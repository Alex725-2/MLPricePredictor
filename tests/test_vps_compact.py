"""Проверки выбора профиля, повторного запуска и восстановления без Docker."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import vps_remote as server


class CompactTests(unittest.TestCase):
    def setUp(self):
        Path(".tmp").mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".tmp"))).resolve()
        self.enterContext(patch.multiple(server, ROOT=self.root, STATE=self.root / "state.json"))

    def test_policies(self):
        for profile, budget in (("fornex", 1024), ("fornex-compact", 768)):
            with self.subTest(profile=profile):
                payload = json.loads(Path(server.profile_path(profile)).read_bytes())
                server.validate_override(payload, profile)
                self.assertEqual(sum(s["mem_limit"] for s in payload["services"].values()), budget * 2**20)
                self.assertEqual(server.budget_for(profile), budget)
                for swap, extra in ((0, 1024), (1023, 1024), (1024, 512), (2048, 512)):
                    needed = budget + extra
                    self.assertEqual(server.threshold(profile, swap), needed)
                    server.enforce(needed, swap, 0, 10, 10, True, profile)
                    with self.assertRaisesRegex(RuntimeError, str(needed)):
                        server.enforce(needed - 1, swap, 0, 10, 10, True, profile)
                    with self.assertRaisesRegex(RuntimeError, "минимум 512"):
                        server.enforce(511, swap, 2048, 10, 10, True, profile)

    def test_reject_unknown_and_mismatched(self):
        for profile in ("", "other", "../fornex", None, []):
            with self.assertRaises(RuntimeError):
                server.profile_path(profile)
        compact = json.loads(Path(server.profile_path("fornex-compact")).read_bytes())
        with self.assertRaises(RuntimeError):
            server.validate_override(compact, "fornex")
        for key, value in (("mem_limit", 123), ("memswap_limit", 0), ("cpus", 1), ("image", "other")):
            with patch.dict(compact["services"]["ml"], {key: value}), self.assertRaises(RuntimeError):
                server.validate_override(compact, "fornex-compact")

    def release(self, profile):
        path = server.profile_path(profile)
        data = {path: Path(path).read_bytes(), server.LOCK: b"{}", "deploy/.env.example": b"MODEL_DIR=\n",
                "models/test": b"abc"}
        files = {k: [len(v), server.hashlib.sha256(v).hexdigest()] for k, v in data.items()}
        request = dict(profile=profile, revision="a"*40, port=18081, nonce="test", files=files.copy())
        with patch.object(server.sys, "stdin") as stream, patch.object(Path, "chmod"):
            stream.buffer = io.BytesIO(b"".join(data.values()))
            name = server.receive(request)
        return name, dict(request, files=files)

    def test_switch_same_sha_and_rollback(self):
        first, regular = self.release("fornex")
        second, compact = self.release("fornex-compact")
        for name, request, other in ((first, regular, compact), (second, compact, regular)):
            self.assertTrue(server.same_release(name, request))
            self.assertFalse(server.same_release(name, other))
        with patch.object(server, "admission"), patch.object(server, "report"), patch.object(server, "run") as run:
            state = {"current": first}
            for candidate, previous, profile in ((second, first, "fornex-compact"), (first, second, "fornex")):
                server.switch(state, candidate)
                state = json.loads(server.STATE.read_text())
                self.assertEqual((state["current"], state["previous"]), (candidate, previous))
                self.assertIn(server.profile_path(profile), run.call_args_list[-2].args)
                self.assertIn(server.profile_path(profile), run.call_args_list[-1].args)
                self.assertIn(server.LOCK, run.call_args.args)

    def test_failed_upgrade_restores_compact(self):
        old, _ = self.release("fornex-compact")
        new, _ = self.release("fornex")
        with patch.object(server, "admission"), patch.object(server, "preflight"), \
                patch.object(server, "report"), patch.object(server, "run") as run:
            run.side_effect = [RuntimeError("up"), None, None]
            with self.assertRaisesRegex(RuntimeError, "up"):
                server.switch({"current": old}, new)
            self.assertIn(server.PROFILE, run.call_args_list[0].args)
            self.assertIn(server.profile_path("fornex-compact"), run.call_args_list[1].args)
            self.assertEqual(json.loads(server.STATE.read_text())["current"], old)

    def test_manifest_validation(self):
        name, _ = self.release("fornex")
        release = self.root / name
        manifest = server.release_manifest(release)
        path = release / "manifest.json"
        path.write_text(json.dumps(manifest["files"]))
        self.assertEqual(server.release_profile(release), "fornex")
        for profile in ("fornex-compact", "unknown"):
            path.write_text(json.dumps(dict(manifest, profile=profile)))
            with self.assertRaises(RuntimeError):
                server.release_profile(release)

    def test_compact_runtime(self):
        name, _ = self.release("fornex-compact")
        release = self.root / name
        items = {}
        for service, (mem, cpu) in server.limits_for("fornex-compact").items():
            group = self.root / service
            group.mkdir()
            for filename, value in {"memory.max": str(mem * 2**20), "memory.swap.max": "0",
                                    "cpu.max": f"{round(cpu * 100000)} 100000", "memory.peak": "123",
                                    "memory.events": "oom 0\noom_kill 0"}.items():
                (group / filename).write_text(value)
            items[service] = dict(Id=service, State=dict(Running=True, Pid=service, OOMKilled=False,
                                  Health=dict(Status="healthy")), RestartCount=0,
                                  HostConfig=dict(Memory=mem * 2**20, MemorySwap=mem * 2**20,
                                                  NanoCpus=round(cpu * 1e9)))
        with patch.object(server, "containers", return_value=items), patch.object(server, "run"), \
                patch.object(server, "host_memory", return_value=(512, 1024)), \
                patch.object(server, "cgroup", side_effect=lambda pid: self.root / pid):
            server.report(release)
            with patch.dict(items["ml"]["HostConfig"], Memory=768 * 2**20), self.assertRaises(RuntimeError):
                server.report(release)
            for filename, value in (("memory.max", "805306368"), ("memory.swap.max", "1"),
                                    ("cpu.max", "50000 100000")):
                path = self.root / "ml" / filename
                original = path.read_text()
                path.write_text(value)
                with self.assertRaises(RuntimeError):
                    server.report(release)
                path.write_text(original)

"""Локальная проверка правил Fornex без доступа к Docker и SSH."""
import copy
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from scripts import verify_linux, vps_remote as server


class ResourceTests(unittest.TestCase):
    def test_profile(self):
        services = json.loads(Path(server.PROFILE).read_text())["services"]
        server.validate_profile(services)
        for service, key in (("backend", "cpus"), ("ml", "mem_limit"), ("frontend", "memswap_limit")):
            damaged = copy.deepcopy(services)
            damaged[service][key] = 0
            with self.assertRaises(RuntimeError):
                server.validate_profile(damaged)
        services["ml"]["environment"]["ML_THREADS"] = "2"
        with self.assertRaises(RuntimeError):
            server.validate_profile(services)

    def test_override_cannot_modify_image_or_ports(self):
        profile = json.loads(Path(server.PROFILE).read_text())
        server.validate_override(profile)
        for key in ("image", "ports", "privileged"):
            with patch.dict(profile["services"]["ml"], {key: True}), self.assertRaises(RuntimeError):
                server.validate_override(profile)

    def test_thresholds(self):
        server.enforce(1536, 1024, 0, 10, 10, True)
        server.enforce(2048, 0, 0, 5, 5, True)
        server.enforce(800, 1024, 736, 5, 5, True)
        for values in ((1312, 0, 0, 15, 10, True), (1312, 2048, 0, 15, 10, True),
                       (1536, 1023, 0, 10, 10, True), (2048, 0, 0, 9.9, 10, True),
                       (2048, 0, 0, 4.9, 5, True), (2048, 0, 0, 10, 5, False),
                       (511, 2048, 1024, 10, 5, True)):
            with self.subTest(values=values), self.assertRaisesRegex(RuntimeError, "заблокирован"):
                server.enforce(*values)

    def test_gate_before_pending_or_start(self):
        with patch.object(server, "admission", side_effect=RuntimeError("RAM")), \
                patch.object(server, "start") as start, patch.object(server, "save") as save:
            with self.assertRaisesRegex(RuntimeError, "RAM"):
                server.switch({"current": "old"}, "new")
            start.assert_not_called()
            save.assert_not_called()

    @patch.object(server, "release_profile", return_value="fornex")
    def test_rollback_uses_saved_profile_and_lock(self, profile):
        with patch.object(server, "run") as run, patch.object(server, "save"), \
                patch.object(server, "admission") as gate, patch.object(server, "preflight") as preflight, \
                patch.object(server, "report") as report:
            run.side_effect = [RuntimeError("up"), None, None]
            with self.assertRaisesRegex(RuntimeError, "up"):
                server.switch({"current": "old"}, "new")
            old = server.ROOT / "old"
            preflight.assert_called_once_with(old)
            self.assertEqual(gate.call_args_list, [call(server.ROOT / "new"), call(old)])
            for entry, name in zip(run.call_args_list[:2], ("new", "old"), strict=True):
                self.assertEqual(entry.kwargs["cwd"], server.ROOT / name)
                self.assertEqual(entry.args[6:10], ("-f", server.PROFILE, "-f", server.LOCK))
                self.assertIn("never", entry.args)
            self.assertIn(server.PROFILE, run.call_args.args)
            self.assertEqual(report.call_count, 3)

    @patch.object(server, "release_profile", return_value="fornex")
    def test_current_frontend_port(self, profile):
        item = {"State": {"Running": True, "Pid": 7}, "NetworkSettings": {"Ports": {
            "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18081"}]}}}
        with patch.object(server, "containers", return_value={"frontend": item}) as containers, \
                patch.object(server, "host_memory", return_value=(1500, 2048)), \
                patch.object(server, "cgroup", return_value=Path("example")), \
                patch.object(Path, "read_text", side_effect=lambda: "memory 1\nanon 41943040"), \
                patch.object(server.shutil, "disk_usage", return_value=MagicMock(free=15 * 2**30)), \
                patch.object(server, "run", side_effect=["/docker", "LISTEN 0 1 127.0.0.1:18081 *:*"] * 2):
            server.admission(Path("old"))
            containers.return_value = {}
            with self.assertRaisesRegex(RuntimeError, "порт 18081"):
                server.admission(Path("new"))

    @patch.object(server, "release_profile", return_value="fornex")
    @patch.object(server, "check_cgroup")
    def test_runtime_checks(self, cgroup, profile):
        items = {name: {"Id": name, "State": {"Running": True, "Pid": 7, "OOMKilled": False,
                 "Health": {"Status": "healthy"}}, "RestartCount": 0, "HostConfig": {
                 "Memory": mem * server.MIB, "MemorySwap": mem * server.MIB, "NanoCpus": round(cpu * 1e9)}}
                 for name, (mem, cpu) in server.LIMITS.items()}
        with patch.object(server, "containers", return_value=items), patch.object(server, "run"), \
                patch.object(server, "host_memory", return_value=(600, 1024)), \
                patch.object(server, "cgroup", return_value=Path("example")), \
                patch.object(Path, "read_text", side_effect=["1048576", "oom 0\noom_kill 0"] * 18):
            server.report(Path("new"))
            ml = items["ml"]
            for obj, key, value in ((ml, "RestartCount", 1), (ml["State"], "OOMKilled", True),
                                    (ml["State"]["Health"], "Status", "starting"),
                                    (ml["HostConfig"], "NanoCpus", 0)):
                with patch.dict(obj, {key: value}), self.assertRaises(RuntimeError):
                    server.report(Path("new"))

    def test_prediction_samples(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(Path, "read_text", return_value="3145728"):
            with verify_linux.observe({"ml": Path("group")}, "Пакет"):
                pass
        self.assertIn("'ml': 3.0", output.getvalue())

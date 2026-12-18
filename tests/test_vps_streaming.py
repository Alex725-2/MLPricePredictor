"""Автономные проверки потоковой передачи и допуска к Deploy."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from scripts import vps, vps_remote as server


def digest(data):
    return hashlib.sha256(data).hexdigest()


class TransferTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.target = self.root / "file"
        self.enterContext(patch.object(server, "ROOT", self.root))
        self.enterContext(patch.object(server, "metrics"))

    def test_stream_boundaries(self):
        for size in (0, 1, server.MIB, 2 * server.MIB + 13):
            with self.subTest(size=size):
                data = b"x" * size
                source = Mock(wraps=io.BytesIO(data + b"next"))
                output = Mock(wraps=io.BytesIO())
                self.assertEqual(server.stream_digest(source, size, output), digest(data))
                self.assertEqual(output.getvalue(), data)
                for entry in source.read.call_args_list:
                    self.assertTrue(0 < entry.args[0] <= 1024 ** 2)
                for entry in output.write.call_args_list:
                    self.assertLessEqual(len(entry.args[0]), 1024 ** 2)
                self.assertEqual(source.read(), b"next")

    def test_local_send_and_changed_model(self):
        data = b"x" * (server.MIB + 9)
        self.target.write_bytes(data)
        model = vps.Model(self.target, len(data), digest(data))
        self.assertEqual(vps.file_spec(model), [len(data), digest(data)])
        output = io.BytesIO()
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            vps.send_file(model, output)
            self.assertTrue(server.matches(self.target, len(data), digest(data)))
            self.assertFalse(server.matches(self.target, len(data) - 1, digest(data)))
            self.assertFalse(server.matches(self.target, len(data), digest(b"bad")))
        self.assertEqual(output.getvalue(), data)
        self.target.write_bytes(data + b"!")
        with self.assertRaises(ValueError):
            vps.send_file(model, io.BytesIO())

    def test_empty_file(self):
        server.receive_file(io.BytesIO(), self.target, 0, digest(b""))
        self.assertTrue(server.matches(self.target, 0, digest(b"")))

    def test_interrupted_or_corrupt(self):
        broken = Mock()
        broken.read.side_effect = [b"a", ConnectionResetError()]
        for source, size in ((io.BytesIO(b"a"), 3), (io.BytesIO(b"bad"), 3),
                             (io.BytesIO(b"abc"), -1), (broken, 3)):
            with self.subTest(size=size), self.assertRaises((RuntimeError, ConnectionResetError)):
                server.receive_file(source, self.target, size, digest(b"abc"))
            self.assertEqual(list(self.root.iterdir()), [])

    def test_failed_rename_and_existing_target(self):
        with patch.object(Path, "replace", side_effect=OSError), self.assertRaises(OSError):
            server.receive_file(io.BytesIO(b"a"), self.target, 1, digest(b"a"))
        self.assertEqual(list(self.root.iterdir()), [])
        self.target.write_bytes(b"old")
        with self.assertRaises(RuntimeError):
            server.receive_file(io.BytesIO(b"a"), self.target, 1, digest(b"a"))
        self.assertEqual(self.target.read_bytes(), b"old")

    def transfer(self, payload):
        env = b"MODEL_DIR=\n"
        files = {"deploy/.env.example": [len(env), digest(env)], "models/test": [3, digest(b"abc")]}
        with patch.object(server.sys, "stdin") as stream, patch.object(Path, "chmod"):
            stream.buffer = io.BytesIO(env + payload)
            return self.root / server.receive(dict(profile="fornex-compact", revision="a" * 40,
                                                   nonce="test", port=18081, files=files))

    def test_cache_integrity(self):
        cache = self.root / "objects"
        for payload in (b"ab", b"xyz"):
            with self.assertRaises(RuntimeError):
                self.transfer(payload)
            self.assertEqual(list(cache.iterdir()), [])
            self.assertFalse(list(self.root.rglob("*.part")))
        first = self.transfer(b"abc")
        second = self.transfer(b"")
        self.assertTrue((first / "models/test").samefile(second / "models/test"))
        obj = cache / digest(b"abc")
        obj.write_bytes(b"bad")
        with self.assertRaises(RuntimeError):
            self.transfer(b"")
        self.transfer(b"abc")
        self.assertEqual(obj.read_bytes(), b"abc")

    def test_cache_publication_failure(self):
        original = Path.replace

        def replace(path, target):
            if target.parent.name == "objects":
                raise OSError
            return original(path, target)

        with patch.object(Path, "replace", replace), self.assertRaises(OSError):
            self.transfer(b"abc")
        self.assertEqual(list((self.root / "objects").iterdir()), [])


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.enterContext(patch.object(server, "metrics"))
        clock = self.enterContext(patch.object(server, "time"))
        clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = self.advance
        self.enterContext(patch.object(server, "release_profile", return_value="fornex-compact"))
        self.enterContext(patch.object(server, "containers", return_value={}))
        self.controllers = self.enterContext(patch.object(Path, "read_text", return_value="memory"))
        self.disk = self.enterContext(patch.object(server.shutil, "disk_usage", return_value=Mock(free=10 * 2**30)))
        self.command = self.enterContext(patch.object(server, "run", return_value=""))
        self.memory = self.enterContext(patch.object(server, "host_memory", return_value=(1280, 1024)))

    def advance(self, seconds):
        self.assertEqual(seconds, 2)
        self.now += seconds

    def gate(self):
        server.admission(Path("release"), before_pull=True, stabilize=True)

    def test_three_successes(self):
        self.gate()
        self.assertEqual((self.now, self.memory.call_count), (4, 3))

    def test_reset_after_dip(self):
        self.memory.side_effect = [(1280, 1024)] * 2 + [(1279, 1024)] + [(1280, 1024)] * 3
        self.gate()
        self.assertEqual(self.now, 10)

    def test_swap_changes_threshold(self):
        self.memory.side_effect = [(1280, 1024), (1791, 1023)] + [(1792, 1023)] * 3
        self.gate()
        self.assertEqual(self.now, 8)

    def test_no_pending_on_timeout(self):
        self.memory.return_value = (1270, 2045)
        state = {}
        with patch.object(server, "save") as save, patch.object(server, "start") as start:
            with self.assertRaises(server.MemoryShortage):
                server.switch(state, "candidate", deploy=True)
            save.assert_not_called()
            start.assert_not_called()
        self.assertNotIn("pending", state)
        self.assertEqual(self.now, 30)

    def test_deadline_includes_checks(self):
        def slow_check():
            self.now += 9
            return 1280, 1024
        self.memory.side_effect = slow_check
        with self.assertRaises(server.MemoryShortage):
            self.gate()

    def test_non_memory_failures_do_not_wait(self):
        self.memory.return_value = (1000, 1024)
        self.disk.return_value.free = 9 * 2**30
        with self.assertRaisesRegex(RuntimeError, "диск"):
            self.gate()
        self.disk.return_value.free = 10 * 2**30
        self.command.return_value = "occupied"
        with self.assertRaisesRegex(RuntimeError, "порт"):
            self.gate()
        self.controllers.return_value = "cpu"
        with self.assertRaisesRegex(RuntimeError, "cgroup"):
            self.gate()
        self.assertEqual(self.now, 0)

    def test_final_port_check(self):
        self.command.side_effect = ["/docker", ""] * 2 + ["/docker", "occupied"]
        with self.assertRaisesRegex(RuntimeError, "порт"):
            self.gate()
        self.assertEqual(self.now, 4)

    def test_rollback_single_check(self):
        server.admission(Path("old"))
        self.assertEqual((self.now, self.memory.call_count), (0, 1))


class RecoveryTests(unittest.TestCase):
    def test_pending_with_and_without_current(self):
        for current in ("old", None):
            with self.subTest(current=current), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                state = root / "state.json"
                state.write_text(json.dumps(dict(project="mlpricepredictor-" + "a" * 32,
                                                 port=18081, current=current, pending="new")))
                remote = MagicMock()
                remote.__str__.return_value = "/home/test"
                remote.__truediv__.side_effect = root.__truediv__
                remote.is_symlink.return_value = False
                remote.stat.return_value = Mock(st_mode=0o40700, st_uid=0)
                with (
                    patch.object(server, "ROOT", remote),
                    patch.object(server, "STATE", state),
                    patch.dict(server.sys.modules, {"fcntl": MagicMock()}),
                    patch.dict(os.environ),
                    patch.object(os, "umask"),
                    patch.object(os, "getuid", return_value=0, create=True),
                    patch.object(server.platform, "machine", return_value="x86_64"),
                    patch.object(server, "preflight") as preflight,
                    patch.object(server, "admission") as gate,
                    patch.object(server, "start") as start,
                    patch.object(server, "dc") as compose,
                ):
                    server.manage(dict(action="rollback", profile="fornex", port=18081))
                self.assertIsNone(json.loads(state.read_text())["pending"])
                if current:
                    preflight.assert_called_once_with(root / current)
                    gate.assert_called_once_with(root / current)
                    start.assert_called_once_with(root / current)
                    compose.assert_not_called()
                else:
                    gate.assert_not_called()
                    start.assert_not_called()
                    compose.assert_called_once_with(root / "new", "stop")


class MetricsTests(unittest.TestCase):
    def test_command_deadline(self):
        with patch.object(server.time, "monotonic", return_value=28), patch.object(server.subprocess, "run") as run:
            server.run("docker", "info", deadline=30)
            self.assertEqual(run.call_args.kwargs["timeout"], 2)
            with self.assertRaisesRegex(RuntimeError, "Истекло"):
                server.run("ss", deadline=28)
            run.assert_called_once()

    def test_optional_psi(self):
        rows = ["MemAvailable: 2048 kB", "VmHWM: 1024 kB", "oom_kill 4\npswpin 8", FileNotFoundError()]
        with patch.object(Path, "read_text", side_effect=rows), patch("sys.stdout", new_callable=io.StringIO) as log:
            server.metrics("проверка")
        for value in ("[проверка]", "MemAvailable=2.00", "VmHWM=1.00", "oom_kill=4", "pswpin=8", "PSI недоступно"):
            self.assertIn(value, log.getvalue())

"""Проверки протокола и отката без SSH и Docker."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

from scripts import vps_remote as server


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        Path(".tmp").mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state.json"
        changes = patch.multiple(server, ROOT=self.root, STATE=self.state)
        changes.start()
        self.admission = self.enterContext(patch.object(server, "admission"))
        self.preflight = self.enterContext(patch.object(server, "preflight"))
        self.addCleanup(changes.stop)

    def test_failed_upgrade(self):
        with patch.object(server, "start", side_effect=[RuntimeError(), None]) as start:
            with self.assertRaises(RuntimeError):
                server.switch({"current": "old", "previous": "older"}, "new")
            self.assertEqual(start.call_args_list, [call(self.root / "new"), call(self.root / "old")])
        state = json.loads(self.state.read_text())
        self.assertEqual(state["current"], "old")
        self.assertEqual(state["previous"], "older")
        self.assertIsNone(state["pending"])

    def test_failed_recovery(self):
        with patch.object(server, "start", side_effect=RuntimeError()):
            with self.assertRaises(RuntimeError):
                server.switch({"current": "old"}, "new")
        self.assertEqual(json.loads(self.state.read_text())["pending"], "new")

    def test_first_failure(self):
        with patch.object(server, "start", side_effect=RuntimeError()), patch.object(server, "dc") as dc:
            with self.assertRaises(RuntimeError):
                server.switch({}, "new")
            dc.assert_called_once_with(self.root / "new", "stop")
        self.assertNotIn("current", json.loads(self.state.read_text()))

    def test_rollback_and_repeat(self):
        with patch.object(server, "start"):
            server.switch({"current": "new", "previous": "old"}, "old")
            server.switch(json.loads(self.state.read_text()), "old")
        state = json.loads(self.state.read_text())
        self.assertEqual((state["current"], state["previous"]), ("old", "new"))

    def transfer(self, payload):
        env = b"FRONTEND_PORT=\nMODEL_DIR=/tmp\n"
        files = {k: [len(v), hashlib.sha256(v).hexdigest()]
                 for k, v in [("deploy/.env.example", env), ("models/example", b"abc")]}
        with patch.object(server.sys, "stdin") as stream, patch.object(Path, "chmod"):
            stream.buffer = io.BytesIO(env + payload)
            return self.root / server.receive(dict(profile="fornex", revision="a"*40, nonce="test", port=18081, files=files))

    def test_reuse(self):
        first = self.transfer(b"abc")
        second = self.transfer(b"")
        self.assertTrue((first / "models/example").samefile(second / "models/example"))
        self.assertIn("FRONTEND_PORT=18081", (second / "deploy/.env").read_text())

    def test_damage(self):
        with self.assertRaises(RuntimeError):
            self.transfer(b"bad")
        with self.assertRaises(RuntimeError):
            self.transfer(b"a")

    def test_artifact(self):
        from argparse import Namespace
        from scripts import vps
        lines = Path("deploy/586081f.digests.txt").read_text().splitlines()
        sha = lines[0].split()[0].split(":")[1]
        args = Namespace(action="deploy", profile="fornex", revision=sha, digests=self.root / "digests.txt")
        args.digests.write_text("\n".join(lines))
        lock = self.root / "compose.digests.json"
        lock.write_text('{"services":{}}')
        with self.assertRaises(ValueError):
            vps.prepare(args)
        services = {}
        for line in lines:
            tag, digest = line.split()
            repo = tag.split(":")[0]
            services[repo.split("-")[-1]] = {"image": repo + "@" + digest}
        lock.write_text(json.dumps({"services": services}))
        with patch.object(vps.subprocess, "check_output", side_effect=LookupError()) as git:
            with self.assertRaises(LookupError):
                vps.prepare(args)
            git.assert_called_once_with(["git", "show", sha + ":deploy/models.json"])

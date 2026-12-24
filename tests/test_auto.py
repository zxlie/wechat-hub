import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wechat_hub import auto


class AutoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "profile with spaces"
        self.path = self.root / "Library" / "LaunchAgents" / f"{auto.LABEL}.plist"
        self.loaded = False
        self.calls = []
        for replacement in (
            patch.object(Path, "home", return_value=self.root),
            patch.object(auto.sys, "platform", "darwin"),
            patch.object(auto, "_launchctl", side_effect=self.fake),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)

    def fake(self, command, target, *args):
        if command != "print":
            self.calls.append(command)
            self.loaded = command == "bootstrap"
        return subprocess.CompletedProcess(
            [], int(command == "print" and not self.loaded), f"\tpath = {self.path}\n"
        )

    def test_repeat(self):
        self.assertFalse(auto.manage("status", self.state, 300)["enabled"])
        for _ in range(2):
            self.assertTrue(auto.manage("enable", self.state, 300)["enabled"])
        job = plistlib.loads(self.path.read_bytes())
        self.assertEqual(job["StartInterval"], 300)
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(
            job["ProgramArguments"][-2:], [str(self.state.resolve()), "sync"]
        )
        self.assertTrue(auto.manage("status", self.state, 300)["enabled"])
        with self.assertRaises(RuntimeError):
            auto.manage("disable", self.root, 300)
        for _ in range(2):
            self.assertFalse(auto.manage("disable", self.state, 300)["enabled"])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.calls, ["bootstrap", "bootout"])

    def test_unrelated_plist(self):
        self.path.parent.mkdir(parents=True)
        data = plistlib.dumps({"Label": "other"})
        self.path.write_bytes(data)
        for action in ("enable", "disable"):
            with self.assertRaises(RuntimeError):
                auto.manage(action, self.state, 300)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertFalse(self.calls)

    def test_failed_bootstrap(self):
        with patch.object(
            auto, "_launchctl", return_value=subprocess.CompletedProcess([], 1, "")
        ):
            with self.assertRaises(RuntimeError):
                auto.manage("enable", self.state, 300)
        self.assertFalse(self.path.exists())

    def test_unsupported(self):
        with patch.object(auto.sys, "platform", "linux"):
            self.assertFalse(auto.manage("status", self.state, 300)["supported"])
            with self.assertRaises(RuntimeError):
                auto.manage("enable", self.state, 300)

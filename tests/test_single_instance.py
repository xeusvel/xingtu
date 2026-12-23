"""Tests for the one-main-window-per-user local-socket guard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

from PySide6.QtWidgets import QApplication

from xingtu.single_instance import SingleInstance

ROOT = Path(__file__).resolve().parent.parent

_SERVER_CODE = """
import json, os, sys
sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(), ".deps"))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from xingtu.single_instance import SingleInstance
app = QApplication([])
guard = SingleInstance(sys.argv[1])
seen = [0]
def got(args):
    print("GOT " + json.dumps(args, ensure_ascii=False), flush=True)
    seen[0] += 1
    if seen[0] >= 2:
        app.quit()
guard.message_received.connect(got)
print("READY" if guard.listen() else "FAIL", flush=True)
QTimer.singleShot(10000, app.quit)
app.exec()
"""


class SingleInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._app = QApplication.instance() or QApplication([])
        self._name = f"XingTu.Test.{uuid.uuid4().hex}"
        self._child: subprocess.Popen | None = None

    def tearDown(self) -> None:
        if self._child is not None and self._child.poll() is None:
            self._child.kill()
            self._child.communicate()

    def test_second_launch_sends_arguments_to_first_instance(self) -> None:
        env = os.environ.copy()
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        self._child = subprocess.Popen(
            [sys.executable, "-c", _SERVER_CODE, self._name],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        ready = self._child.stdout.readline().strip()
        self.assertEqual(ready, "READY", self._child.stderr.read() if ready != "READY" else "")
        time.sleep(0.25)
        client = SingleInstance(self._name)
        self.assertTrue(client.notify_existing(["C:/pics/a b.jpg", "--open"]))
        self.assertTrue(client.notify_existing([]))
        out, err = self._child.communicate(timeout=15)
        got = [
            json.loads(line[len("GOT "):])
            for line in out.splitlines()
            if line.startswith("GOT ")
        ]
        self.assertEqual(got, [["C:/pics/a b.jpg", "--open"], []], err)

    def test_no_server_means_we_are_first(self) -> None:
        client = SingleInstance(self._name)
        self.assertFalse(client.notify_existing([]))
        self.assertTrue(client.listen())
        client.close()
        # The name is free again, so the next launch becomes the first one.
        nxt = SingleInstance(self._name)
        self.assertFalse(nxt.notify_existing([]))
        self.assertTrue(nxt.listen())
        nxt.close()


if __name__ == "__main__":
    unittest.main()

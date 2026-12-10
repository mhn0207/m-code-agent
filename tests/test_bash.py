import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

from agent.background import BackgroundTasks
from agent.tools.bash import BACKGROUND_TIMEOUT, FOREGROUND_TIMEOUT, run_bash, run_teammate_bash


class BashResultTests(unittest.TestCase):
    def assert_results(self, command, *, status, foreground, background=None):
        self.assertEqual(run_bash(command), foreground)
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(run_teammate_bash(command, cwd=Path(directory).resolve()), foreground)

        tasks = BackgroundTasks()
        block = SimpleNamespace(input={"command": command})
        # 同步运行工作线程的入口，便于确定性地检查真实启动回执和完成通知。
        with (
            patch("agent.background.Thread", new=lambda *, target, **_: SimpleNamespace(start=target)),
            patch("agent.background.PREVIEW_CHARS", 1),
        ):
            receipt = tasks.start_background_task(block)
            notifications = tasks.collect_background_results()

        self.assertEqual(len(notifications), 1)
        notification = ElementTree.fromstring(notifications[0]["text"])
        self.assertIn(notification.findtext("task_id"), receipt)
        self.assertEqual(notification.findtext("status"), status)
        self.assertEqual(notification.findtext("summary"), background or foreground)
        self.assertEqual(tasks.collect_background_results(), [])

    def test_reports_nonzero_exit_without_output(self):
        self.assert_results(
            "exit /b 7" if os.name == "nt" else "exit 7",
            status="failed",
            foreground="Error: Command exited with code 7.",
        )

    def test_reports_success_without_output(self):
        self.assert_results(
            "exit /b 0" if os.name == "nt" else "exit 0",
            status="succeeded",
            foreground="Success: Command exited with code 0.",
        )

    def test_reports_timeout_in_all_execution_paths(self):
        with patch("agent.tools.bash.subprocess.run", side_effect=subprocess.TimeoutExpired("example", 1)):
            self.assert_results(
                "example",
                status="timed_out",
                foreground=f"Error: Timeout ({FOREGROUND_TIMEOUT}s)",
                background=f"Error: Timeout ({BACKGROUND_TIMEOUT}s)",
            )

import logging
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from ops_agent.checks import CheckRunner
from ops_agent.incidents import IncidentManager
from ops_agent.models import CheckResult
from ops_agent.store import IncidentStore


class ProcessMonitoringTests(unittest.TestCase):
    def test_detects_process_running_then_stopped(self):
        marker = f"ops-agent-smoke-{uuid.uuid4()}"
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)", marker],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        check = {
            "id": "test-process",
            "name": "本地测试进程",
            "type": "process",
            "name_contains": Path(sys.executable).name,
            "cmdline_contains": marker,
            "minimum_count": 1,
            "severity": "critical",
        }
        runner = CheckRunner(Path.cwd())
        try:
            running = runner.run(check)
            self.assertTrue(running.healthy, running.summary)
        finally:
            process.terminate()
            process.wait(timeout=5)

        stopped = None
        for _ in range(10):
            stopped = runner.run(check)
            if not stopped.healthy:
                break
            time.sleep(0.1)
        self.assertIsNotNone(stopped)
        self.assertEqual(stopped.status, "critical")

    def test_failure_and_recovery_are_each_recorded_once(self):
        config = {
            "incidents": {"repeat_after_seconds": 300, "notify_recovery": True},
            "llm": {"enabled": False, "minimum_severity": "warning"},
            "notifications": {"dingtalk": {"enabled": False}},
        }
        logger = logging.getLogger("incident-test")
        logger.addHandler(logging.NullHandler())
        with tempfile.TemporaryDirectory() as directory:
            store = IncidentStore(Path(directory) / "incidents.jsonl")
            manager = IncidentManager(store, lambda: config, logger)
            healthy = CheckResult("service", "服务", "process", "healthy", "进程正常")
            failed = CheckResult(
                "service", "服务", "process", "critical", "进程死亡", severity="critical"
            )
            manager.handle(healthy)
            manager.handle(failed)
            manager.handle(failed)
            manager.handle(healthy)
            manager.close()
            incidents = list(reversed(store.latest(10)))
            self.assertEqual([item["state"] for item in incidents], ["firing", "recovered"])


if __name__ == "__main__":
    unittest.main()

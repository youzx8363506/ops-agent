import logging
import tempfile
import unittest
from pathlib import Path

from ops_agent.incidents import IncidentManager
from ops_agent.store import IncidentStore


class EventIngestionTests(unittest.TestCase):
    def test_application_error_is_recorded_and_deduplicated(self):
        config = {
            "incidents": {"repeat_after_seconds": 300, "notify_recovery": True},
            "llm": {"enabled": False, "minimum_severity": "warning"},
            "notifications": {
                "dingtalk": {"enabled": False},
                "wecom": {"enabled": False},
            },
        }
        logger = logging.getLogger("event-ingestion-test")
        logger.addHandler(logging.NullHandler())
        with tempfile.TemporaryDirectory() as directory:
            store = IncidentStore(Path(directory) / "incidents.jsonl")
            manager = IncidentManager(store, lambda: config, logger)
            event = {
                "source": "newsmes-backend",
                "severity": "critical",
                "title": "数据库查询失败",
                "message": "连接超时",
                "exception_type": "SqlException",
                "trace_id": "trace-1",
            }
            first = manager.ingest_event(event)
            manager.ingest_event(event)
            manager.close()
            incidents = store.latest(10)
            self.assertTrue(first["accepted"])
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0]["check_type"], "application_event")
            self.assertIn("数据库查询失败", incidents[0]["summary"])


if __name__ == "__main__":
    unittest.main()

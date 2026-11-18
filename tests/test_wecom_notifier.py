import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ops_agent.notifiers import WeComNotifier


class _Handler(BaseHTTPRequestHandler):
    received = None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        type(self).received = json.loads(self.rfile.read(length).decode("utf-8"))
        body = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class WeComNotifierTests(unittest.TestCase):
    def test_sends_incident_to_local_bridge(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = {
                "enabled": True,
                "bridge_url": f"http://127.0.0.1:{server.server_port}/notify",
                "keyword": "测试告警",
            }
            incident = {
                "incident_id": "INC-1",
                "check_name": "后端进程",
                "state": "firing",
                "severity": "critical",
                "created_at": "2026-11-18T16:00:00+08:00",
                "summary": "进程已停止",
            }
            outcome = WeComNotifier().send(incident, config)
            self.assertEqual(outcome["status"], "sent")
            self.assertIn("后端进程", _Handler.received["markdown"])
            self.assertIn("进程已停止", _Handler.received["markdown"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()

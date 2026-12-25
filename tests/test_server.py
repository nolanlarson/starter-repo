import io
import json
import unittest
from unittest.mock import Mock, patch

from app.agent import MAX_PROMPT_CHARS
from app.server import AgentRequestHandler


class AgentServerTests(unittest.TestCase):
    def test_structured_http_log_has_request_id_and_metadata(self):
        handler = AgentRequestHandler.__new__(AgentRequestHandler)
        handler.request_id = "request-123"
        handler.request_started_at = 0
        handler.command = "POST"
        handler.path = "/stream?private=query"

        with (
            patch("app.server.perf_counter", return_value=0.125),
            self.assertLogs("app.server", level="INFO") as captured,
        ):
            handler.log_message('"POST /stream" %s %s', "POST /stream", 200, "-")

        record = json.loads(captured.records[0].getMessage())
        self.assertEqual(record["event"], "http_request")
        self.assertEqual(record["request_id"], "request-123")
        self.assertEqual(record["method"], "POST")
        self.assertEqual(record["path"], "/stream")
        self.assertEqual(record["status"], 200)
        self.assertEqual(record["duration_ms"], 125.0)

    def test_rejects_oversized_prompt_before_starting_agent(self):
        body = json.dumps({"prompt": "x" * (MAX_PROMPT_CHARS + 1)}).encode()
        handler = AgentRequestHandler.__new__(AgentRequestHandler)
        handler.path = "/stream"
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()

        with patch.object(handler, "_stream_events") as stream_events:
            handler.do_POST()

        handler.send_response.assert_called_once_with(413)
        self.assertIn("character limit", handler.wfile.getvalue().decode())
        stream_events.assert_not_called()


if __name__ == "__main__":
    unittest.main()
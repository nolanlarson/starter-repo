"""HTTP server that exposes the agent pipeline as an SSE endpoint."""

import argparse
import asyncio
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import perf_counter
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from app.agent import MAX_PROMPT_CHARS, stream_agent_response

LOGGER = logging.getLogger(__name__)


class AgentRequestHandler(BaseHTTPRequestHandler):
    def _start_request(self) -> str:
        request_id = uuid4().hex
        self.request_id = request_id
        self.request_started_at = perf_counter()
        return request_id

    def do_GET(self) -> None:
        self._start_request()
        if urlparse(self.path).path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        request_id = self._start_request()
        if urlparse(self.path).path != "/stream":
            self._send_json(404, {"error": "not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > 1_000_000:
                raise ValueError("request body must be between 1 and 1000000 bytes")
            payload: Any = json.loads(self.rfile.read(content_length))
            prompt = payload.get("prompt") if isinstance(payload, dict) else None
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("prompt must be a non-empty string")
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json(400, {"error": str(error)})
            return
        if len(prompt) > MAX_PROMPT_CHARS:
            self._send_json(
                413,
                {"error": f"prompt exceeds the {MAX_PROMPT_CHARS:,}-character limit"},
            )
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

        try:
            asyncio.run(self._stream_events(prompt, request_id))
        except (BrokenPipeError, ConnectionResetError):
            pass

    async def _stream_events(self, prompt: str, request_id: str) -> None:
        async for event in stream_agent_response(prompt, request_id=request_id):
            encoded = json.dumps(event, ensure_ascii=False)
            self.wfile.write(f"data: {encoded}\n\n".encode("utf-8"))
            self.wfile.flush()

    def _send_json(self, status: int, payload: dict[str, str]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string: str, *args: object) -> None:
        status = args[1] if len(args) > 1 else None
        duration_ms = round(
            (perf_counter() - self.request_started_at) * 1000, 2
        )
        record = {
            "event": "http_request",
            "request_id": self.request_id,
            "method": self.command,
            "path": urlparse(self.path).path,
            "status": status,
            "duration_ms": duration_ms,
        }
        LOGGER.info(json.dumps(record, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent SSE server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    server = ThreadingHTTPServer((args.host, args.port), AgentRequestHandler)
    print(f"Agent server listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping agent server")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
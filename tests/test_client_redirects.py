"""Regression tests for authenticated HTTP redirects in the Dify API client."""

import json
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from figranium_client import FigraniumClient, FigraniumError, normalize_base_url


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class _Destination(_Handler):
    requests = []

    def do_GET(self):
        self._record()

    def do_POST(self):
        self._record()

    def _record(self):
        type(self).requests.append(dict(self.headers))
        body = json.dumps({"tasks": []}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Redirect(_Handler):
    destination = ""

    def do_GET(self):
        self._redirect()

    def do_POST(self):
        self._redirect()

    def _redirect(self):
        self.send_response(302)
        self.send_header("Location", type(self).destination)
        self.end_headers()


class _Success(_Handler):
    def do_GET(self):
        body = b'{"tasks":[]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def _server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


class AuthenticatedRedirectTests(unittest.TestCase):
    def test_cross_origin_redirect_never_receives_api_key(self):
        for method in ("GET", "POST"):
            with self.subTest(method=method):
                _Destination.requests = []
                with _server(_Destination) as destination:
                    _Redirect.destination = destination + "/capture"
                    with _server(_Redirect) as origin:
                        client = FigraniumClient(origin, "private-api-key", 5)
                        with self.assertRaisesRegex(FigraniumError, "Redirects are blocked"):
                            if method == "GET":
                                client.list_tasks()
                            else:
                                client.execute_task("task-1", {})
                self.assertEqual(_Destination.requests, [])

    def test_non_redirected_requests_still_succeed(self):
        with _server(_Success) as origin:
            client = FigraniumClient(origin, "private-api-key", 5)
            self.assertEqual(client.list_tasks(), {"tasks": []})


class _NonUtf8(_Handler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"\xff")


class _Forbidden(_Handler):
    def do_GET(self):
        self.send_response(403)
        self.end_headers()


class InputAndResponseTests(unittest.TestCase):
    def test_rejects_bad_base_urls(self):
        for url in ("http://[::1", "http://example.com:99999",
                    "https://user:pass@example.com", "http://bad host",
                    "https://example.com?x=1", "ftp://example.com"):
            with self.subTest(url=url), self.assertRaises(FigraniumError):
                normalize_base_url(url)
        self.assertEqual(normalize_base_url(" http://localhost:11345/proxy/ "),
                         "http://localhost:11345/proxy")

    def test_rejects_dot_segment_task_ids(self):
        client = FigraniumClient("http://127.0.0.1:1", "test", 1)
        for task_id in ("", " ", ".", ".."):
            with self.subTest(task_id=task_id), self.assertRaisesRegex(FigraniumError, "valid Task ID"):
                client.execute_task(task_id, {})

    def test_invalid_utf8_and_forbidden_are_safe_tool_errors(self):
        for handler, message in ((_NonUtf8, "invalid UTF-8"), (_Forbidden, "lacks the required permission")):
            with self.subTest(handler=handler), _server(handler) as origin:
                with self.assertRaisesRegex(FigraniumError, message):
                    FigraniumClient(origin, "test", 1).list_tasks()


if __name__ == "__main__":
    unittest.main()

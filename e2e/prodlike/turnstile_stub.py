"""Stand-in for Cloudflare's siteverify endpoint: the token "pass" succeeds, any other token fails."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        token = parse_qs(body).get("response", [""])[0]
        ok = token.startswith("pass")
        payload = (
            b'{"success": true}'
            if ok
            else b'{"success": false, "error-codes": ["invalid-input-response"]}'
        )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_: object) -> None:
        pass


HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()

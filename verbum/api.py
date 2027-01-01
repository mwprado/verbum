"""Opt-in HTTP service scaffold. Lexical API v1 is deliberately not defined yet."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .client import Client


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        try:
            body = self.server.client.health()
            code = 200
        except (OSError, ValueError):
            body = {"status": "unavailable"}
            code = 503
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="verbum-api")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    # No dictionary contents are exposed until authentication and the v1 contract
    # have been designed. Do not offer a public bind address in this phase.
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.client = Client()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

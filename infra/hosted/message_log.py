"""Stands in for Healthchecks.io in the Hosted check workflow: prints one line for each message.

python3 infra/hosted/message_log.py <address> <port>
"""

import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Log(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        text = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        print(self.command, self.path, text.replace("\n", " | "), flush=True)
        self.send_response(200)
        self.end_headers()

    do_POST = do_GET

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer((sys.argv[1], int(sys.argv[2])), Log).serve_forever()

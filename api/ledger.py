import json
import logging
from http.server import BaseHTTPRequestHandler

from ledger.models import LedgerError
from ledger.web import process_upload

MAX_BODY_BYTES = 2_100_000


class handler(BaseHTTPRequestHandler):
    def respond(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
            self.respond(415, {"error": "Expected a JSON upload."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.respond(400, {"error": "Invalid request length."})
            return
        if not 0 < length <= MAX_BODY_BYTES:
            self.respond(413, {"error": "Upload exceeds the 1.5 MB total file limit."})
            return
        try:
            payload = json.loads(self.rfile.read(length))
            self.respond(200, process_upload(payload))
        except (ValueError, UnicodeError) as exc:
            self.respond(400, {"error": str(exc)})
        except (LedgerError, ArithmeticError) as exc:
            self.respond(422, {"error": str(exc)})
        except Exception:
            logging.exception("Ledger request failed")
            self.respond(500, {"error": "Could not process these exports. Please try again."})

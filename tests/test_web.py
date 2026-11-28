import base64
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from api.ledger import handler
from ledger.models import LedgerError
from ledger.web import MAX_FILE_BYTES, process_upload, results

ROOT = Path(__file__).resolve().parents[1]


def payload():
    return {"files": {path.name: base64.b64encode(path.read_bytes()).decode("ascii")
                      for path in (ROOT / "data").iterdir()}}


class WebTests(unittest.TestCase):
    @patch("ledger.fx.fetch_json")
    def test_upload_matches_cli_outputs_and_preserves_original_bytes(self, fetch):
        fetch.return_value = json.loads((ROOT / "tests/fixtures/ecb_rates.json").read_text())
        self.assertEqual(process_upload(payload()), results(ROOT / "output"))

    def test_requires_exact_file_names(self):
        for value in (None, [], {}, {"files": {}}, {"files": {"../escape": ""}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                process_upload(value)

    def test_rejects_bad_encoding(self):
        request = payload()
        request["files"]["broker_a.csv"] = "!not-base64!"
        with self.assertRaisesRegex(ValueError, "invalid file encoding"):
            process_upload(request)

    def test_rejects_oversized_file(self):
        request = payload()
        request["files"]["broker_a.csv"] = base64.b64encode(b"x" * (MAX_FILE_BYTES + 1)).decode()
        with self.assertRaisesRegex(ValueError, "500 KB"):
            process_upload(request)


class QuietHandler(handler):
    def log_message(self, *args):
        pass


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/api/ledger"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, data, content_type="application/json"):
        request = Request(self.url, data=data, headers={"Content-Type": content_type}, method="POST")
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response), response.headers

    @patch("api.ledger.process_upload", return_value={"files": {}, "tables": {}})
    def test_success_and_no_store(self, process):
        status, result, headers = self.request(b'{"files":{}}')
        self.assertEqual((status, result), (200, {"files": {}, "tables": {}}))
        self.assertEqual(headers["Cache-Control"], "no-store")
        process.assert_called_once_with({"files": {}})

    def test_invalid_json_and_content_type(self):
        self.assertEqual(self.request(b"{")[0], 400)
        self.assertEqual(self.request(b"{}", "text/plain")[0], 415)

    @patch("api.ledger.process_upload", side_effect=LedgerError("No ECB rate available"))
    def test_processing_failure_is_visible(self, process):
        status, result, _ = self.request(b'{"files":{}}')
        self.assertEqual(status, 422)
        self.assertIn("No ECB rate", result["error"])


if __name__ == "__main__":
    unittest.main()

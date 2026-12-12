from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import main as m


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.requests = []
        self.handler = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests.append(self.path)
                owner.handler(self)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:%s" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_interrupted_download_restarts_cleanly(self):
        def send(request):
            request.send_response(200)
            request.send_header("Content-Length", "8")
            request.end_headers()
            request.wfile.write(b"bad" if len(self.requests) == 1 else b"complete")

        self.handler = send
        dest = self.root / "mod.zip"
        m.http_get_raw(self.base + "/my mod.zip?keep=%2B", dest)
        self.assertEqual(self.requests, ["/my%20mod.zip?keep=%2B"] * 2)
        self.assertEqual(dest.read_bytes(), b"complete")
        self.assertFalse(Path(str(dest) + ".part").exists())

    def test_invalid_response_cannot_replace_archive(self):
        def send(request):
            request.send_response(200)
            request.send_header("Content-Type", "text/html")
            request.end_headers()
            request.wfile.write(b"<html>Login</html>")

        self.handler = send
        dest = self.root / "mod.zip"
        dest.write_bytes(b"previous")
        with self.assertRaises(m.InstallError):
            m.http_get_raw(self.base + "/invalid", dest)
        self.assertEqual(dest.read_bytes(), b"previous")
        self.assertEqual(len(self.requests), 1)

    def test_account_and_downloads_use_default_browser(self):
        urls = [m.API_KEYS_URL, m.App._mod_page_url(107, 113), m.App._mod_page_url(2380, 111)]
        with patch.object(m.os, "startfile") as launch:
            for url in urls:
                m.open_nexus_page(url)
            self.assertEqual([c.args for c in launch.call_args_list], [(url,) for url in urls])

    def test_default_browser_launch_failure(self):
        with patch.object(m.os, "startfile", side_effect=OSError), self.assertRaises(m.InstallError):
            m.open_nexus_page(m.API_KEYS_URL)


if __name__ == "__main__":
    unittest.main()



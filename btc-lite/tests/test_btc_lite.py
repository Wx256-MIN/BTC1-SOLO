"""Unit and HTTP endpoint tests for Bitcoin Core Lite dashboard."""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

MOD_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "dashboard.py"))
HTML_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "index.html"))
SPEC = importlib.util.spec_from_file_location("btc_lite_dashboard", MOD_PATH)
assert SPEC and SPEC.loader
dashboard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dashboard)


class TestBtcLiteDashboard(unittest.TestCase):
    def test_validate_and_save_settings_preserves_rpc(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            conf_path = os.path.join(tmpdir, "bitcoin.conf")
            with open(conf_path, "w", encoding="utf-8") as f:
                f.write(
                    "server=1\n"
                    "rpcuser=btclitedashboard\n"
                    "rpcpassword=secretpass\n"
                    "prune=2048\n"
                    "dbcache=96\n"
                    "maxconnections=5\n"
                )

            with self.assertRaises(ValueError):
                dashboard.validate_settings({"prune": 100})
            with self.assertRaises(ValueError):
                dashboard.validate_settings({"maxconnections": 50})
            with self.assertRaises(ValueError):
                dashboard.validate_settings({"dbcache": 1024})

            updates = dashboard.validate_settings(
                {
                    "prune": 550,
                    "dbcache": 64,
                    "maxmempool": 16,
                    "maxconnections": 4,
                    "maxuploadtarget": 25,
                    "blocksonly": 1,
                    "par": 1,
                }
            )
            dashboard.save_settings(updates, conf_path)
            parsed = dashboard.read_config(conf_path)
            self.assertEqual(parsed["rpcuser"], "btclitedashboard")
            self.assertEqual(parsed["rpcpassword"], "secretpass")
            self.assertEqual(parsed["prune"], "550")
            self.assertEqual(parsed["dbcache"], "64")
            self.assertEqual(parsed["maxmempool"], "16")
            self.assertEqual(parsed["maxconnections"], "4")
            self.assertEqual(parsed["maxuploadtarget"], "25")
            self.assertEqual(parsed["blocksonly"], "1")
            self.assertEqual(parsed["par"], "1")

    def test_http_endpoints_with_mock_rpc(self) -> None:
        class MockRPC(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method = req.get("method")
                res = {}
                if method == "getblockchaininfo":
                    res = {
                        "chain": "main",
                        "blocks": 880000,
                        "headers": 880000,
                        "initialblockdownload": False,
                        "verificationprogress": 1.0,
                        "size_on_disk": 1950000000,
                    }
                elif method == "getnetworkinfo":
                    res = {"connections": 5, "subversion": "/Satoshi:32.1.0/"}
                elif method == "getnettotals":
                    res = {"totalbytesrecv": 12500000, "totalbytessent": 1200000}
                elif method == "getmempoolinfo":
                    res = {"size": 1420, "bytes": 4200000}
                body = json.dumps({"result": res, "error": None, "id": req.get("id")}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        rpc_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockRPC)
        rpc_thread = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
        rpc_thread.start()

        with tempfile.TemporaryDirectory() as tmpdir:
            conf_path = os.path.join(tmpdir, "bitcoin.conf")
            with open(conf_path, "w", encoding="utf-8") as f:
                f.write(
                    f"rpcport={rpc_srv.server_address[1]}\n"
                    "rpcuser=btclitedashboard\n"
                    "rpcpassword=testpw\n"
                    "prune=2048\n"
                    "dbcache=96\n"
                    "maxmempool=32\n"
                    "maxconnections=5\n"
                    "maxuploadtarget=50\n"
                    "blocksonly=0\n"
                    "par=1\n"
                )
            handler_cls = dashboard.make_handler(conf_path, HTML_PATH, "127.0.0.1")
            web_srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            web_thread = threading.Thread(target=web_srv.serve_forever, daemon=True)
            web_thread.start()
            port = web_srv.server_address[1]
            try:
                html = urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
                self.assertIn("Bitcoin Core Lite", html)

                fav = urlopen(f"http://127.0.0.1:{port}/favicon.svg", timeout=5)
                self.assertEqual(fav.status, 200)
                self.assertIn("image/svg+xml", fav.headers.get("Content-Type", ""))

                status = json.loads(urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
                self.assertTrue(status["ok"])
                self.assertEqual(status["node"]["blocks"], 880000)
                self.assertEqual(status["settings"]["prune"], 2048)
                self.assertEqual(status["nettotals"]["totalbytessent"], 1200000)

                rpc_info = json.loads(urlopen(f"http://127.0.0.1:{port}/api/rpc", timeout=5).read())
                self.assertEqual(rpc_info["user"], "btclitedashboard")
                self.assertEqual(rpc_info["password"], "testpw")

                post_req = Request(
                    f"http://127.0.0.1:{port}/api/settings",
                    data=json.dumps({"prune": 1024, "blocksonly": 1}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                post_res = json.loads(urlopen(post_req, timeout=5).read())
                self.assertTrue(post_res["ok"])
                self.assertEqual(dashboard.read_config(conf_path)["blocksonly"], "1")

                bad_req = Request(
                    f"http://127.0.0.1:{port}/api/settings",
                    data=json.dumps({"prune": 123}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad_req, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
            finally:
                web_srv.shutdown()
                web_srv.server_close()
                rpc_srv.shutdown()
                rpc_srv.server_close()


if __name__ == "__main__":
    unittest.main()

"""Unit and HTTP endpoint tests for Tarcoin Node dashboard."""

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
SPEC = importlib.util.spec_from_file_location("tarcoin_dashboard", MOD_PATH)
assert SPEC and SPEC.loader
dashboard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dashboard)


class TestTarcoinNodeDashboard(unittest.TestCase):
    def test_validate_and_save_settings_preserves_rpc(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            conf_path = os.path.join(tmpdir, "tarcoin.conf")
            with open(conf_path, "w", encoding="utf-8") as f:
                f.write(
                    "server=1\n"
                    "rpcuser=tarcoindashboard\n"
                    "rpcpassword=secretpass\n"
                    "prune=0\n"
                    "txindex=0\n"
                    "dbcache=256\n"
                    "maxconnections=8\n"
                )

            with self.assertRaises(ValueError):
                dashboard.validate_settings({"prune": 100})
            with self.assertRaises(ValueError):
                dashboard.validate_settings({"maxconnections": 99})
            with self.assertRaises(ValueError):
                dashboard.validate_settings({"prune": 2048, "txindex": 1})
            with self.assertRaises(ValueError):
                dashboard.validate_settings({"prune": 5120}, {"prune": "0", "txindex": "1"})

            updates = dashboard.validate_settings(
                {
                    "prune": 5120,
                    "dbcache": 128,
                    "maxmempool": 64,
                    "maxconnections": 12,
                    "maxuploadtarget": 150,
                    "par": 4,
                    "txindex": 0,
                }
            )
            dashboard.save_settings(updates, conf_path)
            parsed = dashboard.read_config(conf_path)
            self.assertEqual(parsed["rpcuser"], "tarcoindashboard")
            self.assertEqual(parsed["rpcpassword"], "secretpass")
            self.assertEqual(parsed["prune"], "5120")
            self.assertEqual(parsed["dbcache"], "128")
            self.assertEqual(parsed["maxmempool"], "64")
            self.assertEqual(parsed["maxconnections"], "12")
            self.assertEqual(parsed["maxuploadtarget"], "150")
            self.assertEqual(parsed["par"], "4")
            self.assertEqual(parsed["txindex"], "0")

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
                        "blocks": 148920,
                        "headers": 148920,
                        "difficulty": 412.85,
                        "initialblockdownload": False,
                        "verificationprogress": 1.0,
                        "size_on_disk": 1240000000,
                    }
                elif method == "getnetworkinfo":
                    res = {"connections": 8, "subversion": "/Tarcoin:2.0.0/"}
                elif method == "getnettotals":
                    res = {"totalbytesrecv": 42100000, "totalbytessent": 8400000}
                elif method == "getmempoolinfo":
                    res = {"size": 14, "bytes": 48200}
                body = json.dumps({"result": res, "error": None, "id": req.get("id")}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        rpc_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockRPC)
        threading.Thread(target=rpc_srv.serve_forever, daemon=True).start()

        with tempfile.TemporaryDirectory() as tmpdir:
            conf_path = os.path.join(tmpdir, "tarcoin.conf")
            with open(conf_path, "w", encoding="utf-8") as f:
                f.write(
                    f"rpcport={rpc_srv.server_address[1]}\n"
                    "rpcuser=tarcoindashboard\n"
                    "rpcpassword=testpw\n"
                    "prune=0\n"
                    "txindex=0\n"
                    "dbcache=256\n"
                    "maxmempool=128\n"
                    "maxconnections=8\n"
                    "maxuploadtarget=200\n"
                    "par=2\n"
                )
            handler_cls = dashboard.make_handler(conf_path, HTML_PATH, "127.0.0.1")
            web_srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            threading.Thread(target=web_srv.serve_forever, daemon=True).start()
            port = web_srv.server_address[1]
            try:
                html = urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
                self.assertIn("Tarcoin Node", html)

                fav = urlopen(f"http://127.0.0.1:{port}/favicon.svg", timeout=5)
                self.assertEqual(fav.status, 200)
                self.assertIn("image/svg+xml", fav.headers.get("Content-Type", ""))

                status = json.loads(urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
                self.assertTrue(status["ok"])
                self.assertEqual(status["node"]["blocks"], 148920)
                self.assertEqual(status["network"]["subversion"], "/Tarcoin:2.0.0/")

                rpc_info = json.loads(urlopen(f"http://127.0.0.1:{port}/api/rpc", timeout=5).read())
                self.assertEqual(rpc_info["user"], "tarcoindashboard")
                self.assertEqual(rpc_info["password"], "testpw")

                post_req = Request(
                    f"http://127.0.0.1:{port}/api/settings",
                    data=json.dumps({"txindex": 1, "prune": 0}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                post_res = json.loads(urlopen(post_req, timeout=5).read())
                self.assertTrue(post_res["ok"])
                self.assertEqual(dashboard.read_config(conf_path)["txindex"], "1")

                bad_req = Request(
                    f"http://127.0.0.1:{port}/api/settings",
                    data=json.dumps({"prune": 2048}).encode(),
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

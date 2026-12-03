"""Web dashboard and REST API for Bitcoin Purity Mining Pool."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .bitcoin_addr import address_to_script_pubkey
from .storage import PoolStore
from .stratum import StratumPoolServer

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">'
    b'<rect width="256" height="256" rx="48" fill="#171717"/>'
    b'<circle cx="128" cy="128" r="82" fill="none" stroke="#f7931a" stroke-width="14" stroke-dasharray="16 12"/>'
    b'<path d="M84 172L166 90M118 76c26-2 52 14 62 36M146 68l30 30" fill="none" stroke="#f7931a" stroke-width="16" stroke-linecap="round" stroke-linejoin="round"/>'
    b'<circle cx="84" cy="172" r="10" fill="#f7931a"/></svg>'
)


class PoolWebServer:
    """Runs the dashboard HTTP server on a background thread bridged to asyncio."""

    def __init__(
        self,
        store: PoolStore,
        pool: StratumPoolServer,
        loop: asyncio.AbstractEventLoop,
        port: int = 21001,
    ) -> None:
        self.store = store
        self.pool = pool
        self.loop = loop
        self.port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, data: bytes | str, kind: str = "application/json") -> None:
                raw = data if isinstance(data, bytes) else data.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 2 or length > 8192:
                    raise ValueError("Invalid request size.")
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object.")
                return data

            def _run_coro(self, coro: Any, timeout: float = 12.0) -> Any:
                fut = asyncio.run_coroutine_threadsafe(coro, parent.loop)
                return fut.result(timeout=timeout)

            def do_GET(self) -> None:
                if self.path == "/":
                    index_path = os.path.join(STATIC_DIR, "index.html")
                    with open(index_path, "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                elif self.path in ("/favicon.svg", "/favicon.ico"):
                    self._send(200, FAVICON_SVG, "image/svg+xml")
                elif self.path == "/api/health":
                    self._send(200, json.dumps({"ok": True}))
                elif self.path == "/api/status":
                    async def _status() -> dict[str, Any]:
                        return parent.pool.get_live_status()

                    try:
                        status_data = self._run_coro(_status(), timeout=5.0)
                        status_data["config"] = parent.store.get_public_config()
                        self._send(200, json.dumps(status_data))
                    except Exception as exc:
                        self._send(500, json.dumps({"ok": False, "error": str(exc)}))
                else:
                    self._send(404, "Not found", "text/plain")

            def do_POST(self) -> None:
                if self.path == "/api/rpc/test":
                    try:
                        body = self._read_json()
                        res = self._run_coro(parent.pool.test_rpc(body), timeout=15.0)
                        self._send(200, json.dumps(res))
                    except Exception as exc:
                        self._send(400, json.dumps({"ok": False, "error": str(exc)}))
                    return

                if self.path == "/api/settings":
                    try:
                        body = self._read_json()
                        updates = _validate_settings(body)

                        async def _apply() -> None:
                            parent.store.update_config(updates)
                            parent.pool.reload_config()

                        self._run_coro(_apply(), timeout=5.0)
                        self._send(
                            200,
                            json.dumps(
                                {
                                    "ok": True,
                                    "message": "Settings saved and applied.",
                                    "config": parent.store.get_public_config(),
                                }
                            ),
                        )
                    except Exception as exc:
                        self._send(400, json.dumps({"ok": False, "error": str(exc)}))
                    return

                self._send(404, json.dumps({"ok": False, "error": "Not found"}))

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._httpd = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="pool-web",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


def _validate_settings(body: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}

    if "rpc_host" in body:
        host = str(body["rpc_host"]).strip()
        if not host or len(host) > 255 or any(c in host for c in " \t\r\n/"):
            raise ValueError("Invalid RPC host.")
        updates["rpc_host"] = host

    if "rpc_port" in body:
        port = int(body["rpc_port"])
        if port < 1 or port > 65535:
            raise ValueError("RPC port must be between 1 and 65535.")
        updates["rpc_port"] = port

    if "rpc_user" in body:
        updates["rpc_user"] = str(body["rpc_user"]).strip()[:128]

    if "rpc_password" in body:
        updates["rpc_password"] = str(body["rpc_password"])[:256]

    if "rpc_use_tls" in body:
        updates["rpc_use_tls"] = bool(body["rpc_use_tls"])

    if "payout_address" in body:
        addr = str(body["payout_address"]).strip()
        if addr:
            address_to_script_pubkey(addr)
        updates["payout_address"] = addr

    if "allow_worker_address" in body:
        updates["allow_worker_address"] = bool(body["allow_worker_address"])

    if "coinbase_tag" in body:
        tag = str(body["coinbase_tag"]).strip()
        if len(tag.encode("utf-8")) > 64:
            raise ValueError("Coinbase tag must be at most 64 UTF-8 bytes.")
        updates["coinbase_tag"] = tag

    if "start_difficulty" in body:
        sd = float(body["start_difficulty"])
        if sd <= 0:
            raise ValueError("Start difficulty must be positive.")
        updates["start_difficulty"] = sd

    if "min_difficulty" in body:
        md = float(body["min_difficulty"])
        if md <= 0:
            raise ValueError("Minimum difficulty must be positive.")
        updates["min_difficulty"] = md

    if "max_difficulty" in body:
        xd = float(body["max_difficulty"])
        if xd <= 0:
            raise ValueError("Maximum difficulty must be positive.")
        updates["max_difficulty"] = xd

    min_d = updates.get("min_difficulty")
    max_d = updates.get("max_difficulty")
    start_d = updates.get("start_difficulty")
    if min_d is not None and max_d is not None and min_d > max_d:
        raise ValueError("Minimum difficulty cannot exceed maximum difficulty.")
    if start_d is not None and min_d is not None and start_d < min_d:
        raise ValueError("Start difficulty cannot be below minimum difficulty.")
    if start_d is not None and max_d is not None and start_d > max_d:
        raise ValueError("Start difficulty cannot exceed maximum difficulty.")

    if "vardiff_target_seconds" in body:
        vt = float(body["vardiff_target_seconds"])
        if vt < 4 or vt > 300:
            raise ValueError("VarDiff target interval must be between 4 and 300 seconds.")
        updates["vardiff_target_seconds"] = vt

    if "require_auth" in body:
        updates["require_auth"] = bool(body["require_auth"])

    if "pool_password" in body:
        updates["pool_password"] = str(body["pool_password"])[:128]

    if body.get("clear_pool_password"):
        updates["clear_pool_password"] = True

    if body.get("clear_rpc_password"):
        updates["clear_rpc_password"] = True

    return updates

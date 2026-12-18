#!/usr/bin/env python3
"""Dashboard backend for Bitcoin Core Lite (low-end / pruned Umbrel node)."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.request import Request, urlopen

CONF_PATH = os.environ.get("BTC_LITE_CONF", "/config/bitcoin.conf")
HTML_PATH = os.environ.get("BTC_LITE_HTML", "/opt/index.html")
RPC_HOST = os.environ.get("BTC_LITE_RPC_HOST", "wx256-min-btc-lite-node")
WEB_PORT = int(os.environ.get("BTC_LITE_WEB_PORT", "21002"))

ALLOWED_PRUNE = {0, 550, 1024, 2048, 5120, 10240}
ALLOWED_DBCACHE = {48, 64, 96, 128, 256}
ALLOWED_MEMPOOL = {16, 32, 64, 128}

FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">'
    b'<rect width="256" height="256" rx="48" fill="#0f172a"/>'
    b'<circle cx="128" cy="128" r="82" fill="none" stroke="#38bdf8" stroke-width="14" stroke-dasharray="140 28 36 28"/>'
    b'<path d="M114 70v116m28-116v116M88 100h68c26 0 26 28 0 28H88m0 0h72c28 0 28 28 0 28H88" '
    b'fill="none" stroke="#f7931a" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/>'
    b"</svg>"
)


def read_config(conf_path: str = CONF_PATH) -> dict[str, str]:
    if not os.path.isfile(conf_path):
        raise RuntimeError("Node configuration is not ready.")
    values: dict[str, str] = {}
    with open(conf_path, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if "=" in stripped and not stripped.startswith("#"):
                k, v = stripped.split("=", 1)
                values[k.strip()] = v.strip()
    return values


def rpc_call(method: str, conf_path: str = CONF_PATH, rpc_host: str = RPC_HOST) -> Any:
    c = read_config(conf_path)
    port = int(c.get("rpcport", "8332"))
    token = base64.b64encode((c["rpcuser"] + ":" + c["rpcpassword"]).encode()).decode()
    body = json.dumps({"jsonrpc": "1.0", "id": "btclite", "method": method, "params": []}).encode()
    req = Request(
        f"http://{rpc_host}:{port}/",
        data=body,
        headers={"Authorization": "Basic " + token, "Content-Type": "application/json"},
    )
    with urlopen(req, timeout=20) as res:
        out = json.loads(res.read())
    if out.get("error"):
        raise RuntimeError(out["error"].get("message", "RPC error"))
    return out["result"]


def save_settings(updates: dict[str, int], conf_path: str = CONF_PATH) -> None:
    if not os.path.isfile(conf_path):
        raise RuntimeError("Node config is not available yet.")
    with open(conf_path, encoding="utf-8") as f:
        lines = f.readlines()

    remaining = {k: str(v) for k, v in updates.items()}
    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                if key not in seen:
                    new_lines.append(f"{key}={remaining[key]}\n")
                    seen.add(key)
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        if key not in seen:
            new_lines.append(f"{key}={val}\n")

    conf_dir = os.path.dirname(conf_path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".btclite-conf-", dir=conf_dir)
    try:
        try:
            os.fchmod(fd, 0o600)
            if os.geteuid() == 0:  # type: ignore[attr-defined]
                os.fchown(fd, 10001, 10001)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, conf_path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def validate_settings(data: dict[str, Any]) -> dict[str, int]:
    if not isinstance(data, dict):
        raise ValueError("Invalid JSON payload.")
    updates: dict[str, int] = {}

    if "prune" in data:
        prune = data["prune"]
        if type(prune) is not int or prune not in ALLOWED_PRUNE:
            raise ValueError("Prune target must be 550, 1024, 2048, 5120, 10240, or 0 (full).")
        updates["prune"] = prune

    if "dbcache" in data:
        dbcache = data["dbcache"]
        if type(dbcache) is not int or dbcache not in ALLOWED_DBCACHE:
            raise ValueError("dbcache must be 48, 64, 96, 128, or 256 MiB.")
        updates["dbcache"] = dbcache

    if "maxmempool" in data:
        mm = data["maxmempool"]
        if type(mm) is not int or mm not in ALLOWED_MEMPOOL:
            raise ValueError("maxmempool must be 16, 32, 64, or 128 MiB.")
        updates["maxmempool"] = mm

    if "maxconnections" in data:
        mc = data["maxconnections"]
        if type(mc) is not int or mc < 2 or mc > 12:
            raise ValueError("maxconnections must be between 2 and 12.")
        updates["maxconnections"] = mc

    if "maxuploadtarget" in data:
        up = data["maxuploadtarget"]
        if type(up) is not int or up < 0 or up > 500:
            raise ValueError("maxuploadtarget must be between 0 and 500 MiB/day.")
        updates["maxuploadtarget"] = up

    if "blocksonly" in data:
        bo = data["blocksonly"]
        if type(bo) is not bool and bo not in (0, 1):
            raise ValueError("blocksonly must be 0 or 1.")
        updates["blocksonly"] = 1 if bo else 0

    if "par" in data:
        par = data["par"]
        if type(par) is not int or par not in (1, 2):
            raise ValueError("Script verification threads (par) must be 1 or 2.")
        updates["par"] = par

    if not updates:
        raise ValueError("No valid settings provided.")
    return updates


def make_handler(
    conf_path: str = CONF_PATH,
    html_path: str = HTML_PATH,
    rpc_host: str = RPC_HOST,
) -> type[BaseHTTPRequestHandler]:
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

        def do_GET(self) -> None:
            if self.path == "/":
                with open(html_path, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif self.path in ("/favicon.svg", "/favicon.ico"):
                self._send(200, FAVICON_SVG, "image/svg+xml")
            elif self.path == "/api/health":
                self._send(200, json.dumps({"ok": True}))
            elif self.path == "/api/status":
                try:
                    c = read_config(conf_path)
                    node = rpc_call("getblockchaininfo", conf_path, rpc_host)
                    net = rpc_call("getnetworkinfo", conf_path, rpc_host)
                    totals = rpc_call("getnettotals", conf_path, rpc_host)
                    mempool = rpc_call("getmempoolinfo", conf_path, rpc_host)
                    self._send(
                        200,
                        json.dumps(
                            {
                                "ok": True,
                                "checked_at": int(time.time()),
                                "node": node,
                                "network": net,
                                "nettotals": totals,
                                "mempool": mempool,
                                "settings": {
                                    "prune": int(c.get("prune", "2048")),
                                    "dbcache": int(c.get("dbcache", "96")),
                                    "maxmempool": int(c.get("maxmempool", "32")),
                                    "maxconnections": int(c.get("maxconnections", "5")),
                                    "maxuploadtarget": int(c.get("maxuploadtarget", "50")),
                                    "blocksonly": int(c.get("blocksonly", "0")),
                                    "par": int(c.get("par", "1")),
                                    "listen": int(c.get("listen", "0")),
                                    "onlynet": c.get("onlynet", "ipv4"),
                                },
                            }
                        ),
                    )
                except Exception as exc:
                    self._send(
                        503,
                        json.dumps(
                            {"ok": False, "error": str(exc), "checked_at": int(time.time())}
                        ),
                    )
            elif self.path == "/api/rpc":
                try:
                    c = read_config(conf_path)
                    self._send(
                        200,
                        json.dumps(
                            {
                                "ok": True,
                                "host": rpc_host,
                                "port": int(c.get("rpcport", "8332")),
                                "user": c.get("rpcuser", ""),
                                "password": c.get("rpcpassword", ""),
                            }
                        ),
                    )
                except Exception as exc:
                    self._send(503, json.dumps({"ok": False, "error": str(exc)}))
            else:
                self._send(404, "Not found", "text/plain")

        def do_POST(self) -> None:
            if self.path != "/api/settings":
                self._send(404, json.dumps({"ok": False, "error": "Not found"}))
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 2 or length > 2048:
                    raise ValueError("Invalid request size.")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                updates = validate_settings(data)
                save_settings(updates, conf_path)
                self._send(
                    200,
                    json.dumps(
                        {
                            "ok": True,
                            "message": "Saved. Restart Bitcoin Core Lite in Umbrel to apply the updated settings.",
                        }
                    ),
                )
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}))

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", WEB_PORT), make_handler()).serve_forever()

"""Persistent HTTP/HTTPS keep-alive JSON-RPC client for Tarcoin (tarcoind)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import http.client
import json
import socket
import threading
from typing import Any


class RPCError(RuntimeError):
    """Error returned by Tarcoin JSON-RPC."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class TarcoinRPC:
    """Thread-safe persistent HTTP/HTTPS JSON-RPC client with dedicated long-poll channel.

    Keeping a separate keep-alive connection for long-polling ensures that
    block submission (`submitblock`) and node info checks are never stalled
    behind an open `getblocktemplate` long-poll request.
    """

    def __init__(
        self,
        host: str = "wx256-min-tarcoin-node",
        port: int = 19332,
        user: str = "tarcoindashboard",
        password: str = "",
        timeout: float = 15.0,
        use_tls: bool = False,
        client_id: str = "tarcoinpool",
    ) -> None:
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.timeout = float(timeout)
        self.use_tls = use_tls
        self.client_id = client_id
        self._closed = False

        self._lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None
        self._active_sock: socket.socket | None = None

        self._lp_lock = threading.Lock()
        self._lp_conn: http.client.HTTPConnection | None = None
        self._active_lp_sock: socket.socket | None = None

    def _auth_header(self) -> str:
        raw = f"{self.user}:{self.password}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def _open_conn(self, timeout: float) -> http.client.HTTPConnection:
        conn_cls = http.client.HTTPSConnection if self.use_tls else http.client.HTTPConnection
        return conn_cls(self.host, self.port, timeout=timeout)

    @staticmethod
    def _safe_close_conn(conn: http.client.HTTPConnection | None) -> None:
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()

    @staticmethod
    def _safe_shutdown_sock(sock: socket.socket | None) -> None:
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def abort(self) -> None:
        """Immediately mark closed and signal active sockets to abort without blocking."""
        self._closed = True
        self._safe_shutdown_sock(self._active_lp_sock)
        self._safe_shutdown_sock(self._active_sock)

    def close(self) -> None:
        """Close cached RPC connections and unblock any in-flight long-poll socket."""
        self.abort()
        with self._lock:
            self._safe_close_conn(self._conn)
            self._conn = None
            self._active_sock = None
        with self._lp_lock:
            self._safe_close_conn(self._lp_conn)
            self._lp_conn = None
            self._active_lp_sock = None

    def call_sync(
        self,
        method: str,
        params: list[Any] | None = None,
        timeout: float | None = None,
        *,
        longpoll: bool = False,
    ) -> Any:
        """Execute a synchronous JSON-RPC call reusing a persistent keep-alive socket."""
        if not self.host:
            raise RPCError("RPC host is not configured")
        if self._closed:
            raise RPCError("RPC client is closed")

        eff_timeout = float(timeout) if timeout is not None else self.timeout
        payload = json.dumps(
            {
                "jsonrpc": "1.0",
                "id": self.client_id,
                "method": method,
                "params": params if params is not None else [],
            }
        ).encode("utf-8")
        headers = {
            "Authorization": self._auth_header(),
            "Content-Type": "application/json",
            "Connection": "keep-alive",
        }

        lock = self._lp_lock if longpoll else self._lock
        with lock:
            last_exc: Exception | None = None
            resp: http.client.HTTPResponse | None = None
            raw = b""
            for attempt in range(2):
                if self._closed:
                    raise RPCError("RPC client is closed")
                conn = self._lp_conn if longpoll else self._conn
                if conn is None:
                    conn = self._open_conn(eff_timeout)
                    if longpoll:
                        self._lp_conn = conn
                    else:
                        self._conn = conn
                else:
                    conn.timeout = eff_timeout
                    if conn.sock is not None:
                        with contextlib.suppress(OSError):
                            conn.sock.settimeout(eff_timeout)
                try:
                    if conn.sock is None:
                        conn.connect()
                    if longpoll:
                        self._active_lp_sock = conn.sock
                    else:
                        self._active_sock = conn.sock
                    conn.request("POST", "/", body=payload, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    if resp.will_close:
                        self._safe_close_conn(conn)
                        if longpoll:
                            self._lp_conn = None
                        else:
                            self._conn = None
                    last_exc = None
                    break
                except (http.client.HTTPException, OSError) as exc:
                    last_exc = exc
                    self._safe_close_conn(conn)
                    if longpoll:
                        self._lp_conn = None
                        self._active_lp_sock = None
                    else:
                        self._conn = None
                        self._active_sock = None
                    if attempt == 0 and not self._closed:
                        continue
                except Exception as exc:
                    self._safe_close_conn(conn)
                    if longpoll:
                        self._lp_conn = None
                        self._active_lp_sock = None
                    else:
                        self._conn = None
                        self._active_sock = None
                    raise RPCError(
                        f"RPC connection failed ({self.host}:{self.port}): {exc}"
                    ) from exc

            if last_exc is not None or resp is None:
                raise RPCError(
                    f"RPC connection failed ({self.host}:{self.port}): {last_exc}"
                ) from last_exc

        if resp.status == 401:
            raise RPCError("RPC authentication failed (check username/password)", code=401)
        if resp.status == 403:
            raise RPCError("RPC access forbidden (check rpcallowip on node)", code=403)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise RPCError(f"Invalid JSON response (HTTP {resp.status}): {exc}") from exc
        if data.get("error"):
            err = data["error"]
            raise RPCError(err.get("message", "RPC error"), code=err.get("code"))
        return data.get("result")

    async def call(
        self,
        method: str,
        params: list[Any] | None = None,
        timeout: float | None = None,
        *,
        longpoll: bool = False,
    ) -> Any:
        """Execute a JSON-RPC call without blocking the asyncio loop."""
        return await asyncio.to_thread(
            self.call_sync, method, params, timeout, longpoll=longpoll
        )

    async def get_blockchain_info(self) -> dict[str, Any]:
        return await self.call("getblockchaininfo")

    async def get_network_info(self) -> dict[str, Any]:
        return await self.call("getnetworkinfo")

    async def get_best_block_hash(self) -> str:
        return await self.call("getbestblockhash")

    async def get_block_template(
        self,
        longpollid: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        req: dict[str, Any] = {"rules": ["segwit"]}
        if longpollid:
            req["longpollid"] = longpollid
            return await self.call(
                "getblocktemplate",
                [req],
                timeout=timeout if timeout is not None else 75.0,
                longpoll=True,
            )
        return await self.call("getblocktemplate", [req], timeout=timeout)

    async def submit_block(self, block_hex: str) -> Any:
        return await self.call("submitblock", [block_hex])

    async def precious_block(self, block_hash: str) -> Any:
        return await self.call("preciousblock", [block_hash])

    async def validate_address(self, address: str) -> dict[str, Any]:
        return await self.call("validateaddress", [address])

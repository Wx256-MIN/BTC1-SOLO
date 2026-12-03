"""JSON-RPC client for Bitcoin Purity (bitcoind)."""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
from typing import Any


class RPCError(RuntimeError):
    """Error returned by Bitcoin Purity JSON-RPC."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class BitcoinRPC:
    """Lightweight HTTP/HTTPS JSON-RPC client for bitcoind."""

    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        timeout: float = 15.0,
        use_tls: bool = False,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.timeout = timeout
        self.use_tls = use_tls

    def _auth_header(self) -> str:
        raw = f"{self.user}:{self.password}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def call_sync(self, method: str, params: list[Any] | None = None) -> Any:
        """Execute a synchronous JSON-RPC call."""
        if not self.host:
            raise RPCError("RPC host is not configured")
        payload = json.dumps(
            {
                "jsonrpc": "1.0",
                "id": "btc1pool",
                "method": method,
                "params": params if params is not None else [],
            }
        ).encode("utf-8")
        headers = {
            "Authorization": self._auth_header(),
            "Content-Type": "application/json",
        }
        conn_cls = http.client.HTTPSConnection if self.use_tls else http.client.HTTPConnection
        conn = conn_cls(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("POST", "/", body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        except Exception as exc:
            raise RPCError(f"RPC connection failed ({self.host}:{self.port}): {exc}") from exc
        finally:
            conn.close()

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

    async def call(self, method: str, params: list[Any] | None = None) -> Any:
        """Execute a JSON-RPC call without blocking the asyncio loop."""
        return await asyncio.to_thread(self.call_sync, method, params)

    async def get_blockchain_info(self) -> dict[str, Any]:
        return await self.call("getblockchaininfo")

    async def get_network_info(self) -> dict[str, Any]:
        return await self.call("getnetworkinfo")

    async def get_best_block_hash(self) -> str:
        return await self.call("getbestblockhash")

    async def get_block_template(self) -> dict[str, Any]:
        return await self.call("getblocktemplate", [{"rules": ["segwit"]}])

    async def submit_block(self, block_hex: str) -> Any:
        return await self.call("submitblock", [block_hex])

    async def precious_block(self, block_hash: str) -> Any:
        return await self.call("preciousblock", [block_hash])

    async def validate_address(self, address: str) -> dict[str, Any]:
        return await self.call("validateaddress", [address])

"""Asyncio Stratum V1 server and Bitcoin Purity block template coordinator."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import struct
import time
from dataclasses import dataclass, field
from typing import Any

from .bitcoin_addr import (
    DIFF1_TARGET,
    address_to_script_pubkey,
    bits_to_difficulty,
    bits_to_target,
    calculate_merkle_branches,
    compute_merkle_root,
    double_sha256,
    encode_bip34_height,
    encode_pushdata,
    encode_varint,
    hash_to_difficulty,
)
from .rpc import BitcoinRPC, RPCError
from .storage import PoolConfig, PoolStore, WORKER_IDLE_TIMEOUT_SECONDS

LOG = logging.getLogger("btc1pool.stratum")

DEFAULT_VERSION_MASK = 0x1FFFE000
EXTRANONCE1_SIZE = 4
EXTRANONCE2_SIZE = 4


@dataclass
class CoinbaseParts:
    coinb1_bytes: bytes
    coinb2_bytes: bytes
    coinb1_hex: str
    coinb2_hex: str


@dataclass
class MiningJob:
    job_id: str
    height: int
    version: int
    previousblockhash: str
    prevhash_stratum: str
    prevhash_le: bytes
    bits: str
    nbits_le: bytes
    curtime: int
    mintime: int
    coinbasevalue: int
    block_target: int
    network_difficulty: float
    coinbase_tag: str
    witness_commitment: bytes
    merkle_branches: list[str]
    tx_raw_list: list[bytes]
    created_at: float = field(default_factory=time.time)
    coinbase_cache: dict[bytes, CoinbaseParts] = field(default_factory=dict)
    seen_shares: set[tuple[str, str, str, str, str, int]] = field(default_factory=set)

    def get_coinbase_parts(self, payout_script: bytes) -> CoinbaseParts:
        cached = self.coinbase_cache.get(payout_script)
        if cached is not None:
            return cached

        bip34 = encode_bip34_height(self.height)
        tag_bytes = self.coinbase_tag.encode("utf-8")[:64]
        tag_push = encode_pushdata(tag_bytes) if tag_bytes else b""
        extranonce_total = EXTRANONCE1_SIZE + EXTRANONCE2_SIZE
        # Canonical scriptSig: BIP34 height + optional pool tag + push(extranonce1 + extranonce2)
        scriptsig_prefix = bip34 + tag_push + bytes((extranonce_total,))
        scriptsig_len = len(scriptsig_prefix) + extranonce_total
        if scriptsig_len > 100:
            # Trim coinbase tag so scriptSig always respects the 100-byte consensus limit.
            excess = scriptsig_len - 100
            trimmed = tag_bytes[:-excess] if excess < len(tag_bytes) else b""
            tag_push = encode_pushdata(trimmed) if trimmed else b""
            scriptsig_prefix = bip34 + tag_push + bytes((extranonce_total,))
            scriptsig_len = len(scriptsig_prefix) + extranonce_total

        coinb1 = (
            struct.pack("<I", 1)
            + b"\x01"
            + (b"\x00" * 32)
            + b"\xff\xff\xff\xff"
            + encode_varint(scriptsig_len)
            + scriptsig_prefix
        )

        outputs = [
            struct.pack("<Q", self.coinbasevalue)
            + encode_varint(len(payout_script))
            + payout_script
        ]
        if self.witness_commitment:
            outputs.append(
                struct.pack("<Q", 0)
                + encode_varint(len(self.witness_commitment))
                + self.witness_commitment
            )

        coinb2 = (
            b"\xff\xff\xff\xff"
            + encode_varint(len(outputs))
            + b"".join(outputs)
            + b"\x00\x00\x00\x00"
        )
        parts = CoinbaseParts(
            coinb1_bytes=coinb1,
            coinb2_bytes=coinb2,
            coinb1_hex=coinb1.hex(),
            coinb2_hex=coinb2.hex(),
        )
        self.coinbase_cache[payout_script] = parts
        return parts

    def assemble_block_hex(
        self,
        header: bytes,
        coinbase_non_witness: bytes,
    ) -> str:
        if self.witness_commitment:
            coinbase_tx = (
                coinbase_non_witness[:4]
                + b"\x00\x01"
                + coinbase_non_witness[4:-4]
                + b"\x01\x20"
                + (b"\x00" * 32)
                + coinbase_non_witness[-4:]
            )
        else:
            coinbase_tx = coinbase_non_witness

        parts = [
            header,
            encode_varint(1 + len(self.tx_raw_list)),
            coinbase_tx,
            *self.tx_raw_list,
        ]
        return b"".join(parts).hex()


@dataclass
class MinerSession:
    session_id: int
    extranonce1: bytes
    extranonce1_hex: str
    peer: str
    writer: asyncio.StreamWriter
    subscribed: bool = False
    authorized: bool = False
    worker_name: str = ""
    user_agent: str = ""
    payout_address: str = ""
    payout_script: bytes = b""
    version_rolling: bool = False
    version_mask: int = 0
    difficulty: float = 1024.0
    prev_difficulty: float = 1024.0
    min_diff_floor: float = 1.0
    last_notify_at: float = 0.0
    vardiff_window_start: float = field(default_factory=time.monotonic)
    vardiff_shares: int = 0
    connected_at: float = field(default_factory=time.time)
    last_share_at: float = 0.0
    accepted_shares: int = 0
    rejected_shares: int = 0
    best_difficulty: float = 0.0

    def send_json(self, obj: dict[str, Any]) -> None:
        if self.writer.is_closing():
            return
        line = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        self.writer.write(line)

    def send_result(self, req_id: Any, result: Any, error: Any = None) -> None:
        self.send_json({"id": req_id, "result": result, "error": error})

    def send_error(self, req_id: Any, code: int, message: str) -> None:
        self.send_json({"id": req_id, "result": None, "error": [code, message, None]})

    def send_notify_call(self, method: str, params: list[Any]) -> None:
        self.send_json({"id": None, "method": method, "params": params})


class StratumPoolServer:
    """Self-hosted Bitcoin Purity Stratum V1 solo/private mining pool."""

    def __init__(self, store: PoolStore) -> None:
        self.store = store
        self._cfg: PoolConfig = store.get_config()
        self._rpc: BitcoinRPC = self._make_rpc(self._cfg)
        self._server: asyncio.AbstractServer | None = None
        self._tasks: list[asyncio.Task[Any]] = []
        self._sessions: dict[int, MinerSession] = {}
        self._next_session_id = 1
        self._job_counter = 0
        self._jobs: dict[str, MiningJob] = {}
        self._current_job: MiningJob | None = None
        self._last_best_hash = ""
        self._last_template_at = 0.0
        self._stop_event = asyncio.Event()
        self._wake_template_event = asyncio.Event()
        self._consecutive_rpc_errors = 0
        self.worker_idle_timeout_seconds = WORKER_IDLE_TIMEOUT_SECONDS
        self._node_state: dict[str, Any] = {
            "connected": False,
            "gbt_ready": False,
            "chain": "",
            "blocks": 0,
            "headers": 0,
            "initialblockdownload": True,
            "verificationprogress": 0.0,
            "connections": 0,
            "subversion": "",
            "network_difficulty": 0.0,
            "error": "Connecting to Bitcoin Purity node...",
            "checked_at": 0,
        }

    @staticmethod
    def _make_rpc(cfg: PoolConfig) -> BitcoinRPC:
        return BitcoinRPC(
            host=cfg.rpc_host,
            port=cfg.rpc_port,
            user=cfg.rpc_user,
            password=cfg.rpc_password,
            timeout=15.0,
            use_tls=cfg.rpc_use_tls,
        )

    def _resolve_default_payout(self) -> tuple[str, bytes]:
        addr = self._cfg.payout_address.strip()
        if not addr:
            return "", b""
        return addr, address_to_script_pubkey(addr)

    def reload_config(self) -> None:
        """Reload configuration after user edits settings in the dashboard."""
        self._cfg = self.store.get_config()
        old_rpc = self._rpc
        self._rpc = self._make_rpc(self._cfg)
        old_rpc.close()
        self._consecutive_rpc_errors = 0
        self._last_template_at = 0.0
        self._wake_template_event.set()

    async def start(self) -> None:
        self._stop_event.clear()
        self._server = await asyncio.start_server(
            self._handle_client,
            host="0.0.0.0",
            port=int(self._cfg.stratum_port),
        )
        self._tasks = [
            asyncio.create_task(self._node_poll_loop(), name="node-poll"),
        ]
        LOG.info("Stratum V1 listening on 0.0.0.0:%s", self._cfg.stratum_port)

    async def stop(self) -> None:
        self._stop_event.set()
        self._wake_template_event.set()
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        for session in list(self._sessions.values()):
            session.writer.close()
        for session in list(self._sessions.values()):
            with contextlib.suppress(Exception):
                await asyncio.wait_for(session.writer.wait_closed(), timeout=1.0)
        self._sessions.clear()
        if self._server is not None:
            self._server.close()
            close_clients = getattr(self._server, "close_clients", None)
            if callable(close_clients):
                close_clients()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            self._server = None
        self._rpc.close()

    def get_live_status(self) -> dict[str, Any]:
        snap = self.store.get_snapshot()
        active_sessions = [
            {
                "session_id": s.session_id,
                "worker": s.worker_name or s.peer,
                "user_agent": s.user_agent,
                "payout_address": s.payout_address,
                "difficulty": s.difficulty,
                "accepted_shares": s.accepted_shares,
                "rejected_shares": s.rejected_shares,
                "best_difficulty": s.best_difficulty,
                "connected_at": s.connected_at,
                "last_share_at": s.last_share_at,
                "version_rolling": s.version_rolling,
                "peer": s.peer,
            }
            for s in self._sessions.values()
            if s.authorized
        ]
        job = self._current_job
        return {
            "ok": True,
            "node": dict(self._node_state),
            "pool": {
                "stratum_port": self._cfg.stratum_port,
                "payout_configured": bool(self._cfg.payout_address.strip()),
                "allow_worker_address": bool(self._cfg.allow_worker_address),
                "active_workers": len(active_sessions),
                "connected_clients": len(self._sessions),
                "current_height": job.height if job else self._node_state.get("blocks", 0),
                "current_job_id": job.job_id if job else "",
                "network_difficulty": job.network_difficulty if job else self._node_state.get("network_difficulty", 0.0),
                "coinbase_value_sats": job.coinbasevalue if job else 0,
                "tx_count": len(job.tx_raw_list) if job else 0,
            },
            "stats": snap["stats"],
            "hashrate_series": snap["hashrate_series"],
            "active_sessions": active_sessions,
            "workers": snap["workers"],
            "blocks": snap["blocks"],
        }

    async def test_rpc(self, cfg_override: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self.store.get_config()
        if cfg_override:
            for k in ("rpc_host", "rpc_port", "rpc_user", "rpc_password", "rpc_use_tls"):
                if k in cfg_override:
                    if k == "rpc_password" and cfg_override[k] == "":
                        continue
                    setattr(cfg, k, cfg_override[k])
        rpc = self._make_rpc(cfg)
        chain = await rpc.get_blockchain_info()
        net = await rpc.get_network_info()
        return {
            "ok": True,
            "chain": chain.get("chain", ""),
            "blocks": chain.get("blocks", 0),
            "headers": chain.get("headers", 0),
            "initialblockdownload": chain.get("initialblockdownload", False),
            "subversion": net.get("subversion", ""),
            "connections": net.get("connections", 0),
        }

    def _evict_idle_sessions(self, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        cutoff = ts - self.worker_idle_timeout_seconds
        evicted = 0
        for sid, session in list(self._sessions.items()):
            last_activity = session.last_share_at if session.last_share_at > 0 else session.connected_at
            if last_activity < cutoff:
                LOG.info(
                    "Removing idle worker %s (no share for %.0fs)",
                    session.worker_name or session.peer,
                    ts - last_activity,
                )
                self._sessions.pop(sid, None)
                session.writer.close()
                evicted += 1
        return evicted

    async def _node_poll_loop(self) -> None:
        info_tick = 0
        while not self._stop_event.is_set():
            try:
                self._evict_idle_sessions()
                if info_tick % 12 == 0:
                    await asyncio.to_thread(
                        self.store.prune_inactive_workers, self.worker_idle_timeout_seconds
                    )
                if info_tick % 4 == 0:
                    chain = await self._rpc.get_blockchain_info()
                    net = await self._rpc.get_network_info()
                    self._node_state.update(
                        {
                            "connected": True,
                            "chain": chain.get("chain", ""),
                            "blocks": int(chain.get("blocks", 0)),
                            "headers": int(chain.get("headers", 0)),
                            "initialblockdownload": bool(chain.get("initialblockdownload", False)),
                            "verificationprogress": float(chain.get("verificationprogress", 0.0)),
                            "network_difficulty": float(chain.get("difficulty", 0.0)),
                            "connections": int(net.get("connections", 0)),
                            "subversion": net.get("subversion", ""),
                            "checked_at": int(time.time()),
                            "error": "",
                        }
                    )
                info_tick += 1

                best_hash = await self._rpc.get_best_block_hash()
                now_mono = time.monotonic()
                new_tip = best_hash != self._last_best_hash
                refresh_due = (now_mono - self._last_template_at) >= max(
                    5.0, float(self._cfg.job_refresh_seconds)
                )
                if new_tip or refresh_due or self._current_job is None:
                    await self._refresh_template(clean_jobs=new_tip)
                    self._last_best_hash = best_hash
                self._consecutive_rpc_errors = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._consecutive_rpc_errors += 1
                if not self._node_state.get("connected") or self._consecutive_rpc_errors >= 3:
                    self._node_state.update(
                        {
                            "connected": False,
                            "gbt_ready": False,
                            "error": str(exc),
                            "checked_at": int(time.time()),
                        }
                    )

            self._wake_template_event.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake_template_event.wait(), timeout=2.5)

    async def _refresh_template(self, clean_jobs: bool) -> None:
        try:
            gbt = await self._rpc.get_block_template()
        except RPCError as exc:
            if exc.code is None:
                raise
            self._node_state["gbt_ready"] = False
            self._node_state["error"] = str(exc)
            return

        prevhash = gbt["previousblockhash"]
        prevhash_stratum = "".join(prevhash[56 - 8 * i : 64 - 8 * i] for i in range(8))
        prevhash_le = bytes.fromhex(prevhash)[::-1]
        bits = gbt["bits"]
        nbits_le = bytes.fromhex(bits)[::-1]
        txs = gbt.get("transactions", [])
        txids_hex = [tx["txid"] for tx in txs]
        tx_raw_list = [bytes.fromhex(tx["data"]) for tx in txs]
        wc_hex = gbt.get("default_witness_commitment", "")
        wc_bytes = bytes.fromhex(wc_hex) if wc_hex else b""

        self._job_counter += 1
        job_id = f"{self._job_counter:08x}"
        job = MiningJob(
            job_id=job_id,
            height=int(gbt["height"]),
            version=int(gbt["version"]),
            previousblockhash=prevhash,
            prevhash_stratum=prevhash_stratum,
            prevhash_le=prevhash_le,
            bits=bits,
            nbits_le=nbits_le,
            curtime=int(gbt["curtime"]),
            mintime=int(gbt.get("mintime", gbt["curtime"])),
            coinbasevalue=int(gbt["coinbasevalue"]),
            block_target=bits_to_target(bits),
            network_difficulty=bits_to_difficulty(bits),
            coinbase_tag=self._cfg.coinbase_tag,
            witness_commitment=wc_bytes,
            merkle_branches=calculate_merkle_branches(txids_hex),
            tx_raw_list=tx_raw_list,
        )

        # Keep recent jobs so shares submitted around refresh boundaries validate cleanly.
        if clean_jobs:
            # Keep only the previous job briefly (5s) for graceful stale reporting, or prune older.
            stale_cutoff = time.time() - 10.0
            self._jobs = {
                jid: j for jid, j in self._jobs.items() if j.created_at >= stale_cutoff
            }
        elif len(self._jobs) > 12:
            oldest = sorted(self._jobs.keys())[:-12]
            for jid in oldest:
                self._jobs.pop(jid, None)

        self._jobs[job_id] = job
        self._current_job = job
        self._last_template_at = time.monotonic()
        self._node_state["gbt_ready"] = True
        self._node_state["network_difficulty"] = job.network_difficulty
        self._node_state["error"] = ""

        # Broadcast work to all authorized miners.
        for session in list(self._sessions.values()):
            if session.authorized and session.payout_script:
                if clean_jobs:
                    session.prev_difficulty = session.difficulty
                self._send_job_to_session(session, job, clean_jobs=clean_jobs)

    def _send_job_to_session(
        self, session: MinerSession, job: MiningJob, clean_jobs: bool
    ) -> None:
        if not session.payout_script:
            return
        cb = job.get_coinbase_parts(session.payout_script)
        session.send_notify_call(
            "mining.notify",
            [
                job.job_id,
                job.prevhash_stratum,
                cb.coinb1_hex,
                cb.coinb2_hex,
                job.merkle_branches,
                f"{job.version:08x}",
                job.bits,
                f"{job.curtime:08x}",
                clean_jobs,
            ],
        )
        session.last_notify_at = time.monotonic()

    @staticmethod
    def _configure_socket(writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if sock is None:
            return
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for opt_name, val in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 15), ("TCP_KEEPCNT", 4)):
            opt = getattr(socket, opt_name, None)
            if opt is not None:
                with contextlib.suppress(OSError):
                    sock.setsockopt(socket.IPPROTO_TCP, opt, val)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._configure_socket(writer)
        sid = self._next_session_id
        self._next_session_id += 1
        extranonce1 = struct.pack(">I", sid)
        peer_info = writer.get_extra_info("peername")
        peer = f"{peer_info[0]}:{peer_info[1]}" if peer_info else "unknown"
        start_diff = max(
            float(self._cfg.min_difficulty),
            min(float(self._cfg.max_difficulty), float(self._cfg.start_difficulty)),
        )
        session = MinerSession(
            session_id=sid,
            extranonce1=extranonce1,
            extranonce1_hex=extranonce1.hex(),
            peer=peer,
            writer=writer,
            difficulty=start_diff,
            prev_difficulty=start_diff,
            min_diff_floor=max(1.0, float(self._cfg.min_difficulty)),
        )
        self._sessions[sid] = session
        LOG.info("Miner connected: sid=%s peer=%s", sid, peer)

        try:
            while not self._stop_event.is_set():
                try:
                    raw = await asyncio.wait_for(reader.readline(), timeout=180.0)
                except asyncio.TimeoutError:
                    if not session.authorized:
                        break
                    if self._current_job is not None:
                        self._send_job_to_session(session, self._current_job, clean_jobs=False)
                        await writer.drain()
                    continue
                if not raw:
                    break
                if len(raw) > 16384:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    await self._dispatch_message(session, msg)
                    await writer.drain()
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        except Exception as exc:
            LOG.warning("Session %s error: %s", sid, exc)
        finally:
            self._sessions.pop(sid, None)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            LOG.info("Miner disconnected: sid=%s worker=%s", sid, session.worker_name or peer)

    async def _dispatch_message(self, session: MinerSession, msg: dict[str, Any]) -> None:
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or []
        if not isinstance(method, str) or not isinstance(params, list):
            if req_id is not None:
                session.send_error(req_id, 20, "Invalid request")
            return

        if method == "mining.configure":
            self._handle_configure(session, req_id, params)
        elif method == "mining.subscribe":
            self._handle_subscribe(session, req_id, params)
        elif method == "mining.authorize":
            self._handle_authorize(session, req_id, params)
        elif method == "mining.extranonce.subscribe":
            session.send_result(req_id, True)
        elif method == "mining.suggest_difficulty":
            self._handle_suggest_difficulty(session, req_id, params)
        elif method == "mining.submit":
            await self._handle_submit(session, req_id, params)
        elif method == "mining.ping":
            session.send_result(req_id, "pong")
        else:
            if req_id is not None:
                session.send_error(req_id, 20, f"Unsupported method: {method}")

    def _handle_configure(
        self, session: MinerSession, req_id: Any, params: list[Any]
    ) -> None:
        extensions = params[0] if len(params) > 0 and isinstance(params[0], list) else []
        ext_params = params[1] if len(params) > 1 and isinstance(params[1], dict) else {}
        result: dict[str, Any] = {}

        if "version-rolling" in extensions:
            req_mask_hex = ext_params.get("version-rolling.mask", "1fffe000")
            try:
                req_mask = int(str(req_mask_hex), 16)
            except ValueError:
                req_mask = DEFAULT_VERSION_MASK
            mask = DEFAULT_VERSION_MASK & req_mask
            if mask == 0:
                mask = DEFAULT_VERSION_MASK
            session.version_rolling = True
            session.version_mask = mask
            result["version-rolling"] = True
            result["version-rolling.mask"] = f"{mask:08x}"

        if "minimum-difficulty" in extensions:
            try:
                req_min = float(ext_params.get("minimum-difficulty.value", self._cfg.min_difficulty))
            except (TypeError, ValueError):
                req_min = float(self._cfg.min_difficulty)
            session.min_diff_floor = max(float(self._cfg.min_difficulty), req_min)
            if session.difficulty < session.min_diff_floor:
                session.difficulty = min(float(self._cfg.max_difficulty), session.min_diff_floor)
                session.prev_difficulty = session.difficulty
            result["minimum-difficulty"] = True

        session.send_result(req_id, result)
        if session.version_rolling:
            session.send_notify_call("mining.set_version_mask", [f"{session.version_mask:08x}"])

    def _handle_subscribe(
        self, session: MinerSession, req_id: Any, params: list[Any]
    ) -> None:
        if len(params) >= 1 and isinstance(params[0], str) and params[0].strip():
            session.user_agent = params[0].strip()[:80]
        session.subscribed = True
        subscriptions = [
            ["mining.set_difficulty", session.extranonce1_hex],
            ["mining.notify", session.extranonce1_hex],
        ]
        session.send_result(req_id, [subscriptions, session.extranonce1_hex, EXTRANONCE2_SIZE])

    def _resolve_worker_payout(self, username: str) -> tuple[str, bytes]:
        if self._cfg.allow_worker_address:
            candidate = username.split(".", 1)[0].strip()
            if candidate:
                try:
                    script = address_to_script_pubkey(candidate)
                    return candidate, script
                except ValueError:
                    pass
        return self._resolve_default_payout()

    def _handle_authorize(
        self, session: MinerSession, req_id: Any, params: list[Any]
    ) -> None:
        username = str(params[0]).strip() if len(params) >= 1 else ""
        password = str(params[1]) if len(params) >= 2 else ""
        if not username:
            session.send_error(req_id, 24, "Missing worker name")
            return
        if self._cfg.require_auth and self._cfg.pool_password:
            if password != self._cfg.pool_password:
                session.send_error(req_id, 24, "Unauthorized worker password")
                return
        try:
            payout_addr, payout_script = self._resolve_worker_payout(username)
        except ValueError as exc:
            session.send_error(req_id, 20, f"Invalid pool payout address: {exc}")
            return
        if not payout_script:
            session.send_error(
                req_id,
                20,
                "Pool payout address not configured. Set it in Bitcoin Purity Mining Pool settings.",
            )
            return

        session.authorized = True
        session.worker_name = username[:96]
        session.payout_address = payout_addr
        session.payout_script = payout_script
        session.send_result(req_id, True)
        session.send_notify_call("mining.set_difficulty", [session.difficulty])
        if self._current_job is not None:
            self._send_job_to_session(session, self._current_job, clean_jobs=True)

    def _handle_suggest_difficulty(
        self, session: MinerSession, req_id: Any, params: list[Any]
    ) -> None:
        if params:
            try:
                val = float(params[0])
                clamped = max(
                    session.min_diff_floor,
                    min(float(self._cfg.max_difficulty), val),
                )
                session.prev_difficulty = min(session.difficulty, clamped)
                session.difficulty = clamped
            except (TypeError, ValueError):
                pass
        session.send_result(req_id, True)
        if session.authorized:
            session.send_notify_call("mining.set_difficulty", [session.difficulty])

    async def _handle_submit(
        self, session: MinerSession, req_id: Any, params: list[Any]
    ) -> None:
        if not session.authorized or not session.payout_script:
            session.send_error(req_id, 24, "Unauthorized worker")
            return
        if len(params) < 5:
            session.send_error(req_id, 20, "Malformed mining.submit parameters")
            return

        job_id = str(params[1])
        extranonce2_hex = str(params[2]).lower()
        ntime_hex = str(params[3]).lower()
        nonce_hex = str(params[4]).lower()
        vbits_hex = str(params[5]).lower() if len(params) >= 6 and params[5] is not None else ""

        job = self._jobs.get(job_id)
        if job is None:
            self._reject_share(session, req_id, 21, "Job not found / stale")
            return
        if self._current_job is not None and job.previousblockhash != self._current_job.previousblockhash:
            self._reject_share(session, req_id, 21, "Stale job (new block)")
            return

        if len(extranonce2_hex) != EXTRANONCE2_SIZE * 2:
            self._reject_share(session, req_id, 20, "Invalid extranonce2 size")
            return
        if len(ntime_hex) != 8 or len(nonce_hex) != 8:
            self._reject_share(session, req_id, 20, "Invalid ntime or nonce length")
            return

        try:
            extranonce2 = bytes.fromhex(extranonce2_hex)
            ntime_val = int(ntime_hex, 16)
            nonce_val = int(nonce_hex, 16)
            vbits_val = int(vbits_hex, 16) if vbits_hex else 0
        except ValueError:
            self._reject_share(session, req_id, 20, "Invalid hex field in share")
            return

        if vbits_hex:
            if not session.version_rolling or (vbits_val & ~session.version_mask) != 0:
                self._reject_share(session, req_id, 20, "Invalid version-rolling bits")
                return
            bver = (job.version & ~session.version_mask) | vbits_val
        else:
            bver = job.version

        # Validate ntime bounds (must be >= mintime and <= curtime + 7200).
        if ntime_val < job.mintime or ntime_val > job.curtime + 7200:
            self._reject_share(session, req_id, 20, "ntime out of range")
            return

        share_key = (
            job_id,
            session.extranonce1_hex,
            extranonce2_hex,
            ntime_hex,
            nonce_hex,
            vbits_val,
        )
        if share_key in job.seen_shares:
            self._reject_share(session, req_id, 22, "Duplicate share")
            return
        job.seen_shares.add(share_key)

        cb = job.get_coinbase_parts(session.payout_script)
        coinbase_raw = cb.coinb1_bytes + session.extranonce1 + extranonce2 + cb.coinb2_bytes
        coinbase_txid = double_sha256(coinbase_raw)
        merkle_root = compute_merkle_root(coinbase_txid, job.merkle_branches)

        header = (
            struct.pack("<I", bver)
            + job.prevhash_le
            + merkle_root
            + struct.pack("<I", ntime_val)
            + job.nbits_le
            + struct.pack("<I", nonce_val)
        )
        header_hash_le = double_sha256(header)
        hash_int = int.from_bytes(header_hash_le, "little")
        share_diff = hash_to_difficulty(hash_int)
        required_diff = min(session.difficulty, session.prev_difficulty)

        # Check block target first so even a borderline block is never dropped.
        if job.block_target > 0 and hash_int <= job.block_target:
            block_hash_hex = header_hash_le[::-1].hex()
            block_hex = job.assemble_block_hex(header, coinbase_raw)
            await self._submit_found_block(
                session=session,
                job=job,
                block_hash_hex=block_hash_hex,
                block_hex=block_hex,
            )

        if share_diff + 1e-9 < required_diff:
            self._reject_share(session, req_id, 23, "Share above target (low difficulty)")
            return

        # Share accepted!
        session.accepted_shares += 1
        session.last_share_at = time.time()
        if share_diff > session.best_difficulty:
            session.best_difficulty = share_diff

        self.store.record_share(
            worker=session.worker_name,
            user_agent=session.user_agent,
            payout_address=session.payout_address,
            accepted=True,
            assigned_diff=session.difficulty,
            share_diff=share_diff,
        )
        session.send_result(req_id, True)
        self._maybe_adjust_vardiff(session)

    def _reject_share(
        self, session: MinerSession, req_id: Any, code: int, message: str
    ) -> None:
        session.rejected_shares += 1
        if session.worker_name:
            self.store.record_share(
                worker=session.worker_name,
                user_agent=session.user_agent,
                payout_address=session.payout_address,
                accepted=False,
                assigned_diff=session.difficulty,
                share_diff=0.0,
            )
        session.send_error(req_id, code, message)

    async def _submit_found_block(
        self,
        session: MinerSession,
        job: MiningJob,
        block_hash_hex: str,
        block_hex: str,
    ) -> None:
        LOG.warning(
            "BLOCK CANDIDATE FOUND height=%s hash=%s worker=%s",
            job.height,
            block_hash_hex,
            session.worker_name,
        )
        status = "accepted"
        err_msg = ""
        try:
            res = await self._rpc.submit_block(block_hex)
            if res is not None:
                status = "rejected"
                err_msg = str(res)
            else:
                with contextlib.suppress(Exception):
                    await self._rpc.precious_block(block_hash_hex)
        except Exception as exc:
            status = "error"
            err_msg = str(exc)

        self.store.record_block(
            height=job.height,
            block_hash=block_hash_hex,
            worker=session.worker_name,
            payout_address=session.payout_address,
            reward_sats=job.coinbasevalue,
            status=status,
            error=err_msg,
        )
        if status == "accepted":
            self._wake_template_event.set()

    def _maybe_adjust_vardiff(self, session: MinerSession) -> None:
        session.vardiff_shares += 1
        elapsed = time.monotonic() - session.vardiff_window_start
        if session.vardiff_shares < 4 and elapsed < 45.0:
            return
        if elapsed <= 0.1:
            return

        target = max(4.0, float(self._cfg.vardiff_target_seconds))
        avg_interval = elapsed / session.vardiff_shares
        ratio = target / avg_interval

        new_diff = session.difficulty
        if ratio > 1.8:
            new_diff = session.difficulty * min(4.0, ratio)
        elif ratio < 0.5:
            new_diff = session.difficulty * max(0.25, ratio)
        else:
            return

        floor = max(float(self._cfg.min_difficulty), session.min_diff_floor)
        ceil = float(self._cfg.max_difficulty)
        new_diff = max(floor, min(ceil, new_diff))
        new_diff = float(int(round(new_diff))) if new_diff >= 1 else round(new_diff, 6)

        session.vardiff_window_start = time.monotonic()
        session.vardiff_shares = 0

        if abs(new_diff - session.difficulty) / max(session.difficulty, 1e-9) >= 0.15:
            session.prev_difficulty = min(session.difficulty, new_diff)
            session.difficulty = new_diff
            session.send_notify_call("mining.set_difficulty", [session.difficulty])
            if self._current_job is not None:
                self._send_job_to_session(session, self._current_job, clean_jobs=False)

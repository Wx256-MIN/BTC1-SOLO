"""Unit and end-to-end integration tests for Tarcoin Mining Pool."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.rpc import RPCError, TarcoinRPC  # noqa: E402
from app.storage import PoolStore  # noqa: E402
from app.stratum import MAX_CACHED_JOBS, StratumPoolServer  # noqa: E402
from app.tarcoin_addr import (  # noqa: E402
    BASE58_P2PKH_MAINNET,
    BASE58_P2PKH_TESTNET,
    BASE58_P2SH_MAINNET,
    BASE58_P2SH_TESTNET,
    address_to_script_pubkey,
    bits_to_difficulty,
    bits_to_target,
    calculate_merkle_branches,
    compute_merkle_root,
    double_sha256,
    encode_base58check,
    encode_bip34_height,
    encode_segwit_address,
    hash_to_difficulty,
)
from app.web import PoolWebServer  # noqa: E402


class TestTarcoinHelpers(unittest.TestCase):
    def test_segwit_addresses_round_trip(self) -> None:
        prog20 = bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6")
        prog32 = bytes.fromhex("00" * 16 + "11" * 16)

        # Mainnet Bech32 v0 (P2WPKH + P2WSH)
        addr_v0_20 = encode_segwit_address("tar", 0, prog20)
        self.assertTrue(addr_v0_20.startswith("tar1q"))
        self.assertEqual(address_to_script_pubkey(addr_v0_20), b"\x00\x14" + prog20)

        addr_v0_32 = encode_segwit_address("tar", 0, prog32)
        self.assertTrue(addr_v0_32.startswith("tar1q"))
        self.assertEqual(address_to_script_pubkey(addr_v0_32), b"\x00\x20" + prog32)

        # Mainnet Bech32m v1 (P2TR)
        addr_v1 = encode_segwit_address("tar", 1, prog32)
        self.assertTrue(addr_v1.startswith("tar1p"))
        self.assertEqual(address_to_script_pubkey(addr_v1), b"\x51\x20" + prog32)

        # Testnet / Signet (ttar) and Regtest (tarrt)
        addr_test = encode_segwit_address("ttar", 0, prog20)
        self.assertTrue(addr_test.startswith("ttar1q"))
        self.assertEqual(address_to_script_pubkey(addr_test), b"\x00\x14" + prog20)

        addr_reg = encode_segwit_address("tarrt", 1, prog32)
        self.assertTrue(addr_reg.startswith("tarrt1p"))
        self.assertEqual(address_to_script_pubkey(addr_reg), b"\x51\x20" + prog32)

        # Uppercase valid
        self.assertEqual(address_to_script_pubkey(addr_v0_20.upper()), b"\x00\x14" + prog20)

        # Corrupted checksum rejected
        bad_last = "p" if addr_v0_20[-1] != "p" else "q"
        with self.assertRaises(ValueError):
            address_to_script_pubkey(addr_v0_20[:-1] + bad_last)

        # Mixed case rejected
        with self.assertRaises(ValueError):
            address_to_script_pubkey("Tar1" + addr_v0_20[4:])

        # Wrong HRP (Bitcoin bc1) rejected
        with self.assertRaises(ValueError):
            address_to_script_pubkey("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")

    def test_base58_addresses_round_trip(self) -> None:
        h20 = bytes.fromhex("62e907b15cbf27d5425399ebf6f0fb50ebb88f18")

        # Tarcoin mainnet P2PKH (version 65 / 0x41 -> 'T...')
        addr_t_main = encode_base58check(BASE58_P2PKH_MAINNET, h20)
        self.assertTrue(addr_t_main.startswith("T"))
        self.assertEqual(
            address_to_script_pubkey(addr_t_main),
            b"\x76\xa9\x14" + h20 + b"\x88\xac",
        )

        # Tarcoin mainnet P2SH (version 127 / 0x7F -> 't...')
        addr_s_main = encode_base58check(BASE58_P2SH_MAINNET, h20)
        self.assertTrue(addr_s_main.startswith("t"))
        self.assertEqual(
            address_to_script_pubkey(addr_s_main),
            b"\xa9\x14" + h20 + b"\x87",
        )

        # Testnet versions 111 / 196
        addr_t_test = encode_base58check(BASE58_P2PKH_TESTNET, h20)
        self.assertEqual(
            address_to_script_pubkey(addr_t_test),
            b"\x76\xa9\x14" + h20 + b"\x88\xac",
        )
        addr_s_test = encode_base58check(BASE58_P2SH_TESTNET, h20)
        self.assertEqual(
            address_to_script_pubkey(addr_s_test),
            b"\xa9\x14" + h20 + b"\x87",
        )

        # Bitcoin mainnet P2PKH (version 0x00) rejected on Tarcoin
        btc_addr = encode_base58check(0x00, h20)
        with self.assertRaises(ValueError):
            address_to_script_pubkey(btc_addr)

        # Invalid Base58 checksum rejected
        bad_ch = "2" if addr_t_main[-1] != "2" else "3"
        with self.assertRaises(ValueError):
            address_to_script_pubkey(addr_t_main[:-1] + bad_ch)

    def test_bip34_height_and_merkle_and_diff(self) -> None:
        self.assertEqual(encode_bip34_height(0), b"\x00")
        self.assertEqual(encode_bip34_height(1), b"\x51")
        self.assertEqual(encode_bip34_height(16), b"\x60")
        self.assertEqual(encode_bip34_height(17), b"\x01\x11")
        self.assertEqual(encode_bip34_height(380), b"\x02\x7c\x01")
        self.assertEqual(encode_bip34_height(500000), b"\x03\x20\xa1\x07")

        cb_txid = double_sha256(b"coinbase")
        tx1 = "11" * 32
        tx2 = "22" * 32
        tx3 = "33" * 32
        branches = calculate_merkle_branches([tx1, tx2, tx3])
        root = compute_merkle_root(cb_txid, branches)
        l1 = bytes.fromhex(tx1)[::-1]
        l2 = bytes.fromhex(tx2)[::-1]
        l3 = bytes.fromhex(tx3)[::-1]
        expected = double_sha256(double_sha256(cb_txid + l1) + double_sha256(l2 + l3))
        self.assertEqual(root, expected)

        self.assertAlmostEqual(bits_to_difficulty("1d00ffff"), 1.0, places=6)
        self.assertEqual(hash_to_difficulty(bits_to_target("1d00ffff")), 1.0)


class TestBatchedPoolStore(unittest.TestCase):
    def test_defaults_wal_batched_flush_stale_and_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = PoolStore(data_dir=tmpdir)
            try:
                cfg = store.get_config()
                self.assertEqual(cfg.rpc_host, "wx256-min-tarcoin-node")
                self.assertEqual(cfg.rpc_port, 19332)
                self.assertEqual(cfg.rpc_user, "tarcoindashboard")
                self.assertEqual(cfg.stratum_port, 3334)
                self.assertEqual(cfg.coinbase_tag, "/Wx256-MIN/")

                # Verify WAL (persisted) & synchronous=NORMAL (per-connection on store._conn)
                store_sync = store._conn.execute("PRAGMA synchronous").fetchone()[0]
                self.assertEqual(int(store_sync), 1)  # NORMAL
                chk_conn = sqlite3.connect(store.db_path)
                try:
                    jm = chk_conn.execute("PRAGMA journal_mode").fetchone()[0]
                    self.assertEqual(str(jm).lower(), "wal")

                    # Buffer shares in memory without flushing to SQLite yet
                    store.record_share("tar1q.rig1", "bitaxe", "tar1q", True, 64.0, 128.0)
                    store.record_share("tar1q.rig1", "bitaxe", "tar1q", True, 64.0, 96.0)
                    store.record_share("tar1q.rig1", "bitaxe", "tar1q", False, 64.0, 0.0, stale=False)
                    store.record_share("tar1q.rig1", "bitaxe", "tar1q", False, 64.0, 0.0, stale=True)
                    self.assertEqual(store.pending_share_count(), 4)

                    # Raw DB still has 0 before flush_pending()
                    raw_before = chk_conn.execute(
                        "SELECT accepted_shares, rejected_shares, stale_shares FROM pool_stats WHERE id = 1"
                    ).fetchone()
                    self.assertEqual(raw_before, (0, 0, 0))

                    flushed = store.flush_pending()
                    self.assertEqual(flushed, 4)
                    self.assertEqual(store.pending_share_count(), 0)

                    raw_after = chk_conn.execute(
                        "SELECT accepted_shares, rejected_shares, stale_shares, best_difficulty FROM pool_stats WHERE id = 1"
                    ).fetchone()
                    self.assertEqual(raw_after, (2, 2, 1, 128.0))

                    # Verify 24h pruning removes stale share_events and keeps fresh ones
                    old_ts = time.time() - 90000.0
                    with chk_conn:
                        chk_conn.execute(
                            "INSERT INTO share_events (worker, difficulty, ts) VALUES (?, ?, ?)",
                            ("old.rig", 16.0, old_ts),
                        )
                    store.flush_pending(force_prune=True)
                    remaining = chk_conn.execute("SELECT COUNT(*) FROM share_events").fetchone()[0]
                    self.assertEqual(remaining, 2)
                finally:
                    chk_conn.close()

                snap = store.get_snapshot()
                self.assertEqual(snap["stats"]["accepted_shares"], 2)
                self.assertEqual(snap["stats"]["rejected_shares"], 2)
                self.assertEqual(snap["stats"]["stale_shares"], 1)
                self.assertAlmostEqual(snap["stats"]["efficiency_pct"], 50.0, places=2)
                self.assertEqual(snap["workers"][0]["stale_shares"], 1)
            finally:
                store.close()


class MockTarcoindRPC:
    def __init__(self) -> None:
        self.submitted_blocks: list[str] = []
        self.precious_blocks: list[str] = []
        self.longpoll_requests: list[str] = []
        self.last_ids: list[str] = []
        self.dummy_tx = (
            "0100000001" + "aa" * 32 + "0000000000ffffffff0100e1f50500000000015100000000"
        )
        self.dummy_txid = double_sha256(bytes.fromhex(self.dummy_tx))[::-1].hex()
        self.bits = "207fffff"
        self.target_hex = f"{bits_to_target(self.bits):064x}"
        self.height = 401
        self.prevhash = "0f" * 32
        self.longpollid = "lp-0001"
        self.lp_event = threading.Event()
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    def trigger_new_block(self, new_prevhash: str) -> None:
        self.height += 1
        self.prevhash = new_prevhash
        self.longpollid = f"lp-{self.height:04d}"
        self.lp_event.set()

    def start(self) -> None:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method = req.get("method")
                params = req.get("params") or []
                mock.last_ids.append(str(req.get("id", "")))
                result = None
                if method == "getblockchaininfo":
                    result = {
                        "chain": "regtest",
                        "blocks": mock.height - 1,
                        "headers": mock.height - 1,
                        "initialblockdownload": False,
                        "verificationprogress": 1.0,
                        "difficulty": 0.0001,
                    }
                elif method == "getnetworkinfo":
                    result = {"connections": 6, "subversion": "/Tarcoin:2.0.0/"}
                elif method == "getbestblockhash":
                    result = mock.prevhash
                elif method == "getblocktemplate":
                    lp_arg = params[0].get("longpollid") if params and isinstance(params[0], dict) else None
                    if lp_arg:
                        mock.longpoll_requests.append(lp_arg)
                        mock.lp_event.wait(timeout=3.0)
                        mock.lp_event.clear()
                    result = {
                        "version": 0x20000000,
                        "previousblockhash": mock.prevhash,
                        "height": mock.height,
                        "bits": mock.bits,
                        "target": mock.target_hex,
                        "curtime": 1760000000,
                        "mintime": 1759999000,
                        "coinbasevalue": 5000000000,
                        "default_witness_commitment": "6a24aa21a9ed" + ("00" * 32),
                        "longpollid": mock.longpollid,
                        "transactions": [
                            {"data": mock.dummy_tx, "txid": mock.dummy_txid}
                        ],
                    }
                elif method == "submitblock":
                    mock.submitted_blocks.append(params[0])
                    result = None
                elif method == "preciousblock":
                    mock.precious_blocks.append(params[0])
                    result = None

                body = json.dumps({"result": result, "error": None, "id": req.get("id")}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.lp_event.set()
        if self.server:
            self.server.shutdown()
            self.server.server_close()


class TestEndToEndStratum(unittest.IsolatedAsyncioTestCase):
    async def test_stratum_tarcoin_longpoll_share_block_ratelimit_and_api(self) -> None:
        mock_rpc = MockTarcoindRPC()
        mock_rpc.start()

        tar_v0 = encode_segwit_address("tar", 0, bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6"))
        tar_legacy = encode_base58check(BASE58_P2PKH_MAINNET, bytes.fromhex("62e907b15cbf27d5425399ebf6f0fb50ebb88f18"))

        with tempfile.TemporaryDirectory() as tmpdir:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                stratum_port = s.getsockname()[1]
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                web_port = s.getsockname()[1]

            store = PoolStore(data_dir=tmpdir)
            store.update_config(
                {
                    "rpc_host": "127.0.0.1",
                    "rpc_port": mock_rpc.port,
                    "rpc_user": "tarcoindashboard",
                    "rpc_password": "secret",
                    "payout_address": tar_v0,
                    "stratum_port": stratum_port,
                    "start_difficulty": 1.0,
                    "min_difficulty": 1e-10,
                    "max_shares_per_minute": 5,
                }
            )
            pool = StratumPoolServer(store)
            loop = asyncio.get_running_loop()
            web = PoolWebServer(store=store, pool=pool, loop=loop, port=web_port)
            await pool.start()
            web.start()
            try:
                for _ in range(40):
                    if pool._current_job is not None and pool._longpoll_active:
                        break
                    await asyncio.sleep(0.05)
                self.assertIsNotNone(pool._current_job)
                self.assertTrue(pool._longpoll_active)
                self.assertIn("tarcoinpool", mock_rpc.last_ids)

                reader, writer = await asyncio.open_connection("127.0.0.1", stratum_port)

                async def rpc_send(req: dict[str, object]) -> dict[str, object]:
                    writer.write((json.dumps(req) + "\n").encode())
                    await writer.drain()
                    while True:
                        line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                        msg = json.loads(line.decode())
                        if msg.get("id") == req["id"]:
                            return msg

                cfg_resp = await rpc_send(
                    {
                        "id": 1,
                        "method": "mining.configure",
                        "params": [["version-rolling"], {"version-rolling.mask": "1fffe000"}],
                    }
                )
                self.assertTrue(cfg_resp["result"]["version-rolling"])
                self.assertEqual(cfg_resp["result"]["version-rolling.mask"], "1fffe000")

                sug_resp = await rpc_send(
                    {"id": 2, "method": "mining.suggest_difficulty", "params": [1e-10]}
                )
                self.assertTrue(sug_resp["result"])

                sub_resp = await rpc_send(
                    {"id": 3, "method": "mining.subscribe", "params": ["bitaxe-tar/2.4"]}
                )
                extranonce1_hex = sub_resp["result"][1]
                self.assertEqual(sub_resp["result"][2], 4)

                # Authorize with Tarcoin Bech32 worker address
                worker = f"{tar_v0}.rig1"
                writer.write(
                    (
                        json.dumps({"id": 4, "method": "mining.authorize", "params": [worker, "x"]})
                        + "\n"
                    ).encode()
                )
                await writer.drain()

                notify_params = None
                auth_ok = False
                for _ in range(10):
                    line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                    msg = json.loads(line.decode())
                    if msg.get("id") == 4:
                        auth_ok = bool(msg.get("result"))
                    elif msg.get("method") == "mining.notify":
                        notify_params = msg["params"]
                    if auth_ok and notify_params is not None:
                        break
                self.assertTrue(auth_ok)
                self.assertIsNotNone(notify_params)

                # Also verify a second miner can authorize with a Tarcoin legacy T... address
                r2, w2 = await asyncio.open_connection("127.0.0.1", stratum_port)
                w2.write((json.dumps({"id": 10, "method": "mining.authorize", "params": [f"{tar_legacy}.legacy", "x"]}) + "\n").encode())
                await w2.drain()
                auth2 = json.loads((await asyncio.wait_for(r2.readline(), timeout=5.0)).decode())
                self.assertTrue(auth2["result"])
                w2.close()
                await w2.wait_closed()

                job_id, prevhash_s, coinb1_hex, coinb2_hex, branches, ver_hex, nbits_hex, ntime_hex, _ = notify_params
                extranonce2_hex = "00000001"
                cb_raw = bytes.fromhex(coinb1_hex + extranonce1_hex + extranonce2_hex + coinb2_hex)
                cb_txid = double_sha256(cb_raw)
                merkle_root = compute_merkle_root(cb_txid, branches)
                prevhash_le = bytes.fromhex(
                    "".join(prevhash_s[56 - 8 * i : 64 - 8 * i] for i in range(8))
                )[::-1]
                bver = int(ver_hex, 16)
                ntime_val = int(ntime_hex, 16)
                nbits_le = bytes.fromhex(nbits_hex)[::-1]
                target_int = bits_to_target(nbits_hex)

                found_nonce = None
                for nonce in range(10000):
                    hdr = (
                        struct.pack("<I", bver)
                        + prevhash_le
                        + merkle_root
                        + struct.pack("<I", ntime_val)
                        + nbits_le
                        + struct.pack("<I", nonce)
                    )
                    if int.from_bytes(double_sha256(hdr), "little") <= target_int:
                        found_nonce = f"{nonce:08x}"
                        break
                self.assertIsNotNone(found_nonce)

                # Valid share + block submission
                sub_share = await rpc_send(
                    {
                        "id": 5,
                        "method": "mining.submit",
                        "params": [worker, job_id, extranonce2_hex, ntime_hex, found_nonce, "00000000"],
                    }
                )
                self.assertTrue(sub_share["result"])
                self.assertEqual(len(mock_rpc.submitted_blocks), 1)
                block_bytes = bytes.fromhex(mock_rpc.submitted_blocks[0])
                self.assertEqual(block_bytes[80], 2)
                self.assertEqual(block_bytes[81 + 4 : 81 + 6], b"\x00\x01")

                # Duplicate share rejected (code 22)
                dup_share = await rpc_send(
                    {
                        "id": 6,
                        "method": "mining.submit",
                        "params": [worker, job_id, extranonce2_hex, ntime_hex, found_nonce, "00000000"],
                    }
                )
                self.assertIsNone(dup_share["result"])
                self.assertEqual(dup_share["error"][0], 22)

                # Stale job rejected (code 21) and increments stale_shares
                stale_share = await rpc_send(
                    {
                        "id": 7,
                        "method": "mining.submit",
                        "params": [worker, "deadbeef", extranonce2_hex, ntime_hex, found_nonce, "00000000"],
                    }
                )
                self.assertIsNone(stale_share["result"])
                self.assertEqual(stale_share["error"][0], 21)

                # Fill remaining rate-limit budget (limit=5) then verify code 29
                await rpc_send({"id": 8, "method": "mining.submit", "params": [worker, "deadbeef", extranonce2_hex, ntime_hex, "00000001"]})
                await rpc_send({"id": 9, "method": "mining.submit", "params": [worker, "deadbeef", extranonce2_hex, ntime_hex, "00000002"]})
                rl_resp = await rpc_send({"id": 11, "method": "mining.submit", "params": [worker, "deadbeef", extranonce2_hex, ntime_hex, "00000003"]})
                self.assertEqual(rl_resp["error"][0], 29)

                # Trigger long-poll new block and confirm instant push (<1s)
                t0 = time.monotonic()
                old_job_id = pool._current_job.job_id if pool._current_job else ""
                mock_rpc.trigger_new_block("ab" * 32)
                for _ in range(40):
                    if pool._current_job and pool._current_job.job_id != old_job_id:
                        break
                    await asyncio.sleep(0.025)
                self.assertNotEqual(pool._current_job.job_id, old_job_id)
                self.assertLess(time.monotonic() - t0, 1.5)
                self.assertGreaterEqual(len(mock_rpc.longpoll_requests), 1)

                # Verify REST API endpoints & exact contract
                health = await asyncio.to_thread(
                    lambda: json.loads(urlopen(f"http://127.0.0.1:{web_port}/api/health", timeout=5).read())
                )
                self.assertTrue(health["ok"])

                fav = await asyncio.to_thread(
                    lambda: urlopen(f"http://127.0.0.1:{web_port}/favicon.svg", timeout=5)
                )
                self.assertEqual(fav.status, 200)
                self.assertIn("image/svg+xml", fav.headers.get("Content-Type", ""))

                status_data = await asyncio.to_thread(
                    lambda: json.loads(urlopen(f"http://127.0.0.1:{web_port}/api/status", timeout=5).read())
                )
                for key in ("ok", "node", "pool", "stats", "config", "hashrate_series", "active_sessions", "workers", "blocks"):
                    self.assertIn(key, status_data)
                self.assertIn("longpoll_active", status_data["pool"])
                self.assertIn("cached_jobs", status_data["pool"])
                self.assertIn("uptime_seconds", status_data["pool"])
                self.assertIn("stale_shares", status_data["stats"])
                self.assertIn("efficiency_pct", status_data["stats"])
                self.assertEqual(status_data["stats"]["accepted_shares"], 1)
                self.assertEqual(status_data["stats"]["stale_shares"], 3)
                self.assertEqual(status_data["stats"]["blocks_found"], 1)
                self.assertEqual(len(status_data["hashrate_series"]), 20)

                # /api/settings rejects invalid & Bitcoin addresses, accepts tar1 and T...
                for bad in ("notanaddress", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"):
                    req = Request(
                        f"http://127.0.0.1:{web_port}/api/settings",
                        data=json.dumps({"payout_address": bad}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(HTTPError) as ctx:
                        await asyncio.to_thread(lambda r=req: urlopen(r, timeout=5))
                    self.assertEqual(ctx.exception.code, 400)
                    ctx.exception.close()

                for good in (tar_v0, tar_legacy):
                    req = Request(
                        f"http://127.0.0.1:{web_port}/api/settings",
                        data=json.dumps({"payout_address": good}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    resp = await asyncio.to_thread(
                        lambda r=req: json.loads(urlopen(r, timeout=5).read())
                    )
                    self.assertTrue(resp["ok"])

                writer.close()
                await writer.wait_closed()
            finally:
                web.stop()
                t_stop = time.monotonic()
                await pool.stop()
                # Shutdown must unblock long-poll quickly (never wait 75s!)
                self.assertLess(time.monotonic() - t_stop, 5.0)
                store.close()
                mock_rpc.stop()


class TestConnectionResilience(unittest.IsolatedAsyncioTestCase):
    def test_rpc_reconnects_when_connection_closes(self) -> None:
        mock_rpc = MockTarcoindRPC()
        mock_rpc.start()
        rpc = TarcoinRPC("127.0.0.1", mock_rpc.port, "u", "p", timeout=3.0)
        try:
            self.assertEqual(rpc.call_sync("getbestblockhash"), "0f" * 32)
            # Simulate a stale/dropped cached socket before the next call
            rpc._conn = rpc._open_conn(3.0)
            rpc._conn.connect()
            assert rpc._conn.sock is not None
            rpc._conn.sock.close()
            self.assertEqual(rpc.call_sync("getbestblockhash"), "0f" * 32)
        finally:
            rpc.close()
            mock_rpc.stop()

    async def test_per_ip_cap_and_job_retention(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                stratum_port = s.getsockname()[1]
            store = PoolStore(data_dir=tmpdir)
            store.update_config({"stratum_port": stratum_port, "max_connections_per_ip": 2})
            pool = StratumPoolServer(store)
            pool._server = await asyncio.start_server(pool._handle_client, "127.0.0.1", stratum_port)
            try:
                # Job cache strictly bounded to MAX_CACHED_JOBS (6)
                for i in range(10):
                    pool._apply_template(
                        {
                            "version": 0x20000000,
                            "previousblockhash": f"{i:064x}",
                            "height": 500 + i,
                            "bits": "207fffff",
                            "curtime": 1760000000 + i,
                            "mintime": 1759999000,
                            "coinbasevalue": 5000000000,
                            "transactions": [],
                        },
                        clean_jobs=True,
                    )
                self.assertEqual(len(pool._jobs), MAX_CACHED_JOBS)

                c1 = await asyncio.open_connection("127.0.0.1", stratum_port)
                c2 = await asyncio.open_connection("127.0.0.1", stratum_port)
                c3_r, c3_w = await asyncio.open_connection("127.0.0.1", stratum_port)
                # 3rd connection should be closed immediately by server cap
                eof = await asyncio.wait_for(c3_r.readline(), timeout=2.0)
                self.assertEqual(eof, b"")
                c3_w.close()
                await c3_w.wait_closed()
                for _, w in (c1, c2):
                    w.close()
                    await w.wait_closed()
            finally:
                await pool.stop()
                store.close()

    async def test_transient_rpc_errors_require_three_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = PoolStore(data_dir=tmpdir)
            pool = StratumPoolServer(store)
            pool._node_state["connected"] = True
            pool._node_state["gbt_ready"] = True

            class FlakyRPC:
                def close(self) -> None:
                    return

                async def get_blockchain_info(self) -> dict[str, object]:
                    raise RPCError("temporary timeout")

                async def get_network_info(self) -> dict[str, object]:
                    return {}

            pool._rpc = FlakyRPC()  # type: ignore[assignment]
            task = asyncio.create_task(pool._node_info_loop())
            try:
                for _ in range(40):
                    if pool._consecutive_rpc_errors >= 1:
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(pool._consecutive_rpc_errors, 1)
                self.assertTrue(pool._node_state["connected"])

                pool._wake_info_event.set()
                for _ in range(40):
                    if pool._consecutive_rpc_errors >= 2:
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(pool._node_state["connected"])

                pool._wake_info_event.set()
                for _ in range(40):
                    if pool._consecutive_rpc_errors >= 3:
                        break
                    await asyncio.sleep(0.02)
                self.assertGreaterEqual(pool._consecutive_rpc_errors, 3)
                self.assertFalse(pool._node_state["connected"])
            finally:
                pool._stop_event.set()
                pool._wake_info_event.set()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                store.close()

    async def test_idle_workers_removed_after_15min(self) -> None:
        from app.storage import WORKER_IDLE_TIMEOUT_SECONDS
        from app.stratum import MinerSession

        with tempfile.TemporaryDirectory() as tmpdir:
            store = PoolStore(data_dir=tmpdir)
            pool = StratumPoolServer(store)
            try:
                self.assertEqual(WORKER_IDLE_TIMEOUT_SECONDS, 900.0)
                store.record_share("active.rig", "ua", "tar1active", True, 1.0, 2.0)
                store.record_share("stale.rig", "ua", "tar1stale", True, 1.0, 2.0)
                store.record_share("never.rig", "ua", "tar1never", False, 1.0, 0.0)
                store.flush_pending()
                old_ts = time.time() - 901.0
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE workers SET last_share_at = ?, last_seen_at = ? WHERE name = ?",
                        (old_ts, old_ts, "stale.rig"),
                    )
                    store._conn.execute(
                        "UPDATE workers SET last_seen_at = ? WHERE name = ?",
                        (old_ts, "never.rig"),
                    )

                snap = store.get_snapshot()
                names = [w["name"] for w in snap["workers"]]
                self.assertEqual(names, ["active.rig"])
                # Lifetime pool stats stay intact
                self.assertEqual(snap["stats"]["accepted_shares"], 2)
                self.assertEqual(snap["stats"]["rejected_shares"], 1)

                class FakeWriter:
                    def __init__(self) -> None:
                        self.closed = False

                    def close(self) -> None:
                        self.closed = True

                w_old = FakeWriter()
                w_fresh = FakeWriter()
                w_idle_new = FakeWriter()
                now = time.time()
                pool._sessions[1] = MinerSession(
                    session_id=1, extranonce1=b"\x00\x00\x00\x01", extranonce1_hex="00000001",
                    peer="127.0.0.1:1", peer_ip="127.0.0.1", writer=w_old, authorized=True,
                    worker_name="stale.rig", connected_at=now - 1800.0, last_share_at=now - 901.0,
                )
                pool._sessions[2] = MinerSession(
                    session_id=2, extranonce1=b"\x00\x00\x00\x02", extranonce1_hex="00000002",
                    peer="127.0.0.1:2", peer_ip="127.0.0.1", writer=w_idle_new, authorized=True,
                    worker_name="never.rig", connected_at=now - 901.0, last_share_at=0.0,
                )
                pool._sessions[3] = MinerSession(
                    session_id=3, extranonce1=b"\x00\x00\x00\x03", extranonce1_hex="00000003",
                    peer="127.0.0.1:3", peer_ip="127.0.0.1", writer=w_fresh, authorized=True,
                    worker_name="active.rig", connected_at=now - 1800.0, last_share_at=now - 10.0,
                )
                self.assertEqual(pool._evict_idle_sessions(now), 2)
                self.assertTrue(w_old.closed)
                self.assertTrue(w_idle_new.closed)
                self.assertFalse(w_fresh.closed)
                self.assertEqual(list(pool._sessions.keys()), [3])
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

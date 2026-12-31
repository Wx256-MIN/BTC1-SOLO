"""Unit and end-to-end integration tests for Bitcoin Purity Mining Pool."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.bitcoin_addr import (  # noqa: E402
    address_to_script_pubkey,
    bits_to_target,
    calculate_merkle_branches,
    compute_merkle_root,
    double_sha256,
    encode_bip34_height,
)
from app.rpc import BitcoinRPC, RPCError  # noqa: E402
from app.storage import PoolStore  # noqa: E402
from app.stratum import StratumPoolServer  # noqa: E402
from app.web import PoolWebServer  # noqa: E402


class TestBitcoinHelpers(unittest.TestCase):
    def test_addresses(self) -> None:
        # BIP-173 P2WPKH vector
        spk = address_to_script_pubkey("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")
        self.assertEqual(spk, bytes.fromhex("0014751e76e8199196d454941c45d1b3a323f1433bd6"))

        # BIP-350 P2TR vector
        spk_tr = address_to_script_pubkey(
            "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0"
        )
        self.assertEqual(spk_tr[:2], b"\x51\x20")
        self.assertEqual(len(spk_tr), 34)

        # Base58 P2PKH (Satoshi genesis address)
        spk_p2pkh = address_to_script_pubkey("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")
        self.assertEqual(
            spk_p2pkh,
            bytes.fromhex("76a91462e907b15cbf27d5425399ebf6f0fb50ebb88f1888ac"),
        )

        # Base58 P2SH
        spk_p2sh = address_to_script_pubkey("3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy")
        self.assertEqual(
            spk_p2sh,
            bytes.fromhex("a914b472a266d0bd89c13706a4132ccfb16f7c3b9fcb87"),
        )

        with self.assertRaises(ValueError):
            address_to_script_pubkey("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5")
        with self.assertRaises(ValueError):
            address_to_script_pubkey("Bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")

    def test_bip34_height(self) -> None:
        self.assertEqual(encode_bip34_height(0), b"\x00")
        self.assertEqual(encode_bip34_height(1), b"\x51")
        self.assertEqual(encode_bip34_height(16), b"\x60")
        self.assertEqual(encode_bip34_height(17), b"\x01\x11")
        self.assertEqual(encode_bip34_height(500000), b"\x03\x20\xa1\x07")

    def test_merkle_tree(self) -> None:
        cb_txid = double_sha256(b"coinbase")
        tx1 = "11" * 32
        tx2 = "22" * 32
        tx3 = "33" * 32
        branches = calculate_merkle_branches([tx1, tx2, tx3])
        root = compute_merkle_root(cb_txid, branches)

        # Manual 4-leaf tree: [cb, le(tx1), le(tx2), le(tx3)]
        l1 = bytes.fromhex(tx1)[::-1]
        l2 = bytes.fromhex(tx2)[::-1]
        l3 = bytes.fromhex(tx3)[::-1]
        n01 = double_sha256(cb_txid + l1)
        n23 = double_sha256(l2 + l3)
        expected = double_sha256(n01 + n23)
        self.assertEqual(root, expected)


class MockBitcoindRPC:
    def __init__(self) -> None:
        self.submitted_blocks: list[str] = []
        self.precious_blocks: list[str] = []
        self.dummy_tx = (
            "0100000001" + "aa" * 32 + "0000000000ffffffff0100e1f50500000000015100000000"
        )
        self.dummy_txid = double_sha256(bytes.fromhex(self.dummy_tx))[::-1].hex()
        self.bits = "207fffff"  # Easy regtest-like target (~50% of hashes succeed)
        self.target_hex = f"{bits_to_target(self.bits):064x}"
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    def start(self) -> None:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method = req.get("method")
                params = req.get("params") or []
                result = None
                if method == "getblockchaininfo":
                    result = {
                        "chain": "regtest",
                        "blocks": 100,
                        "headers": 100,
                        "initialblockdownload": False,
                        "verificationprogress": 1.0,
                        "difficulty": 0.0001,
                    }
                elif method == "getnetworkinfo":
                    result = {"connections": 4, "subversion": "/Bitcoin Purity:1.2.1/"}
                elif method == "getbestblockhash":
                    result = "0f" * 32
                elif method == "getblocktemplate":
                    result = {
                        "version": 0x20000000,
                        "previousblockhash": "0f" * 32,
                        "height": 101,
                        "bits": mock.bits,
                        "target": mock.target_hex,
                        "curtime": 1760000000,
                        "mintime": 1759999000,
                        "coinbasevalue": 5000000000,
                        "default_witness_commitment": "6a24aa21a9ed" + ("00" * 32),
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
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()


class TestEndToEndStratum(unittest.IsolatedAsyncioTestCase):
    async def test_stratum_share_and_block_submission(self) -> None:
        mock_rpc = MockBitcoindRPC()
        mock_rpc.start()
        with tempfile.TemporaryDirectory() as tmpdir:
            store = PoolStore(data_dir=tmpdir)
            store.update_config(
                {
                    "rpc_host": "127.0.0.1",
                    "rpc_port": mock_rpc.port,
                    "rpc_user": "u",
                    "rpc_password": "p",
                    "payout_address": "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",
                    "stratum_port": 0,
                    "start_difficulty": 1.0,
                    "min_difficulty": 0.0001,
                }
            )
            # Bind Stratum on ephemeral free port
            import socket

            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                stratum_port = s.getsockname()[1]
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                web_port = s.getsockname()[1]

            store.update_config({"stratum_port": stratum_port})
            pool = StratumPoolServer(store)
            loop = asyncio.get_running_loop()
            web = PoolWebServer(store=store, pool=pool, loop=loop, port=web_port)
            await pool.start()
            web.start()
            try:
                # Wait for initial template
                for _ in range(40):
                    if pool._current_job is not None:
                        break
                    await asyncio.sleep(0.05)
                self.assertIsNotNone(pool._current_job)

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

                sub_resp = await rpc_send(
                    {"id": 2, "method": "mining.subscribe", "params": ["bitaxe/2.4"]}
                )
                extranonce1_hex = sub_resp["result"][1]
                extranonce2_size = sub_resp["result"][2]
                self.assertEqual(extranonce2_size, 4)

                # Authorize with worker-specific payout address
                worker = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4.rig1"
                writer.write(
                    (
                        json.dumps({"id": 3, "method": "mining.authorize", "params": [worker, "x"]})
                        + "\n"
                    ).encode()
                )
                await writer.drain()

                notify_params = None
                auth_ok = False
                for _ in range(10):
                    line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                    msg = json.loads(line.decode())
                    if msg.get("id") == 3:
                        auth_ok = bool(msg.get("result"))
                    elif msg.get("method") == "mining.notify":
                        notify_params = msg["params"]
                    if auth_ok and notify_params is not None:
                        break

                self.assertTrue(auth_ok)
                self.assertIsNotNone(notify_params)
                job_id, prevhash_s, coinb1_hex, coinb2_hex, branches, ver_hex, nbits_hex, ntime_hex, _ = notify_params

                # Solve a block against regtest target 207fffff (takes a handful of hashes!)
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

                # Set session difficulty low enough to accept regtest-difficulty share on 207fffff
                pool._sessions[1].difficulty = 1e-10
                pool._sessions[1].prev_difficulty = 1e-10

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
                    h_int = int.from_bytes(double_sha256(hdr), "little")
                    if h_int <= target_int:
                        found_nonce = f"{nonce:08x}"
                        break
                self.assertIsNotNone(found_nonce)

                sub_share = await rpc_send(
                    {
                        "id": 4,
                        "method": "mining.submit",
                        "params": [worker, job_id, extranonce2_hex, ntime_hex, found_nonce, "00000000"],
                    }
                )
                self.assertTrue(sub_share["result"])
                self.assertEqual(len(mock_rpc.submitted_blocks), 1)
                # Verify SegWit coinbase marker/flag is present inside submitted block
                block_bytes = bytes.fromhex(mock_rpc.submitted_blocks[0])
                self.assertEqual(block_bytes[80], 2)  # varint 2 txns
                self.assertEqual(block_bytes[81 + 4 : 81 + 6], b"\x00\x01")  # segwit marker+flag

                # Duplicate share must be rejected
                dup_share = await rpc_send(
                    {
                        "id": 5,
                        "method": "mining.submit",
                        "params": [worker, job_id, extranonce2_hex, ntime_hex, found_nonce, "00000000"],
                    }
                )
                self.assertIsNone(dup_share["result"])
                self.assertEqual(dup_share["error"][0], 22)

                # Verify REST dashboard status & favicon endpoints
                fav_resp = await asyncio.to_thread(
                    lambda: urlopen(f"http://127.0.0.1:{web_port}/favicon.svg", timeout=5)
                )
                self.assertEqual(fav_resp.status, 200)
                self.assertIn("image/svg+xml", fav_resp.headers.get("Content-Type", ""))
                status_data = await asyncio.to_thread(
                    lambda: json.loads(
                        urlopen(f"http://127.0.0.1:{web_port}/api/status", timeout=5).read()
                    )
                )
                self.assertTrue(status_data["ok"])
                self.assertEqual(status_data["stats"]["accepted_shares"], 1)
                self.assertEqual(status_data["stats"]["rejected_shares"], 1)
                self.assertEqual(status_data["stats"]["blocks_found"], 1)
                self.assertEqual(status_data["blocks"][0]["status"], "accepted")
                self.assertEqual(len(status_data["hashrate_series"]), 20)
                self.assertGreater(status_data["hashrate_series"][-1], 0.0)
                html_resp = await asyncio.to_thread(
                    lambda: urlopen(f"http://127.0.0.1:{web_port}/", timeout=5).read().decode("utf-8")
                )
                self.assertIn("Bitcoin Purity Mining Pool", html_resp)
                self.assertIn("fmtWorkerName", html_resp)

                # Verify invalid payout address rejected by /api/settings
                req = Request(
                    f"http://127.0.0.1:{web_port}/api/settings",
                    data=json.dumps({"payout_address": "invalidaddr"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    await asyncio.to_thread(lambda: urlopen(req, timeout=5))
                    self.fail("Expected HTTP 400 for invalid payout address")
                except Exception as exc:
                    self.assertIn("400", str(exc))

                writer.close()
                await writer.wait_closed()
            finally:
                web.stop()
                await pool.stop()
                store.close()
                mock_rpc.stop()


class TestConnectionResilience(unittest.IsolatedAsyncioTestCase):
    def test_rpc_reconnects_when_connection_closes(self) -> None:
        mock_rpc = MockBitcoindRPC()
        mock_rpc.start()
        rpc = BitcoinRPC("127.0.0.1", mock_rpc.port, "u", "p", timeout=3.0)
        try:
            res1 = rpc.call_sync("getbestblockhash")
            self.assertEqual(res1, "0f" * 32)
            # Simulate a stale/broken cached socket before the next request
            rpc._conn = rpc._open_conn()
            rpc._conn.connect()
            assert rpc._conn.sock is not None
            rpc._conn.sock.close()
            res2 = rpc.call_sync("getbestblockhash")
            self.assertEqual(res2, "0f" * 32)
        finally:
            rpc.close()
            mock_rpc.stop()

    async def test_transient_rpc_errors_require_three_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = PoolStore(data_dir=tmpdir)
            pool = StratumPoolServer(store)
            pool._node_state["connected"] = True
            pool._node_state["gbt_ready"] = True

            class FlakyRPC:
                def __init__(self) -> None:
                    self.calls = 0

                def close(self) -> None:
                    return

                async def get_blockchain_info(self) -> dict[str, object]:
                    self.calls += 1
                    raise RPCError("temporary timeout")

                async def get_network_info(self) -> dict[str, object]:
                    return {}

                async def get_best_block_hash(self) -> str:
                    raise RPCError("temporary timeout")

            pool._rpc = FlakyRPC()  # type: ignore[assignment]
            task = asyncio.create_task(pool._node_poll_loop())
            try:
                for _ in range(30):
                    if pool._consecutive_rpc_errors >= 1:
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(pool._consecutive_rpc_errors, 1)
                self.assertTrue(pool._node_state["connected"])

                # Wake the loop twice more; only on the 3rd failure should connected drop
                pool._wake_template_event.set()
                for _ in range(30):
                    if pool._consecutive_rpc_errors >= 2:
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(pool._node_state["connected"])

                pool._wake_template_event.set()
                for _ in range(30):
                    if pool._consecutive_rpc_errors >= 3:
                        break
                    await asyncio.sleep(0.02)
                self.assertGreaterEqual(pool._consecutive_rpc_errors, 3)
                self.assertFalse(pool._node_state["connected"])
            finally:
                pool._stop_event.set()
                pool._wake_template_event.set()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                store.close()

    async def test_idle_workers_removed_after_15min(self) -> None:
        import time

        from app.storage import WORKER_IDLE_TIMEOUT_SECONDS
        from app.stratum import MinerSession

        with tempfile.TemporaryDirectory() as tmpdir:
            store = PoolStore(data_dir=tmpdir)
            pool = StratumPoolServer(store)
            try:
                self.assertEqual(WORKER_IDLE_TIMEOUT_SECONDS, 900.0)
                store.record_share("active.rig", "ua", "bc1qactive", True, 1.0, 2.0)
                store.record_share("stale.rig", "ua", "bc1qstale", True, 1.0, 2.0)
                store.record_share("never.rig", "ua", "bc1qnever", False, 1.0, 0.0)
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
                    peer="127.0.0.1:1", writer=w_old, authorized=True, worker_name="stale.rig",
                    connected_at=now - 1800.0, last_share_at=now - 901.0,
                )
                pool._sessions[2] = MinerSession(
                    session_id=2, extranonce1=b"\x00\x00\x00\x02", extranonce1_hex="00000002",
                    peer="127.0.0.1:2", writer=w_idle_new, authorized=True, worker_name="never.rig",
                    connected_at=now - 901.0, last_share_at=0.0,
                )
                pool._sessions[3] = MinerSession(
                    session_id=3, extranonce1=b"\x00\x00\x00\x03", extranonce1_hex="00000003",
                    peer="127.0.0.1:3", writer=w_fresh, authorized=True, worker_name="active.rig",
                    connected_at=now - 1800.0, last_share_at=now - 10.0,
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

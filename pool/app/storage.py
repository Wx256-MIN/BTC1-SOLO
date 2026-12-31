"""Persistent configuration and SQLite statistics store for the mining pool."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

WORKER_IDLE_TIMEOUT_SECONDS = 900.0  # Remove workers with no share for 15 minutes


@dataclass
class PoolConfig:
    """User-configurable pool and upstream node RPC settings."""

    rpc_host: str = "wx256-min-btc1-node"
    rpc_port: int = 8332
    rpc_user: str = "btc1dashboard"
    rpc_password: str = ""
    rpc_use_tls: bool = False
    payout_address: str = ""
    allow_worker_address: bool = True
    coinbase_tag: str = "/Wx256-MIN/"
    stratum_port: int = 3333
    start_difficulty: float = 1024.0
    min_difficulty: float = 1.0
    max_difficulty: float = 1_000_000_000.0
    vardiff_target_seconds: float = 15.0
    job_refresh_seconds: float = 30.0
    require_auth: bool = False
    pool_password: str = ""


class PoolStore:
    """Thread-safe configuration and SQLite metrics persistence."""

    def __init__(self, data_dir: str = "/data") -> None:
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)
        self.config_path = os.path.join(self.data_dir, "config.json")
        self.db_path = os.path.join(self.data_dir, "pool.db")
        self._lock = threading.Lock()
        self.config = self._load_config()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _load_config(self) -> PoolConfig:
        cfg = PoolConfig()
        if os.path.isfile(self.config_path):
            try:
                with open(self.config_path, encoding="utf-8") as f:
                    raw = json.load(f)
                for key, val in raw.items():
                    if hasattr(cfg, key):
                        setattr(cfg, key, val)
            except Exception:
                pass
        else:
            self._write_config_file(cfg)
        return cfg

    def _write_config_file(self, cfg: PoolConfig) -> None:
        fd, tmp = tempfile.mkstemp(prefix=".pool-conf-", dir=self.data_dir)
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(asdict(cfg), f, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.config_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _init_db(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pool_stats (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    accepted_shares INTEGER NOT NULL DEFAULT 0,
                    rejected_shares INTEGER NOT NULL DEFAULT 0,
                    total_diff_accepted REAL NOT NULL DEFAULT 0,
                    best_difficulty REAL NOT NULL DEFAULT 0,
                    best_worker TEXT NOT NULL DEFAULT '',
                    started_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                INSERT OR IGNORE INTO pool_stats (id, started_at) VALUES (1, ?)
                """,
                (time.time(),),
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workers (
                    name TEXT PRIMARY KEY,
                    user_agent TEXT NOT NULL DEFAULT '',
                    payout_address TEXT NOT NULL DEFAULT '',
                    accepted_shares INTEGER NOT NULL DEFAULT 0,
                    rejected_shares INTEGER NOT NULL DEFAULT 0,
                    total_diff_accepted REAL NOT NULL DEFAULT 0,
                    best_difficulty REAL NOT NULL DEFAULT 0,
                    last_difficulty REAL NOT NULL DEFAULT 0,
                    last_share_at REAL NOT NULL DEFAULT 0,
                    last_seen_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS share_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    worker TEXT NOT NULL,
                    difficulty REAL NOT NULL,
                    ts REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_share_events_ts ON share_events(ts)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS blocks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    height INTEGER NOT NULL,
                    block_hash TEXT NOT NULL,
                    worker TEXT NOT NULL,
                    payout_address TEXT NOT NULL,
                    reward_sats INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT NOT NULL DEFAULT '',
                    found_at REAL NOT NULL
                )
                """
            )

    def get_config(self) -> PoolConfig:
        with self._lock:
            return PoolConfig(**asdict(self.config))

    def get_public_config(self) -> dict[str, Any]:
        cfg = self.get_config()
        data = asdict(cfg)
        data["rpc_password_set"] = bool(cfg.rpc_password)
        data["pool_password_set"] = bool(cfg.pool_password)
        data["rpc_password"] = ""
        data["pool_password"] = ""
        return data

    def update_config(self, updates: dict[str, Any]) -> PoolConfig:
        with self._lock:
            cfg = PoolConfig(**asdict(self.config))
            for key, val in updates.items():
                if not hasattr(cfg, key):
                    continue
                if key in ("rpc_password", "pool_password") and val == "":
                    # Empty string preserves existing password unless clear flag is passed.
                    continue
                setattr(cfg, key, val)
            if updates.get("clear_pool_password"):
                cfg.pool_password = ""
            if updates.get("clear_rpc_password"):
                cfg.rpc_password = ""
            self._write_config_file(cfg)
            self.config = cfg
            return PoolConfig(**asdict(cfg))

    def record_share(
        self,
        worker: str,
        user_agent: str,
        payout_address: str,
        accepted: bool,
        assigned_diff: float,
        share_diff: float,
    ) -> None:
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO workers (
                    name, user_agent, payout_address,
                    accepted_shares, rejected_shares, total_diff_accepted,
                    best_difficulty, last_difficulty, last_share_at, last_seen_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    user_agent = CASE WHEN excluded.user_agent != '' THEN excluded.user_agent ELSE workers.user_agent END,
                    payout_address = excluded.payout_address,
                    accepted_shares = workers.accepted_shares + excluded.accepted_shares,
                    rejected_shares = workers.rejected_shares + excluded.rejected_shares,
                    total_diff_accepted = workers.total_diff_accepted + excluded.total_diff_accepted,
                    best_difficulty = MAX(workers.best_difficulty, excluded.best_difficulty),
                    last_difficulty = excluded.last_difficulty,
                    last_share_at = CASE WHEN excluded.accepted_shares > 0 THEN excluded.last_share_at ELSE workers.last_share_at END,
                    last_seen_at = excluded.last_seen_at
                """,
                (
                    worker,
                    user_agent,
                    payout_address,
                    1 if accepted else 0,
                    0 if accepted else 1,
                    assigned_diff if accepted else 0.0,
                    share_diff if accepted else 0.0,
                    assigned_diff,
                    now if accepted else 0.0,
                    now,
                ),
            )
            if accepted:
                row = self._conn.execute(
                    "SELECT best_difficulty FROM pool_stats WHERE id = 1"
                ).fetchone()
                prev_best = float(row["best_difficulty"]) if row else 0.0
                if share_diff > prev_best:
                    self._conn.execute(
                        """
                        UPDATE pool_stats
                        SET accepted_shares = accepted_shares + 1,
                            total_diff_accepted = total_diff_accepted + ?,
                            best_difficulty = ?,
                            best_worker = ?
                        WHERE id = 1
                        """,
                        (assigned_diff, share_diff, worker),
                    )
                else:
                    self._conn.execute(
                        """
                        UPDATE pool_stats
                        SET accepted_shares = accepted_shares + 1,
                            total_diff_accepted = total_diff_accepted + ?
                        WHERE id = 1
                        """,
                        (assigned_diff,),
                    )
                self._conn.execute(
                    "INSERT INTO share_events (worker, difficulty, ts) VALUES (?, ?, ?)",
                    (worker, assigned_diff, now),
                )
                # Keep 1 hour of share events for rolling hashrate calculation.
                self._conn.execute(
                    "DELETE FROM share_events WHERE ts < ?",
                    (now - 3600.0,),
                )
            else:
                self._conn.execute(
                    "UPDATE pool_stats SET rejected_shares = rejected_shares + 1 WHERE id = 1"
                )

    def record_block(
        self,
        height: int,
        block_hash: str,
        worker: str,
        payout_address: str,
        reward_sats: int,
        status: str,
        error: str = "",
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO blocks (height, block_hash, worker, payout_address, reward_sats, status, error, found_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (height, block_hash, worker, payout_address, reward_sats, status, error, time.time()),
            )

    def prune_inactive_workers(
        self, max_idle_seconds: float = WORKER_IDLE_TIMEOUT_SECONDS
    ) -> int:
        """Delete workers with no accepted share (or seen time if none) within max_idle_seconds."""
        cutoff = time.time() - max_idle_seconds
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                DELETE FROM workers
                WHERE (CASE WHEN last_share_at > 0 THEN last_share_at ELSE last_seen_at END) < ?
                """,
                (cutoff,),
            )
            return cur.rowcount

    def get_snapshot(self) -> dict[str, Any]:
        now = time.time()
        idle_cutoff = now - WORKER_IDLE_TIMEOUT_SECONDS
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    DELETE FROM workers
                    WHERE (CASE WHEN last_share_at > 0 THEN last_share_at ELSE last_seen_at END) < ?
                    """,
                    (idle_cutoff,),
                )
            stats = dict(
                self._conn.execute("SELECT * FROM pool_stats WHERE id = 1").fetchone()
            )
            rows_5m = self._conn.execute(
                "SELECT worker, SUM(difficulty) AS diff_sum FROM share_events WHERE ts >= ? GROUP BY worker",
                (now - 300.0,),
            ).fetchall()
            rows_15m = self._conn.execute(
                "SELECT SUM(difficulty) AS diff_sum FROM share_events WHERE ts >= ?",
                (now - 900.0,),
            ).fetchone()
            rows_60m = self._conn.execute(
                "SELECT difficulty, ts FROM share_events WHERE ts >= ?",
                (now - 3600.0,),
            ).fetchall()
            worker_rows = self._conn.execute(
                "SELECT * FROM workers ORDER BY last_seen_at DESC LIMIT 100"
            ).fetchall()
            block_rows = self._conn.execute(
                "SELECT * FROM blocks ORDER BY found_at DESC LIMIT 50"
            ).fetchall()

        diff_by_worker_5m = {r["worker"]: float(r["diff_sum"] or 0.0) for r in rows_5m}
        pool_diff_5m = sum(diff_by_worker_5m.values())
        pool_diff_15m = float((rows_15m["diff_sum"] if rows_15m else 0.0) or 0.0)
        # Hashrate (H/s) = sum(difficulty) * 2^32 / window_seconds
        two32 = 4294967296.0
        pool_hashrate_5m = (pool_diff_5m * two32) / 300.0
        pool_hashrate_15m = (pool_diff_15m * two32) / 900.0

        workers = []
        for row in worker_rows:
            w = dict(row)
            w["hashrate_5m"] = (diff_by_worker_5m.get(w["name"], 0.0) * two32) / 300.0
            workers.append(w)

        # Build 20 x 3-minute buckets over the last hour for the dashboard chart.
        bucket_secs = 180.0
        bucket_count = 20
        window_start = now - (bucket_secs * bucket_count)
        buckets = [0.0] * bucket_count
        for ev in rows_60m:
            idx = int((float(ev["ts"]) - window_start) // bucket_secs)
            if 0 <= idx < bucket_count:
                buckets[idx] += float(ev["difficulty"] or 0.0)
        hashrate_series = [(b * two32) / bucket_secs for b in buckets]

        return {
            "stats": {
                **stats,
                "hashrate_5m": pool_hashrate_5m,
                "hashrate_15m": pool_hashrate_15m,
                "blocks_found": len(block_rows),
            },
            "hashrate_series": hashrate_series,
            "workers": workers,
            "blocks": [dict(b) for b in block_rows],
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()

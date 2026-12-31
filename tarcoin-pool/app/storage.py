"""Persistent configuration and batched SQLite WAL store for Tarcoin Mining Pool."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

SHARE_EVENT_RETENTION_SECONDS = 86400.0  # 24 hours
WORKER_IDLE_TIMEOUT_SECONDS = 900.0  # Remove workers with no share for 15 minutes
PRUNE_INTERVAL_SECONDS = 300.0


@dataclass
class PoolConfig:
    """User-configurable Tarcoin pool and upstream node RPC settings."""

    rpc_host: str = "wx256-min-tarcoin-node"
    rpc_port: int = 19332
    rpc_user: str = "tarcoindashboard"
    rpc_password: str = ""
    rpc_use_tls: bool = False
    payout_address: str = ""
    allow_worker_address: bool = True
    coinbase_tag: str = "/Wx256-MIN/"
    stratum_port: int = 3334
    start_difficulty: float = 1024.0
    min_difficulty: float = 1.0
    max_difficulty: float = 1_000_000_000.0
    vardiff_target_seconds: float = 15.0
    job_refresh_seconds: float = 30.0
    max_connections_per_ip: int = 64
    max_shares_per_minute: int = 240
    require_auth: bool = False
    pool_password: str = ""


class PoolStore:
    """Thread-safe configuration and batched SQLite WAL metrics persistence.

    High-frequency share updates are buffered in memory under lock and committed
    atomically in a single transaction via `flush_pending()`, minimizing SQLite
    fsync overhead on the Stratum hot path.
    """

    def __init__(self, data_dir: str = "/data") -> None:
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)
        self.config_path = os.path.join(self.data_dir, "config.json")
        self.db_path = os.path.join(self.data_dir, "pool.db")
        self._lock = threading.Lock()
        self.config = self._load_config()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

        # Pending in-memory share batch (protected by self._lock).
        self._pending_dirty = False
        self._pending_accepted = 0
        self._pending_rejected = 0
        self._pending_stale = 0
        self._pending_diff_accepted = 0.0
        self._pending_best_diff = 0.0
        self._pending_best_worker = ""
        self._pending_workers: dict[str, dict[str, Any]] = {}
        self._pending_share_events: list[tuple[str, float, float]] = []
        self._last_prune_at = 0.0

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
        fd, tmp = tempfile.mkstemp(prefix=".tarcoin-pool-conf-", dir=self.data_dir)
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
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA wal_autocheckpoint=1000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pool_stats (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    accepted_shares INTEGER NOT NULL DEFAULT 0,
                    rejected_shares INTEGER NOT NULL DEFAULT 0,
                    stale_shares INTEGER NOT NULL DEFAULT 0,
                    total_diff_accepted REAL NOT NULL DEFAULT 0,
                    best_difficulty REAL NOT NULL DEFAULT 0,
                    best_worker TEXT NOT NULL DEFAULT '',
                    started_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO pool_stats (id, started_at) VALUES (1, ?)",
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
                    stale_shares INTEGER NOT NULL DEFAULT 0,
                    total_diff_accepted REAL NOT NULL DEFAULT 0,
                    best_difficulty REAL NOT NULL DEFAULT 0,
                    last_difficulty REAL NOT NULL DEFAULT 0,
                    last_share_at REAL NOT NULL DEFAULT 0,
                    last_seen_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            # Safe schema upgrade if an older database lacked stale_shares.
            for table in ("pool_stats", "workers"):
                cols = {
                    row["name"]
                    for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if "stale_shares" not in cols:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN stale_shares INTEGER NOT NULL DEFAULT 0"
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
                    continue
                setattr(cfg, key, val)
            if updates.get("clear_pool_password"):
                cfg.pool_password = ""
            if updates.get("clear_rpc_password"):
                cfg.rpc_password = ""
            self._write_config_file(cfg)
            self.config = cfg
            return PoolConfig(**asdict(cfg))

    def pending_share_count(self) -> int:
        """Return total buffered (unflushed) share updates."""
        with self._lock:
            return self._pending_accepted + self._pending_rejected

    def record_share(
        self,
        worker: str,
        user_agent: str,
        payout_address: str,
        accepted: bool,
        assigned_diff: float,
        share_diff: float,
        stale: bool = False,
    ) -> None:
        """Buffer a share outcome in memory for batched commit by `flush_pending()`.

        Stale shares increment both `stale_shares` and `rejected_shares` so
        `efficiency_pct = accepted / max(accepted + rejected, 1) * 100` reflects
        effective pool acceptance accurately.
        """
        now = time.time()
        with self._lock:
            self._pending_dirty = True
            w = self._pending_workers.get(worker)
            if w is None:
                w = {
                    "user_agent": "",
                    "payout_address": payout_address,
                    "accepted_shares": 0,
                    "rejected_shares": 0,
                    "stale_shares": 0,
                    "total_diff_accepted": 0.0,
                    "best_difficulty": 0.0,
                    "last_difficulty": assigned_diff,
                    "last_share_at": 0.0,
                    "last_seen_at": now,
                }
                self._pending_workers[worker] = w

            if user_agent:
                w["user_agent"] = user_agent
            w["payout_address"] = payout_address
            w["last_difficulty"] = assigned_diff
            w["last_seen_at"] = now

            if accepted:
                self._pending_accepted += 1
                self._pending_diff_accepted += assigned_diff
                if share_diff > self._pending_best_diff:
                    self._pending_best_diff = share_diff
                    self._pending_best_worker = worker
                w["accepted_shares"] += 1
                w["total_diff_accepted"] += assigned_diff
                if share_diff > w["best_difficulty"]:
                    w["best_difficulty"] = share_diff
                w["last_share_at"] = now
                self._pending_share_events.append((worker, assigned_diff, now))
            else:
                self._pending_rejected += 1
                w["rejected_shares"] += 1
                if stale:
                    self._pending_stale += 1
                    w["stale_shares"] += 1

    def _flush_pending_locked(self, force_prune: bool = False) -> int:
        now = time.time()
        should_prune = force_prune or (now - self._last_prune_at >= PRUNE_INTERVAL_SECONDS)
        if not self._pending_dirty and not should_prune:
            return 0

        flushed = self._pending_accepted + self._pending_rejected
        with self._conn:
            if self._pending_dirty:
                for worker, w in self._pending_workers.items():
                    self._conn.execute(
                        """
                        INSERT INTO workers (
                            name, user_agent, payout_address,
                            accepted_shares, rejected_shares, stale_shares,
                            total_diff_accepted, best_difficulty,
                            last_difficulty, last_share_at, last_seen_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(name) DO UPDATE SET
                            user_agent = CASE WHEN excluded.user_agent != '' THEN excluded.user_agent ELSE workers.user_agent END,
                            payout_address = excluded.payout_address,
                            accepted_shares = workers.accepted_shares + excluded.accepted_shares,
                            rejected_shares = workers.rejected_shares + excluded.rejected_shares,
                            stale_shares = workers.stale_shares + excluded.stale_shares,
                            total_diff_accepted = workers.total_diff_accepted + excluded.total_diff_accepted,
                            best_difficulty = MAX(workers.best_difficulty, excluded.best_difficulty),
                            last_difficulty = excluded.last_difficulty,
                            last_share_at = CASE WHEN excluded.last_share_at > 0 THEN excluded.last_share_at ELSE workers.last_share_at END,
                            last_seen_at = MAX(workers.last_seen_at, excluded.last_seen_at)
                        """,
                        (
                            worker,
                            w["user_agent"],
                            w["payout_address"],
                            w["accepted_shares"],
                            w["rejected_shares"],
                            w["stale_shares"],
                            w["total_diff_accepted"],
                            w["best_difficulty"],
                            w["last_difficulty"],
                            w["last_share_at"],
                            w["last_seen_at"],
                        ),
                    )

                row = self._conn.execute(
                    "SELECT best_difficulty FROM pool_stats WHERE id = 1"
                ).fetchone()
                prev_best = float(row["best_difficulty"]) if row else 0.0
                if self._pending_best_diff > prev_best:
                    self._conn.execute(
                        """
                        UPDATE pool_stats
                        SET accepted_shares = accepted_shares + ?,
                            rejected_shares = rejected_shares + ?,
                            stale_shares = stale_shares + ?,
                            total_diff_accepted = total_diff_accepted + ?,
                            best_difficulty = ?,
                            best_worker = ?
                        WHERE id = 1
                        """,
                        (
                            self._pending_accepted,
                            self._pending_rejected,
                            self._pending_stale,
                            self._pending_diff_accepted,
                            self._pending_best_diff,
                            self._pending_best_worker,
                        ),
                    )
                else:
                    self._conn.execute(
                        """
                        UPDATE pool_stats
                        SET accepted_shares = accepted_shares + ?,
                            rejected_shares = rejected_shares + ?,
                            stale_shares = stale_shares + ?,
                            total_diff_accepted = total_diff_accepted + ?
                        WHERE id = 1
                        """,
                        (
                            self._pending_accepted,
                            self._pending_rejected,
                            self._pending_stale,
                            self._pending_diff_accepted,
                        ),
                    )

                if self._pending_share_events:
                    self._conn.executemany(
                        "INSERT INTO share_events (worker, difficulty, ts) VALUES (?, ?, ?)",
                        self._pending_share_events,
                    )

            if should_prune:
                self._conn.execute(
                    "DELETE FROM share_events WHERE ts < ?",
                    (now - SHARE_EVENT_RETENTION_SECONDS,),
                )
                self._last_prune_at = now

        self._pending_dirty = False
        self._pending_accepted = 0
        self._pending_rejected = 0
        self._pending_stale = 0
        self._pending_diff_accepted = 0.0
        self._pending_best_diff = 0.0
        self._pending_best_worker = ""
        self._pending_workers.clear()
        self._pending_share_events.clear()
        return flushed

    def flush_pending(self, force_prune: bool = False) -> int:
        """Atomically flush all buffered share updates into SQLite in a single transaction."""
        with self._lock:
            return self._flush_pending_locked(force_prune=force_prune)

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
        """Flush any pending shares and record a discovered block immediately."""
        with self._lock:
            self._flush_pending_locked()
            with self._conn:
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
        """Flush pending shares and delete workers idle longer than max_idle_seconds."""
        cutoff = time.time() - max_idle_seconds
        with self._lock:
            if self._pending_dirty:
                self._flush_pending_locked()
            with self._conn:
                cur = self._conn.execute(
                    """
                    DELETE FROM workers
                    WHERE (CASE WHEN last_share_at > 0 THEN last_share_at ELSE last_seen_at END) < ?
                    """,
                    (cutoff,),
                )
                return cur.rowcount

    def get_snapshot(self, flush: bool = True) -> dict[str, Any]:
        now = time.time()
        idle_cutoff = now - WORKER_IDLE_TIMEOUT_SECONDS
        with self._lock:
            if flush and self._pending_dirty:
                self._flush_pending_locked()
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

        accepted = int(stats.get("accepted_shares", 0))
        rejected = int(stats.get("rejected_shares", 0))
        efficiency_pct = (accepted / max(accepted + rejected, 1)) * 100.0

        return {
            "stats": {
                **stats,
                "stale_shares": int(stats.get("stale_shares", 0)),
                "hashrate_5m": pool_hashrate_5m,
                "hashrate_15m": pool_hashrate_15m,
                "blocks_found": len(block_rows),
                "efficiency_pct": round(efficiency_pct, 2),
            },
            "hashrate_series": hashrate_series,
            "workers": workers,
            "blocks": [dict(b) for b in block_rows],
        }

    def close(self) -> None:
        with self._lock:
            with_flush_err: Exception | None = None
            try:
                self._flush_pending_locked()
            except Exception as exc:
                with_flush_err = exc
            self._conn.close()
            if with_flush_err is not None:
                raise with_flush_err

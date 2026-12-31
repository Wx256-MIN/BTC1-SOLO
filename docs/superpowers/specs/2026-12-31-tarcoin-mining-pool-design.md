# Tarcoin Mining Pool (`wx256-min-tarcoin-pool`) — Design

- **Date:** 2026-12-31
- **Status:** Approved (user confirmed solo/private pool, Option 1)
- **App ID:** `wx256-min-tarcoin-pool` · **Version:** `0.1.0`
- **Ports:** Web Dashboard `21004` · Stratum V1 `3334/tcp` · Default upstream RPC `wx256-min-tarcoin-node:19332`

## Intent & Goals
Provide a non-custodial, solo/private Stratum V1 mining pool for **Tarcoin (TAR) v2.0.0** on UmbrelOS that pairs directly with `wx256-min-tarcoin-node` with zero extra infrastructure (no Redis, no duplicate blockchain download) and minimal disk/CPU overhead.

## Non-Goals / Anti-Goals
- No shared PPLNS/PROP balances, accounts, or hot-wallet payout daemon.
- No bundled `tarcoind` container.
- No unverified consensus guesses — exact Tarcoin v2.0.0 address/network parameters only.

## Tarcoin v2.0.0 Parameters (Verified from `Tarcoin/tarcoin`)
- Bech32/Bech32m HRP: `tar` (mainnet), `ttar` (testnet/signet), `tarrt` (regtest).
- Base58Check versions: P2PKH `65` (`0x41`, `T...`), P2SH `127` (`0x7F`, `t...`); testnet `111`/`196`.
- `nPowTargetSpacing`: `600s` · `nSubsidyHalvingInterval`: `400000` · `BIP34Height`: `380` · `SegwitHeight`: `380`.

## Approaches Considered
1. **Upgraded Python `asyncio` Stratum V1 engine (Chosen)** — builds on the repo's tested `pool/` architecture with GBT long-polling, batched SQLite WAL writes, TCP_NODELAY, rate limiting, `mining.suggest_difficulty`, and Tarcoin Gold UI. Zero Redis, tiny container, fast unit tests.
2. **Go native Stratum V1 binary** — lower CPU at 10k+ miners, but introduces a separate toolchain in a Python-first repo.
3. **Upstream `Tarcoin/tarcoin/mining_pool`** — requires Redis, older Express/Helmet v3 dependencies, heavier memory footprint, no Umbrel-native UI.

## Architecture & Key Optimizations
- `tarcoin-pool/app/tarcoin_addr.py`: Tarcoin Bech32/Bech32m (`tar`/`ttar`/`tarrt`) & Base58Check (`65`/`127`/`111`/`196`) decoder/encoder, BIP-34 height, SegWit commitment, merkle branches, difficulty/target helpers.
- `tarcoin-pool/app/rpc.py`: Persistent HTTP/HTTPS keep-alive JSON-RPC client with `longpollid` support, clean reconnection, and exponential backoff with jitter.
- `tarcoin-pool/app/storage.py`: Thread-safe `PoolStore` with SQLite WAL (`synchronous=NORMAL`, `busy_timeout=5000`, `wal_autocheckpoint=1000`), **batched share flushing** (every 1s or immediately on block found/shutdown), and automatic 24h `share_events` pruning.
- `tarcoin-pool/app/stratum.py`: `asyncio` Stratum V1 server (`TCP_NODELAY`, `SO_KEEPALIVE`, 16 KiB line cap, per-IP connection cap, sliding-window rate limit, `mining.suggest_difficulty`, BIP-320 version rolling `1fffe000`, smooth EMA VarDiff, GBT `longpollid` instant job push with polling fallback, 6-job grace window, stale/duplicate/efficiency tracking, coinbase/merkle caching).
- `tarcoin-pool/app/web.py`: REST API + static UI server (`21004`), exposing `/`, `/favicon.svg`, `/api/health`, `/api/status`, `/api/rpc/test`, `/api/settings` with strict Tarcoin address validation.
- `tarcoin-pool/app/static/index.html`: Cohesive Wx256 MIN Suite Tarcoin Gold (`#EAB308`) frosted-glass dashboard with `Overview` (KPIs including Efficiency % & Long-Poll badge, 60m interactive SVG chart, Stratum endpoint, Workers table using `fmtWorkerName()`), `Blocks`, and `Configuration`.
- `tarcoin-pool/tests/test_tarcoin_pool.py`: Comprehensive unit, rate-limit, batched-flush, long-poll, and end-to-end Stratum share/block submission tests.
- `wx256-min-tarcoin-pool/`: Umbrel manifest (`port: 21004`), `docker-compose.yml` (`3334:3334/tcp`, `512M` cap), `icon.svg`, `icon.png`, `gallery/1.png`, `gallery/2.png`.
- `.github/workflows/publish-tarcoin-pool.yml`: Test gate + multi-arch (`linux/amd64`, `linux/arm64`) GHCR publish.

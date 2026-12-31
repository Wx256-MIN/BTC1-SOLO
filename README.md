# Wx256 MIN Apps for UmbrelOS

Community App Store (`Wx256 MIN`) providing five apps on UmbrelOS 1.7.4:

1. **Bitcoin Purity Node** (`wx256-min-btc1-solo`) — Independent Bitcoin Purity full-node app (`v1.2.1` upstream) with live dashboard and configurable pruning.
2. **Bitcoin Purity Mining Pool** (`wx256-min-btc1-pool`) — Self-hosted Stratum V1 solo & private mining pool that connects to your node via RPC (no duplicate blockchain download).
3. **Bitcoin Core Lite** (`wx256-min-btc-lite`) — Bitcoin Core (`v32.1`) node tuned for pruning (`2 GB` default, down to `550 MiB`), low-end RAM/CPU devices (`768M` container cap, `dbcache=96`, `par=1`), and zero home-network impact (`listen=0`, `maxconnections=5`, `maxuploadtarget=50`, `natpmp=0`, `onlynet=ipv4`).
4. **Tarcoin Node** (`wx256-min-tarcoin-node`) — Independent Tarcoin (`v2.0.0`) SHA256d full node with live dashboard, configurable pruning or full archival storage, optional `txindex=1`, and internal JSON-RPC access (`19333` P2P / `19332` RPC).
5. **Tarcoin Mining Pool** (`wx256-min-tarcoin-pool`) — Optimized solo & private Tarcoin Stratum V1 mining pool connecting directly to your Tarcoin Node via RPC (no duplicate blockchain download, zero Redis).

## Community App Store
Add `https://github.com/Wx256-MIN/Wx256-MIN-Community-App-Store` under **App Store → ⋯ → Community App Stores**, then open **Wx256 MIN**.

## What Bitcoin Purity Node runs
- Bitcoin Purity upstream v1.2.1.
- Full or pruned node with persistent blockchain data.
- Local dashboard for chain, block height, sync progress, peer count and Mining Pool RPC credentials.
- RPC stays on Umbrel's internal Docker network (`umbrel_main_network`); it is not exposed on the host LAN.
- AMD64 and ARM64 images (`ghcr.io/wx256-min/btc1-solo`).

## What Bitcoin Purity Mining Pool runs
- Self-hosted Stratum V1 server on TCP port `3333` with BIP-320 version rolling (`1fffe000`) and VarDiff.
- Connects to **Bitcoin Purity Node** (`wx256-min-btc1-node:8332`) or any LAN Bitcoin Purity node over JSON-RPC.
- Supports a default pool payout address (`bc1...`, `1...`, `3...`) as well as optional per-worker addresses (`<address>.worker`).
- Live dashboard on port `21001` showing pool hashrate, active workers, accepted/rejected shares, best difficulty and found blocks.
- AMD64 and ARM64 images (`ghcr.io/wx256-min/btc1-pool`).

## What Bitcoin Core Lite runs
- Official Bitcoin Core v32.1 (`bitcoind` + `bitcoin-cli`) verified by SHA-256 checksum during Docker build.
- Default `prune=2048` (2 GB), `dbcache=96`, `maxmempool=32`, `par=1`, `disablewallet=1`, and `768M` node memory limit.
- Strict network isolation: `listen=0` (outbound-only), `onlynet=ipv4`, `natpmp=0`, `discover=0`, `listenonion=0`, `maxconnections=5`, `maxuploadtarget=50` MiB/day, plus an optional `blocksonly=1` toggle in the dashboard (port `21002`).
- AMD64 and ARM64 images (`ghcr.io/wx256-min/btc-lite`).

## What Tarcoin Node runs
- Built from upstream `Tarcoin/tarcoin` (`v2.0.0`, `blockchain_core/tarcoin-core`) with `tarcoind`, `tarcoin-cli`, and `tarcoin-tx`.
- Defaults to outbound-only P2P (`listen=0`, `natpmp=0`, `onlynet=ipv4`, `maxconnections=8`, `maxuploadtarget=200`), `dbcache=256`, `maxmempool=128`, `disablewallet=1`, and `1536M` node memory limit.
- Live dashboard on port `21003` with sync progress, difficulty, RX/TX traffic, full archival or pruned storage (`550 MiB`–`50 GB`), optional `txindex=1` (full mode only), and private RPC credentials (`wx256-min-tarcoin-node:19332`).
- AMD64 and ARM64 images (`ghcr.io/wx256-min/tarcoin-node`).

## What Tarcoin Mining Pool runs
- Optimized Stratum V1 server on TCP port `3334` with GBT long-polling, VarDiff, and BIP-320 version rolling (`1fffe000`).
- Connects to **Tarcoin Node** (`wx256-min-tarcoin-node:19332`) or any LAN Tarcoin node over JSON-RPC.
- Non-custodial payouts supporting `tar1...` and `T...` addresses (default pool address or per-worker `<address>.worker`).
- Lightweight storage using batched SQLite WAL writes with zero Redis dependency (`512M` container cap).
- Live dashboard on port `21004` showing pool hashrate, active workers, efficiency, best share difficulty, and solved blocks.
- AMD64 and ARM64 images (`ghcr.io/wx256-min/tarcoin-pool`).

## Quick setup
1. Install and sync **Bitcoin Purity Node**.
2. Open **Bitcoin Purity Node** → **Mining Pool RPC Connection** → **Show RPC credentials**.
3. Install **Bitcoin Purity Mining Pool**, paste the RPC password and your Bitcoin Purity payout address, click **Test RPC connection**, then **Save settings**.
4. Point your ASICs (Bitaxe, NerdAxe, Antminer, Whatsminer) to `stratum+tcp://<umbrel-ip>:3333`.

Bitcoin Purity is a separate network from Bitcoin Core BTC mainnet. Confirm the displayed chain and your payout address before mining.

## Build speed
GitHub Actions uses BuildKit GitHub Actions cache (`cache-from/cache-to: type=gha`) to reuse compiled layers across builds. The first build for each architecture still has to compile Bitcoin Purity; later builds should be faster when the build inputs remain unchanged.

## Data
The app stores chain data in its persistent Umbrel app-data directory. Do not uninstall or delete app data if you want to preserve synchronization progress.

## Status
Experimental until a clean multi-architecture build, Umbrel install, RPC health check and full chain sync have been verified.

Upstream: https://github.com/saltduck/bitcoinpurity

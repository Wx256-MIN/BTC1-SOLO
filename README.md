# Bitcoin Purity Node for UmbrelOS

A node-only Bitcoin Purity full-node app for UmbrelOS 1.7.4. Mining, Stratum, DATUM, wallet and payout features are intentionally excluded from this phase.

## Community App Store
Add `https://github.com/Wx256-MIN/BTC1-SOLO` under **App Store → ⋯ → Community App Stores**, then open **Wx256 MIN**.

## What it runs
- Bitcoin Purity upstream v1.2.1.
- Full, unpruned node with persistent blockchain data.
- Local dashboard for chain, block height, sync progress and peer count.
- RPC stays on the internal Docker network; only the dashboard is exposed through Umbrel.
- AMD64 and ARM64 images.

Bitcoin Purity is a separate network from Bitcoin Core BTC mainnet. This app does not create a wallet or manage private keys. Confirm the displayed chain before relying on the node.

## Build speed
GitHub Actions uses BuildKit GitHub Actions cache (`cache-from/cache-to: type=gha`) to reuse compiled layers across builds. The first build for each architecture still has to compile Bitcoin Purity; later builds should be faster when the build inputs remain unchanged.

## Data
The app stores chain data in its persistent Umbrel app-data directory. Do not uninstall or delete app data if you want to preserve synchronization progress.

## Status
Experimental until a clean multi-architecture build, Umbrel install, RPC health check and full chain sync have been verified.

Upstream: https://github.com/saltduck/bitcoinpurity

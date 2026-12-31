# Bitcoin Purity Node — UmbrelOS

A node-only Bitcoin Purity full-node app. DATUM, Stratum, mining pools, wallet and payout functions are deliberately excluded.

## Install
Add `https://github.com/Wx256-MIN/Wx256-MIN-Community-App-Store` in Umbrel → App Store → Community App Stores, then open Wx256 MIN and install **Bitcoin Purity Node**.

## Pruning and storage
Open the dashboard's **Storage & pruning** section and choose:
- Full node: retain the complete blockchain.
- Pruned 2 GB, 5 GB, 10 GB or 50 GB: retain a limited recent block history and delete older block files as pruning proceeds.

The configured target is written to `bitcoin.conf`. Restart the app from Umbrel to apply it. Select pruning before initial synchronization whenever possible. Pruning is not a way to instantly shrink an already downloaded full blockchain; changing modes later can require reindexing or downloading the chain again. A pruned node cannot provide old block data to peers or applications that need historical blocks.

## Dashboard
Displays node health, chain, block and header heights, sync progress, peer count, best block, disk usage and software version. RPC remains internal to the app network.

## Build
The workflow builds AMD64 and ARM64 on native GitHub-hosted runners rather than emulating ARM64 on AMD64. Each architecture has its own BuildKit cache; branch builds are concurrency-limited so obsolete builds are cancelled. The first clean build still compiles upstream Bitcoin Purity and can take time.

## Data safety
Blockchain and config are stored persistently under the Umbrel app-data directory. Do not delete app data during upgrades. This is an experimental integration until clean installation, sync, pruning and restart behavior are verified.

Upstream: https://github.com/saltduck/bitcoinpurity

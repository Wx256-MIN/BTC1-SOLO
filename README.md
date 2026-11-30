# BTC1-SOLO — Bitcoin Purity for UmbrelOS 1.7.4

A self-hosted Bitcoin Purity node with its native embedded DATUM Stratum V1 solo-mining service and a local dashboard.

**Release status: integration scaffold, not production verified.** Multi-architecture Docker builds, Umbrel installation, upstream functional tests and real ASIC acceptance tests are still required.

## Install through the community app store

Add this repository in UmbrelOS under **App Store → ⋯ → Community App Stores**:

`https://github.com/Wx256-MIN/BTC1-SOLO`

The store ID is `wx256-min`; the app package is `wx256-min-btc1-solo` in the matching top-level folder. After adding the store, open **Wx256 MIN** to browse its app listing. This listing fix does not mean the image is ready to install: the multi-architecture image and runtime tests are still pending.

## Architecture
- Bitcoin Purity upstream release: v1.2.1 (pinned in Dockerfile).
- Native embedded DATUM solo mode; Stratum V1 on TCP 23334.
- Full unpruned chain data persisted in the Umbrel app data directory.
- Dashboard reads node/DATUM status RPC from an internal Docker network.
- AMD64 + ARM64 image publication workflow.

BTC1/Purity is a separate chain from Bitcoin Core BTC mainnet. Verify the chain and payout address. BTC1's SV2 gateway is a separate mode and must not be enabled together with DATUM solo.

## Configure before first start
Create `config/btc1.env` in the app's persistent data directory:
```sh
BTC1_ADDRESS=YOUR_VALID_BITCOIN_PURITY_ADDRESS
DATUM_PASSWORD=YOUR_LONG_RANDOM_PASSWORD
DATUM_PORT=23334
```
Protect the file with mode 600. Do not commit secrets.

## Miner
- Pool: `stratum+tcp://UMBREL_LAN_IP:23334`
- Username: `miner.<worker>`
- Password: configured DATUM_PASSWORD

Stratum V1 is plaintext. Keep it on a trusted LAN/VPN; do not expose it publicly.

## Build and test
See [docs/INSTALL.md](docs/INSTALL.md), [docs/SECURITY.md](docs/SECURITY.md), and [docs/TESTING.md](docs/TESTING.md). The GitHub Actions workflow publishes multi-arch GHCR images on version tags. Do not install until builds and tests pass.

Upstream: https://github.com/saltduck/bitcoinpurity

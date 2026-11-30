# Installation and first run

## Status warning
This is an experimental integration. The container image build does not prove upstream DATUM behavior, a clean Umbrel installation, chain synchronization or ASIC share acceptance. Verify all of those before production use.

## First-run setup
1. Add the Wx256 MIN community app store and install BTC1 Solo.
2. Open BTC1 Solo in Umbrel. The dashboard displays a first-time setup form if no node configuration exists.
3. Enter a public Bitcoin Purity mainnet payout address and a unique DATUM password (16–128 characters; letters, numbers, dot, underscore or hyphen).
4. Submit once. The dashboard writes the config into the app's persistent config directory with restrictive permissions. The node container waits for this file and then generates `bitcoin.conf`.
5. Keep the dashboard open and allow the node to start and synchronize. Do not delete app data during setup or upgrades.

The setup endpoint refuses to overwrite an existing `btc1.env` or `bitcoin.conf`. Back up the app config and blockchain data before any manual recovery. The password is not returned by the status API. The dashboard is intended to be accessed through Umbrel's authenticated app proxy.

## Prerequisites
- UmbrelOS 1.7.4.
- Several hundred GB or more of free persistent storage; this app uses an unpruned full node configuration.
- A valid Bitcoin Purity mainnet payout address.
- A unique DATUM password.
- ASIC connected on a trusted LAN.

## Miner
Pool: `stratum+tcp://UMBREL_LAN_IP:23334`
Worker: `miner.nano3s` (or another `miner.<worker>` label)
Password: the DATUM password entered during setup.

Stratum V1 is plaintext. Restrict access to a trusted LAN or VPN. Do not forward port 23334 from your router to the public internet.

## Verify
Confirm the dashboard reports the intended Purity chain, completes initial block download, reports DATUM running and requires authentication. Then connect one miner and confirm accepted shares before adding more devices.

## Rollback
Stop the app before changing or removing it. Back up the app data directory (blockchain and config) before upgrades. Do not point Bitcoin Core or another fork at this data directory.

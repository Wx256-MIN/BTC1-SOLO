# Installation and first run

## Status warning
This repository is an initial integration scaffold. It is not yet a verified Umbrel release. Do not install it on a production node until the multi-architecture build, upstream DATUM functional tests, clean Umbrel installation and real ASIC test have passed.

## Prerequisites
- UmbrelOS 1.7.4.
- Several hundred GB or more of free persistent storage; this app uses an unpruned full node configuration.
- A valid Bitcoin Purity mainnet payout address.
- A unique strong DATUM password.
- ASIC connected on a trusted LAN.

## Configure secrets
After installing the app once (or creating its app data directory), create `config/btc1.env` in the app's persistent data directory with:

```sh
BTC1_ADDRESS=YOUR_VALID_BITCOIN_PURITY_ADDRESS
DATUM_PASSWORD=YOUR_LONG_RANDOM_PASSWORD
DATUM_PORT=23334
```

Set file permissions to 600. Do not commit this file. The node startup script refuses to start if it is missing. Verify the exact Umbrel app-data path for your installation before editing it.

## Miner
Pool: `stratum+tcp://UMBREL_LAN_IP:23334`
Worker: `miner.nano3s` (or another `miner.<worker>` label)
Password: the DATUM_PASSWORD above.

Stratum V1 is plaintext. Restrict access to a trusted LAN or VPN. Do not forward port 23334 from your router to the public internet.

## Verify inside the node container
```sh
bitcoin-cli -conf=/config/bitcoin.conf -datadir=/data getblockchaininfo
bitcoin-cli -conf=/config/bitcoin.conf -datadir=/data getdatuminfo
```
Check the returned chain is the intended Purity mainnet, the node eventually completes initial block download, DATUM is running and authentication is required.

## Rollback
Stop the app before changing or removing it. Back up the app data directory (blockchain and config) before upgrades. Do not point Bitcoin Core or another fork at this data directory.

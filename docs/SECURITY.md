# Security notes

- RPC port 8332 is not published to the host; only the private Compose network should reach it.
- Stratum V1 TCP 23334 is published for ASIC access. It is plaintext; use a trusted LAN/VPN and firewall restrictions.
- DATUM authentication is enabled with a user-specific password.
- DATUM UPnP is not enabled.
- The dashboard reads only node status RPC methods and does not expose a general RPC proxy.
- The dashboard mounts config read-only. The config contains RPC and DATUM secrets; protect it with restrictive filesystem permissions.
- Wallet support is disabled in this build. Create and back up the payout address in a separate secure Bitcoin Purity wallet.
- Do not enable BTC1's SV2 gateway together with DATUM solo mode; they are distinct operating modes.
- Bitcoin Purity is not Bitcoin Core mainnet. Verify network identity and address before mining.
- Bitcoin Purity's documentation describes transaction replay considerations. Do not assume BTC and BTC1/Purity transactions or balances are interchangeable.

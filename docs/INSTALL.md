# Bitcoin Purity Node — install and verify

1. Add the Wx256 MIN community app store in Umbrel.
2. Install **Bitcoin Purity Node**.
3. Open the dashboard. It should report node connection, chain name, block height, sync progress and peer count.
4. Leave the app running until initial synchronization completes.

## Storage
This is an unpruned full node. Ensure ample free disk space before installing. Blockchain data is stored in the app's persistent `data` directory; configuration is stored separately in `config`. Do not delete either directory when updating.

## Network and security
RPC port 8332 is only reachable on the app's private Docker network and is not published to the LAN. The app exposes its dashboard through Umbrel's authenticated proxy. P2P port 8333 is not published in this initial node-only build; peer connectivity uses the node's internal outbound networking.

## Verify
- Dashboard API `/api/status` returns `ok: true`.
- `chain` identifies the intended Bitcoin Purity network.
- `blocks` and `headers` increase during initial synchronization.
- `verificationprogress` approaches 1.0 and `initialblockdownload` becomes false.
- The container health check succeeds using `getblockchaininfo`.

## Scope
Mining, Stratum, DATUM, wallet, payout and pool configuration are intentionally absent. They will be considered only after node installation, synchronization and restart persistence have been verified.

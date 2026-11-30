# Required validation before release

## Static checks
```sh
docker compose -f umbrel/docker-compose.yml config
python3 -m py_compile docker/dashboard.py
sh -n docker/start-node docker/start-dashboard docker/node-health
```

## Multi-architecture build
```sh
docker buildx build --platform linux/amd64,linux/arm64 -t btc1-solo:test .
```
For multi-platform publication use the GitHub Actions workflow and inspect the resulting GHCR manifest.

## Upstream DATUM functional tests
Build the pinned BTC1 source with its test targets enabled in a dedicated CI job and run the upstream functional DATUM test (including `test/functional/feature_datum.py`) against regtest. The production image omits test binaries to reduce image size.

## Required cases
- DATUM disabled means no Stratum listener.
- DATUM enabled starts the Stratum V1 listener.
- Correct auth succeeds; incorrect auth fails.
- Stratum subscribe, authorize, share submit and block-candidate path.
- Invalid payout address/config is rejected.
- `getdatuminfo` reports state without exposing credentials or remote worker identity.
- Node restarts cleanly and blockchain data persists.
- Dashboard handles node startup/unavailable state.
- RPC is not exposed on host; only intended Stratum port is.
- Test both AMD64 and ARM64.
- Clean install on UmbrelOS 1.7.4 and real Stratum V1 ASIC test.

Record commit, image digest, architecture, BTC1 release, chain name, sync status, miner model, accepted/rejected shares and relevant redacted logs. Do not label the app production-ready until all checks pass.

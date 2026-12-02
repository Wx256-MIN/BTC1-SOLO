# syntax=docker/dockerfile:1.7
# Initial multi-arch build scaffold. Pin/verify the upstream release before production use.
FROM debian:bookworm-slim AS build
ARG BTC1_VERSION=v1.2.1
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git cmake build-essential pkgconf python3 libevent-dev zlib1g-dev libboost-dev libcurl4-openssl-dev libjansson-dev libsodium-dev libsqlite3-dev libzmq3-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git clone --depth 1 --branch "${BTC1_VERSION}" https://github.com/saltduck/bitcoinpurity.git .
RUN cmake -S . -B build -DBUILD_DATUM=ON -DBUILD_SV2=OFF -DBUILD_DAEMON=ON -DBUILD_CLI=ON -DBUILD_GUI=OFF -DBUILD_TESTS=OFF -DENABLE_WALLET=OFF -DWITH_SQLITE=OFF -DWITH_BDB=OFF -DWITH_ZMQ=ON -DWITH_MINIUPNPC=OFF
RUN cmake --build build --parallel 2 && cmake --install build --prefix /opt/btc1
FROM debian:bookworm-slim AS runtime
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libevent-2.1-7 zlib1g libboost-filesystem1.74.0 libboost-system1.74.0 libcurl4 libjansson4 libsodium23 libzmq5 python3 util-linux && rm -rf /var/lib/apt/lists/* && useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin btc1
COPY --from=build /opt/btc1/bin/ /usr/local/bin/
COPY docker/ /usr/local/share/btc1/
RUN install -m 0755 /usr/local/share/btc1/start-node /usr/local/bin/start-node && install -m 0755 /usr/local/share/btc1/start-dashboard /usr/local/bin/start-dashboard && install -m 0755 /usr/local/share/btc1/node-health /usr/local/bin/node-health && install -m 0644 /usr/local/share/btc1/dashboard.py /opt/dashboard.py && install -m 0644 /usr/local/share/btc1/index.html /opt/index.html && mkdir -p /data /config && chown -R btc1:btc1 /data /config
EXPOSE 8333 8332 23334 21000
USER btc1

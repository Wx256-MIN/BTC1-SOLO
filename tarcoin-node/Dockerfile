# syntax=docker/dockerfile:1
FROM ubuntu:22.04 AS builder

ENV DEBIAN_FRONTEND=noninteractive
ARG TARCOIN_REF=v2.0.0

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    build-essential \
    cmake \
    libtool \
    autotools-dev \
    automake \
    pkg-config \
    libssl-dev \
    libevent-dev \
    bsdmainutils \
    libboost-system-dev \
    libboost-filesystem-dev \
    libboost-chrono-dev \
    libboost-program-options-dev \
    libboost-test-dev \
    libboost-thread-dev \
    libminiupnpc-dev \
    libzmq3-dev \
    libsqlite3-dev \
    libdb-dev \
    libdb++-dev \
    python3 \
    git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN git clone --depth 1 --branch "${TARCOIN_REF}" https://github.com/Tarcoin/tarcoin.git /src/tarcoin

WORKDIR /src/tarcoin/blockchain_core/tarcoin-core
RUN touch contrib/filter-lcov.py || true && \
    rm -rf build && \
    cmake -B build \
      -DBUILD_GUI=OFF \
      -DBUILD_WALLET=OFF \
      -DENABLE_IPC=OFF \
      -DBUILD_TESTS=OFF \
      -DBUILD_TX=ON && \
    cmake --build build -j"$(nproc)" && \
    strip build/bin/tarcoind build/bin/tarcoin-cli build/bin/tarcoin-tx

FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libssl3 \
    libevent-2.1-7 \
    libevent-pthreads-2.1-7 \
    libevent-extra-2.1-7 \
    libboost-system1.74.0 \
    libboost-filesystem1.74.0 \
    libboost-chrono1.74.0 \
    libboost-program-options1.74.0 \
    libboost-thread1.74.0 \
    libminiupnpc17 \
    libzmq5 \
    libsqlite3-0 \
    libdb5.3++ \
    python3 \
    util-linux \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 10001 -r tarcoin && useradd -u 10001 -r -m -g tarcoin tarcoin

COPY --from=builder /src/tarcoin/blockchain_core/tarcoin-core/build/bin/tarcoind /usr/local/bin/
COPY --from=builder /src/tarcoin/blockchain_core/tarcoin-core/build/bin/tarcoin-cli /usr/local/bin/
COPY --from=builder /src/tarcoin/blockchain_core/tarcoin-core/build/bin/tarcoin-tx /usr/local/bin/

COPY tarcoin-node/start-node /usr/local/bin/start-node
COPY tarcoin-node/start-dashboard /usr/local/bin/start-dashboard
COPY tarcoin-node/node-health /usr/local/bin/node-health
COPY tarcoin-node/dashboard.py /opt/dashboard.py
COPY tarcoin-node/index.html /opt/index.html

RUN chmod +x /usr/local/bin/start-node /usr/local/bin/start-dashboard /usr/local/bin/node-health && \
    mkdir -p /data /config && \
    chown 10001:10001 /data /config

EXPOSE 19333 19332 21003
CMD ["/usr/local/bin/start-node"]

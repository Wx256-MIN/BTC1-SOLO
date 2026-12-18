# syntax=docker/dockerfile:1.7
FROM debian:bookworm-slim
ARG BTC_VERSION=32.1
ARG TARGETARCH
ENV DEBIAN_FRONTEND=noninteractive
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl python3 util-linux; \
    case "${TARGETARCH}" in \
      amd64) ARCH="x86_64-linux-gnu"; SHA256="61545c17c3120fb7412f896d248b11993af04ec8817aad3649c55b2afb044963" ;; \
      arm64) ARCH="aarch64-linux-gnu"; SHA256="7ed37c7373eb6aa3e3f72842596a1afeba1b223717033cade9842b25773e1922" ;; \
      *) echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    TARBALL="bitcoin-${BTC_VERSION}-${ARCH}.tar.gz"; \
    curl -fsSL "https://bitcoincore.org/bin/bitcoin-core-${BTC_VERSION}/${TARBALL}" -o "/tmp/${TARBALL}"; \
    echo "${SHA256}  /tmp/${TARBALL}" | sha256sum -c -; \
    tar -xzf "/tmp/${TARBALL}" -C /usr/local/bin --strip-components=2 "bitcoin-${BTC_VERSION}/bin/bitcoind" "bitcoin-${BTC_VERSION}/bin/bitcoin-cli"; \
    rm -f "/tmp/${TARBALL}"; \
    apt-get purge -y --auto-remove curl; \
    rm -rf /var/lib/apt/lists/*; \
    /usr/local/bin/bitcoind --version; \
    useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin btclite
COPY btc-lite/ /usr/local/share/btc-lite/
RUN install -m 0755 /usr/local/share/btc-lite/start-node /usr/local/bin/start-node \
 && install -m 0755 /usr/local/share/btc-lite/start-dashboard /usr/local/bin/start-dashboard \
 && install -m 0755 /usr/local/share/btc-lite/node-health /usr/local/bin/node-health \
 && install -m 0644 /usr/local/share/btc-lite/dashboard.py /opt/dashboard.py \
 && install -m 0644 /usr/local/share/btc-lite/index.html /opt/index.html \
 && mkdir -p /data /config \
 && chown -R btclite:btclite /data /config
EXPOSE 8332 21002
USER btclite

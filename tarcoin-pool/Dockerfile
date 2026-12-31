# syntax=docker/dockerfile:1.7
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TARCOIN_POOL_DATA_DIR=/data \
    TARCOIN_POOL_WEB_PORT=21004 \
    TARCOIN_POOL_STRATUM_PORT=3334

RUN groupadd --system --gid 10001 tarcoinpool \
    && useradd --system --uid 10001 --gid 10001 --home-dir /data --shell /usr/sbin/nologin tarcoinpool \
    && mkdir -p /opt/tarcoin-pool /data \
    && chown -R tarcoinpool:tarcoinpool /data

WORKDIR /opt/tarcoin-pool
COPY tarcoin-pool/app/ /opt/tarcoin-pool/app/
COPY tarcoin-pool/start-pool /usr/local/bin/start-pool
RUN chmod +x /usr/local/bin/start-pool

EXPOSE 3334 21004
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=5 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:21004/api/health', timeout=5)"]
CMD ["/usr/local/bin/start-pool"]

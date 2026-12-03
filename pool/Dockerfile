# syntax=docker/dockerfile:1.7
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    POOL_DATA_DIR=/data \
    POOL_WEB_PORT=21001

RUN useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin btc1pool \
    && mkdir -p /opt/pool /data \
    && chown -R btc1pool:btc1pool /data

WORKDIR /opt/pool
COPY pool/app/ /opt/pool/app/
COPY pool/start-pool /usr/local/bin/start-pool
RUN chmod 0755 /usr/local/bin/start-pool

EXPOSE 3333 21001
ENTRYPOINT ["/usr/local/bin/start-pool"]

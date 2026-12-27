FROM rust:1.97.1-slim-bookworm AS rust-builder
COPY services/hubbot-rust/ /build/
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/* && cd /build && cargo build --release --locked -p peers-hubbot && mkdir -p /app/bin && cp /build/target/release/peers-hubbot /app/bin/peers-hubbot
FROM oven/bun:1-slim
COPY VERSION broker.remote-hub.ts hubbot_auth.ts hubbot_shared.ts hubbot_ops.ts hubbot_skills.ts hubbot_routines.ts hubbot_manual.ts hubbot_memory_bundle.ts tenant_context.ts dashboard.html peers_client.py service_bridge.py /app/
COPY broker /app/broker
COPY skills/peers/SKILL.md /app/skills/peers/SKILL.md
COPY scripts/install.sh scripts/install.ps1 /app/scripts/
COPY scripts/docker-entrypoint.sh /app/scripts/docker-entrypoint.sh
COPY assets/pwa /app/assets/pwa
COPY docs/privacy.html /app/docs/privacy.html
COPY --from=rust-builder /app/bin/peers-hubbot /app/bin/peers-hubbot

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /data/attachments \
    && chmod +x /app/scripts/docker-entrypoint.sh \
    && chown -R bun:bun /app /data

USER bun

# Leave CLAUDE_PEERS_PORT unset so PaaS providers (Render, Railway, Cloud Run)
# can inject PORT automatically; falls back to 7899 when unset.
ENV CLAUDE_PEERS_HOST=0.0.0.0 \
    CLAUDE_PEERS_DB=/data/peers.db \
    CLAUDE_PEERS_ATTACHMENT_DIR=/data/attachments \
    HUBBOT_DB_PATH=/data/hubbot-rust.db

EXPOSE 7899
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD bun -e 'const p = process.env.CLAUDE_PEERS_PORT ?? process.env.PORT ?? "7899"; const r = await fetch(`http://127.0.0.1:${p}/health`); process.exit(r.ok ? 0 : 1);'

ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]
CMD ["bun", "broker.remote-hub.ts"]

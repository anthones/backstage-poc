FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends stunnel4 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
USER 65534:65534
ENTRYPOINT ["/usr/bin/stunnel4", "/etc/stunnel/stunnel.conf"]

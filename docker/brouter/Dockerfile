# syntax=docker/dockerfile:1
# BRouter routing engine for the Pathifier route planner (docs/ROUTING.md §4.1).
# Started via the compose profile "routing"; reachable only on the internal network.
FROM eclipse-temurin:21-jre-alpine

ARG BROUTER_VERSION=1.7.10
ARG BROUTER_SHA256=023fec3ba997758e8cd7ab9e1bae52e962af3f00b57683e3de86b84ffad01532

RUN apk add --no-cache su-exec \
    && wget -q -O /tmp/brouter.zip \
       "https://github.com/abrensch/brouter/releases/download/v${BROUTER_VERSION}/brouter-${BROUTER_VERSION}.zip" \
    && echo "${BROUTER_SHA256}  /tmp/brouter.zip" | sha256sum -c - \
    && mkdir -p /opt/brouter \
    && unzip -q /tmp/brouter.zip -d /tmp \
    && mv "/tmp/brouter-${BROUTER_VERSION}/brouter-${BROUTER_VERSION}-all.jar" /opt/brouter/brouter.jar \
    && mv "/tmp/brouter-${BROUTER_VERSION}/profiles2" /opt/brouter/profiles2 \
    && rm -rf /tmp/brouter.zip "/tmp/brouter-${BROUTER_VERSION}"

COPY entrypoint.sh /opt/brouter/entrypoint.sh
RUN chmod +x /opt/brouter/entrypoint.sh

# PUID/PGID must match the user Pathifier runs as (it writes segments and profiles).
ENV PUID=1000 \
    PGID=1000 \
    BROUTER_THREADS=4 \
    BROUTER_XMX=1g \
    BROUTER_MAX_RUNNING_TIME=60

EXPOSE 17777
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD nc -z 127.0.0.1 17777 || exit 1

ENTRYPOINT ["/opt/brouter/entrypoint.sh"]

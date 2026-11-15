#!/bin/sh
# Prepares the shared volumes, then runs the BRouter server as PUID:PGID.
#   /segments4  rd5 map data (written by Pathifier)
#   /profiles2  stock profiles + lookups.dat (refreshed here on every start, so they
#               always match the jar) and Pathifier's generated pf-*.brf profiles
set -eu

mkdir -p /segments4 /profiles2 /customprofiles
# stock files only; Pathifier's own profiles (pf-*) are left alone
cp -f /opt/brouter/profiles2/* /profiles2/
chown "$PUID:$PGID" /segments4 /profiles2 /customprofiles /profiles2/*

exec su-exec "$PUID:$PGID" java \
    "-Xmx${BROUTER_XMX}" -Xms128m \
    "-DmaxRunningTime=${BROUTER_MAX_RUNNING_TIME}" -DuseRFCMimeType=false \
    -cp /opt/brouter/brouter.jar btools.server.RouteServer \
    /segments4 /profiles2 /customprofiles 17777 "${BROUTER_THREADS}"

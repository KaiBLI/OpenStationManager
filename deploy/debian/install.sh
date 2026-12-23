#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Install OpenStationManager on Debian 12 (bookworm) or 13 (trixie).
# Run as root from a checkout:  sudo sh deploy/debian/install.sh
set -eu

SRC=$(cd "$(dirname "$0")/../.." && pwd)
PREFIX=/opt/osm
DATA=/var/lib/osm
ETC=/etc/osm

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run as root (sudo)." >&2
    exit 1
fi

echo "==> Installing packages"
apt-get update
apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip liquidsoap ffmpeg nodejs npm rsync ca-certificates

echo "==> Creating user and folders"
id osm >/dev/null 2>&1 || adduser --system --group --home "$DATA" --no-create-home osm
install -d -o osm -g osm "$DATA" "$DATA/library/music" "$DATA/library/jingles" "$DATA/library/adverts" \
    "$DATA/library/programmes" \
    "$DATA/bulletins/news" "$DATA/bulletins/traffic" "$DATA/emergency" "$DATA/art"
install -d -m 0750 -g osm "$ETC"

echo "==> Copying application to $PREFIX"
install -d "$PREFIX"
rsync -a --delete --exclude .git --exclude .venv --exclude node_modules --exclude frontend/dist \
    --exclude data "$SRC/" "$PREFIX/"

echo "==> Python environment"
python3 -m venv "$PREFIX/.venv"
"$PREFIX/.venv/bin/pip" install --upgrade pip >/dev/null
"$PREFIX/.venv/bin/pip" install "$PREFIX/backend"

echo "==> Building web UI"
(cd "$PREFIX/frontend" && npm ci --no-audit --no-fund 2>/dev/null || npm install --no-audit --no-fund)
(cd "$PREFIX/frontend" && npm run build)

if [ ! -f "$ETC/osm.toml" ]; then
    echo "==> Writing $ETC/osm.toml with fresh secrets"
    SRCPW=$(head -c 18 /dev/urandom | base64 | tr -d '/+=')
    TOKEN=$(head -c 18 /dev/urandom | base64 | tr -d '/+=')
    ADMINPW=$(head -c 12 /dev/urandom | base64 | tr -d '/+=')
    HOST=$(hostname -f 2>/dev/null || hostname)
    sed -e "s|^source_password = .*|source_password = \"$SRCPW\"|" \
        -e "s|^playout_token = .*|playout_token = \"$TOKEN\"|" \
        -e "s|^admin_password = .*|admin_password = \"$ADMINPW\"|" \
        -e "s|^public_url = .*|public_url = \"http://$HOST:8000\"|" \
        "$PREFIX/deploy/debian/osm.toml.example" > "$ETC/osm.toml"
    cat > "$ETC/liquidsoap.env" <<EOF
OSM_API=http://127.0.0.1:8000
OSM_PLAYOUT_TOKEN=$TOKEN
OSM_SOURCE_HOST=127.0.0.1
OSM_SOURCE_PORT=8010
OSM_SOURCE_PASSWORD=$SRCPW
OSM_TELNET_PORT=1234
OSM_EMERGENCY_DIR=$DATA/emergency
OSM_STATION_NAME=Open Station
EOF
    chgrp osm "$ETC/osm.toml" "$ETC/liquidsoap.env"
    chmod 0640 "$ETC/osm.toml" "$ETC/liquidsoap.env"
    echo "    Web UI login: admin / $ADMINPW   (change it in $ETC/osm.toml)"
fi

echo "==> Initialising database"
runuser -u osm -- env OSM_CONFIG="$ETC/osm.toml" "$PREFIX/.venv/bin/osm" scan
runuser -u osm -- env OSM_CONFIG="$ETC/osm.toml" "$PREFIX/.venv/bin/osm" seed

echo "==> Enabling services"
install -m 0644 "$PREFIX/deploy/debian/osm.service" /etc/systemd/system/osm.service
install -m 0644 "$PREFIX/deploy/debian/osm-liquidsoap.service" /etc/systemd/system/osm-liquidsoap.service
systemctl daemon-reload
systemctl enable --now osm.service osm-liquidsoap.service

echo
echo "Done. Open http://$(hostname -f 2>/dev/null || hostname):8000/"
echo "Put music in $DATA/library/music/<Category>/, jingles in $DATA/library/jingles/,"
echo "programme series in $DATA/library/programmes/<Series>/ (episodes play in filename order),"
echo "a few safe tracks in $DATA/emergency/, then press 'Rescan folders' in the Library."
echo "Stream for listeners and the PAD service: http://<host>:8000/stream.mp3"

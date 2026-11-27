#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_DIR="$REPO_DIR/custom_components/idotmatrix"
HA_CONFIG_DIR="${HA_CONFIG_DIR:-/home/manuel220/homeassistant/config}"
DEST_DIR="$HA_CONFIG_DIR/custom_components/idotmatrix"

if [ ! -d "$SRC_DIR" ]; then
  echo "Source component not found: $SRC_DIR" >&2
  exit 1
fi

echo "Deploying $SRC_DIR -> $DEST_DIR"
sudo mkdir -p "$DEST_DIR"
sudo rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' "$SRC_DIR/" "$DEST_DIR/"
sudo chown -R root:root "$DEST_DIR"
sudo find "$DEST_DIR" -type d -exec chmod 755 {} +
sudo find "$DEST_DIR" -type f -exec chmod 644 {} +

echo "Deployed successfully. Next steps:"
echo "  1. Validate config: docker exec homeassistant python3 -m homeassistant --config /config --script check_config"
echo "  2. Restart HA:      docker compose -f /home/manuel220/homeassistant/compose.yaml restart homeassistant"

#!/usr/bin/env bash
# Make the Raspberry Pi start straight into the camera wall, without Pi Home.
#
#   sudo scripts/install.sh             install, or install again
#   sudo scripts/install.sh --update    get the newest version
#   sudo scripts/install.sh --remove    back to the text console. --remove --all also deletes the key
#
# WALL_USER chooses another user than the one who calls this.
set -euo pipefail

[[ $EUID == 0 ]] || { echo "Please run this with sudo." >&2; exit 1; }
FOLDER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WHO="${WALL_USER:-${SUDO_USER:-$(id -un 1000)}}"
THEIRS="$(getent passwd "$WHO" | cut -d: -f6)"
UNIT=/etc/systemd/system/camera-wall.service

if [[ "${1:-}" == --remove ]]; then
  systemctl disable --now camera-wall 2>/dev/null || true
  rm -f "$UNIT"
  systemctl daemon-reload
  if [[ "${2:-}" == --all ]]; then rm -f "$THEIRS/.camera_wall.json"; fi
  systemctl enable --now getty@tty1
  echo "The camera wall does not start any more. Its folder is still here."
  exit
fi

if systemctl is-enabled --quiet pi-home 2>/dev/null; then
  echo "This Raspberry Pi has Pi Home, which starts the camera wall by itself. Add it with:" >&2
  echo "  sudo pi-home/scripts/install.sh https://github.com/RandyNorthrup/pi-camera-wall.git" >&2
  exit 1
fi

if [[ "${1:-}" == --update ]]; then
  sudo -u "$WHO" -H git -C "$FOLDER" pull --ff-only
fi

echo "[1/3] Packages..."
MISSING=()
for package in python3-numpy python3-pil python3-pygame python3-qrcode python3-av python3-nacl python3-websocket; do
  [[ "$(dpkg-query -W -f '${Status}' "$package" 2>/dev/null)" == *"ok installed" ]] || MISSING+=("$package")
done
if ((${#MISSING[@]})); then
  apt-get update
  apt-get install -y --no-install-recommends "${MISSING[@]}"
fi

echo "[2/3] The service..."
sed "s|@USER@|${WHO}|g; s|@FOLDER@|${FOLDER}|g" "$FOLDER/scripts/camera-wall.service" >"$UNIT"
systemctl daemon-reload
systemctl disable getty@tty1 2>/dev/null || true
systemctl enable camera-wall

echo "[3/3] Starting..."
systemctl restart camera-wall
echo "Done. The TV shows what to do next."

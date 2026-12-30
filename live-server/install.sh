#!/usr/bin/env bash
# Sets up both lives on a new Ubuntu 24.04 (or 22.04) server. Safe to run again, for example to change a stream key.
#   sudo bash install.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run it like this: sudo bash install.sh"; exit 1; }
[ "$(uname -m)" = x86_64 ] || { echo "This needs an Intel or AMD server, not an Arm one."; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
export DEBIAN_FRONTEND=noninteractive
echo "Installing the programs (a few minutes)..."
apt-get update -qq
apt-get install -y -qq xvfb ffmpeg python3 curl ca-certificates fonts-inter fonts-noto-color-emoji procps >/dev/null
if ! command -v google-chrome >/dev/null; then
  curl -fsSL -o /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
  apt-get install -y -qq /tmp/chrome.deb >/dev/null
fi
id live >/dev/null 2>&1 || useradd --create-home --shell /usr/sbin/nologin live
mkdir -p /opt/live /etc/live
cp -r "$HERE/live.sh" "$HERE/check.sh" "$HERE/tune.sh" "$HERE/music" "$HERE/above-you" /opt/live/
if [ ! -s /opt/live/above-you/contact.txt ]; then
  echo; echo "The satellite map's cloud comes from the Norwegian weather service, which asks for a contact email."
  read -rp "Email to give them (or press Enter for no cloud): " mail
  if [ -n "$mail" ]; then printf '%s' "$mail" > /opt/live/above-you/contact.txt; fi
fi
chown -R live:live /opt/live
echo
echo "Now your two stream keys, from YouTube Studio > Go live. Paste each one and press Enter."
echo "Nothing shows while you paste. Press Enter on its own to keep the key you already gave."
for name in trains satellites; do
  read -rsp "Stream key for the $name live: " key; echo
  if [ -n "$key" ]; then printf '%s' "$key" > "/etc/live/$name.key"; fi
done
chown -R live:live /etc/live; chmod 700 /etc/live; chmod 600 /etc/live/* 2>/dev/null || true

cat > /etc/systemd/system/satellite-page.service <<'U'
[Unit]
Description=The satellite page and its data
After=network-online.target
Wants=network-online.target
[Service]
User=live
WorkingDirectory=/opt/live/above-you
ExecStart=/usr/bin/python3 -u stream.py
Restart=always
RestartSec=60
[Install]
WantedBy=multi-user.target
U
cat > /etc/systemd/system/live@.service <<'U'
[Unit]
Description=YouTube live: %i
After=network-online.target satellite-page.service
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
User=live
Environment=HOME=/home/live
ExecStart=/bin/bash /opt/live/live.sh %i
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload
systemctl enable -q satellite-page live@trains live@satellites
systemctl restart satellite-page
for name in trains satellites; do
  if [ -s "/etc/live/$name.key" ]; then systemctl restart "live@$name"; echo "The $name live is starting. It reaches YouTube in about a minute."; else echo "No key for the $name live, so it is not running."; systemctl stop "live@$name"; fi
done
echo; echo "Done. To see how they are doing: systemctl status live@trains live@satellites"

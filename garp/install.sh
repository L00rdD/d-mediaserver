#!/bin/sh
# Install (or update) Lynis and its weekly audit of the host, read by Garp on
# Sunday. Run from anywhere: sudo ./install.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
apt-get install -y lynis
# Debian's package audits every night: once a week is enough on a Pi
systemctl disable --now lynis.timer 2>/dev/null || true
cp "$here/garp-lynis.service" "$here/garp-lynis.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now garp-lynis.timer
systemctl start garp-lynis.service
grep -E "^hardening_index=" /var/log/lynis-report.dat

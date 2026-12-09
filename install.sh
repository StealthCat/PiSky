#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo sh install.sh" >&2
    exit 1
fi
command -v nginx >/dev/null
install -d /opt/pi-sky/www
install -m 644 collector.py timing.py /opt/pi-sky/
install -m 644 index.html app.js observer.js chrony.js /opt/pi-sky/www/
install -m 644 pi-sky.service /etc/systemd/system/
site=/etc/nginx/conf.d/pi-sky.conf
welcome=/etc/nginx/sites-enabled/default
backup=$(mktemp -d)
trap 'rm -rf "$backup"' EXIT
if [ -f "$site" ]; then cp -p "$site" "$backup/previous"; fi
if [ -L "$welcome" ] && [ "$(readlink -f "$welcome")" = /etc/nginx/sites-available/default ]; then
    mv "$welcome" "$backup/welcome"
fi
restore_site() {
    if [ -f "$backup/previous" ]; then cp -p "$backup/previous" "$site"; else rm -f "$site"; fi
    if [ -L "$backup/welcome" ]; then mv "$backup/welcome" "$welcome"; fi
}
if ! install -m 644 nginx.conf "$site" || ! nginx -t; then
    restore_site
    exit 1
fi
systemctl daemon-reload
systemctl enable pi-sky
systemctl restart pi-sky
if ! systemctl reload-or-restart nginx; then
    restore_site
    exit 1
fi

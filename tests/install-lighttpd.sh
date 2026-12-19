#!/bin/bash
# Add PiSky to an existing lighttpd server under a path, move it, then uninstall.
. "$(dirname "$0")/install-lib.sh"
prepare lighttpd

sudo ./install.sh --server lighttpd | grep -F 'served at /pisky/'
sudo ./install.sh --server lighttpd --path /tools/pi.sky
systemctl is-active lighttpd pi-sky
served http://127.0.0.1/tools/pi.sky
curl -fsS -D /tmp/headers -o /dev/null http://127.0.0.1/tools/pi.sky/state.json
state_has http://127.0.0.1/tools/pi.sky chrony
history_served http://127.0.0.1/tools/pi.sky
grep -i '^Cache-Control: no-store' /tmp/headers
grep -i '^Last-Modified:' /tmp/headers
redirects http://127.0.0.1/tools/pi.sky
test "$(status http://127.0.0.1/pisky/)" = 404
if sudo ./install.sh --server caddy; then exit 1; fi

uninstalled lighttpd
test ! -e /etc/lighttpd/conf-available/88-pi-sky.conf
test ! -L /etc/lighttpd/conf-enabled/88-pi-sky.conf
test "$(status http://127.0.0.1/tools/pi.sky/)" = 404

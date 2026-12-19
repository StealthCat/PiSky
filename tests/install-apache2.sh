#!/bin/bash
# Add PiSky to an existing apache2 server under a path, move it, then uninstall.
. "$(dirname "$0")/install-lib.sh"
prepare apache2
sudo systemctl restart apache2

sudo ./install.sh --server apache | grep -F 'served at /pisky/'
sudo ./install.sh --server apache2 --path /tools/pi.sky
systemctl is-active apache2 pi-sky
served http://127.0.0.1/tools/pi.sky
curl -fsS -D /tmp/headers -o /dev/null http://127.0.0.1/tools/pi.sky/state.json
state_has http://127.0.0.1/tools/pi.sky chrony
history_served http://127.0.0.1/tools/pi.sky
grep -i '^Last-Modified:' /tmp/headers
redirects http://127.0.0.1/tools/pi.sky
test "$(status http://127.0.0.1/pisky/)" = 404

uninstalled apache2
test ! -e /etc/apache2/conf-available/pi-sky.conf
test ! -L /etc/apache2/conf-enabled/pi-sky.conf
test "$(status http://127.0.0.1/tools/pi.sky/)" = 404

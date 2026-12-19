#!/bin/bash
# Install as the default nginx site, then under a path, then uninstall.
. "$(dirname "$0")/install-lib.sh"
prepare nginx

sudo ./install.sh
sudo ./install.sh
systemctl is-active pi-sky
grep -F 'GPSD_DEVICE' /etc/default/pi-sky
served http://127.0.0.1
python3 - <<'PY'
import json, time, urllib.request
for attempt in range(20):
    with urllib.request.urlopen("http://127.0.0.1/state.json") as response:
        report = json.load(response)["chrony"]
    if "sources" in report:
        break
    time.sleep(1)
assert "stratum" in report, report
PY
google-chrome --headless --disable-gpu --virtual-time-budget=3500 --dump-dom 'http://127.0.0.1/#chrony' > /tmp/chrony.html
grep -F 'aria-controls="chrony" aria-selected="true"' /tmp/chrony.html
grep -F '<dt>Reference ID</dt>' /tmp/chrony.html
grep -F "<title>$(hostname -s | python3 -c 'import re,sys; print(re.sub("(^|[^a-z0-9])([a-z])", lambda m: m[1]+m[2].upper(), sys.stdin.read().strip().lower()))') · PiSky</title>" /tmp/chrony.html
grep -E '<span id="host">[^<]+</span>' /tmp/chrony.html
google-chrome --headless --disable-gpu --virtual-time-budget=3500 --dump-dom 'http://127.0.0.1/' > /tmp/gps.html
grep -F 'aria-controls="gps" aria-selected="true"' /tmp/gps.html
curl -gfsS --noproxy '*' 'http://[::1]/app.js' | cmp web/app.js -
curl --retry 5 --retry-all-errors -fsS http://127.0.0.1/state.json | python3 -c 'import json,sys; assert isinstance(json.load(sys.stdin)["devices"], dict)'
history_served http://127.0.0.1
menu_moves_history http://127.0.0.1

# Under a path of an existing site. The dedicated site goes away, the welcome
# site returns, and its regex location must not take the dashboard's scripts.
sudo ./install.sh --path /pisky | grep -F 'include snippets/pi-sky.conf;'
test ! -e /etc/nginx/conf.d/pi-sky.conf
ls -l /etc/nginx/sites-enabled/
test -L /etc/nginx/sites-enabled/default
gone http://127.0.0.1/app.js
sudo sed -i 's|server_name _;|&\n\tinclude snippets/pi-sky.conf;\n\tlocation ~* \\.(js\|css)$ { expires 1h; }|' /etc/nginx/sites-available/default
sudo ./install.sh --path /pisky/ | grep -F 'served at /pisky/'
served http://127.0.0.1/pisky
state_has http://127.0.0.1/pisky chrony
history_served http://127.0.0.1/pisky
redirects http://127.0.0.1/pisky
gone http://127.0.0.1/app.js
if sudo ./install.sh --path 'pisky;'; then exit 1; fi
if sudo ./install.sh --uninstall --path /pisky; then exit 1; fi

# The welcome site still includes the snippet, so the uninstall empties it.
uninstalled nginx
test ! -e /etc/nginx/conf.d/pi-sky.conf
if grep -q location /etc/nginx/snippets/pi-sky.conf; then exit 1; fi
gone http://127.0.0.1/pisky/app.js

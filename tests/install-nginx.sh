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

# Under a path of an existing site.
sudo ./install.sh --path /pisky | grep -F 'include snippets/pi-sky.conf;'
sudo sed -i 's|index index.html;|&\n    include snippets/pi-sky.conf;|' /etc/nginx/conf.d/pi-sky.conf
sudo ./install.sh --path /pisky/ | grep -F 'served at /pisky/'
served http://127.0.0.1/pisky
state_has http://127.0.0.1/pisky chrony
redirects http://127.0.0.1/pisky
served http://127.0.0.1
if sudo ./install.sh --path 'pisky;'; then exit 1; fi
if sudo ./install.sh --uninstall --path /pisky; then exit 1; fi

uninstalled nginx
test ! -e /etc/nginx/conf.d/pi-sky.conf
test ! -e /etc/nginx/snippets/pi-sky.conf
test "$(status http://127.0.0.1/app.js)" != 200

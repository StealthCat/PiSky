# Helpers shared by the install tests. Each test runs on a throwaway Debian or
# Ubuntu machine with sudo, such as a CI runner, because it changes the system.
set -euo pipefail
cd "$(dirname "$0")/.."

prepare() {
    sudo apt-get update -qq
    sudo apt-get install -y chrony "$@"
    sudo systemctl start chrony
}

# served URL: every file in web/ is served unchanged under URL.
served() {
    curl --retry 5 --retry-all-errors -fsS "$1/" | cmp web/index.html -
    for file in web/*; do
        curl -fsS "$1/${file#web/}" | cmp "$file" -
    done
}

# state_has URL KEY: state.json under URL is JSON with KEY at the top level.
state_has() {
    curl --retry 5 --retry-all-errors -fsS "$1/state.json" |
        python3 -c 'import json,sys; assert sys.argv[1] in json.load(sys.stdin)' "$2"
}

# history_served URL: history.json under URL reports stored history, and the
# SQLite file exists in the service's state directory.
history_served() {
    curl --retry 8 --retry-all-errors -fsS "$1/history.json" |
        python3 -c 'import json,sys; report = json.load(sys.stdin); assert report["store"] == "SQLite" and report["ranges"] and "timeline" in report, report'
    sudo test -s /var/lib/pi-sky/history.db
}

redirects() {
    curl -fsS -o /dev/null -w '%{redirect_url}' "$1" | grep -Fx "$1/"
}

status() {
    curl -s -o /dev/null -w '%{http_code}' "$1"
}

# gone URL: URL stops answering 200, allowing a moment for the server to reload.
gone() {
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        if [ "$(status "$1")" != 200 ]; then return 0; fi
        sleep 0.5
    done
    echo "$1 still answers 200" >&2
    return 1
}

# uninstalled SERVER: the uninstall removed PiSky and left SERVER running.
uninstalled() {
    sudo ./install.sh --uninstall | grep -F 'PiSky is uninstalled'
    sudo ./install.sh --uninstall
    if systemctl is-active pi-sky; then exit 1; fi
    test ! -e /opt/pi-sky
    test ! -e /etc/systemd/system/pi-sky.service
    test -f /etc/default/pi-sky
    sudo test -s /var/lib/pi-sky/history.db
    sudo ./install.sh --uninstall --remove-history | grep -F 'local history is removed'
    sudo test ! -e /var/lib/pi-sky
    sudo test ! -e /var/lib/private/pi-sky
    systemctl is-active "$1"
}

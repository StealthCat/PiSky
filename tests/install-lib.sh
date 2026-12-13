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

redirects() {
    curl -fsS -o /dev/null -w '%{redirect_url}' "$1" | grep -Fx "$1/"
}

status() {
    curl -s -o /dev/null -w '%{http_code}' "$1"
}

# uninstalled SERVER: the uninstall removed PiSky and left SERVER running.
uninstalled() {
    sudo ./install.sh --uninstall | grep -F 'PiSky is uninstalled'
    sudo ./install.sh --uninstall
    if systemctl is-active pi-sky; then exit 1; fi
    test ! -e /opt/pi-sky
    test ! -e /etc/systemd/system/pi-sky.service
    test -f /etc/default/pi-sky
    systemctl is-active "$1"
}

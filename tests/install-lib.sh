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

# stored_in URL STORE: history.json under URL comes to report STORE.
stored_in() {
    for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
        if curl -fsS "$1/history.json" | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("store") != sys.argv[1])' "$2" 2>/dev/null; then return 0; fi
        sleep 1
    done
    curl -sS "$1/history.json" >&2
    return 1
}

# menu_moves_history URL: the --configure menu moves history to MySQL and back,
# taking the rows along. Uses the machine's MySQL or MariaDB server, installing one if needed.
menu_moves_history() {
    if ! command -v mysql >/dev/null; then sudo apt-get install -y mariadb-server; fi
    sudo apt-get install -y python3-pymysql python3-cryptography
    sudo systemctl start mysql || sudo systemctl start mariadb
    admin="sudo mysql"
    if ! $admin -e 'SELECT 1' >/dev/null 2>&1; then admin="mysql -uroot -proot"; fi
    # The menu's default database: the user name, then this machine's short host name, in lowercase.
    db="pisky_$(hostname | cut -d. -f1 | tr '[:upper:]' '[:lower:]')"
    # It does not exist yet, so the menu has to create it.
    $admin -e "DROP DATABASE IF EXISTS \`$db\`;"
    for from in localhost 127.0.0.1; do
        $admin -e "DROP USER IF EXISTS 'pisky'@'$from'; CREATE USER 'pisky'@'$from' IDENTIFIED BY 'p@ss w0rd';
            GRANT ALL ON \`$db\`.* TO 'pisky'@'$from';"
    done
    # Answers: MySQL, server, port, user, database, password, copy, quit.
    printf '%s\n' 1 127.0.0.1 '' '' '' 'p@ss w0rd' y q | sudo ./install.sh --configure | tee /tmp/menu
    grep -F 'The database did not exist, so it was created.' /tmp/menu
    grep -E 'Copied [1-9][0-9]* rows?\.' /tmp/menu
    if grep -F 'p@ss' /tmp/menu; then exit 1; fi
    sudo grep -Fx "HISTORY_DATABASE=mysql://pisky:p%40ss%20w0rd@127.0.0.1/$db" /etc/default/pi-sky
    test "$(sudo stat -c %a /etc/default/pi-sky)" = 600
    systemctl is-active pi-sky
    stored_in "$1" 'MySQL on 127.0.0.1'
    test "$($admin -N -e "SELECT COUNT(*) FROM \`$db\`.pisky_mark")" -gt 0
    printf '%s\n' 2 y q | sudo ./install.sh --configure | tee /tmp/menu
    grep -E 'Copied [1-9][0-9]* rows?\.' /tmp/menu
    if sudo grep -E '^HISTORY_DATABASE=' /etc/default/pi-sky; then exit 1; fi
    systemctl is-active pi-sky
    stored_in "$1" SQLite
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

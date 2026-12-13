#!/bin/sh
set -eu
cd "$(dirname "$0")"
path=
server=
usage() {
    echo "Usage: sudo sh install.sh [--path /pisky] [--server nginx|lighttpd]" >&2
    exit 2
}
while [ $# -gt 0 ]; do
    case "$1" in
        --path=*) path=${1#--path=}; set_path=yes ;;
        --path) [ $# -gt 1 ] || usage; path=$2; set_path=yes; shift ;;
        --server=*) server=${1#--server=} ;;
        --server) [ $# -gt 1 ] || usage; server=$2; shift ;;
        *) usage ;;
    esac
    shift
done
if [ -z "$server" ]; then
    if command -v nginx >/dev/null; then server=nginx
    elif command -v lighttpd >/dev/null; then server=lighttpd
    else echo "Install nginx or lighttpd first." >&2; exit 1
    fi
fi
case "$server" in
    nginx) ;;
    lighttpd) if [ -z "${set_path-}" ]; then path=/pisky; set_path=yes; fi ;;
    *) usage ;;
esac
if [ -n "${set_path-}" ]; then
    path=${path%/}
    if ! printf '%s\n' "$path" | grep -Eqx '(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+'; then
        echo "The path must look like /pisky, using letters, digits, dots, dashes and underscores." >&2
        exit 2
    fi
fi
if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo sh install.sh" >&2
    exit 1
fi
if ! command -v "$server" >/dev/null; then
    echo "$server is not installed." >&2
    exit 1
fi
install -d /opt/pi-sky/www
install -m 644 collector.py timing.py /opt/pi-sky/
install -m 644 index.html app.js observer.js chrony.js markers.js tables.js /opt/pi-sky/www/
install -m 644 pi-sky.service /etc/systemd/system/
if [ "$server" = lighttpd ]; then
    # Add PiSky to the existing lighttpd site as its own configuration file.
    available=/etc/lighttpd/conf-available/88-pi-sky.conf
    enabled=/etc/lighttpd/conf-enabled/88-pi-sky.conf
    if [ ! -d /etc/lighttpd/conf-available ] || [ ! -d /etc/lighttpd/conf-enabled ]; then
        echo "Expected the Debian lighttpd layout under /etc/lighttpd." >&2
        exit 1
    fi
    backup=$(mktemp -d)
    trap 'rm -rf "$backup"' EXIT
    if [ -f "$available" ]; then cp -p "$available" "$backup/previous"; fi
    was_enabled=no
    if [ -L "$enabled" ]; then was_enabled=yes; fi
    restore_lighttpd() {
        if [ -f "$backup/previous" ]; then cp -p "$backup/previous" "$available"; else rm -f "$available"; fi
        if [ "$was_enabled" = no ]; then rm -f "$enabled"; fi
    }
    pattern=$(printf '%s\n' "$path" | sed 's/\./\\\\./g')
    sed "s|@PATH@|$path|g; s|@PATTERN@|$pattern|g" lighttpd-path.conf > "$available"
    chmod 644 "$available"
    ln -sf ../conf-available/88-pi-sky.conf "$enabled"
    if ! lighttpd -tt -f /etc/lighttpd/lighttpd.conf; then
        restore_lighttpd
        exit 1
    fi
    systemctl daemon-reload
    systemctl enable pi-sky
    systemctl restart pi-sky
    if ! systemctl restart lighttpd; then
        restore_lighttpd
        systemctl restart lighttpd || true
        exit 1
    fi
    echo "Pi Sky is served at $path/"
    exit 0
fi
if [ -n "$path" ]; then
    # Serve under a path of an existing nginx server and leave its sites alone.
    snippet=/etc/nginx/snippets/pi-sky.conf
    backup=$(mktemp -d)
    trap 'rm -rf "$backup"' EXIT
    if [ -f "$snippet" ]; then cp -p "$snippet" "$backup/previous"; fi
    restore_snippet() {
        if [ -f "$backup/previous" ]; then cp -p "$backup/previous" "$snippet"; else rm -f "$snippet"; fi
    }
    included() { nginx -T 2>/dev/null | grep -Eq '^[[:space:]]*include[[:space:]].*snippets/pi-sky\.conf'; }
    was_included=no
    if included; then was_included=yes; fi
    install -d /etc/nginx/snippets
    sed "s|@PATH@|$path|g" nginx-path.conf > "$snippet"
    chmod 644 "$snippet"
    if [ "$was_included" = yes ] && ! nginx -t; then
        restore_snippet
        exit 1
    fi
    systemctl daemon-reload
    systemctl enable pi-sky
    systemctl restart pi-sky
    if [ "$was_included" = yes ]; then
        if ! systemctl reload-or-restart nginx; then
            restore_snippet
            exit 1
        fi
        echo "Pi Sky is served at $path/"
    else
        echo "Pi Sky is installed. To serve it at $path/, add this line inside the"
        echo "server { } block of your existing nginx site:"
        echo "    include snippets/pi-sky.conf;"
        echo "Then run: sudo nginx -t && sudo systemctl reload nginx"
    fi
    exit 0
fi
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

#!/bin/sh
set -eu
cd "$(dirname "$0")"
path=
server=
uninstall=
remove_history=
configure=
usage() {
    echo "Usage: sudo sh install.sh [--path /pisky] [--server nginx|lighttpd|apache2]" >&2
    echo "       sudo sh install.sh --configure" >&2
    echo "       sudo sh install.sh --uninstall [--remove-history]" >&2
    exit 2
}
need_root() {
    if [ "$(id -u)" -ne 0 ]; then
        echo "Run with sudo sh install.sh" >&2
        exit 1
    fi
}
nginx_included() { nginx -T 2>/dev/null | grep -Eq '^[[:space:]]*include[[:space:]].*snippets/pi-sky\.conf'; }
site=/etc/nginx/conf.d/pi-sky.conf
snippet=/etc/nginx/snippets/pi-sky.conf
welcome=/etc/nginx/sites-enabled/default
# Each remove_ function takes away what an install for that server wrote. An
# install calls the others, so a change of server or mode leaves nothing behind.
remove_lighttpd() {
    lighttpd_changed=
    for conf in /etc/lighttpd/conf-enabled/88-pi-sky.conf /etc/lighttpd/conf-available/88-pi-sky.conf; do
        if [ -e "$conf" ] || [ -L "$conf" ]; then rm -f "$conf"; lighttpd_changed=yes; fi
    done
    if [ -n "$lighttpd_changed" ] && systemctl -q is-active lighttpd; then systemctl restart lighttpd; fi
}
remove_apache() {
    apache_changed=
    for conf in /etc/apache2/conf-enabled/pi-sky.conf /etc/apache2/conf-available/pi-sky.conf; do
        if [ -e "$conf" ] || [ -L "$conf" ]; then rm -f "$conf"; apache_changed=yes; fi
    done
    if [ -n "$apache_changed" ] && systemctl -q is-active apache2; then systemctl reload-or-restart apache2; fi
}
remove_nginx_site() {
    if [ -f "$site" ]; then
        rm -f "$site"
        nginx_changed=yes
        # Put back the packaged welcome site that the install switched off, if it still fits.
        if [ -d /etc/nginx/sites-enabled ] && [ -f /etc/nginx/sites-available/default ] && [ ! -e "$welcome" ] && [ ! -L "$welcome" ]; then
            ln -s /etc/nginx/sites-available/default "$welcome"
            if ! nginx -t 2>/dev/null; then rm -f "$welcome"; fi
        fi
    fi
}
remove_nginx_snippet() {
    if [ -f "$snippet" ]; then
        if command -v nginx >/dev/null && nginx_included; then
            # An existing site still includes the snippet, so leave an empty one behind.
            echo "# PiSky no longer uses this file. Remove the include of this file, then delete it." > "$snippet"
            echo "Remove the line 'include snippets/pi-sky.conf;' from your nginx site, then delete $snippet"
        else
            rm -f "$snippet"
        fi
        nginx_changed=yes
    fi
}
reload_nginx() {
    if [ -n "${nginx_changed-}" ] && systemctl -q is-active nginx && nginx -t; then systemctl reload nginx; fi
}
remove_all() {
    # Remove everything an install may have written, for any of the servers.
    systemctl disable --now pi-sky 2>/dev/null || true
    rm -f /etc/systemd/system/pi-sky.service
    systemctl daemon-reload
    rm -rf /opt/pi-sky
    remove_lighttpd
    remove_apache
    remove_nginx_site
    remove_nginx_snippet
    reload_nginx
}
while [ $# -gt 0 ]; do
    case "$1" in
        --path=*) path=${1#--path=}; set_path=yes ;;
        --path) [ $# -gt 1 ] || usage; path=$2; set_path=yes; shift ;;
        --server=*) server=${1#--server=} ;;
        --server) [ $# -gt 1 ] || usage; server=$2; shift ;;
        --uninstall) uninstall=yes ;;
        --remove-history) remove_history=yes ;;
        --configure) configure=yes ;;
        *) usage ;;
    esac
    shift
done
if [ -n "$configure" ]; then
    # A menu for where history is kept: SQLite or MySQL, moving the history across.
    if [ -n "${set_path-}" ] || [ -n "$server" ] || [ -n "$uninstall" ] || [ -n "$remove_history" ]; then usage; fi
    need_root
    if [ ! -f /opt/pi-sky/configure.py ]; then
        echo "Install PiSky first: sudo sh install.sh" >&2
        exit 1
    fi
    for file in collector/*.py; do
        if ! cmp -s "$file" "/opt/pi-sky/${file#collector/}"; then
            echo "Note: the installed PiSky differs from this checkout, so this menu runs the installed version."
            echo "To update it, run the installer again with the flags you installed with, then this menu."
            break
        fi
    done
    exec python3 /opt/pi-sky/configure.py
fi
if [ -n "$uninstall" ]; then
    if [ -n "${set_path-}" ] || [ -n "$server" ]; then usage; fi
    need_root
    remove_all
    if [ -n "$remove_history" ]; then
        # The service keeps its history here. A MySQL database is left alone.
        rm -rf /var/lib/pi-sky /var/lib/private/pi-sky
        echo "PiSky is uninstalled and its local history is removed. Settings in /etc/default/pi-sky were kept."
    else
        echo "PiSky is uninstalled. Settings in /etc/default/pi-sky and history in /var/lib/pi-sky were kept."
        echo "To remove the history too, run: sudo sh install.sh --uninstall --remove-history"
    fi
    exit 0
fi
if [ -n "$remove_history" ]; then usage; fi
if [ -z "$server" ]; then
    if command -v nginx >/dev/null; then server=nginx
    elif command -v lighttpd >/dev/null; then server=lighttpd
    elif command -v apache2 >/dev/null; then server=apache2
    else echo "Install nginx, lighttpd or apache2 first." >&2; exit 1
    fi
fi
case "$server" in
    apache) server=apache2 ;;
esac
case "$server" in
    nginx) ;;
    lighttpd|apache2) if [ -z "${set_path-}" ]; then path=/pisky; set_path=yes; fi ;;
    *) usage ;;
esac
if [ -n "${set_path-}" ]; then
    path=${path%/}
    if ! printf '%s\n' "$path" | grep -Eqx '(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+'; then
        echo "The path must look like /pisky, using letters, digits, dots, dashes and underscores." >&2
        exit 2
    fi
fi
need_root
if ! command -v "$server" >/dev/null; then
    echo "$server is not installed." >&2
    exit 1
fi
install -d /opt/pi-sky/www
install -m 644 collector/*.py /opt/pi-sky/
install -m 644 web/* /opt/pi-sky/www/
install -m 644 deploy/pi-sky.service /etc/systemd/system/
if [ ! -e /etc/default/pi-sky ]; then install -m 644 deploy/pi-sky.default /etc/default/pi-sky; fi
if [ "$server" != nginx ]; then
    # Add PiSky to the existing site as its own configuration file.
    if [ "$server" = lighttpd ]; then
        folder=/etc/lighttpd name=88-pi-sky.conf
        check() { lighttpd -tt -f /etc/lighttpd/lighttpd.conf; }
        apply() { systemctl restart lighttpd; }
    else
        folder=/etc/apache2 name=pi-sky.conf
        check() { apache2ctl configtest; }
        apply() { systemctl reload-or-restart apache2; }
    fi
    available=$folder/conf-available/$name
    enabled=$folder/conf-enabled/$name
    if [ ! -d "$folder/conf-available" ] || [ ! -d "$folder/conf-enabled" ]; then
        echo "Expected the Debian $server layout under $folder." >&2
        exit 1
    fi
    backup=$(mktemp -d)
    trap 'rm -rf "$backup"' EXIT
    if [ -f "$available" ]; then cp -p "$available" "$backup/previous"; fi
    was_enabled=no
    if [ -L "$enabled" ]; then was_enabled=yes; fi
    restore_config() {
        if [ -f "$backup/previous" ]; then cp -p "$backup/previous" "$available"; else rm -f "$available"; fi
        if [ "$was_enabled" = no ]; then rm -f "$enabled"; fi
    }
    pattern=$(printf '%s\n' "$path" | sed 's/\./\\\\./g')
    sed "s|@PATH@|$path|g; s|@PATTERN@|$pattern|g" "deploy/$server-path.conf" > "$available"
    chmod 644 "$available"
    ln -sf "../conf-available/$name" "$enabled"
    if ! check; then
        restore_config
        exit 1
    fi
    systemctl daemon-reload
    systemctl enable pi-sky
    systemctl restart pi-sky
    if ! apply; then
        restore_config
        apply || true
        exit 1
    fi
    if [ "$server" = lighttpd ]; then remove_apache; else remove_lighttpd; fi
    remove_nginx_site
    remove_nginx_snippet
    reload_nginx
    echo "PiSky is served at $path/"
    exit 0
fi
if [ -n "$path" ]; then
    # Serve under a path of an existing nginx server and leave its sites alone.
    backup=$(mktemp -d)
    trap 'rm -rf "$backup"' EXIT
    if [ -f "$snippet" ]; then cp -p "$snippet" "$backup/previous"; fi
    restore_snippet() {
        if [ -f "$backup/previous" ]; then cp -p "$backup/previous" "$snippet"; else rm -f "$snippet"; fi
    }
    was_included=no
    if nginx_included; then was_included=yes; fi
    install -d /etc/nginx/snippets
    sed "s|@PATH@|$path|g" deploy/nginx-path.conf > "$snippet"
    chmod 644 "$snippet"
    if [ "$was_included" = yes ] && ! nginx -t; then
        restore_snippet
        exit 1
    fi
    systemctl daemon-reload
    systemctl enable pi-sky
    systemctl restart pi-sky
    remove_lighttpd
    remove_apache
    # A dedicated PiSky site from an earlier install would keep the / URI.
    remove_nginx_site
    if nginx_included; then
        if ! systemctl reload-or-restart nginx; then
            restore_snippet
            exit 1
        fi
        echo "PiSky is served at $path/"
    else
        reload_nginx
        echo "PiSky is installed. To serve it at $path/, add this line inside the"
        echo "server { } block of your existing nginx site:"
        echo "    include snippets/pi-sky.conf;"
        echo "Then run: sudo nginx -t && sudo systemctl reload nginx"
    fi
    exit 0
fi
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
if ! install -m 644 deploy/nginx-site.conf "$site" || ! nginx -t; then
    restore_site
    exit 1
fi
systemctl daemon-reload
systemctl enable pi-sky
systemctl restart pi-sky
remove_lighttpd
remove_apache
remove_nginx_snippet
if ! systemctl reload-or-restart nginx; then
    restore_site
    exit 1
fi
echo "PiSky is served at /"

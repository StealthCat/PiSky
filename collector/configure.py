"""A text menu for choosing where PiSky keeps its history, moving the history along.

Run it with: sudo ./install.sh --configure
"""
import getpass
import importlib.util
import math
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from urllib.parse import quote, unquote, urlsplit

import history

SETTINGS = Path(os.environ.get("PISKY_SETTINGS", "/etc/default/pi-sky"))
STATE = Path(os.environ.get("PISKY_STATE", "/var/lib/pi-sky"))
SERVICE = "pi-sky"
# Every table and its columns, read from the statements that create them.
TABLES = {}
for statement in history.SCHEMA:
    name, body = re.search(r"TABLE IF NOT EXISTS (\w+) \((.*)PRIMARY KEY", statement, re.S).groups()
    TABLES[name] = [part.split()[0] for part in body.split(",") if part.strip()]


def read_settings(path=None):
    """The settings file as a dict. Lines that are commented out do not count."""
    values = {}
    try:
        lines = Path(path or SETTINGS).read_text().splitlines()
    except OSError:
        return values
    for line in lines:
        key, mark, value = line.strip().partition("=")
        if mark and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            values[key] = value.strip().strip("\"'")
    return values


def write_setting(name, value, path=None):
    """Set one setting in the file, or remove it when value is None. Other lines stay."""
    path = Path(path or SETTINGS)
    try:
        lines = path.read_text().splitlines()
    except OSError:
        lines = []
    kept = [line for line in lines if not re.match(r"\s*%s=" % re.escape(name), line)]
    if value is not None:
        kept.append("%s=%s" % (name, value))
    text = "\n".join(kept) + "\n"
    # A password may be in here, so the file is private from the moment it holds one.
    secret = "mysql://" in text
    handle = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if secret else 0o644)
    with os.fdopen(handle, "w") as file:
        file.write(text)
    if secret:
        os.chmod(str(path), 0o600)


def current_target(settings):
    """Where history goes now: a file path, a mysql:// address, or None when it is off."""
    made = history.configured("/run/pi-sky", {**settings, "STATE_DIRECTORY": str(STATE)})
    return None if made is None else made.database.target


def describe(target):
    if target is None:
        return "No history is kept"
    if target.startswith("mysql://"):
        parts = urlsplit(target)
        return "MySQL database %s on %s, as user %s" % (
            unquote(parts.path.lstrip("/")), parts.hostname, unquote(parts.username or ""))
    return "SQLite file %s" % target


def this_host():
    return socket.gethostname().split(".")[0][:64]


def count_rows(database, host=None):
    database.connect()
    where, values = (" WHERE host = ?", (host,)) if host else ("", ())
    return sum(int(database.run("SELECT COUNT(*) FROM %s%s" % (table, where), values)[0][0]) for table in TABLES)


def transfer(source, destination, host=None):
    """Copy the history from one store into another. Returns the number of rows copied.

    Rows already in the destination stay, except where a copied row has the same
    key. With a host, only that Pi's rows are copied: a MySQL database may hold others.
    """
    source.connect()
    destination.connect()
    copied = 0
    where, values = (" WHERE host = ?", (host,)) if host else ("", ())
    for table, columns in TABLES.items():
        rows = source.run("SELECT %s FROM %s%s" % (", ".join(columns), table, where), values)
        insert = "REPLACE INTO %s (%s) VALUES (%s)" % (table, ", ".join(columns), ", ".join("?" * len(columns)))
        for start in range(0, len(rows), 1000):
            destination.run(insert, [tuple(row) for row in rows[start:start + 1000]], many=True)
        copied += len(rows)
    destination.commit()
    source.commit()
    return copied


def own_like_folder(path):
    """Give a file made by root to the service user, who owns the folder it is in."""
    path = Path(path)
    try:
        owner = path.parent.stat()
        for item in [path] + list(path.parent.glob(path.name + "-*")):
            os.chown(str(item), owner.st_uid, owner.st_gid)
    except OSError:
        pass


def service(action):
    if shutil.which("systemctl") is None:
        return False
    return subprocess.run(["systemctl", action, SERVICE], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


class Menu:
    def __init__(self, ask=input, secret=None, say=print):
        self.ask_line = ask
        self.secret = secret or (getpass.getpass if sys.stdin.isatty() else ask)
        self.say = say

    def ask(self, question, default=""):
        answer = self.ask_line("%s%s: " % (question, " [%s]" % default if default else "")).strip()
        return answer or default

    def yes(self, question, default=True):
        answer = self.ask_line("%s [%s]: " % (question, "Y/n" if default else "y/N")).strip().lower()
        return default if not answer else answer.startswith("y")

    def run(self):
        while True:
            settings = read_settings()
            target = current_target(settings)
            self.say("")
            self.say("PiSky history storage")
            self.say("=====================")
            self.say("Now: %s" % describe(target))
            self.say("Detail kept for %s days, long-term averages for %s days" % (
                settings.get("HISTORY_DAYS", "7"), settings.get("HISTORY_LONG_DAYS", "365")))
            self.say("")
            self.say("  1) Store history in a MySQL or MariaDB database")
            self.say("  2) Store history in the SQLite file on this Pi")
            self.say("  3) Keep no history")
            self.say("  4) Change how long history is kept")
            self.say("  q) Quit")
            try:
                choice = self.ask_line("Choose: ").strip().lower()
            except EOFError:
                return
            try:
                if choice == "1":
                    self.to_mysql(target)
                elif choice == "2":
                    self.switch(target, str(STATE / "history.db"), None)
                elif choice == "3":
                    self.switch(target, None, "off")
                elif choice == "4":
                    self.retention(settings)
                elif choice in ("q", "quit", "exit"):
                    return
                else:
                    self.say("Type 1, 2, 3, 4 or q.")
            except EOFError:
                return

    def to_mysql(self, target):
        if importlib.util.find_spec("pymysql") is None:
            self.say("MySQL needs the PyMySQL driver, which is not installed.")
            # MySQL 8 checks passwords in a way that also needs the cryptography package.
            if not self.yes("Install it now with apt (python3-pymysql and python3-cryptography)?"):
                return
            if subprocess.run(["apt-get", "install", "-y", "python3-pymysql", "python3-cryptography"]).returncode != 0:
                self.say("The install failed. Run: sudo apt install python3-pymysql python3-cryptography")
                return
            importlib.invalidate_caches()
        old = urlsplit(target) if target and target.startswith("mysql://") else urlsplit("mysql://pisky@")
        self.say("Give the database and a user that may create tables in it.")
        host = self.ask("Server name or address", old.hostname or "")
        if not host:
            self.say("A server is needed. Nothing was changed.")
            return
        port = self.ask("Port", str(old.port or 3306))
        user = self.ask("User", unquote(old.username or "") or "pisky")
        # A database of its own for each Pi, in lowercase, unless one is configured already.
        name = self.ask("Database", unquote(old.path.lstrip("/")) or ("%s_%s" % (user, this_host())).lower())
        password = self.secret("Password (not shown): ")
        if not port.isdigit():
            self.say("The port must be a number. Nothing was changed.")
            return
        address = "mysql://%s:%s@%s%s/%s" % (
            quote(user, safe=""), quote(password, safe=""), host,
            "" if port == "3306" else ":" + port, quote(name, safe=""))
        self.switch(target, address, address)

    def switch(self, old, new, setting):
        """Move to the store at new. setting is the HISTORY_DATABASE value, or None for the default."""
        if old == new:
            self.say("That is where history is kept already. Nothing was changed.")
            return
        destination = None
        if new is not None and not new.startswith("mysql://") and not Path(new).parent.is_dir():
            self.say("%s does not exist yet. Start PiSky once to create it: sudo systemctl start %s"
                     % (Path(new).parent, SERVICE))
            return
        if new is not None:
            destination = history.Database(new)
            try:
                destination.connect(create=True)
            except Exception as error:
                self.say("Cannot open %s." % describe(new))
                self.say("  %s: %s" % (type(error).__name__, error))
                if destination.mysql:
                    parts = urlsplit(new)
                    name = "`%s`" % unquote(parts.path.lstrip("/")).replace("`", "``")
                    user = "'%s'@'%%'" % unquote(parts.username or "").replace("'", "''")
                    self.say("On the database server, a database and user can be made with:")
                    self.say("  CREATE DATABASE %s;" % name)
                    self.say("  CREATE USER %s IDENTIFIED BY 'a password';" % user)
                    self.say("  GRANT ALL ON %s.* TO %s;" % (name, user))
                self.say("Nothing was changed.")
                destination.close()
                return
            if destination.created:
                self.say("The database did not exist, so it was created.")
            self.say("Connected to %s." % describe(new))
        copy = old is not None and new is not None and self.yes("Copy the history kept so far into it?")
        running = service("is-active")
        if running:
            self.say("Stopping PiSky while the history moves...")
            service("stop")
        try:
            if copy:
                source = history.Database(old)
                try:
                    # A MySQL database can hold several Pis. Only this one moves.
                    copied = transfer(source, destination, this_host() if source.mysql else None)
                finally:
                    source.close()
                self.say("Copied %d row%s. The old store was left as it is." % (copied, "" if copied == 1 else "s"))
            if destination is not None:
                destination.close()
                if not destination.mysql:
                    own_like_folder(new)
            write_setting("HISTORY_DATABASE", setting)
            self.say("Now: %s" % describe(new))
            if setting and setting.startswith("mysql://"):
                self.say("%s holds the password, so only root can read it now." % SETTINGS)
        except Exception as error:
            self.say("The move failed, and the setting was not changed.")
            self.say("  %s: %s" % (type(error).__name__, error))
        finally:
            if destination is not None:
                destination.close()
            if running:
                service("start")
                self.say("PiSky is running again.")
        if not running:
            self.say("PiSky is not running. Start it with: sudo systemctl start %s" % SERVICE)

    def retention(self, settings):
        for name, default, least, what in (("HISTORY_DAYS", "7", 1, "Days of detailed history"),
                                           ("HISTORY_LONG_DAYS", "365", 0, "Days of long-term averages")):
            answer = self.ask(what, settings.get(name, default))
            try:
                usable = math.isfinite(float(answer)) and float(answer) >= least
            except ValueError:
                usable = False
            if not usable:
                self.say("%s needs a number of at least %d. It was not changed." % (what, least))
                continue
            write_setting(name, answer)
        if service("is-active"):
            service("restart")
            self.say("Saved, and PiSky was restarted.")
        else:
            self.say("Saved.")


if __name__ == "__main__":
    if hasattr(os, "geteuid") and os.geteuid() != 0 and "PISKY_SETTINGS" not in os.environ:
        sys.exit("Run with: sudo ./install.sh --configure")
    try:
        Menu().run()
    except KeyboardInterrupt:
        print()

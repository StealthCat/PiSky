"""Keep clock and sky history in SQLite or MySQL and publish it for the charts.

The collector hands over samples in memory. A separate thread writes them once
a minute, so a slow disk or database never delays the live gpsd reports.
"""
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import threading
import time
from urllib.parse import unquote, urlsplit

SAMPLE_SECONDS = 5
FLUSH_SECONDS = 60
AZ_STEP, EL_STEP = 10, 5
CLOCK_FIELDS = ("correction", "rms", "frequency", "skew")
MAX_PENDING_MINUTES = 1440
EARLIEST_CLOCK = 1_700_000_000  # A Pi without a clock battery boots far in the past.

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS pisky_clock_minute (
        host VARCHAR(64) NOT NULL, t BIGINT NOT NULL, correction DOUBLE, rms DOUBLE,
        frequency DOUBLE, skew DOUBLE, samples INTEGER NOT NULL, PRIMARY KEY (host, t))""",
    """CREATE TABLE IF NOT EXISTS pisky_clock_hour (
        host VARCHAR(64) NOT NULL, t BIGINT NOT NULL, correction DOUBLE, rms DOUBLE,
        frequency DOUBLE, skew DOUBLE, samples INTEGER NOT NULL, PRIMARY KEY (host, t))""",
    """CREATE TABLE IF NOT EXISTS pisky_sky_day (
        host VARCHAR(64) NOT NULL, device VARCHAR(120) NOT NULL, day INTEGER NOT NULL,
        az INTEGER NOT NULL, el INTEGER NOT NULL, total DOUBLE NOT NULL,
        samples INTEGER NOT NULL, peak DOUBLE NOT NULL,
        PRIMARY KEY (host, device, day, az, el))""",
)


def number_setting(name, default, minimum=0.0, environ=os.environ):
    """Read a numeric setting, keeping the default when it is unusable."""
    value = environ.get(name)
    if value is None or not value.strip():
        return default
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number) or number < minimum:
        print("Ignoring %s=%r: expected a number of at least %g, using %g."
              % (name, value, minimum, default), flush=True)
        return default
    return number


class Database:
    """The few statements PiSky needs, written once for SQLite and MySQL."""

    def __init__(self, target):
        self.target = target
        self.mysql = target.startswith("mysql://")
        self.connection = None

    def describe(self):
        if not self.mysql:
            return "SQLite"
        parts = urlsplit(self.target)
        return "MySQL on %s" % (parts.hostname or "localhost")

    def connect(self):
        if self.connection is not None:
            return
        if self.mysql:
            try:
                import pymysql
            except ImportError:
                raise RuntimeError("MySQL history needs PyMySQL. Run: sudo apt install python3-pymysql")
            parts = urlsplit(self.target)
            name = unquote(parts.path.lstrip("/"))
            if not name:
                raise RuntimeError("HISTORY_DATABASE needs a database name, as in mysql://user:password@host/pisky")
            self.connection = pymysql.connect(
                host=parts.hostname or "localhost", port=parts.port or 3306,
                user=unquote(parts.username or ""), password=unquote(parts.password or ""),
                database=name, charset="utf8mb4", autocommit=False,
                connect_timeout=5, read_timeout=20, write_timeout=20)
        else:
            path = Path(self.target)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.connection = sqlite3.connect(str(path), timeout=10)
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA synchronous=NORMAL")
        for statement in SCHEMA:
            self.run(statement)
        self.connection.commit()

    def close(self):
        if self.connection is not None:
            try:
                self.connection.close()
            except Exception:
                pass
            self.connection = None

    def run(self, statement, values=(), many=False):
        if self.mysql:
            # PyMySQL fills in %s itself, so a literal % (the remainder operator) is doubled.
            statement = statement.replace("%", "%%").replace("?", "%s")
        cursor = self.connection.cursor()
        try:
            if many:
                cursor.executemany(statement, values)
                return []
            cursor.execute(statement, tuple(values))
            return cursor.fetchall() if cursor.description else []
        finally:
            cursor.close()

    def commit(self):
        self.connection.commit()


class History:
    def __init__(self, target, runtime, days=7.0, long_days=365.0, host=None, clock=time.time):
        self.database = Database(target)
        self.runtime = Path(runtime)
        self.days = days
        self.long_days = long_days
        self.host = (host or socket.gethostname().split(".")[0])[:64]
        self.clock = clock
        self.lock = threading.Lock()
        self.minutes = {}   # minute start -> [sums of CLOCK_FIELDS..., samples]
        self.cells = {}     # (device, day, az, el) -> [total, samples, peak]
        self.last_sample = 0
        self.last_rollup = 0
        self.last_error = None

    # Called from the collector, once a second or so. Must stay cheap.
    def observe(self, devices, chrony):
        now = self.clock()
        if now < EARLIEST_CLOCK or now - self.last_sample < SAMPLE_SECONDS:
            return
        self.last_sample = now
        with self.lock:
            if all(isinstance(chrony.get(field), (int, float)) for field in CLOCK_FIELDS):
                minute = int(now // 60) * 60
                entry = self.minutes.setdefault(minute, [0.0] * len(CLOCK_FIELDS) + [0])
                for index, field in enumerate(CLOCK_FIELDS):
                    entry[index] += chrony[field]
                entry[-1] += 1
                while len(self.minutes) > MAX_PENDING_MINUTES:
                    del self.minutes[min(self.minutes)]
            day = int(now // 86400)
            for device, reports in devices.items():
                for satellite in reports.get("SKY", {}).get("satellites", []):
                    az, el, ss = satellite.get("az"), satellite.get("el"), satellite.get("ss")
                    if not all(isinstance(value, (int, float)) and math.isfinite(value)
                               for value in (az, el, ss)):
                        continue
                    if not (0 <= az <= 360 and 0 <= el <= 90 and ss > 0):
                        continue
                    key = (str(device)[:120], day, int(az % 360 // AZ_STEP),
                           min(int(el // EL_STEP), 90 // EL_STEP - 1))
                    cell = self.cells.setdefault(key, [0.0, 0, 0.0])
                    cell[0] += ss
                    cell[1] += 1
                    cell[2] = max(cell[2], ss)

    def take(self):
        """Hand over finished minutes and all sky samples, leaving the current minute."""
        current = int(self.clock() // 60) * 60
        with self.lock:
            minutes = {t: self.minutes.pop(t) for t in [t for t in self.minutes if t < current]}
            cells, self.cells = self.cells, {}
        return minutes, cells

    def give_back(self, minutes, cells):
        with self.lock:
            for t, entry in minutes.items():
                self.minutes.setdefault(t, entry)
            for key, (total, samples, peak) in cells.items():
                cell = self.cells.setdefault(key, [0.0, 0, 0.0])
                cell[0] += total
                cell[1] += samples
                cell[2] = max(cell[2], peak)

    def store(self, minutes, cells):
        db, host = self.database, self.host
        db.connect()
        rows = [(host, t, *(entry[i] / entry[-1] for i in range(len(CLOCK_FIELDS))), entry[-1])
                for t, entry in sorted(minutes.items())]
        if rows:
            db.run("REPLACE INTO pisky_clock_minute (host, t, correction, rms, frequency, skew, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)", rows, many=True)
        groups = {}
        for (device, day, az, el), cell in cells.items():
            groups.setdefault((device, day), {})[(az, el)] = cell
        for (device, day), added in groups.items():
            stored = {(az, el): (total, samples, peak) for az, el, total, samples, peak in db.run(
                "SELECT az, el, total, samples, peak FROM pisky_sky_day WHERE host = ? AND device = ? AND day = ?",
                (host, device, day))}
            merged = []
            for (az, el), (total, samples, peak) in added.items():
                old = stored.get((az, el), (0.0, 0, 0.0))
                merged.append((host, device, day, az, el, old[0] + total, old[1] + samples, max(old[2], peak)))
            db.run("REPLACE INTO pisky_sky_day (host, device, day, az, el, total, samples, peak) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", merged, many=True)
        db.commit()

    def maintain(self, now):
        """Fold minutes into hours and drop what is older than the retention."""
        db, host = self.database, self.host
        db.run("REPLACE INTO pisky_clock_hour (host, t, correction, rms, frequency, skew, samples) "
               "SELECT host, t - t % 3600, AVG(correction), AVG(rms), AVG(frequency), AVG(skew), SUM(samples) "
               "FROM pisky_clock_minute WHERE host = ? AND t >= ? GROUP BY host, t - t % 3600",
               (host, int(now - 26 * 3600) // 3600 * 3600))
        db.run("DELETE FROM pisky_clock_minute WHERE host = ? AND t < ?", (host, int(now - self.days * 86400)))
        db.run("DELETE FROM pisky_clock_hour WHERE host = ? AND t < ?", (host, int(now - self.long_days * 86400)))
        db.run("DELETE FROM pisky_sky_day WHERE host = ? AND day < ?", (host, int((now - self.days * 86400) // 86400)))
        db.commit()

    def series(self, table, since, step):
        rows = self.database.run(
            "SELECT t - t %% %d, AVG(correction), AVG(rms), AVG(frequency), AVG(skew) FROM %s "
            "WHERE host = ? AND t >= ? GROUP BY t - t %% %d ORDER BY 1" % (step, table, step),
            (self.host, int(since)))
        tidy = lambda value: None if value is None else float("%.5g" % value)
        return {"step": step, "points": [[int(t), *map(tidy, values)] for t, *values in rows]}

    def report(self, now):
        db = self.database
        detail = max(60, int(self.days * 86400 / 700) // 60 * 60)
        ranges = [
            {"key": "day", "label": "24 hours", "seconds": 86400, **self.series("pisky_clock_minute", now - 86400, 60)},
            {"key": "days", "label": "%g days" % self.days, "seconds": int(self.days * 86400),
             **self.series("pisky_clock_minute", now - self.days * 86400, detail)},
        ]
        if self.long_days > self.days:
            ranges.append({"key": "long", "label": "%g days" % self.long_days, "seconds": int(self.long_days * 86400),
                           **self.series("pisky_clock_hour", now - self.long_days * 86400, 86400)})
        if self.days <= 1:
            del ranges[1]
        sky = {}
        first_day = int((now - self.days * 86400) // 86400)
        for device, az, el, total, samples, peak in db.run(
                "SELECT device, az, el, SUM(total), SUM(samples), MAX(peak) FROM pisky_sky_day "
                "WHERE host = ? AND day >= ? GROUP BY device, az, el", (self.host, first_day)):
            samples = int(samples or 0)
            if samples:
                sky.setdefault(device, []).append(
                    [int(az), int(el), round(float(total) / samples, 1), samples, round(float(peak), 1)])
        db.commit()
        return {"generated": int(now), "host": self.host, "store": db.describe(), "days": self.days,
                "fields": list(CLOCK_FIELDS), "ranges": ranges,
                "sky": {"azStep": AZ_STEP, "elStep": EL_STEP, "devices": sky}}

    def publish(self, payload):
        tmp = self.runtime / "history.tmp"
        tmp.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
        os.replace(tmp, self.runtime / "history.json")

    def flush(self):
        """Write pending samples and refresh history.json. Returns True when stored."""
        now = self.clock()
        minutes, cells = self.take()
        try:
            self.store(minutes, cells)
            minutes, cells = {}, {}
            if now - self.last_rollup >= 600:
                self.maintain(now)
                self.last_rollup = now
            payload = self.report(now)
            if self.last_error:
                print("History is being stored again.", flush=True)
            self.last_error = None
        except Exception as error:  # Any database fault: keep the samples and try again.
            self.database.close()
            self.give_back(minutes, cells)
            message = str(error) if isinstance(error, RuntimeError) else \
                "Cannot store history in %s. Check HISTORY_DATABASE and the journal." % self.database.describe()
            if message != self.last_error:
                print("History: %s (%s: %s)" % (message, type(error).__name__, error), flush=True)
            self.last_error = message
            payload = {"generated": int(now), "host": self.host, "error": message}
        try:
            self.publish(payload)
        except OSError as error:
            print("History: cannot write history.json: %s" % error, flush=True)
        return self.last_error is None

    def run(self):
        while True:
            self.flush()
            time.sleep(FLUSH_SECONDS - self.clock() % FLUSH_SECONDS + 1)


def configured(runtime, environ=os.environ):
    """Build the history from the service settings, or None when it is switched off."""
    target = (environ.get("HISTORY_DATABASE") or "").strip()
    if target.lower() in ("off", "none", "no", "false", "0"):
        return None
    if not target:
        target = str(Path(environ.get("STATE_DIRECTORY", "/var/lib/pi-sky").split(":")[0]) / "history.db")
    elif target.startswith("sqlite://"):
        target = target[len("sqlite://"):]
    elif "://" in target and not target.startswith("mysql://"):
        print("Ignoring HISTORY_DATABASE: use a file path or mysql://user:password@host/database.", flush=True)
        return None
    days = number_setting("HISTORY_DAYS", 7.0, 1 / 24, environ)
    long_days = number_setting("HISTORY_LONG_DAYS", 365.0, 0, environ)
    return History(target, runtime, days, long_days)

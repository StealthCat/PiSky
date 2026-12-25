"""Keep clock, satellite and position history in SQLite or MySQL and publish it for the charts.

The collector hands over samples in memory. A separate thread writes them once
a minute, so a slow disk or database never delays the live gpsd reports.
"""
import ipaddress
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import threading
import time
from urllib.parse import unquote, urlsplit

SAMPLE_SECONDS = 5
FLUSH_SECONDS = 60
AZ_STEP, EL_STEP = 10, 5
CLOCK_FIELDS = ("correction", "rms", "frequency", "skew")
MAX_PENDING_MINUTES = 1440
SERIES_SECONDS = 60      # Minute detail for the two-hour charts.
TRACK_STEP = 300         # Sky path sampling is independent of trend resolution.
TRACK_SECONDS = 86400    # How long satellite paths across the sky are kept.
GAP_SECONDS = 180        # A longer silence between flushes is shown as "not recorded".
SCATTER_CELL = 0.5       # Metres. Position scatter is kept as counts on this grid.
SCATTER_LIMIT = 400      # Cells either side of the origin: 200 m.
MOVED_METRES = 200       # A fix this far from the origin means the antenna was moved.
LOWER_IS_BETTER = {"pdop"}
PRN_RANGES = ((1, 32, 0), (33, 64, 1), (65, 96, 6), (120, 158, 1), (193, 202, 5), (301, 336, 2), (401, 463, 3))
EARLIEST_CLOCK = 1_700_000_000  # A Pi without a clock battery boots far in the past.

# The periods the charts offer, as (key, label, seconds). One is offered once the stored
# history reaches back further than the period before it.
PERIODS = tuple((key, label, seconds * 3600) for key, label, seconds in (
    ("2h", "2 hours", 2), ("8h", "8 hours", 8), ("24h", "24 hours", 24), ("48h", "48 hours", 48),
    ("7d", "7 days", 7 * 24), ("14d", "14 days", 14 * 24), ("30d", "30 days", 30 * 24),
    ("3mo", "3 months", 91 * 24), ("6mo", "6 months", 183 * 24), ("1y", "1 year", 365 * 24),
    ("2y", "2 years", 2 * 365 * 24), ("3y", "3 years", 3 * 365 * 24),
    ("5y", "5 years", 5 * 365 * 24), ("10y", "10 years", 10 * 365 * 24)))
CHART_POINTS = 720       # About how many values a chart gets for its period.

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
    """CREATE TABLE IF NOT EXISTS pisky_series_recent (
        host VARCHAR(64) NOT NULL, subject VARCHAR(120) NOT NULL, name VARCHAR(40) NOT NULL,
        t BIGINT NOT NULL, value DOUBLE NOT NULL, samples INTEGER NOT NULL,
        PRIMARY KEY (host, subject, name, t))""",
    """CREATE TABLE IF NOT EXISTS pisky_series_day (
        host VARCHAR(64) NOT NULL, subject VARCHAR(120) NOT NULL, name VARCHAR(40) NOT NULL,
        t BIGINT NOT NULL, value DOUBLE NOT NULL, samples INTEGER NOT NULL,
        PRIMARY KEY (host, subject, name, t))""",
    """CREATE TABLE IF NOT EXISTS pisky_source_name (
        host VARCHAR(64) NOT NULL, subject VARCHAR(120) NOT NULL, label VARCHAR(255) NOT NULL,
        PRIMARY KEY (host, subject, label))""",
    """CREATE TABLE IF NOT EXISTS pisky_event (
        host VARCHAR(64) NOT NULL, track VARCHAR(130) NOT NULL, t BIGINT NOT NULL,
        value VARCHAR(120) NOT NULL, PRIMARY KEY (host, track, t))""",
    """CREATE TABLE IF NOT EXISTS pisky_satellite (
        host VARCHAR(64) NOT NULL, device VARCHAR(120) NOT NULL, sat VARCHAR(24) NOT NULL,
        gnss INTEGER NOT NULL, first_seen BIGINT NOT NULL, last_seen BIGINT NOT NULL,
        peak DOUBLE NOT NULL, used_seconds DOUBLE NOT NULL, seen_seconds DOUBLE NOT NULL,
        PRIMARY KEY (host, device, sat))""",
    """CREATE TABLE IF NOT EXISTS pisky_track (
        host VARCHAR(64) NOT NULL, device VARCHAR(120) NOT NULL, sat VARCHAR(24) NOT NULL,
        t BIGINT NOT NULL, az DOUBLE NOT NULL, el DOUBLE NOT NULL, used INTEGER NOT NULL,
        PRIMARY KEY (host, device, sat, t))""",
    """CREATE TABLE IF NOT EXISTS pisky_scatter (
        host VARCHAR(64) NOT NULL, device VARCHAR(120) NOT NULL, day INTEGER NOT NULL,
        x INTEGER NOT NULL, y INTEGER NOT NULL, samples INTEGER NOT NULL,
        PRIMARY KEY (host, device, day, x, y))""",
    """CREATE TABLE IF NOT EXISTS pisky_mark (
        host VARCHAR(64) NOT NULL, name VARCHAR(160) NOT NULL, value DOUBLE NOT NULL,
        t BIGINT NOT NULL, detail VARCHAR(200) NOT NULL, PRIMARY KEY (host, name))""",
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


def spacing(seconds, finest):
    """The time between chart values for a period, in whole steps of the stored spacing."""
    return max(1, math.ceil(seconds / CHART_POINTS / finest)) * finest


class Database:
    """The few statements PiSky needs, written once for SQLite and MySQL."""

    def __init__(self, target):
        self.target = target
        self.mysql = target.startswith("mysql://")
        self.connection = None
        self.created = False   # whether connect() had to make the MySQL database

    def describe(self):
        if not self.mysql:
            return "SQLite"
        parts = urlsplit(self.target)
        return "MySQL on %s" % (parts.hostname or "localhost")

    def connect(self, create=False):
        """Open the store and make its tables. With create, also make a missing MySQL database."""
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
            settings = dict(
                host=parts.hostname or "localhost", port=parts.port or 3306,
                user=unquote(parts.username or ""), password=unquote(parts.password or ""),
                database=name, charset="utf8mb4", autocommit=False,
                connect_timeout=5, read_timeout=20, write_timeout=20)
            # Encrypt when the server offers it, as the mysql client does, without checking
            # its certificate. A server set to require_secure_transport refuses anything else.
            encrypted = ssl.create_default_context()
            encrypted.check_hostname = False
            encrypted.verify_mode = ssl.CERT_NONE

            def reach(settings):
                try:
                    return pymysql.connect(ssl=encrypted, **settings)
                except pymysql.err.MySQLError as error:
                    # This server has no TLS: a newer PyMySQL says so itself (2026), and an older
                    # one asks for TLS regardless, which the server calls a bad handshake (1043).
                    if not error.args or error.args[0] not in (2026, 1043):
                        raise
                    try:
                        return pymysql.connect(**settings)
                    except pymysql.err.MySQLError as plain:
                        # 3159: the server demands TLS after all, so the failed TLS attempt is the cause.
                        raise error if plain.args and plain.args[0] == 3159 else plain

            try:
                self.connection = reach(settings)
            except pymysql.err.MySQLError as missing:
                # 1049: the server has no database of this name.
                if not create or not missing.args or missing.args[0] != 1049:
                    raise
                server = reach({**settings, "database": None})
                try:
                    with server.cursor() as cursor:
                        cursor.execute("CREATE DATABASE IF NOT EXISTS `%s` CHARACTER SET utf8mb4"
                                       % name.replace("`", "``"))
                    server.commit()
                finally:
                    server.close()
                self.connection = reach(settings)
                self.created = True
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


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def identify(satellite):
    """Return a stable key and the gpsd system number for one satellite entry."""
    gnss, number, prn = satellite.get("gnssid"), satellite.get("svid"), satellite.get("PRN")
    if isinstance(gnss, int) and isinstance(number, int):
        return "%d:%d" % (gnss, number), gnss
    if isinstance(prn, int):
        return "P:%d" % prn, next((system for low, high, system in PRN_RANGES if low <= prn <= high), -1)
    return None, -1


def host_names(hosts_path="/etc/hosts"):
    """Canonical and alternate local names, indexed by numeric address."""
    labels, aliases = {}, {}
    try:
        with open(hosts_path, encoding="utf-8", errors="replace") as hosts:
            for line in hosts:
                fields = line.partition("#")[0].split()
                if len(fields) < 2:
                    continue
                try:
                    address = str(ipaddress.ip_address(fields[0]))
                except ValueError:
                    continue
                labels.setdefault(address, fields[1])
                aliases.setdefault(address, set()).update(fields[1:])
    except OSError:
        pass
    return labels, aliases


def source_names(observed, hosts_path="/etc/hosts", historical=()):
    """Coalesce known network identities without DNS on the reporting thread."""
    labels, local = host_names(hosts_path)
    aliases, literal, remembered, live_names = {}, set(), {}, {}
    normalize = lambda name: name.rstrip(".").casefold()
    for subject, name in (*historical, *observed.items()):
        key = subject[7:]
        try:
            address = str(ipaddress.ip_address(key))
        except ValueError:
            # Observed named-only sources (e.g. refclocks) remain separate.
            literal.add(normalize(key))
            continue
        try:
            ipaddress.ip_address(name)
        except ValueError:
            remembered.setdefault(address, set()).add(name)
    for subject, name in observed.items():
        try:
            address = str(ipaddress.ip_address(subject[7:]))
        except ValueError:
            continue
        if name in remembered.get(address, set()):
            live_names[address] = name
    for address in set(labels) | set(remembered):
        names = remembered.get(address, set())
        current = local.get(address, set())
        known = {normalize(name) for name in names}
        local_names = {normalize(name) for name in current}
        # Short-name and FQDN forms of a single name count as the same identity,
        # unless several different FQDNs claim that short name.
        def compatible(forms):
            full = {name for name in forms if "." in name}
            return len(full) == 1 and forms <= full | {next(iter(full)).split(".", 1)[0]}
        # An IP that has been reassigned to an unrelated name cannot reliably
        # be split after the fact, especially in daily rollups. Leave its raw
        # samples separate instead of joining otherwise unrelated peers.
        if ((len(known) > 1 and not known <= local_names and not compatible(known)) or
                (known and local_names and not known & local_names and not compatible(known | local_names))):
            labels.pop(address, None)
            continue
        labels[address] = live_names.get(address) or labels.get(address) or min(names, key=lambda s: (normalize(s), s))
        for name in current | names:
            aliases.setdefault(normalize(name), set()).add(address)
    # Treat all addresses with a shared known hostname or alias as one logical
    # network source. Prefer the current collector's label over a hosts-file label.
    # Preserve the historical keys in storage; only the reports are coalesced.
    peers = {}
    for addresses in aliases.values():
        for address in addresses:
            peers.setdefault(address, set()).update(addresses)
    groups, canonical = {}, {}
    remaining = set(labels)
    while remaining:
        address = min(remaining)
        component, pending = set(), {address}
        while pending:
            member = pending.pop()
            if member in component:
                continue
            component.add(member)
            pending.update(peers.get(member, set()) - component)
        remaining.difference_update(component)
        live = [live_names[member] for member in component if member in live_names]
        name = min(live or [labels[member] for member in component], key=lambda s: (normalize(s), s))
        key = "network:" + normalize(name)
        groups[key] = name
        for member in component:
            canonical[member] = key
    for alias, addresses in aliases.items():
        if alias not in literal:
            canonical[alias] = canonical[next(iter(addresses))]
    return groups, canonical


def trim(mapping, limit):
    """Forget the oldest entries of a buffer that a long database outage has filled."""
    while len(mapping) > limit:
        del mapping[next(iter(mapping))]


class Pending:
    """Samples waiting in memory for the next write."""

    def __init__(self):
        self.minutes = {}     # minute start -> [sums of CLOCK_FIELDS..., samples]
        self.cells = {}       # (device, day, az, el) -> [total, samples, peak]
        self.series = {}      # (subject, name, bucket start) -> [sum, samples]
        self.events = []      # (track, time, value) whenever a fix or the clock source changes
        self.identities = set()  # durable (raw subject, resolved label) observations
        self.satellites = {}  # (device, sat) -> [gnss, first, last, peak, used seconds, seen seconds]
        self.tracks = {}      # (device, sat, bucket start) -> (az, el, used)
        self.scatter = {}     # (device, day, x, y) -> fixes
        self.resets = set()   # devices whose scatter starts again around a new origin
        self.records = {}     # key -> (value, time, detail)

    def record(self, key, value, when, detail=""):
        best = self.records.get(key)
        if best is None or (value < best[0] if key in LOWER_IS_BETTER else value > best[0]):
            self.records[key] = (value, int(when), str(detail)[:200])

    def absorb(self, other):
        """Take back a batch that could not be stored. It is older than what is here."""
        for t, entry in other.minutes.items():
            self.minutes.setdefault(t, entry)
        for key, (total, samples, peak) in other.cells.items():
            cell = self.cells.setdefault(key, [0.0, 0, 0.0])
            cell[0] += total
            cell[1] += samples
            cell[2] = max(cell[2], peak)
        for key, entry in other.series.items():
            self.series.setdefault(key, entry)
        self.events[:0] = other.events
        self.identities.update(other.identities)
        for key, (gnss, first, last, peak, used, seen) in other.satellites.items():
            mine = self.satellites.setdefault(key, [gnss, first, last, 0.0, 0.0, 0.0])
            mine[1], mine[2], mine[3] = min(mine[1], first), max(mine[2], last), max(mine[3], peak)
            mine[4] += used
            mine[5] += seen
        for key, point in other.tracks.items():
            self.tracks.setdefault(key, point)
        for key, count in other.scatter.items():
            self.scatter[key] = self.scatter.get(key, 0) + count
        self.resets |= other.resets
        for key, (value, when, detail) in other.records.items():
            self.record(key, value, when, detail)
        trim(self.minutes, MAX_PENDING_MINUTES)
        trim(self.series, 40000)
        trim(self.tracks, 40000)
        trim(self.scatter, 100000)
        del self.events[:-5000]


class History:
    def __init__(self, target, runtime, days=7.0, long_days=365.0, host=None, clock=time.time, state=None,
                 chrony=True):
        # Whether the collector found Chrony at its start. Without it, nothing about the
        # clock is recorded, read back or published, even if earlier history holds some.
        self.chrony = chrony
        self.database = Database(target)
        self.runtime = Path(runtime)
        self.days = days
        self.long_days = long_days
        self.host = (host or socket.gethostname().split(".")[0])[:64]
        self.clock = clock
        self.lock = threading.Lock()
        self.pending = Pending()
        self.current = {}     # track -> latest value for the fix of each receiver and the clock source
        self.devices = set()
        self.labels = {}      # source subject -> the name Chrony shows for it
        # Where each antenna is, so the database holds offsets and never coordinates.
        folder = Path(state) if state else (self.runtime if self.database.mysql else Path(target).parent)
        self.origin_file = folder / "origins.json"
        self.origins = None
        self.started = clock()
        self.resumed = False
        self.previous_tracks = {}
        self.last_sample = 0
        self.last_rollup = 0
        self.last_error = None

    # Called from the collector, once a second or so. Must stay cheap.
    def observe(self, devices, chrony):
        now = self.clock()
        if now < EARLIEST_CLOCK or now - self.last_sample < SAMPLE_SECONDS:
            return
        elapsed = min(now - self.last_sample, 2 * SAMPLE_SECONDS) if self.last_sample else SAMPLE_SECONDS
        self.last_sample = now
        with self.lock:
            self.observe_clock(now, chrony)
            self.devices.update(str(device)[:120] for device in list(devices)[:16 - len(self.devices)])
            for device in self.devices:
                self.observe_device(now, elapsed, device, devices.get(device) or {})

    def add(self, subject, name, now, value):
        entry = self.pending.series.setdefault((subject, name, int(now // SERIES_SECONDS) * SERIES_SECONDS), [0.0, 0])
        entry[0] += value
        entry[1] += 1

    def change(self, track, now, value):
        """Note the state of a timeline track, recording an event when it differs."""
        value = str(value)[:120]
        if self.current.get(track) != value:
            self.current[track] = value
            self.pending.events.append((track, int(now), value))

    def observe_clock(self, now, chrony):
        pending = self.pending
        if chrony is None or not self.chrony:   # Chrony is not installed, so there is no clock to follow.
            return
        if all(finite(chrony.get(field)) for field in CLOCK_FIELDS):
            entry = pending.minutes.setdefault(int(now // 60) * 60, [0.0] * len(CLOCK_FIELDS) + [0])
            for index, field in enumerate(CLOCK_FIELDS):
                entry[index] += chrony[field]
            entry[-1] += 1
            trim(pending.minutes, MAX_PENDING_MINUTES)
        selected = ""
        sources = chrony.get("sources")
        for source in sources if isinstance(sources, list) else []:
            name = str(source.get("name") or "")
            if not name:
                continue
            subject = "source " + str(source.get("address") or name)[:100]
            self.labels[subject] = name
            trim(self.labels, 64)
            if name != subject[7:] or source.get("mode") == "#" or not source.get("address"):
                # Numeric-only network samples do not establish a hostname.
                try:
                    ipaddress.ip_address(name)
                except ValueError:
                    self.pending.identities.add((subject, name[:255]))
            if isinstance(source.get("reach"), int):
                self.add(subject, "reach", now, bin(source["reach"] & 255).count("1") / 8)
            for field, key in (("offset", "adjusted"), ("error", "error")):
                if finite(source.get(key)):
                    self.add(subject, field, now, source[key])
            if source.get("state") == "*":
                selected = name
        # A failed query says nothing about the clock. A successful tracking
        # report can also precede a source change between the two chronyc calls.
        if chrony.get("error") or not isinstance(sources, list):
            selected = "gap"
        elif chrony.get("leap") == "Not synchronised":
            selected = ""
        elif not selected and chrony.get("leap") in ("Normal", "Insert second", "Delete second"):
            selected = "Synchronized (source unknown)"
        self.change("clock", now, selected)

    def observe_device(self, now, elapsed, device, reports):
        pending = self.pending
        tpv, sky = reports.get("TPV") or {}, reports.get("SKY")
        mode = tpv.get("mode")
        self.change("fix " + device, now, {2: "2D", 3: "3D"}.get(mode, "none"))
        if isinstance(sky, dict):
            listed = sky.get("satellites")
            sats = {}  # key -> [gnss, used, az, el, strongest signal]
            day = int(now // 86400)
            for satellite in listed if isinstance(listed, list) else []:
                key, gnss = identify(satellite)
                az, el, ss = satellite.get("az"), satellite.get("el"), satellite.get("ss")
                placed = finite(az) and finite(el) and 0 <= az <= 360 and 0 <= el <= 90
                heard = finite(ss) and ss > 0
                if placed and heard:
                    cell = pending.cells.setdefault(
                        (device, day, int(az % 360 // AZ_STEP), min(int(el // EL_STEP), 90 // EL_STEP - 1)),
                        [0.0, 0, 0.0])
                    cell[0] += ss
                    cell[1] += 1
                    cell[2] = max(cell[2], ss)
                if key is None:
                    continue
                entry = sats.setdefault(key, [gnss, False, None, None, 0.0])
                entry[1] = entry[1] or satellite.get("used") is True
                if placed:
                    entry[2], entry[3] = az, el
                if heard:
                    entry[4] = max(entry[4], ss)
            if isinstance(listed, list):
                self.add(device, "seen", now, len(sats))
                self.add(device, "used", now, sum(1 for entry in sats.values() if entry[1]))
                for gnss in {entry[0] for entry in sats.values()}:
                    members = [entry for entry in sats.values() if entry[0] == gnss]
                    self.add(device, "seen.%d" % gnss, now, len(members))
                    self.add(device, "used.%d" % gnss, now, sum(1 for entry in members if entry[1]))
                used = sum(1 for entry in sats.values() if entry[1])
                if used:
                    pending.record("used", used, now, device)
            for name in ("pdop", "hdop"):
                if finite(sky.get(name)) and 0 < sky[name] < 99:
                    self.add(device, name, now, sky[name])
            if mode in (2, 3) and finite(sky.get("pdop")) and 0 < sky["pdop"] < 99:
                pending.record("pdop", sky["pdop"], now, device)
            bucket = int(now // TRACK_STEP) * TRACK_STEP
            for key, (gnss, used, az, el, ss) in sats.items():
                entry = pending.satellites.setdefault((device, key), [gnss, int(now), int(now), 0.0, 0.0, 0.0])
                entry[2], entry[3] = int(now), max(entry[3], ss)
                entry[4] += elapsed if used else 0
                entry[5] += elapsed
                if ss:
                    pending.record("signal", ss, now, key)
                if az is not None:
                    pending.tracks[(device, key, bucket)] = (round(az, 1), round(el, 1), int(used))
            trim(pending.tracks, 40000)
        lat, lon = tpv.get("lat"), tpv.get("lon")
        if mode in (2, 3) and finite(lat) and finite(lon) and abs(lat) <= 90 and abs(lon) <= 180:
            self.observe_position(now, device, lat, lon)

    def observe_position(self, now, device, lat, lon):
        if self.origins is None:
            try:
                self.origins = {str(key): (float(a), float(b))
                                for key, (a, b) in json.loads(self.origin_file.read_text()).items()}
            except (OSError, ValueError, TypeError, AttributeError):
                self.origins = {}
        for attempt in (1, 2):
            origin = self.origins.get(device)
            if origin is not None:
                north = (lat - origin[0]) * 111320
                east = (lon - origin[1]) * 111320 * math.cos(math.radians(origin[0]))
                if math.hypot(north, east) <= MOVED_METRES:
                    break
            # A new or moved antenna: start its scatter again around this fix.
            self.origins[device] = (lat, lon)
            self.pending.resets.add(device)
            for key in [key for key in self.pending.scatter if key[0] == device]:
                del self.pending.scatter[key]
            try:
                self.origin_file.parent.mkdir(parents=True, exist_ok=True)
                self.origin_file.write_text(json.dumps(self.origins))
            except OSError:
                pass
        x, y = round(east / SCATTER_CELL), round(north / SCATTER_CELL)
        key = (device, int(now // 86400), x, y)
        self.pending.scatter[key] = self.pending.scatter.get(key, 0) + 1
        trim(self.pending.scatter, 100000)

    def take(self):
        """Hand over what is ready to store, leaving the minute and bucket still being filled."""
        now = self.clock()
        minute, bucket = int(now // 60) * 60, int(now // SERIES_SECONDS) * SERIES_SECONDS
        batch = Pending()
        with self.lock:
            mine, self.pending = self.pending, Pending()
            self.pending.minutes = {t: entry for t, entry in mine.minutes.items() if t >= minute}
            self.pending.series = {key: entry for key, entry in mine.series.items() if key[2] >= bucket}
            batch.__dict__.update(mine.__dict__)
            batch.minutes = {t: entry for t, entry in mine.minutes.items() if t < minute}
            batch.series = {key: entry for key, entry in mine.series.items() if key[2] < bucket}
        # A system with no satellites in a sample adds nothing, so count it against every sample.
        for (subject, name, start), entry in batch.series.items():
            if name.startswith(("seen.", "used.")):
                entry[1] = batch.series[(subject, "seen", start)][1]
        return batch

    def give_back(self, batch):
        with self.lock:
            self.pending.absorb(batch)

    def merge(self, table, keys, rows, combine):
        """Add rows to the totals already stored: rows is {group: {key: values}}."""
        db, host = self.database, self.host
        group_names, key_names, value_names = keys
        for group, added in rows.items():
            stored = {row[:len(key_names)]: row[len(key_names):] for row in db.run(
                "SELECT %s FROM %s WHERE host = ? AND %s" % (
                    ", ".join(key_names + value_names), table, " AND ".join(n + " = ?" for n in group_names)),
                (host, *group))}
            merged = [(host, *group, *key, *combine(stored.get(key), values)) for key, values in added.items()]
            names = ("host",) + group_names + key_names + value_names
            db.run("REPLACE INTO %s (%s) VALUES (%s)" % (table, ", ".join(names), ", ".join("?" * len(names))),
                   merged, many=True)

    def store(self, batch):
        db, host = self.database, self.host
        db.connect()
        now = int(self.clock())
        if self.chrony:
            identities = set(batch.identities)
            if not self.resumed:
                # Seed only previously unassociated numeric series from the current
                # local hosts file, so old names survive subsequent address changes.
                labels, _ = host_names()
                known = {subject for subject, in db.run(
                    "SELECT DISTINCT subject FROM pisky_source_name WHERE host = ?", (host,))}
                known.update(subject for subject, _ in identities)
                for table in ("pisky_series_recent", "pisky_series_day"):
                    for subject, in db.run("SELECT DISTINCT subject FROM " + table +
                                           " WHERE host = ? AND subject LIKE 'source %'", (host,)):
                        try:
                            address = str(ipaddress.ip_address(subject[7:]))
                        except ValueError:
                            continue
                        if subject not in known and address in labels:
                            identities.add((subject, labels[address][:255]))
            if identities:
                db.run("REPLACE INTO pisky_source_name (host, subject, label) VALUES (?, ?, ?)",
                       [(host, subject, label) for subject, label in sorted(identities)], many=True)
        if not self.resumed:
            # If the collector was away, close every timeline track at the last write before it stopped.
            beat = db.run("SELECT t FROM pisky_mark WHERE host = ? AND name = ?", (host, "heartbeat"))
            if beat:
                tracks = db.run("SELECT DISTINCT track FROM pisky_event WHERE host = ?", (host,))
                self.previous_tracks = {track: int(beat[0][0]) for (track,) in tracks}
        # A removed receiver must not accrue a record indefinitely after a restart.
        previous = self.previous_tracks.copy()
        for track, t, _ in batch.events:
            if track in previous and t - previous[track] <= GAP_SECONDS:
                previous.pop(track)
        expired = [(host, track, t, "gap") for track, t in previous.items() if now - t > GAP_SECONDS]
        if expired:
            db.run("REPLACE INTO pisky_event (host, track, t, value) VALUES (?, ?, ?, ?)", expired, many=True)
            previous.clear()
        rows = [(host, t, *(entry[i] / entry[-1] for i in range(len(CLOCK_FIELDS))), entry[-1])
                for t, entry in sorted(batch.minutes.items())]
        if rows:
            db.run("REPLACE INTO pisky_clock_minute (host, t, correction, rms, frequency, skew, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)", rows, many=True)
        rows = [(host, subject, name, t, total / samples, samples)
                for (subject, name, t), (total, samples) in batch.series.items() if samples]
        if rows:
            db.run("REPLACE INTO pisky_series_recent (host, subject, name, t, value, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?)", rows, many=True)
        if batch.events:
            db.run("REPLACE INTO pisky_event (host, track, t, value) VALUES (?, ?, ?, ?)",
                   [(host, *event) for event in batch.events], many=True)
        if batch.tracks:
            db.run("REPLACE INTO pisky_track (host, device, sat, t, az, el, used) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [(host, *key, *point) for key, point in batch.tracks.items()], many=True)

        groups = {}
        for (device, day, az, el), cell in batch.cells.items():
            groups.setdefault((device, day), {})[(az, el)] = cell
        self.merge("pisky_sky_day", (("device", "day"), ("az", "el"), ("total", "samples", "peak")), groups,
                   lambda old, new: (new[0] + old[0], new[1] + old[1], max(new[2], old[2])) if old else tuple(new))
        groups = {}
        for (device, sat), entry in batch.satellites.items():
            groups.setdefault((device,), {})[(sat,)] = entry
        self.merge("pisky_satellite", (("device",), ("sat",),
                                       ("gnss", "first_seen", "last_seen", "peak", "used_seconds", "seen_seconds")),
                   groups, lambda old, new: (new[0], min(new[1], old[1]), max(new[2], old[2]), max(new[3], old[3]),
                                             new[4] + old[4], new[5] + old[5]) if old else tuple(new))
        for device in batch.resets:
            db.run("DELETE FROM pisky_scatter WHERE host = ? AND device = ?", (host, device))
        groups = {}
        for (device, day, x, y), count in batch.scatter.items():
            if abs(x) <= SCATTER_LIMIT and abs(y) <= SCATTER_LIMIT:
                groups.setdefault((device, day), {})[(x, y)] = (count,)
        self.merge("pisky_scatter", (("device", "day"), ("x", "y"), ("samples",)), groups,
                   lambda old, new: (new[0] + old[0],) if old else new)

        if batch.records:
            stored = {name: value for name, value in db.run(
                "SELECT name, value FROM pisky_mark WHERE host = ? AND name LIKE 'record:%'", (host,))}
            better = []
            for key, (value, when, detail) in batch.records.items():
                old = stored.get("record:" + key)
                if old is None or (value < old if key in LOWER_IS_BETTER else value > old):
                    better.append((host, "record:" + key, float(value), when, detail))
            db.run("REPLACE INTO pisky_mark (host, name, value, t, detail) VALUES (?, ?, ?, ?, ?)", better, many=True)
        db.run("REPLACE INTO pisky_mark (host, name, value, t, detail) VALUES (?, ?, ?, ?, ?)",
               (host, "heartbeat", 0.0, now, ""))
        db.commit()
        self.resumed = True
        self.previous_tracks = previous

    def maintain(self, now):
        """Fold recent rows into longer ones and drop what is older than the retention."""
        db, host = self.database, self.host
        horizon, long_horizon = int(now - self.days * 86400), int(now - max(self.days, self.long_days) * 86400)
        # Keep the last two hours at minute resolution. Fold completed older
        # blocks in this transaction, preserving the weight of incomplete minutes.
        cutoff = (int(now) - 7200) // 300 * 300
        lower = max(horizon, (int(self.last_rollup) - 7200) // 300 * 300)
        blocks = db.run(
            "SELECT subject, name, t - t % 300, SUM(value * samples) / SUM(samples), SUM(samples) "
            "FROM pisky_series_recent WHERE host = ? AND t >= ? AND t < ? "
            "GROUP BY subject, name, t - t % 300 HAVING MAX(t % 300) > 0", (host, lower, cutoff))
        if blocks:
            db.run("DELETE FROM pisky_series_recent WHERE host = ? AND t >= ? AND t < ? AND t % 300 <> 0",
                   (host, lower, cutoff))
            db.run("REPLACE INTO pisky_series_recent (host, subject, name, t, value, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?)", [(host, *row) for row in blocks], many=True)
        # Only fold periods whose rows have not started to expire, or a part would replace the whole.
        hours = max(int(now - 26 * 3600) // 3600 * 3600, -(-horizon // 3600) * 3600)
        db.run("REPLACE INTO pisky_clock_hour (host, t, correction, rms, frequency, skew, samples) "
               "SELECT host, t - t % 3600, AVG(correction), AVG(rms), AVG(frequency), AVG(skew), SUM(samples) "
               "FROM pisky_clock_minute WHERE host = ? AND t >= ? GROUP BY host, t - t % 3600", (host, hours))
        days = max(int(now - 2 * 86400) // 86400 * 86400, -(-horizon // 86400) * 86400)
        db.run("REPLACE INTO pisky_series_day (host, subject, name, t, value, samples) "
               "SELECT host, subject, name, t - t % 86400, SUM(value * samples) / SUM(samples), SUM(samples) "
               "FROM pisky_series_recent WHERE host = ? AND t >= ? GROUP BY host, subject, name, t - t % 86400",
               (host, days))
        db.run("DELETE FROM pisky_clock_minute WHERE host = ? AND t < ?", (host, horizon))
        db.run("DELETE FROM pisky_clock_hour WHERE host = ? AND t < ?", (host, int(now - self.long_days * 86400)))
        db.run("DELETE FROM pisky_series_recent WHERE host = ? AND t < ?", (host, horizon))
        db.run("DELETE FROM pisky_series_day WHERE host = ? AND t < ?", (host, int(now - self.long_days * 86400)))
        first_day = int(horizon // 86400)
        db.run("DELETE FROM pisky_sky_day WHERE host = ? AND day < ?", (host, first_day))
        db.run("DELETE FROM pisky_scatter WHERE host = ? AND day < ?", (host, first_day))
        db.run("DELETE FROM pisky_track WHERE host = ? AND t < ?", (host, int(now - TRACK_SECONDS)))
        db.run("DELETE FROM pisky_satellite WHERE host = ? AND last_seen < ?", (host, long_horizon))
        # Keep the last event before the horizon: it says what each track was doing when the window opens.
        for track, last in db.run("SELECT track, MAX(t) FROM pisky_event WHERE host = ? AND t <= ? GROUP BY track",
                                  (host, horizon)):
            db.run("DELETE FROM pisky_event WHERE host = ? AND track = ? AND t < ?", (host, track, int(last)))
        db.commit()

    def oldest(self):
        """The time of the earliest stored value, or None when nothing is stored."""
        def first(clock, values):
            # Without Chrony only the receivers' values count, not the clock's or its sources'.
            queries = ["SELECT MIN(t) FROM %s WHERE host = ?" % clock] if self.chrony else []
            queries.append("SELECT MIN(t) FROM %s WHERE host = ?%s" % (
                values, "" if self.chrony else " AND subject NOT LIKE 'source %'"))
            times = [row[0][0] for row in (self.database.run(query, (self.host,)) for query in queries)
                     if row and row[0][0] is not None]
            return int(min(times)) if times else None
        recent, long = first("pisky_clock_minute", "pisky_series_recent"), first("pisky_clock_hour", "pisky_series_day")
        # A long-term row is stamped with the start of its hour or day, so it only counts
        # as older than the detailed rows when it is older by more than that.
        if recent is None or (long is not None and long + 86400 <= recent):
            return long
        return recent

    def periods(self, now):
        """The periods to offer: each one that shows more than the period before it."""
        oldest = self.oldest()
        # Nothing older than the retention is kept, however the clock or the settings moved.
        kept = max(self.days, self.long_days) * 86400
        age = 0 if oldest is None else min(now - oldest, kept)
        return [period for index, period in enumerate(PERIODS) if index == 0 or age > PERIODS[index - 1][2]]

    def series(self, table, now, since, step):
        if not self.chrony:
            return {"step": step, "points": []}
        rows = self.database.run(
            "SELECT t - t %% %d, AVG(correction), AVG(rms), AVG(frequency), AVG(skew) FROM %s "
            "WHERE host = ? AND t >= ? AND t < ? GROUP BY t - t %% %d ORDER BY 1" % (step, table, step),
            (self.host, math.ceil(since / step) * step, int(now)))
        tidy = lambda value: None if value is None else float("%.5g" % value)
        return {"step": step, "points": [[int(t), *map(tidy, values)] for t, *values in rows]}

    def detail(self, table, now, since, step, names=None):
        """Satellite counts, DOP and per-source values on one shared time axis."""
        start = math.ceil(since / step) * step
        count = max(0, math.ceil((int(now) - start) / step))
        gps, sources = {}, {}
        # Old histories include numeric addresses, hostnames and both address families
        # for a single peer. Merge those logical sources when publishing, retaining
        # the original address/name keys and sample counts in storage.
        labels, canonical = names if names is not None else self.identity_names()
        source_totals = {}
        rows = self.database.run(
                "SELECT subject, name, t - t %% %d, SUM(value * samples), SUM(samples) FROM %s "
                "WHERE host = ? AND t >= ? AND t < ? GROUP BY subject, name, t - t %% %d" % (step, table, step),
                (self.host, start, int(now)))
        for subject, name, t, total, samples in rows:
            index = (int(t) - start) // step
            if total is None or not samples or not 0 <= index < count:
                continue
            if subject.startswith("source "):
                if not self.chrony:
                    continue
                key = subject[7:]
                try:
                    key = str(ipaddress.ip_address(key))
                except ValueError:
                    key = canonical.get(key.rstrip(".").casefold(), key)
                else:
                    key = canonical.get(key, key)
                entry = source_totals.setdefault((key, name, index), [0.0, 0])
                entry[0] += float(total)
                entry[1] += int(samples)
            else:
                group = gps.setdefault(subject, {})
                group.setdefault(name, [None] * count)[index] = float("%.4g" % (float(total) / int(samples)))
        for (key, name, index), (total, samples) in source_totals.items():
            group = sources.setdefault(key, {"label": labels.get(key, key)})
            group.setdefault(name, [None] * count)[index] = float("%.4g" % (total / samples))
        return {"start": start, "step": step, "gps": gps, "sources": sources}

    def timeline(self, now, since, records):
        events = {}
        for track, t, value in self.database.run(
                "SELECT track, t, value FROM pisky_event WHERE host = ? ORDER BY track, t", (self.host,)):
            if track == "clock" and not self.chrony:
                continue
            changes = events.setdefault(track, [])
            if t <= now and (not changes or changes[-1][1] != value):
                changes.append((int(t), value))
        # Until a track returns, show only the time actually observed.
        for track, beat in self.previous_tracks.items():
            if events.get(track) and events[track][-1][1] != "gap":
                events[track].append((beat, "gap"))
        result = []
        original = records.copy()
        for track, changes in sorted(events.items()):
            # Use the same unthinned transitions as the timeline, including
            # runs spanning short restarts and switches between healthy sources.
            key = "sync" if track == "clock" else "fix"
            start = None
            for t, value in changes + [(int(now), "gap")]:
                active = value not in ("", "gap") if key == "sync" else value == "3D"
                if active and start is None:
                    start, detail = t, value if key == "sync" else track[4:]
                elif active and key == "sync" and value != detail:
                    detail = "Multiple sources"
                elif not active and start is not None:
                    duration = t - start
                    if duration > records.get(key, [0])[0]:
                        records[key] = [duration, t, detail]
                    start = None
            # Only a track that flaps is thinned, to changes far enough apart to draw.
            limit = (now - since) / 1500 if len(changes) > 1500 else 0
            segments = [[int(since), "gap"]]
            for t, value in changes:
                t = max(int(since), t)
                if t - segments[-1][0] <= limit:
                    segments[-1][1] = value
                else:
                    segments.append([t, value])
                if len(segments) > 1 and segments[-2][1] == segments[-1][1]:
                    segments.pop()
            if any(value != "gap" for _, value in segments):
                result.append({"key": track, "label": "Clock source" if track == "clock" else track[4:],
                               "segments": segments})
        for key in ("sync", "fix"):
            if records.get(key) != original.get(key):
                self.database.run("REPLACE INTO pisky_mark (host, name, value, t, detail) "
                                  "VALUES (?, ?, ?, ?, ?)", (self.host, "record:" + key, *records[key]))
        return result

    def identity_names(self):
        historical = self.database.run("SELECT subject, label FROM pisky_source_name WHERE host = ?", (self.host,))
        return source_names(self.labels.copy(), historical=historical)

    def report(self, now):
        db, host = self.database, self.host
        span = self.days * 86400
        ranges = []
        names = self.identity_names() if self.chrony else ({}, {})
        for key, label, seconds in self.periods(now):
            # Recent periods read the detailed rows; longer ones read the long-term averages.
            recent = seconds <= span
            clock, values = ("pisky_clock_minute", "pisky_series_recent") if recent else \
                ("pisky_clock_hour", "pisky_series_day")
            resolution = SERIES_SECONDS if key == "2h" else 300
            ranges.append({"key": key, "label": label, "seconds": seconds,
                           **self.series(clock, now, int(now) - seconds, spacing(seconds, 60 if recent else 3600)),
                           "detail": self.detail(values, now, int(now) - seconds,
                                                 spacing(seconds, resolution if recent else 86400), names)})
        sky, first_day = {}, int((now - span) // 86400)
        for device, az, el, total, samples, peak in db.run(
                "SELECT device, az, el, SUM(total), SUM(samples), MAX(peak) FROM pisky_sky_day "
                "WHERE host = ? AND day >= ? GROUP BY device, az, el", (host, first_day)):
            samples = int(samples or 0)
            if samples:
                sky.setdefault(device, []).append(
                    [int(az), int(el), round(float(total) / samples, 1), samples, round(float(peak), 1)])
        satellites, tracks, scatter = {}, {}, {}
        for device, sat, gnss, first, last, peak, used, seen in db.run(
                "SELECT device, sat, gnss, first_seen, last_seen, peak, used_seconds, seen_seconds "
                "FROM pisky_satellite WHERE host = ? ORDER BY device, sat", (host,)):
            satellites.setdefault(device, []).append(
                [sat, int(gnss), int(first), int(last), round(float(peak), 1), int(used), int(seen)])
        for device, sat, t, az, el, used in db.run(
                "SELECT device, sat, t, az, el, used FROM pisky_track WHERE host = ? AND t >= ? "
                "ORDER BY device, sat, t", (host, int(now - TRACK_SECONDS))):
            tracks.setdefault(device, {}).setdefault(sat, []).append([int(t), float(az), float(el), int(used)])
        for device, x, y, samples in db.run(
                "SELECT device, x, y, SUM(samples) FROM pisky_scatter WHERE host = ? AND day >= ? "
                "GROUP BY device, x, y", (host, first_day)):
            scatter.setdefault(device, []).append([int(x), int(y), int(samples)])
        records = {name[7:]: [float(value), int(t), detail] for name, value, t, detail in db.run(
            "SELECT name, value, t, detail FROM pisky_mark WHERE host = ? AND name LIKE 'record:%'", (host,))}
        timeline = self.timeline(int(now), int(now - span), records)
        if not self.chrony:
            records.pop("sync", None)
        db.commit()
        return {"generated": int(now), "host": host, "store": db.describe(), "days": self.days,
                "chrony": self.chrony,
                "fields": list(CLOCK_FIELDS), "ranges": ranges,
                "sky": {"azStep": AZ_STEP, "elStep": EL_STEP, "devices": sky},
                "timeline": {"seconds": int(span), "tracks": timeline},
                "satellites": satellites,
                "tracks": {"seconds": TRACK_SECONDS, "step": TRACK_STEP, "devices": tracks},
                "scatter": {"cell": SCATTER_CELL, "devices": scatter},
                "records": records}

    def publish(self, payload):
        tmp = self.runtime / "history.tmp"
        tmp.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
        os.replace(tmp, self.runtime / "history.json")

    def flush(self):
        """Write pending samples and refresh history.json. Returns True when stored."""
        now = self.clock()
        batch = self.take()
        try:
            self.store(batch)
            batch = None
            if now - self.last_rollup >= 600:
                self.maintain(now)
                self.last_rollup = now
            payload = self.report(now)
            if self.last_error:
                print("History is being stored again.", flush=True)
            self.last_error = None
        except Exception as error:  # Any database fault: keep the samples and try again.
            self.database.close()
            if batch is not None:
                self.give_back(batch)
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


def configured(runtime, environ=os.environ, chrony=True):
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
    days = number_setting("HISTORY_DAYS", 7.0, 1, environ)
    long_days = number_setting("HISTORY_LONG_DAYS", 365.0, 0, environ)
    return History(target, runtime, days, long_days, state=environ.get("STATE_DIRECTORY", "").split(":")[0] or None,
                   chrony=chrony)

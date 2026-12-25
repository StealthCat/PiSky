"""Read local chronyd monitoring reports without delaying gpsd."""
import csv
from concurrent.futures import ThreadPoolExecutor
import glob
import ipaddress
import math
import os
import shutil
import socket
import subprocess
import time

_latest = (0, {"error": "Waiting for Chrony"})
_resolver = ThreadPoolExecutor(max_workers=4, thread_name_prefix="source-name")
_lookups = {}
CONFIGS = ("/etc/chrony/chrony.conf", "/etc/chrony.conf")
PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin"


def installed():
    """Tell whether this system has the chronyc client the reports come from."""
    return shutil.which("chronyc", path=PATH) is not None


def resolve_name(address):
    try:
        return socket.gethostbyaddr(address)[0] or address
    except (OSError, UnicodeError):
        return address


def named_sources(sources, now):
    """Publish completed host lookups without blocking either collector."""
    active = set()
    result = []
    for source in sources:
        address = source["name"]
        if source["mode"] not in ("^", "="):
            result.append(source)
            continue
        try:
            ipaddress.ip_address(address)
        except ValueError:
            result.append(source)
            continue
        active.add(address)
        name, expires, pending = _lookups.get(address, (address, 0, None))
        if pending is not None and pending.done():
            name = pending.result()
            expires = now + (60 if name == address else 300)
            pending = None
        if pending is None and now >= expires:
            pending = _resolver.submit(resolve_name, address)
        _lookups[address] = name, expires, pending
        result.append({**source, "name": name, "address": str(ipaddress.ip_address(address))})
    for address in _lookups.keys() - active:
        _, _, pending = _lookups.pop(address)
        if pending is not None:
            pending.cancel()
    return result


def address_key(name):
    try:
        return str(ipaddress.ip_address(name))
    except ValueError:
        return name.lower()


def noselect_sources(paths=None):
    """Find the sources that Chrony's configuration marks noselect."""
    names, refids, clocks, seen = set(), set(), 0, set()

    def read(path, sources_only=False):
        nonlocal clocks
        path = os.path.abspath(path)
        if path in seen:
            return
        seen.add(path)
        try:
            with open(path, encoding="utf-8", errors="replace") as file:
                lines = file.read().splitlines()
        except OSError:
            return
        for line in lines:
            words = line.split()
            if not words or words[0][0] in "#%;!":
                continue
            directive, options = words[0].lower(), [word.lower() for word in words[2:]]
            if directive in ("server", "pool", "peer") and len(words) > 1:
                if "noselect" in options:
                    names.add(address_key(words[1]))
            elif sources_only:
                continue
            elif directive == "refclock" and len(words) > 2:
                refid = "%.3s%d" % (words[1], clocks % 10)
                if "refid" in options[:-1]:
                    refid = words[options.index("refid") + 3]
                clocks += 1
                if "noselect" in options:
                    refids.add(refid)
            elif directive == "include" and len(words) > 1:
                for match in sorted(glob.glob(words[1])):
                    read(match)
            elif directive in ("confdir", "sourcedir"):
                suffix = ".conf" if directive == "confdir" else ".sources"
                files = {}
                for folder in reversed(words[1:]):
                    for match in glob.glob(os.path.join(glob.escape(folder), "*" + suffix)):
                        files[os.path.basename(match)] = match
                for name in sorted(files):
                    read(files[name], directive == "sourcedir")

    for path in paths or CONFIGS:
        read(path)
    return names, refids


def mark_noselect(sources, configured):
    """Flag noselect sources, matching servers by their configured names."""
    names, refids = noselect_sources()
    if len(configured) != len(sources):
        configured = sources
    for source, original in zip(sources, configured):
        if source["mode"] == "#":
            source["noselect"] = source["name"] in refids
        else:
            known = {address_key(source["name"])}
            if original["mode"] == source["mode"]:
                known.add(address_key(original["name"]))
            source["noselect"] = not names.isdisjoint(known)
    return sources


def query(command, names="-n"):
    output = subprocess.run(
        ["chronyc", names, "-c", command], check=True, capture_output=True,
        text=True, timeout=3, env={"LC_ALL": "C", "PATH": PATH}
    ).stdout
    return list(csv.reader(output.splitlines()))


def numeric(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Invalid Chrony number")
    return result


def parse_source(row):
    mode, state, name, stratum, poll, reach, age, adjusted, measured, error = row[:10]
    age = int(age) if age.isdigit() and int(age) < 2**31 else None
    return {
        "mode": mode, "state": state, "name": name, "stratum": int(stratum),
        "poll": int(poll), "reach": int(reach, 8), "age": age,
        "adjusted": numeric(adjusted) if age is not None else None,
        "measured": numeric(measured) if age is not None else None,
        "error": numeric(error) if age is not None else None,
    }


def configured_sources():
    """Read sources under their configured names, which chronyc 4 can report."""
    try:
        return [parse_source(source) for source in query("sources", "-N")]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, csv.Error):
        return []


def read_status():
    try:
        row = query("tracking")[0]
        sources = [parse_source(source) for source in query("sources")]
        fields = ("referenceTime", "correction", "last", "rms", "frequency",
                  "residual", "skew", "delay", "dispersion", "interval")
        return {
            "reference": row[0], "stratum": int(row[2]), "leap": row[13],
            **dict(zip(fields, map(numeric, row[3:13]))),
            "sources": mark_noselect(sources, configured_sources()),
        }
    except FileNotFoundError:
        return {"error": "chronyc is missing. Install the Chrony client on this Pi."}
    except (OSError, subprocess.SubprocessError):
        return {"error": "Cannot reach chronyd. Check the local Chrony service and monitoring access."}
    except (ValueError, IndexError, csv.Error):
        return {"error": "Unexpected chronyc output. Check chronyc -c tracking and chronyc -c sources."}


def monitor():
    global _latest
    while True:
        status = read_status()
        _latest = (time.monotonic(), status)
        time.sleep(5)


def snapshot():
    when, status = _latest
    if when and time.monotonic() - when > 15:
        return {"error": "Chrony reports stopped updating."}
    if "sources" in status:
        return {**status, "sources": named_sources(status["sources"], time.monotonic())}
    return status

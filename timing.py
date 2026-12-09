"""Read local chronyd monitoring reports without delaying gpsd."""
import csv
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import math
import socket
import subprocess
import time

_latest = (0, {"error": "Waiting for Chrony"})
_resolver = ThreadPoolExecutor(max_workers=4, thread_name_prefix="source-name")
_lookups = {}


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
        result.append({**source, "name": name})
    for address in _lookups.keys() - active:
        _, _, pending = _lookups.pop(address)
        if pending is not None:
            pending.cancel()
    return result


def query(command):
    output = subprocess.run(
        ["chronyc", "-n", "-c", command], check=True, capture_output=True,
        text=True, timeout=3, env={"LC_ALL": "C", "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin"}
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


def read_status():
    try:
        row = query("tracking")[0]
        fields = ("referenceTime", "correction", "last", "rms", "frequency",
                  "residual", "skew", "delay", "dispersion", "interval")
        return {
            "reference": row[0], "stratum": int(row[2]), "leap": row[13],
            **dict(zip(fields, map(numeric, row[3:13]))),
            "sources": [parse_source(source) for source in query("sources")],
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

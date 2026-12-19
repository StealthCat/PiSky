"""Publish gpsd sky and fix reports to a RAM-backed web server endpoint."""
import json
import math
import os
from pathlib import Path
import socket
import threading
import time

import history
import timing

ROOT = Path(os.environ.get("RUNTIME_DIRECTORY", "/run/pi-sky"))
DEVICE = os.environ.get("GPSD_DEVICE", "")
MAX_AGE = 20
# Checked once per start, so installing or removing Chrony needs a service restart.
CHRONY = timing.installed()


def hold_seconds(value, default=30.0):
    """Read SATELLITE_HOLD, keeping the default when the setting is unusable."""
    if value is None or not value.strip():
        return default
    try:
        seconds = float(value)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds) or seconds < 0:
        print("Ignoring SATELLITE_HOLD=%r: expected a number of seconds, using %g."
              % (value, default), flush=True)
        return default
    return seconds


HOLD = hold_seconds(os.environ.get("SATELLITE_HOLD"))
HISTORY = None


def satellite_key(satellite):
    if "gnssid" in satellite and "svid" in satellite:
        return "%s:%s:%s" % (satellite["gnssid"], satellite["svid"], satellite.get("sigid"))
    return "PRN:%s" % satellite.get("PRN")


def update_report(devices, device, report, now):
    kind = report["class"]
    fields = devices.setdefault(device, {}).setdefault(kind, {})
    if kind == "TPV" and report.get("mode") in (0, 1):
        fields.clear()
    if kind == "SKY" and report.get("nSat") == 0 and "satellites" not in report:
        report = {**report, "satellites": []}
    if kind == "SKY" and isinstance(report.get("satellites"), list):
        # Receivers often split the sky across several reports, so keep each
        # satellite until it has gone unreported for HOLD seconds.
        fields.pop("uSat", None)
        fields.pop("nSat", None)
        listed = [entry for entry in report["satellites"] if isinstance(entry, dict)]
        seen = fields.get("satellites", (now, {}))[1] if listed else {}
        for entry in listed:
            seen[satellite_key(entry)] = (now, entry)
        report = {key: value for key, value in report.items()
                  if key not in ("satellites", "uSat", "nSat")}
        fields["satellites"] = (now, seen)
    for key, value in report.items():
        fields[key] = (now, value)


def publish(devices, connected):
    now = time.monotonic()
    result = {}
    for device, reports in devices.items():
        current = {}
        for kind, fields in reports.items():
            fresh = {key: value for key, (when, value) in fields.items()
                     if now - when <= MAX_AGE and key != "satellites"}
            when, seen = fields.get("satellites", (now, None))
            if kind == "SKY" and seen is not None:
                for key in [key for key, (last, _) in seen.items() if now - last > HOLD]:
                    del seen[key]
                if seen or now - when <= MAX_AGE:
                    fresh["satellites"] = [entry for _, entry in seen.values()]
                else:
                    del fields["satellites"]
            if fresh:
                current[kind] = fresh
        if current:
            result[device] = current
    tmp = ROOT / "state.tmp"
    chrony = timing.snapshot() if CHRONY else None
    if HISTORY is not None:
        HISTORY.observe(result, chrony)
    report = {"host": socket.gethostname().split(".")[0], "connected": connected,
              "devices": result, "history": HISTORY is not None}
    if CHRONY:
        report["chrony"] = chrony
    tmp.write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
    os.replace(tmp, ROOT / "state.json")


def collect():
    devices = {}
    with socket.create_connection(("127.0.0.1", 2947), timeout=5) as sock:
        sock.sendall(b'?WATCH={"enable":true,"json":true};\n')
        sock.settimeout(1)
        pending = b""
        last_write = 0
        while True:
            try:
                chunk = sock.recv(65536)
                if not chunk:
                    return
                pending += chunk
            except socket.timeout:
                pass
            *lines, pending = pending.split(b"\n")
            if len(pending) > 1048576:
                raise ValueError("oversized gpsd report")
            for line in lines:
                try:
                    obj = json.loads(line)
                    if not isinstance(obj, dict):
                        continue
                    kind = obj.get("class")
                    device = obj.get("device") or "Receiver"
                    if kind not in ("TPV", "SKY") or (DEVICE and DEVICE != device):
                        continue
                    json.dumps(obj, allow_nan=False)
                    update_report(devices, device, obj, time.monotonic())
                except (ValueError, UnicodeError):
                    continue
            if time.monotonic() - last_write >= 1:
                publish(devices, True)
                last_write = time.monotonic()


if __name__ == "__main__":
    if CHRONY:
        threading.Thread(target=timing.monitor, daemon=True).start()
    HISTORY = history.configured(ROOT, chrony=CHRONY)
    if HISTORY is not None:
        threading.Thread(target=HISTORY.run, daemon=True).start()
    while True:
        publish({}, False)
        try:
            collect()
        except (OSError, ValueError) as error:
            print(error, flush=True)
        publish({}, False)
        time.sleep(2)

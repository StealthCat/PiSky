"""Publish gpsd sky and fix reports to a RAM-backed nginx endpoint."""
import json
import os
from pathlib import Path
import socket
import threading
import time

import timing

ROOT = Path(os.environ.get("RUNTIME_DIRECTORY", "/run/pi-sky"))
DEVICE = os.environ.get("GPSD_DEVICE", "")
MAX_AGE = 20


def update_report(devices, device, report, now):
    kind = report["class"]
    fields = devices.setdefault(device, {}).setdefault(kind, {})
    if kind == "TPV" and report.get("mode") in (0, 1):
        fields.clear()
    if kind == "SKY" and report.get("nSat") == 0 and "satellites" not in report:
        report = {**report, "satellites": []}
    if kind == "SKY" and "satellites" in report:
        fields.pop("uSat", None)
        fields.pop("nSat", None)
    for key, value in report.items():
        fields[key] = (now, value)


def publish(devices, connected):
    now = time.monotonic()
    result = {}
    for device, reports in devices.items():
        current = {}
        for kind, fields in reports.items():
            fresh = {key: value for key, (when, value) in fields.items()
                     if now - when <= MAX_AGE}
            if fresh:
                current[kind] = fresh
        if current:
            result[device] = current
    tmp = ROOT / "state.tmp"
    report = {"host": socket.gethostname().split(".")[0], "connected": connected,
              "devices": result, "chrony": timing.snapshot()}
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
    threading.Thread(target=timing.monitor, daemon=True).start()
    while True:
        publish({}, False)
        try:
            collect()
        except (OSError, ValueError) as error:
            print(error, flush=True)
        publish({}, False)
        time.sleep(2)

"""Publish gpsd sky and fix reports to a RAM-backed nginx endpoint."""
import json
import os
from pathlib import Path
import socket
import time

ROOT = Path(os.environ.get("RUNTIME_DIRECTORY", "/run/pi-sky"))
DEVICE = os.environ.get("GPSD_DEVICE", "")


def publish(devices, connected):
    now = time.monotonic()
    result = {}
    for device, reports in devices.items():
        current = {kind: data for kind, (when, data) in reports.items()
                   if now - when <= 20}
        if current:
            result[device] = current
    tmp = ROOT / "state.tmp"
    tmp.write_text(json.dumps({"connected": connected, "devices": result},
                              allow_nan=False), encoding="utf-8")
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
                    devices.setdefault(device, {})[kind] = (time.monotonic(), obj)
                except (ValueError, UnicodeError):
                    continue
            if time.monotonic() - last_write >= 1:
                publish(devices, True)
                last_write = time.monotonic()


if __name__ == "__main__":
    while True:
        publish({}, False)
        try:
            collect()
        except (OSError, ValueError) as error:
            print(error, flush=True)
        publish({}, False)
        time.sleep(2)

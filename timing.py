"""Read local chronyd monitoring reports without delaying gpsd."""
import csv
import math
import subprocess
import time

_latest = (0, {"error": "Waiting for Chrony"})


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
    return status

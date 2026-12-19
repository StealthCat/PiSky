import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import history

START = 1_800_000_000 // 86400 * 86400  # midnight UTC


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


def chrony(correction=2e-6, frequency=1.5):
    return {"correction": correction, "rms": 4e-6, "frequency": frequency, "skew": 0.01}


def sky(*satellites):
    return {"/dev/gps": {"SKY": {"satellites": [dict(zip(("az", "el", "ss"), s)) for s in satellites]}}}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.clock = Clock()
        self.history = history.History(str(Path(self.folder.name) / "state" / "history.db"),
                                       self.folder.name, days=7, long_days=30, host="pi", clock=self.clock)
        self.addCleanup(self.history.database.close)

    def published(self):
        return json.loads((Path(self.folder.name) / "history.json").read_text())

    def test_minutes_and_sky_cells_are_averaged_and_published(self):
        for second, correction in ((0, 1e-6), (5, 3e-6), (7, 9e-6), (60, 5e-6)):
            self.clock.now = START + second
            self.history.observe(sky((15, 47, 40), (15, 49, 20), (359.9, 90, 30), (10, 10, 0), (10, None, 5)),
                                 chrony(correction))
        self.clock.now = START + 125
        self.assertTrue(self.history.flush())
        report = self.published()
        day = report["ranges"][0]
        self.assertEqual((day["key"], day["step"]), ("day", 60))
        self.assertEqual(day["points"], [[START, 2e-6, 4e-6, 1.5, 0.01], [START + 60, 5e-6, 4e-6, 1.5, 0.01]])
        self.assertEqual([r["key"] for r in report["ranges"]], ["day", "days", "long"])
        cells = sorted(report["sky"]["devices"]["/dev/gps"])
        self.assertEqual(cells, [[1, 9, 30.0, 6, 40.0], [35, 17, 30.0, 3, 30.0]])
        self.assertEqual(report["store"], "SQLite")
        # A second flush adds to the stored cells without counting anything twice.
        self.clock.now = START + 130
        self.history.observe(sky((15, 47, 10)), chrony())
        self.clock.now = START + 200
        self.history.flush()
        cells = sorted(self.published()["sky"]["devices"]["/dev/gps"])
        self.assertEqual(cells[0], [1, 9, 27.1, 7, 40.0])

    def test_retention_and_hourly_rollup(self):
        for age_days in (9, 3, 0):
            self.clock.now = START + 10 * 86400 - age_days * 86400 + 30
            self.history.last_sample = 0
            self.history.observe(sky((100, 30, 35)), chrony(frequency=float(age_days)))
            self.clock.now += 60
            self.history.last_rollup = 0
            self.history.flush()
        db = self.history.database
        self.assertEqual(len(db.run("SELECT t FROM pisky_clock_minute")), 2)
        self.assertEqual(len(db.run("SELECT t FROM pisky_clock_hour")), 3)
        self.assertEqual(len(db.run("SELECT day FROM pisky_sky_day")), 2)
        report = self.published()
        self.assertEqual([p[3] for p in report["ranges"][1]["points"]], [3.0, 0.0])
        self.assertEqual([p[3] for p in report["ranges"][2]["points"]], [9.0, 3.0, 0.0])
        self.assertEqual(report["sky"]["devices"]["/dev/gps"], [[10, 6, 35.0, 2, 35.0]])

    def test_database_fault_keeps_samples_for_the_next_try(self):
        self.history.observe(sky((100, 30, 35)), chrony())
        self.clock.now = START + 70
        with patch.object(self.history, "store", side_effect=OSError("disk")), patch("builtins.print"):
            self.assertFalse(self.history.flush())
        self.assertIn("error", self.published())
        with patch("builtins.print"):
            self.assertTrue(self.history.flush())
        report = self.published()
        self.assertEqual(len(report["ranges"][0]["points"]), 1)
        self.assertEqual(report["sky"]["devices"]["/dev/gps"][0][3], 1)

    def test_unset_clock_and_chrony_errors_are_not_recorded(self):
        self.clock.now = 1000
        self.history.observe(sky((100, 30, 35)), chrony())
        self.clock.now = START
        self.history.observe({}, {"error": "Waiting for Chrony"})
        self.assertEqual(self.history.take(), ({}, {}))

    def test_settings(self):
        with patch("builtins.print") as printed:
            env = {"HISTORY_DAYS": "soon", "HISTORY_LONG_DAYS": "90", "STATE_DIRECTORY": "/var/lib/pi-sky"}
            made = history.configured("/run/pi-sky", env)
            self.assertEqual((made.days, made.long_days), (7.0, 90.0))
            self.assertEqual(made.database.target, "/var/lib/pi-sky/history.db")
            self.assertEqual(printed.call_count, 1)
            self.assertIsNone(history.configured("/run", {"HISTORY_DATABASE": "off"}))
            self.assertIsNone(history.configured("/run", {"HISTORY_DATABASE": "postgres://x/y"}))
            remote = history.configured("/run", {"HISTORY_DATABASE": "mysql://u:p%40ss@db.lan:3307/pisky"})
            self.assertTrue(remote.database.mysql)
            self.assertEqual(remote.database.describe(), "MySQL on db.lan")
            self.assertNotIn("p@ss", remote.database.describe())

    def test_mysql_statements_use_its_placeholders(self):
        class Cursor:
            description = None
            def execute(self, statement, values): seen.append(statement)
            def close(self): pass
        class Connection:
            def cursor(self): return Cursor()
        seen = []
        database = history.Database("mysql://u@h/d")
        database.connection = Connection()
        database.run("SELECT t - t % 3600 FROM x WHERE host = ?", ("pi",))
        self.assertEqual(seen, ["SELECT t - t %% 3600 FROM x WHERE host = %s"])

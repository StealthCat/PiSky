import json
import ssl
import types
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
        self.assertEqual((day["key"], day["step"]), ("2h", 60))
        self.assertEqual(day["points"], [[START, 2e-6, 4e-6, 1.5, 0.01], [START + 60, 5e-6, 4e-6, 1.5, 0.01]])
        self.assertEqual([r["key"] for r in report["ranges"]], ["2h"])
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
        # Nine days are stored, so the periods stop at the first one that covers them all.
        self.assertEqual([r["key"] for r in report["ranges"]], ["2h", "8h", "24h", "48h", "7d", "14d"])
        self.assertEqual([p[3] for p in report["ranges"][4]["points"]], [3.0, 0.0])
        self.assertEqual([p[3] for p in report["ranges"][5]["points"]], [9.0, 3.0, 0.0])
        self.assertEqual(report["sky"]["devices"]["/dev/gps"], [[10, 6, 35.0, 2, 35.0]])

    def test_periods_follow_the_stored_history_and_the_retention(self):
        self.assertEqual(history.spacing(2 * 3600, 60), 60)
        self.assertEqual(history.spacing(7 * 86400, 60), 840)
        self.assertEqual(history.spacing(365 * 86400, 3600), 13 * 3600)
        self.assertEqual(history.spacing(365 * 86400, 86400), 86400)
        self.assertEqual([p[1] for p in history.PERIODS],
                         ["2 hours", "8 hours", "24 hours", "48 hours", "7 days", "14 days", "30 days", "3 months",
                          "6 months", "1 year", "2 years", "3 years", "5 years", "10 years"])
        now = START + 4000 * 86400
        self.history.database.connect()
        keys = lambda: [key for key, _, _ in self.history.periods(now)]
        self.assertEqual(keys(), ["2h"])
        db = self.history.database
        add = lambda table, age: db.run(
            "INSERT INTO %s (host, t, samples) VALUES ('pi', ?, 1)" % table, (now - age,))
        add("pisky_clock_minute", 3 * 3600)
        self.assertEqual(keys(), ["2h", "8h"])
        add("pisky_clock_minute", 3 * 86400)
        self.assertEqual(keys(), ["2h", "8h", "24h", "48h", "7d"])
        # A long-term row is stamped with the start of its day, which alone is not older history.
        add("pisky_clock_hour", 3 * 86400 + 80000)
        self.assertEqual(keys()[-1], "7d")
        add("pisky_clock_hour", 20 * 86400)
        self.assertEqual(keys()[-1], "30d")
        # Nothing is offered beyond what the retention keeps: 30 days here.
        add("pisky_clock_hour", 900 * 86400)
        self.assertEqual(keys()[-1], "30d")
        self.history.long_days = 3650
        self.assertEqual(keys()[-1], "3y")
        db.connection.rollback()

    def test_without_chrony_nothing_about_the_clock_is_recorded_or_published(self):
        timing = {**chrony(), "sources": [{"name": "PPS", "state": "*", "reach": 255, "adjusted": 1e-6}]}
        self.history.observe(self.receiver(mode=3), timing)
        self.clock.now = START + 400
        self.history.observe(self.receiver(mode=3), timing)
        self.clock.now = START + 700
        self.assertTrue(self.history.flush())
        report = self.published()
        self.assertTrue(report["chrony"])
        self.assertTrue(report["ranges"][0]["points"] and report["ranges"][0]["detail"]["sources"])
        self.assertIn("clock", [track["key"] for track in report["timeline"]["tracks"]])
        # Chrony is gone at the next start: the clock history stays stored but is left out.
        self.history.chrony = False
        self.history.observe(self.receiver(mode=3), timing)
        self.clock.now = START + 800
        self.assertTrue(self.history.flush())
        report = self.published()
        self.assertFalse(report["chrony"])
        self.assertEqual([r["points"] for r in report["ranges"]], [[]] * len(report["ranges"]))
        self.assertEqual([r["detail"]["sources"] for r in report["ranges"]], [{}] * len(report["ranges"]))
        self.assertTrue(report["ranges"][0]["detail"]["gps"])
        self.assertNotIn("clock", [track["key"] for track in report["timeline"]["tracks"]])
        self.assertNotIn("sync", report["records"])
        db = self.history.database
        self.assertEqual(db.run("SELECT MAX(t) FROM pisky_clock_minute")[0][0], START + 360)

    def test_legacy_source_aliases_merge_without_losing_samples(self):
        db = self.history.database
        db.connect()
        for subject, value, samples in (("source 192.0.2.5", 1e-6, 2),
                                        ("source tick.example", 4e-6, 1),
                                        ("source PPS", 1e-9, 1),
                                        ("source 192.0.2.6", 2e-6, 1)):
            db.run("INSERT INTO pisky_series_recent (host, subject, name, t, value, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?)", ("pi", subject, "offset", START, value, samples))
        self.history.labels = {"source 192.0.2.5": "tick.example", "source 192.0.2.6": "tock.example"}
        result = self.history.detail("pisky_series_recent", START + 60, START, 60)["sources"]
        self.assertEqual(set(result), {"network:tick.example", "network:tock.example", "PPS"})
        self.assertEqual(result["network:tick.example"]["label"], "tick.example")
        self.assertEqual(result["network:tick.example"]["offset"], [2e-6])
        self.assertEqual(db.run("SELECT COUNT(*) FROM pisky_series_recent")[0][0], 4)
        self.history.labels["source 192.0.2.6"] = "tick.example"
        result = self.history.detail("pisky_series_recent", START + 60, START, 60)["sources"]
        self.assertEqual(set(result), {"network:tick.example", "PPS"})
        self.assertEqual(result["network:tick.example"]["offset"], [2e-6])

    def test_published_history_labels_inactive_ipv6_and_preserves_named_refclock(self):
        db = self.history.database
        db.connect()
        for subject in ("2001:0db8:0:0:0:0:0:5", "clock", "PPS"):
            db.run("INSERT INTO pisky_series_recent (host, subject, name, t, value, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?)", ("pi", "source " + subject, "reach", START, 1.0, 1))
        hosts = Path(self.folder.name) / "hosts"
        hosts.write_text("2001:db8::5 clock.example clock PPS # also a real refclock\n")
        self.history.labels["source PPS"] = "PPS"
        resolver = history.source_names
        with patch.object(history, "source_names", side_effect=lambda labels, **kw: resolver(labels, hosts, **kw)):
            self.clock.now = START + 65
            self.assertTrue(self.history.flush())
        chart = self.published()["ranges"][0]["detail"]["sources"]
        self.assertEqual(set(chart), {"network:clock.example", "PPS"})
        self.assertEqual(chart["network:clock.example"]["label"], "clock.example")
        self.assertEqual(chart["PPS"]["label"], "PPS")

    def test_dual_stack_alias_coalesces_in_published_history(self):
        hosts = Path(self.folder.name) / "hosts"
        hosts.write_text("192.0.2.5 clock.example clock\n2001:db8::5 clock.example clock\n")
        db = self.history.database
        db.connect()
        for key, reach, samples in (("192.0.2.5", 1.0, 4), ("2001:db8::5", 0.0, 2), ("CLOCK", 0.5, 2)):
            db.run("INSERT INTO pisky_series_recent (host, subject, name, t, value, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?)", ("pi", "source " + key, "reach", START, reach, samples))
        before = db.run("SELECT subject, value, samples FROM pisky_series_recent ORDER BY subject")
        resolver = history.source_names
        with patch.object(history, "source_names", side_effect=lambda labels, **kw: resolver(labels, hosts, **kw)):
            self.clock.now = START + 65
            self.assertTrue(self.history.flush())
        chart = self.published()["ranges"][0]["detail"]
        sources = chart["sources"]
        self.assertEqual(set(sources), {"network:clock.example"})
        self.assertEqual(sources["network:clock.example"]["label"], "clock.example")
        reach = [value for value in sources["network:clock.example"]["reach"] if value is not None]
        self.assertEqual(reach, [0.625])
        self.assertEqual(db.run("SELECT subject, value, samples FROM pisky_series_recent ORDER BY subject"), before)
        # Long-range reports use daily rows with the same weighted aggregation.
        # flush() also writes the daily rollup, including all original keys.
        daily = self.history.detail("pisky_series_day", START + 86400, START, 86400,
                                    resolver({}, hosts))["sources"]
        self.assertEqual(set(daily), {"network:clock.example"})
        self.assertEqual(daily["network:clock.example"]["reach"], [0.625])
        # A historical hostname on its own can still be identified through /etc/hosts.
        db.run("DELETE FROM pisky_series_day WHERE subject != ?", ("source CLOCK",))
        daily = self.history.detail("pisky_series_day", START + 86400, START, 86400,
                                    resolver({}, hosts))["sources"]
        self.assertEqual(set(daily), {"network:clock.example"})
        self.assertEqual(daily["network:clock.example"]["reach"], [0.5])

    def test_source_identity_persists_across_restart_ip_change_and_reuse(self):
        hosts = Path(self.folder.name) / "hosts"
        hosts.write_text("192.0.2.5 clock.example clock\n")
        resolver = history.host_names
        def source(address, name, reach):
            return {**chrony(), "sources": [{"address": address, "name": name, "mode": "^",
                                             "state": "+", "reach": reach}]}
        with patch.object(history, "host_names", side_effect=lambda path="/etc/hosts": resolver(hosts)):
            self.history.observe({}, source("192.0.2.5", "clock", 0o377))
            self.clock.now = START + 65
            self.assertTrue(self.history.flush())
            self.history.database.close()
            hosts.write_text("192.0.2.6 clock.example clock\n")
            later = history.History(self.history.database.target, self.folder.name,
                                    days=7, long_days=30, host="pi", clock=self.clock)
            self.addCleanup(later.database.close)
            later.observe({}, source("192.0.2.6", "CLOCK", 0o377))
            self.clock.now = START + 125
            self.assertTrue(later.flush())
            chart = self.published()["ranges"][0]["detail"]["sources"]
            self.assertEqual(set(chart), {"network:clock"})
            self.assertEqual([v for v in chart["network:clock"]["reach"] if v is not None], [1.0, 1.0])
            # A known reused address is deliberately not merged with either peer.
            hosts.write_text("192.0.2.6 clock.example clock\n192.0.2.5 other.example other\n")
            later.observe({}, source("192.0.2.5", "other", 0))
            self.clock.now = START + 185
            self.assertTrue(later.flush())
            chart = self.published()["ranges"][0]["detail"]["sources"]
            self.assertEqual(set(chart), {"network:clock", "192.0.2.5"})
            self.assertEqual([v for v in chart["192.0.2.5"]["reach"] if v is not None], [1.0, 0.0])
            db = later.database
            self.assertEqual({row[0] for row in db.run("SELECT subject FROM pisky_series_recent WHERE name = 'reach'")},
                             {"source 192.0.2.5", "source 192.0.2.6"})
            self.assertEqual(len(db.run("SELECT subject, label FROM pisky_source_name WHERE host = 'pi'")), 3)

    def test_migration_seeds_only_known_numeric_history_for_this_collector(self):
        hosts = Path(self.folder.name) / "hosts"
        hosts.write_text("192.0.2.5 clock.example clock\n")
        db = self.history.database
        db.connect()
        for host, subject in (("pi", "192.0.2.5"), ("pi", "192.0.2.99"), ("other", "192.0.2.5")):
            db.run("INSERT INTO pisky_series_recent (host, subject, name, t, value, samples) "
                   "VALUES (?, ?, ?, ?, ?, ?)", (host, "source " + subject, "reach", START, 1.0, 1))
        resolver = history.host_names
        with patch.object(history, "host_names", side_effect=lambda path="/etc/hosts": resolver(hosts)):
            self.clock.now = START + 65
            self.assertTrue(self.history.flush())
            self.assertEqual(db.run("SELECT host, subject, label FROM pisky_source_name"),
                             [("pi", "source 192.0.2.5", "clock.example")])
            hosts.write_text("")
            keys = self.history.detail("pisky_series_recent", START + 60, START, 60)["sources"]
            self.assertEqual(set(keys), {"network:clock.example", "192.0.2.99"})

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
        batch = self.history.take()
        self.assertEqual((batch.minutes, batch.cells, batch.series), ({}, {}, {}))
        self.assertEqual(batch.events, [("clock", START, "gap")])

    def receiver(self, mode=3, lat=52.0, lon=4.0, pdop=1.8, satellites=()):
        return {"/dev/gps": {"TPV": {"mode": mode, "lat": lat, "lon": lon},
                             "SKY": {"pdop": pdop, "hdop": 1.1, "satellites": list(satellites)}}}

    def test_satellite_counts_dop_and_sources_are_averaged_into_buckets(self):
        gps = {"gnssid": 0, "svid": 7, "az": 100, "el": 40, "ss": 41, "used": True}
        second_signal = {**gps, "sigid": 3, "ss": 44}
        glonass = {"PRN": 70, "az": 200, "el": 20, "ss": 30, "used": False}
        timing = {**chrony(), "sources": [
            {"name": "PPS", "state": "*", "reach": 0o377, "adjusted": 2e-7, "error": 1e-7},
            {"name": "ntp.example", "state": "+", "reach": 0o17, "adjusted": 4e-4, "error": 2e-3}]}
        self.history.observe(self.receiver(satellites=[gps, second_signal, glonass]), timing)
        self.clock.now = START + 10
        self.history.observe(self.receiver(pdop=2.2, satellites=[gps]), timing)
        self.clock.now = START + 400
        self.assertTrue(self.history.flush())
        detail = self.published()["ranges"][0]["detail"]
        values = {name: [v for v in series if v is not None] for name, series in detail["gps"]["/dev/gps"].items()}
        self.assertEqual(values, {"seen": [1.5], "used": [1.0], "seen.0": [1.0], "used.0": [1.0],
                                  "seen.6": [0.5], "used.6": [0.0], "pdop": [2.0], "hdop": [1.1]})
        self.assertEqual(detail["step"], 60)
        self.assertEqual(detail["start"] + 60 * detail["gps"]["/dev/gps"]["pdop"].index(2.0), START)
        network = detail["sources"]["ntp.example"]
        self.assertEqual([[v for v in network[name] if v is not None] for name in ("reach", "offset", "error")],
                         [[0.5], [4e-4], [2e-3]])

    def test_timeline_records_changes_and_marks_time_without_the_collector(self):
        timing = {**chrony(), "sources": [{"name": "PPS", "state": "*"}]}
        self.history.observe(self.receiver(mode=3), timing)
        self.clock.now = START + 600
        self.history.observe(self.receiver(mode=2), {"error": "Cannot reach chronyd."})
        self.clock.now = START + 660
        self.assertTrue(self.history.flush())
        tracks = {track["key"]: track for track in self.published()["timeline"]["tracks"]}
        self.assertEqual(tracks["clock"]["segments"][1:], [[START, "PPS"], [START + 600, "gap"]])
        self.assertEqual(tracks["fix /dev/gps"]["segments"][1:], [[START, "3D"], [START + 600, "2D"]])
        self.assertEqual(tracks["fix /dev/gps"]["label"], "/dev/gps")
        records = self.published()["records"]
        self.assertEqual(records["fix"], [600.0, START + 600, "/dev/gps"])
        self.assertEqual(records["sync"], [600.0, START + 600, "PPS"])
        # A new collector an hour later: the hour in between was not recorded.
        self.clock.now = START + 4260
        later = history.History(self.history.database.target, self.folder.name, days=7, host="pi", clock=self.clock)
        self.addCleanup(later.database.close)
        later.observe(self.receiver(mode=2), timing)
        self.clock.now += 5
        self.assertTrue(later.flush())
        fix = [t["segments"] for t in self.published()["timeline"]["tracks"] if t["key"] == "fix /dev/gps"][0]
        self.assertEqual(fix[2:], [[START + 600, "2D"], [START + 660, "gap"], [START + 4260, "2D"]])

    def test_satellite_history_tracks_and_records(self):
        gps = {"gnssid": 0, "svid": 7, "az": 100, "el": 40, "ss": 41, "used": True}
        for second, signal in ((0, 41), (5, 47), (10, 38)):
            self.clock.now = START + second
            self.history.observe(self.receiver(pdop=1.4 + second, satellites=[{**gps, "ss": signal, "used": second < 10}]),
                                 chrony())
        self.clock.now = START + 20
        self.assertTrue(self.history.flush())
        self.clock.now = START + 25
        self.history.observe(self.receiver(satellites=[{**gps, "az": 110}]), chrony())
        self.clock.now = START + 30
        self.assertTrue(self.history.flush())
        report = self.published()
        self.assertEqual(report["satellites"]["/dev/gps"], [["0:7", 0, START, START + 25, 47.0, 20, 25]])
        self.assertEqual(report["tracks"]["devices"]["/dev/gps"]["0:7"], [[START, 110.0, 40.0, 1]])
        self.assertEqual(report["records"]["signal"], [47.0, START + 5, "0:7"])
        self.assertEqual(report["records"]["pdop"], [1.4, START, "/dev/gps"])
        self.assertEqual(report["records"]["used"][0], 1.0)

    def test_position_scatter_stores_offsets_and_restarts_when_the_antenna_moves(self):
        metre = 1 / 111320
        for second, north in ((0, 0), (5, 2), (10, 2)):
            self.clock.now = START + second
            self.history.observe(self.receiver(lat=52 + north * metre), chrony())
        self.assertTrue(self.history.flush())
        self.assertEqual(sorted(self.published()["scatter"]["devices"]["/dev/gps"]), [[0, 0, 1], [0, 4, 2]])
        stored = json.dumps(self.history.database.run("SELECT * FROM pisky_scatter"))
        self.assertNotIn("52", stored)
        self.assertIn("52", (Path(self.folder.name) / "state" / "origins.json").read_text())
        self.clock.now = START + 15
        self.history.observe(self.receiver(lat=52.01), chrony())
        self.assertTrue(self.history.flush())
        self.assertEqual(self.published()["scatter"]["devices"]["/dev/gps"], [[0, 0, 1]])

    def test_two_hour_window_and_weighted_rollup(self):
        for second, dop in ((0, 1), (5, 2), (60, 3), (120, 6)):
            self.clock.now = START + second
            self.history.observe(self.receiver(pdop=dop), {**chrony(), "sources": [
                {"state": "*", "name": "PPS", "adjusted": dop / 1e6}]})
        self.clock.now = START + 7201
        self.assertTrue(self.history.flush())
        short = self.published()["ranges"][0]
        detail = short["detail"]
        self.assertEqual(detail["start"], START + 60)
        self.assertEqual([row[0] for row in short["points"]], [START + 60, START + 120])
        self.assertEqual(detail["gps"]["/dev/gps"]["pdop"][:2], [3, 6])
        self.assertEqual(detail["sources"]["PPS"]["offset"][:2], [3e-6, 6e-6])
        self.clock.now += 610
        self.assertTrue(self.history.flush())
        self.assertEqual(self.history.database.run(
            "SELECT t, value, samples FROM pisky_series_recent WHERE name = 'pdop'"), [(START, 3.0, 4)])

    def test_records_continue_over_short_restart_and_source_switch(self):
        timing = {**chrony(), "sources": [{"name": "PPS", "state": "*"}]}
        self.history.observe(self.receiver(), timing)
        self.clock.now += 3600
        self.assertTrue(self.history.flush())
        self.clock.now += 30
        later = history.History(self.history.database.target, self.folder.name, host="pi", clock=self.clock)
        self.addCleanup(later.database.close)
        later.observe(self.receiver(), timing)
        self.clock.now += 10
        later.observe(self.receiver(), {"sources": [{"name": "Tock", "state": "*"}]})
        self.clock.now += 10
        later.observe(self.receiver(), {"sources": [], "leap": "Not synchronised"})
        self.clock.now += 10
        self.assertTrue(later.flush())
        records = self.published()["records"]
        self.assertEqual(records["fix"], [3660, START + 3660, "/dev/gps"])
        self.assertEqual(records["sync"], [3650, START + 3650, "Multiple sources"])

    def test_removed_receiver_does_not_extend_a_record(self):
        self.history.observe(self.receiver(), None)
        self.clock.now += 60
        self.assertTrue(self.history.flush())
        later = history.History(self.history.database.target, self.folder.name, host="pi", clock=self.clock)
        self.addCleanup(later.database.close)
        for elapsed in (90, 300):
            self.clock.now = START + elapsed
            self.assertTrue(later.flush())
            self.assertEqual(self.published()["records"]["fix"][0], 60)
            self.assertEqual(self.published()["timeline"]["tracks"][0]["segments"][-1], [START + 60, "gap"])

    def test_missing_query_and_real_loss_are_distinct(self):
        for index, status in enumerate(({"sources": [{"name": "PPS", "state": "*"}]},
                                        {"error": "timeout"}, {"sources": [], "leap": "Normal"},
                                        {"sources": [], "leap": "Not synchronised"})):
            self.clock.now = START + index * 5
            self.history.observe({}, status)
        self.assertEqual([value for _, _, value in self.history.take().events],
                         ["PPS", "gap", "Synchronized (source unknown)", ""])

    def test_settings(self):
        with patch("builtins.print") as printed:
            env = {"HISTORY_DAYS": "soon", "HISTORY_LONG_DAYS": "90", "STATE_DIRECTORY": "/var/lib/pi-sky"}
            made = history.configured("/run/pi-sky", env)
            self.assertEqual((made.days, made.long_days), (7.0, 90.0))
            self.assertEqual(Path(made.database.target), Path("/var/lib/pi-sky/history.db"))
            self.assertEqual(printed.call_count, 1)
            self.assertIsNone(history.configured("/run", {"HISTORY_DATABASE": "off"}))
            self.assertIsNone(history.configured("/run", {"HISTORY_DATABASE": "postgres://x/y"}))
            remote = history.configured("/run", {"HISTORY_DATABASE": "mysql://u:p%40ss@db.lan:3307/pisky"})
            self.assertTrue(remote.database.mysql)
            self.assertEqual(remote.database.describe(), "MySQL on db.lan")
            self.assertNotIn("p@ss", remote.database.describe())

    def test_mysql_connects_encrypted_and_falls_back_without_tls(self):
        class OperationalError(Exception):
            pass
        class Connection:
            def cursor(self): return self
            def execute(self, statement, values): pass
            description = None
            def close(self): pass
            def commit(self): pass
        calls = []
        def connect(**settings):
            calls.append(settings)
            if refuse and "ssl" in settings:
                raise OperationalError(*refuse)
            if plain and "ssl" not in settings:
                raise OperationalError(*plain)
            return Connection()
        driver = types.SimpleNamespace(connect=connect, err=types.SimpleNamespace(MySQLError=OperationalError))
        with patch.dict(sys.modules, {"pymysql": driver}):
            refuse = plain = None
            history.Database("mysql://u:p@db.lan/pisky").connect()
            context = calls[0]["ssl"]
            self.assertEqual((len(calls), context.verify_mode, context.check_hostname), (1, ssl.CERT_NONE, False))
            # A server without TLS is refused in two ways; the plain connection still works.
            for refuse in ((2026, "SSL is required but the server doesn't support it"), (1043, "Bad handshake")):
                history.Database("mysql://u:p@db.lan/pisky").connect()
                self.assertNotIn("ssl", calls[-1])
            self.assertEqual(len(calls), 5)
            refuse = (1045, "Access denied")
            with self.assertRaises(OperationalError):
                history.Database("mysql://u:p@db.lan/pisky").connect()
            self.assertEqual(len(calls), 6)
            # When the plain retry fails too, the error that explains the failure is the one raised.
            for plain, shown in (((3159, "insecure transport"), 1043), ((1045, "Access denied"), 1045)):
                refuse = (1043, "Bad handshake")
                with self.assertRaises(OperationalError) as raised:
                    history.Database("mysql://u:p@db.lan/pisky").connect()
                self.assertEqual(raised.exception.args[0], shown)

    def test_a_missing_mysql_database_is_created_only_on_request(self):
        class MySQLError(Exception):
            pass
        class Connection:
            description = None
            def cursor(self): return self
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, statement, values=()): ran.append(statement)
            def close(self): pass
            def commit(self): pass
        def connect(**settings):
            if settings["database"] and not any(s.startswith("CREATE DATABASE") for s in ran):
                raise MySQLError(*missing)
            return Connection()
        driver = types.SimpleNamespace(connect=connect, err=types.SimpleNamespace(MySQLError=MySQLError))
        with patch.dict(sys.modules, {"pymysql": driver}):
            ran, missing = [], (1049, "Unknown database")
            with self.assertRaises(MySQLError):
                history.Database("mysql://u:p@db.lan/pi%60sky").connect()
            self.assertEqual(ran, [])
            database = history.Database("mysql://u:p@db.lan/pi%60sky")
            database.connect(create=True)
            self.assertEqual(ran[0], "CREATE DATABASE IF NOT EXISTS `pi``sky` CHARACTER SET utf8mb4")
            self.assertTrue(database.created)
            # Another refusal, such as a wrong password, is not a reason to create anything.
            ran, missing = [], (1045, "Access denied")
            with self.assertRaises(MySQLError):
                history.Database("mysql://u:p@db.lan/pisky").connect(create=True)
            self.assertEqual(ran, [])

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

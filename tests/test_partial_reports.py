import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

import collector  # noqa: E402


class PartialReportTests(unittest.TestCase):
    def setUp(self):
        self.devices = {}

    def report(self, kind, when, **fields):
        collector.update_report(self.devices, "receiver", {"class": kind, **fields}, when)

    def snapshot(self, now):
        with TemporaryDirectory() as directory, patch.object(collector, "ROOT", Path(directory)):
            with patch.object(collector.time, "monotonic", return_value=now):
                collector.publish(self.devices, True)
            return json.loads((Path(directory) / "state.json").read_text())["devices"].get("receiver", {})

    def test_chrony_report_follows_the_start_check(self):
        for found in (False, True):
            with TemporaryDirectory() as directory, patch.object(collector, "ROOT", Path(directory)), \
                    patch.object(collector, "CHRONY", found):
                collector.publish({}, True)
                state = json.loads((Path(directory) / "state.json").read_text())
            self.assertEqual("chrony" in state, found)

    def test_summary_preserves_detail_until_detail_expires(self):
        satellites = [{"PRN": 1, "used": True}]
        self.report("SKY", 0, satellites=satellites)
        self.report("SKY", 10, uSat=12, pdop=1.21)
        self.assertEqual(self.snapshot(10)["SKY"]["satellites"], satellites)
        self.assertEqual(self.snapshot(21)["SKY"]["satellites"], satellites)
        self.assertEqual(self.snapshot(21)["SKY"]["uSat"], 12)
        self.assertNotIn("SKY", self.snapshot(31))
        self.report("SKY", 32, satellites=[], uSat=0)
        self.assertEqual(self.snapshot(32)["SKY"]["satellites"], [])
        self.assertNotIn("uSat", self.snapshot(32)["SKY"])

    def test_satellites_persist_across_split_reports(self):
        gps = [{"gnssid": 0, "svid": 5, "sigid": 0, "ss": 30, "used": True},
               {"gnssid": 0, "svid": 5, "sigid": 3, "ss": 25, "used": True}]
        glonass = [{"gnssid": 6, "svid": 5, "ss": 20, "used": False}, {"PRN": 70}]
        self.report("SKY", 0, satellites=gps, uSat=2, nSat=2)
        self.report("SKY", 1, satellites=glonass, uSat=0, nSat=2)
        sky = self.snapshot(1)["SKY"]
        self.assertEqual(sky["satellites"], gps + glonass)
        self.assertNotIn("uSat", sky)
        stronger = {**gps[0], "ss": 41}
        self.report("SKY", 20, satellites=[stronger])
        self.assertEqual(self.snapshot(20)["SKY"]["satellites"], [stronger, gps[1]] + glonass)
        self.assertEqual(self.snapshot(31)["SKY"]["satellites"], [stronger] + glonass)
        self.assertEqual(self.snapshot(32)["SKY"]["satellites"], [stronger])
        self.assertNotIn("SKY", self.snapshot(51))

    def test_unusable_hold_setting_keeps_the_default(self):
        self.assertEqual(collector.hold_seconds(None), 30)
        self.assertEqual(collector.hold_seconds(" 45.5 "), 45.5)
        self.assertEqual(collector.hold_seconds("0"), 0)
        with patch("builtins.print") as printed:
            for value in ("", "  "):
                self.assertEqual(collector.hold_seconds(value), 30)
            printed.assert_not_called()
            for value in ("30s", "nan", "inf", "-1"):
                self.assertEqual(collector.hold_seconds(value), 30)
            self.assertEqual(printed.call_count, 4)

    def test_zero_visible_clears_detail(self):
        self.report("SKY", 0, satellites=[{"PRN": 1}])
        self.report("SKY", 1, nSat=0)
        self.assertEqual(self.snapshot(1)["SKY"]["satellites"], [])

    def test_partial_fix_then_loss_and_reacquisition(self):
        self.report("TPV", 0, mode=3, lat=1, lon=2)
        self.report("TPV", 1, time="00:00:01")
        self.assertEqual(self.snapshot(1)["TPV"]["mode"], 3)
        self.report("TPV", 2, mode=1)
        self.assertEqual(self.snapshot(2)["TPV"]["mode"], 1)
        self.report("TPV", 3, mode=2)
        self.assertNotIn("lat", self.snapshot(3)["TPV"])

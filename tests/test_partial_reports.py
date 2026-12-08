import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collector


class PartialReportTests(unittest.TestCase):
    def setUp(self):
        self.devices = {}

    def report(self, kind, when, **fields):
        collector.update_report(self.devices, "receiver", {"class": kind, **fields}, when)

    def snapshot(self, now):
        with TemporaryDirectory() as directory, patch.object(collector, "ROOT", Path(directory)):
            with patch.object(collector.time, "monotonic", return_value=now):
                collector.publish(self.devices, True)
            return json.loads((Path(directory) / "state.json").read_text())["devices"]["receiver"]

    def test_summary_preserves_detail_until_detail_expires(self):
        satellites = [{"PRN": 1, "used": True}]
        self.report("SKY", 0, satellites=satellites)
        self.report("SKY", 10, uSat=12, pdop=1.21)
        self.assertEqual(self.snapshot(10)["SKY"]["satellites"], satellites)
        self.assertNotIn("satellites", self.snapshot(21)["SKY"])
        self.assertEqual(self.snapshot(21)["SKY"]["uSat"], 12)
        self.report("SKY", 22, satellites=[])
        self.assertEqual(self.snapshot(22)["SKY"]["satellites"], [])
        self.assertNotIn("uSat", self.snapshot(22)["SKY"])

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

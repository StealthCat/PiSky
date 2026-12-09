import unittest
from concurrent.futures import Future
from unittest.mock import patch

import timing


class TimingTests(unittest.TestCase):
    def test_local_source_names_and_cache(self):
        sources = [{"mode": "^", "name": "192.0.2.5"}, {"mode": "=", "name": "2001:db8::1"},
                   {"mode": "#", "name": "PPS"}, {"mode": "^", "name": "already.named"}]
        first, second = Future(), Future()
        with patch.dict(timing._lookups, clear=True), patch.object(
                timing._resolver, "submit", side_effect=[first, second]) as submit:
            self.assertEqual(timing.named_sources(sources, 10), sources)
            first.set_result("tick.example")
            second.set_result("tock.example")
            resolved = timing.named_sources(sources, 11)
            self.assertEqual([s["name"] for s in resolved],
                             ["tick.example", "tock.example", "PPS", "already.named"])
            self.assertEqual(timing.named_sources(sources, 300), resolved)
            self.assertEqual(submit.call_count, 2)
            self.assertEqual(sources[0]["name"], "192.0.2.5")
            timing.named_sources([], 301)
            self.assertFalse(timing._lookups)

    def test_reverse_lookup_failure(self):
        with patch("timing.socket.gethostbyaddr", side_effect=OSError):
            self.assertEqual(timing.resolve_name("192.0.2.5"), "192.0.2.5")

    def test_pps_and_unreachable_source(self):
        tracking = "50505300,,1,1700000000.25,0.000001,-0.000003,0.000004,1.2,0.1,0.5,0,0.00001,1,Normal"
        sources = "#,*,PPS,0,-2,377,0,-0.000000024,-0.000000025,0.0000001\n^,?,192.0.2.5,0,6,0,4294967295,0,0,0"
        with patch("timing.subprocess.run") as run:
            run.side_effect = [timing.subprocess.CompletedProcess([], 0, stdout=value)
                               for value in [tracking, sources]]
            result = timing.read_status()
        self.assertEqual(result["stratum"], 1)
        self.assertEqual(result["last"], -3e-6)
        self.assertEqual(result["sources"][0]["reach"], 255)
        self.assertEqual(result["sources"][0]["adjusted"], -24e-9)
        self.assertIsNone(result["sources"][1]["age"])

    def test_missing_and_invalid_reports(self):
        with patch("timing.query", side_effect=FileNotFoundError):
            self.assertIn("error", timing.read_status())
        with patch("timing.query", return_value=[]):
            self.assertIn("error", timing.read_status())

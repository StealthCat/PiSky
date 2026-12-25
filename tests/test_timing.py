import os
import tempfile
import unittest
from concurrent.futures import Future
from unittest.mock import patch

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

import timing  # noqa: E402


class TimingTests(unittest.TestCase):
    def test_local_source_names_and_cache(self):
        sources = [{"mode": "^", "name": "192.0.2.5"}, {"mode": "=", "name": "2001:db8::1"},
                   {"mode": "#", "name": "PPS"}, {"mode": "^", "name": "already.named"}]
        first, second = Future(), Future()
        with patch.dict(timing._lookups, clear=True), patch.object(
                timing._resolver, "submit", side_effect=[first, second]) as submit:
            initial = timing.named_sources(sources, 10)
            self.assertEqual([s["name"] for s in initial], [s["name"] for s in sources])
            self.assertEqual([s.get("address") for s in initial],
                             ["192.0.2.5", "2001:db8::1", None, None])
            first.set_result("tick.example")
            second.set_result("tock.example")
            resolved = timing.named_sources(sources, 11)
            self.assertEqual([s["name"] for s in resolved],
                             ["tick.example", "tock.example", "PPS", "already.named"])
            self.assertEqual([s.get("address") for s in resolved],
                             ["192.0.2.5", "2001:db8::1", None, None])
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
        with patch("timing.subprocess.run") as run, patch(
                "timing.noselect_sources", return_value=(set(), set())):
            run.side_effect = [timing.subprocess.CompletedProcess([], 0, stdout=value)
                               for value in [tracking, sources, sources]]
            result = timing.read_status()
        self.assertEqual(result["stratum"], 1)
        self.assertEqual(result["last"], -3e-6)
        self.assertEqual(result["sources"][0]["reach"], 255)
        self.assertEqual(result["sources"][0]["adjusted"], -24e-9)
        self.assertIsNone(result["sources"][1]["age"])

    def test_noselect_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            main = os.path.join(folder, "chrony.conf")
            with open(main, "w") as file:
                file.write("# server 192.0.2.1 noselect\n"
                           "server 192.0.2.5 iburst noselect\n"
                           "Server Tick.Example NoSelect\n"
                           "server 2001:DB8::0001 noselect\n"
                           "peer 192.0.2.9\n"
                           "refclock SHM 0 noselect\n"
                           "refclock SHM 1 refid GPS\n"
                           "refclock PPS /dev/pps0 refid PPS noselect\n"
                           "refclock SOCK /run/x.sock noselect\n"
                           f"sourcedir {folder}\nconfdir {folder}\n")
            with open(os.path.join(folder, "lan.sources"), "w") as file:
                file.write("pool pool.example noselect\nrefclock SHM 9 noselect\n")
            names, refids = timing.noselect_sources([main, main])
            self.assertEqual(names, {"192.0.2.5", "tick.example", "2001:db8::1", "pool.example"})
            self.assertEqual(refids, {"SHM0", "PPS", "SOC3"})
            rows = [("#", "SHM0"), ("#", "GPS"), ("^", "192.0.2.5"), ("^", "198.51.100.7"),
                    ("^", "2001:db8::1"), ("=", "192.0.2.9")]
            sources = [{"mode": mode, "name": name} for mode, name in rows]
            configured = [dict(source) for source in sources]
            configured[3]["name"] = "tick.example"
            with patch("timing.CONFIGS", (main,)):
                marked = timing.mark_noselect(sources, configured)
                self.assertEqual([s["noselect"] for s in marked],
                                 [True, False, True, True, True, False])
                self.assertFalse(timing.mark_noselect(sources[3:4], [])[0]["noselect"])
        self.assertEqual(timing.noselect_sources(["/nonexistent"]), (set(), set()))

    def test_installed_looks_for_chronyc(self):
        with tempfile.TemporaryDirectory() as folder, patch("timing.PATH", folder):
            self.assertFalse(timing.installed())
            client = os.path.join(folder, "chronyc")
            with open(client, "w") as file:
                file.write("#!/bin/sh\n")
            os.chmod(client, 0o755)
            self.assertTrue(timing.installed())

    def test_missing_and_invalid_reports(self):
        with patch("timing.query", side_effect=FileNotFoundError):
            self.assertIn("error", timing.read_status())
        with patch("timing.query", return_value=[]):
            self.assertIn("error", timing.read_status())

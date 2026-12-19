import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import configure
import history

START = 1_800_000_000 // 86400 * 86400


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.settings = self.root / "pi-sky"
        self.settings.write_text("# Comment stays\n#HISTORY_DATABASE=off\nGPSD_DEVICE=/dev/gps\n")
        for name, value in (("SETTINGS", self.settings), ("STATE", self.root / "state")):
            patcher = patch.object(configure, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(configure, "service", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def filled(self, name):
        """A store with a minute of clock, a satellite, a sky cell and a timeline."""
        now = [START]
        made = history.History(str(self.root / name), self.root, host="pi", clock=lambda: now[0])
        satellite = {"gnssid": 0, "svid": 7, "az": 100, "el": 40, "ss": 41, "used": True}
        made.observe({"/dev/gps": {"TPV": {"mode": 3, "lat": 52.0, "lon": 4.0},
                                   "SKY": {"pdop": 1.8, "satellites": [satellite]}}},
                     {"correction": 1e-6, "rms": 2e-6, "frequency": 1.5, "skew": 0.01})
        now[0] += 400
        self.assertTrue(made.flush())
        made.database.close()
        return made.database

    def menu(self, *answers):
        lines, said = list(answers), []
        made = configure.Menu(ask=lambda prompt: lines.pop(0), secret=lambda prompt: lines.pop(0), say=said.append)
        made.run()
        return "\n".join(said)

    def test_every_table_is_known_with_its_columns(self):
        self.assertEqual(len(configure.TABLES), len(history.SCHEMA))
        self.assertEqual(configure.TABLES["pisky_event"], ["host", "track", "t", "value"])

    def test_transfer_copies_every_row_and_can_keep_to_one_host(self):
        source = self.filled("one.db")
        target = history.Database(str(self.root / "two.db"))
        self.addCleanup(target.close)
        copied = configure.transfer(source, target)
        self.assertGreater(copied, 8)
        self.assertEqual(configure.count_rows(target), copied)
        for table, columns in configure.TABLES.items():
            select = "SELECT %s FROM %s ORDER BY 1, 2, 3" % (", ".join(columns), table)
            self.assertEqual(source.run(select), target.run(select), table)
        # Copying again replaces the same rows, and another Pi's rows are left out.
        self.assertEqual(configure.transfer(source, target), copied)
        self.assertEqual(configure.count_rows(target), copied)
        other = history.Database(str(self.root / "three.db"))
        self.addCleanup(other.close)
        self.assertEqual(configure.transfer(source, other, "another-pi"), 0)
        self.assertEqual(configure.transfer(source, other, "pi"), copied)

    def test_settings_are_changed_in_place_and_a_password_makes_the_file_private(self):
        configure.write_setting("HISTORY_DAYS", "14")
        configure.write_setting("HISTORY_DATABASE", "mysql://u:p%40ss@db/pisky")
        configure.write_setting("HISTORY_DAYS", "30")
        self.assertEqual(self.settings.read_text(), "# Comment stays\n#HISTORY_DATABASE=off\nGPSD_DEVICE=/dev/gps\n"
                                                    "HISTORY_DATABASE=mysql://u:p%40ss@db/pisky\nHISTORY_DAYS=30\n")
        self.assertEqual(stat.S_IMODE(os.stat(self.settings).st_mode), 0o600)
        self.assertEqual(configure.read_settings()["HISTORY_DATABASE"], "mysql://u:p%40ss@db/pisky")
        configure.write_setting("HISTORY_DATABASE", None)
        self.assertNotIn("HISTORY_DATABASE", configure.read_settings())
        self.assertEqual(configure.describe("mysql://u:p%40ss@db/pisky"), "MySQL database pisky on db, as user u")

    def test_menu_switches_off_and_back_to_sqlite_and_sets_retention(self):
        (self.root / "state").mkdir()
        said = self.menu("3", "4", "14", "none", "q")
        self.assertIn("Now: SQLite file", said)
        self.assertIn("Now: No history is kept", said)
        self.assertIn("Days of long-term averages needs a number", said)
        self.assertEqual(configure.read_settings(), {"GPSD_DEVICE": "/dev/gps", "HISTORY_DATABASE": "off",
                                                     "HISTORY_DAYS": "14"})
        said = self.menu("2", "2", "x", "q")
        self.assertIn("That is where history is kept already", said)
        self.assertIn("Type 1, 2, 3, 4 or q.", said)
        self.assertNotIn("HISTORY_DATABASE", configure.read_settings())
        self.assertTrue((self.root / "state" / "history.db").exists())

    def test_menu_moves_history_into_the_chosen_store(self):
        (self.root / "state").mkdir()
        source = self.filled("elsewhere.db")
        self.settings.write_text("HISTORY_DATABASE=%s\n" % source.target)
        said = self.menu("2", "y", "q")
        self.assertIn("Copied", said)
        moved = history.Database(str(self.root / "state" / "history.db"))
        self.addCleanup(moved.close)
        self.assertEqual(configure.count_rows(moved), configure.count_rows(source))
        self.assertNotIn("HISTORY_DATABASE", configure.read_settings())

    def test_a_database_that_cannot_be_reached_changes_nothing(self):
        with patch.object(history.Database, "connect", side_effect=OSError("refused")), \
                patch("importlib.util.find_spec", return_value=object()), \
                patch.object(configure, "this_host", return_value="tock"):
            said = self.menu("1", "db.lan", "", "", "", "secret", "q")
        self.assertIn("Cannot open MySQL database pisky_tock on db.lan, as user pisky.", said)
        self.assertIn("  GRANT ALL ON `pisky_tock`.* TO 'pisky'@'%';", said)
        # The database is named after the user that was given, then this Pi.
        with patch.object(history.Database, "connect", side_effect=OSError("refused")), \
                patch("importlib.util.find_spec", return_value=object()), \
                patch.object(configure, "this_host", return_value="Tock"):
            said = self.menu("1", "db.lan", "", "Sky", "", "secret", "q")
        self.assertIn("Cannot open MySQL database sky_tock on db.lan, as user Sky.", said)
        self.assertIn("Nothing was changed.", said)
        self.assertNotIn("secret", said)
        self.assertNotIn("HISTORY_DATABASE", configure.read_settings())


if __name__ == "__main__":
    unittest.main()

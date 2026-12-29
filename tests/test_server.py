"""Checks how server.py reads chrony's and gpsd's output, using output from a real Pi.

    python3 -m unittest discover tests

The files in tests/pi-output came from a Raspberry Pi on 2026-12-29 (Debian 12, chrony 4.3,
gpsd 3.22, a u-blox 7 receiver with PPS), and are cut down to one second of GPS reports.
Because this repository is public, everything in them that depends on where the receiver is, or
when it was read, is made up. The latitude and longitude of exactly 0 are what the page showed.

The cases the Pi was not in (no fix, no satellites) are made here by changing its reports.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server

PI_OUTPUT = Path(__file__).resolve().parent / "pi-output"
MADE_UP_LATITUDE, MADE_UP_LONGITUDE = 12.5, -45.25


def pi_output(report):
    return (PI_OUTPUT / report).read_text(encoding="utf-8").strip()


def changed_gps_reports(fix_changes=None, sky_changes=None):
    """Returns the Pi's GPS reports with some fields replaced. A value of None removes the field."""
    lines = []
    for line in pi_output("gps").splitlines():
        report = json.loads(line)
        report.update((fix_changes if report["class"] == "TPV" else sky_changes) or {})
        lines.append(json.dumps({name: value for name, value in report.items() if value is not None}))
    return "\n".join(lines)


class ChronyOutput(unittest.TestCase):
    def test_clock_is_synchronized_to_pps(self):
        status = server.parse_chrony(pi_output("tracking"), 1767225613)
        self.assertEqual(status, {"synced": True, "source": "PPS", "stratum": 1, "errorMs": 0.01})

    def test_old_correction_is_not_synchronized(self):
        self.assertFalse(server.parse_chrony(pi_output("tracking"), 1767225608 + 700)["synced"])

    def test_tracking(self):
        details = server.tracking_details(pi_output("tracking"), 1767225613)
        self.assertEqual(details["referenceName"], "PPS")
        self.assertEqual(details["secondsSinceUpdate"], 5.0)
        self.assertEqual(details["frequencyPpm"], 8.1)
        self.assertEqual(details["leapStatus"], "Normal")

    def test_sources(self):
        serial_time, pps = server.sources_details(pi_output("sources"))
        self.assertEqual((serial_time["name"], serial_time["state"]), ("NEMA", "may be wrong"))
        self.assertEqual((pps["name"], pps["kind"], pps["state"]), ("PPS", "reference clock", "selected"))
        self.assertEqual((pps["pollSeconds"], pps["answersOfLast8"], pps["secondsSinceHeard"]), (8, 8, 9))
        self.assertEqual((pps["offsetSeconds"], pps["errorSeconds"]), (1.315e-06, 2.51e-07))


class GpsOutput(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, server, "privacy_level", server.HIDE_NOTHING)
        self.addCleanup(setattr, server, "DIRECTION_SECRET", None)

    def test_fix_and_satellites(self):
        details = server.gps_details(pi_output("gps"))
        self.assertEqual(details["fix"], "3D")
        self.assertEqual((details["horizontalDilution"], details["positionDilution"]), (2.5, 4.0))
        self.assertEqual(len(details["satellites"]), 18)
        self.assertEqual(sum(satellite["used"] for satellite in details["satellites"]), 6)
        self.assertEqual({satellite["system"] for satellite in details["satellites"]}, {"GPS", "SBAS", "QZSS"})

    def test_satellite_without_a_direction(self):
        qzss = [satellite for satellite in server.gps_details(pi_output("gps"))["satellites"]
                if satellite["system"] == "QZSS"]
        self.assertEqual({(satellite["elevation"], satellite["azimuth"]) for satellite in qzss}, {(None, None)})

    def test_zero_position_is_replaced_by_the_ecef_one(self):
        details = server.gps_details(pi_output("gps"))
        self.assertAlmostEqual(details["position"]["latitude"], MADE_UP_LATITUDE, places=6)
        self.assertAlmostEqual(details["position"]["longitude"], MADE_UP_LONGITUDE, places=6)
        self.assertIsNone(details["position"]["altitudeMeters"])
        self.assertEqual(details["horizontalErrorMeters"], 25.0)

    def test_zero_position_without_a_usable_ecef_one(self):
        for ecef in (None, 0.0, 1.0):
            details = server.gps_details(changed_gps_reports({"ecefx": ecef, "ecefy": ecef, "ecefz": ecef}))
            self.assertIsNone(details["position"])
            self.assertIsNone(details["horizontalErrorMeters"])

    def test_ordinary_position_is_used_as_given(self):
        details = server.gps_details(changed_gps_reports({"lat": -33.5, "lon": 20.25, "altMSL": 321.0, "eph": 4.5}))
        self.assertEqual(details["position"], {"latitude": -33.5, "longitude": 20.25, "altitudeMeters": 321.0})
        self.assertEqual(details["horizontalErrorMeters"], 4.5)

    def test_no_fix(self):
        details = server.gps_details(changed_gps_reports({"mode": 1}))
        self.assertEqual((details["fix"], details["position"]), ("none", None))
        self.assertEqual(len(details["satellites"]), 18)

    def test_no_satellites(self):
        for satellites in (None, []):  # gpsd may leave the list out, or send an empty one
            details = server.gps_details(changed_gps_reports({"mode": 1}, {"satellites": satellites}))
            self.assertEqual((details["fix"], details["satellites"]), ("none", []))

    def test_hidden_position_appears_nowhere(self):
        server.privacy_level = server.BLUR_SATELLITES
        for reports in (pi_output("gps"), changed_gps_reports({"lat": MADE_UP_LATITUDE, "lon": MADE_UP_LONGITUDE})):
            details = server.gps_details(reports)
            self.assertTrue(details["positionHidden"])
            self.assertIsNone(details["position"])
            for secret in ("12.5", "45.25", "ecef"):
                self.assertNotIn(secret, json.dumps(details))


    def hidden_details(self, reports=None, secret=b"s" * 32):
        server.privacy_level, server.DIRECTION_SECRET = server.BLUR_SATELLITES, secret
        return server.gps_details(reports or pi_output("gps"))

    def test_directions_are_exact_when_position_is_shown(self):
        details = server.gps_details(pi_output("gps"))
        self.assertEqual(details["directions"], "exact")
        self.assertEqual([(satellite["elevation"], satellite["azimuth"]) for satellite in details["satellites"][:3]],
                         [(5, 0), (10, 23), (15, 46)])

    def test_hidden_position_makes_directions_approximate(self):
        details = self.hidden_details()
        self.assertEqual(details["directions"], "approximate")
        self.assertEqual(len(details["satellites"]), 18)
        for satellite in details["satellites"]:
            self.assertIn(satellite["elevation"], (None, *range(0, 91, 15)))
            self.assertIn(satellite["azimuth"], (None, *range(0, 360, 15)))
        for number in range(1, 100):  # never off by more than the shift and the rounding together
            elevation, azimuth = server.approximate_direction(f"GPS {number}", 40, 3)
            self.assertLessEqual(abs(elevation - 40), 17.5)
            self.assertLessEqual(abs((azimuth - 3 + 180) % 360 - 180), 17.5)

    def test_hidden_position_gives_no_hint_of_satellite_numbers(self):
        for secret in (b"s" * 32, None):
            details = self.hidden_details(secret=secret)
            self.assertEqual({satellite["number"] for satellite in details["satellites"]}, {None})
            # The order gpsd lists them in must make no difference to what is sent
            sky = json.loads(pi_output("gps").splitlines()[-1])
            backwards = changed_gps_reports(sky_changes={"satellites": sky["satellites"][::-1]})
            self.assertEqual(details, self.hidden_details(backwards, secret=secret))

    def test_shifts_depend_only_on_the_secret_and_the_satellite(self):
        first = self.hidden_details()["satellites"]
        self.assertEqual(first, self.hidden_details()["satellites"])
        self.assertNotEqual(first, self.hidden_details(secret=b"t" * 32)["satellites"])
        server.DIRECTION_SECRET = b"s" * 32
        directions = {server.approximate_direction(f"GPS {number}", 37.5, 97.5) for number in range(1, 33)}
        # Halfway between multiples of 15, so different shifts must round to all four corners
        self.assertEqual(directions, {(30, 90), (30, 105), (45, 90), (45, 105)})

    def test_directions_at_the_limits(self):
        server.DIRECTION_SECRET = b"s" * 32
        for number in range(1, 100):
            for elevation in (-90, -1, 0, 89, 90):
                for azimuth in (0, 1, 359, 360):
                    shown = server.approximate_direction(f"GPS {number}", elevation, azimuth)
                    self.assertIn(shown[0], range(0, 91, 15))
                    self.assertIn(shown[1], range(0, 360, 15))

    def test_hidden_position_without_a_secret_leaves_directions_out(self):
        details = self.hidden_details(secret=None)
        self.assertEqual(details["directions"], "withheld")
        self.assertEqual({(satellite["elevation"], satellite["azimuth"]) for satellite in details["satellites"]},
                         {(None, None)})

    def test_hidden_position_coarsens_figures_worked_out_from_directions(self):
        details = self.hidden_details(changed_gps_reports({"lat": -33.5, "lon": 20.25, "eph": 4.5}))
        self.assertEqual(details["horizontalDilution"], 3)
        self.assertIsNone(details["positionDilution"])
        self.assertIsNone(details["horizontalErrorMeters"])


    def test_strictest_level_gives_nothing_about_the_satellites(self):
        server.privacy_level = server.HIDE_SATELLITES
        server.DIRECTION_SECRET = b"s" * 32
        ordinary_fix = {"lat": MADE_UP_LATITUDE, "lon": MADE_UP_LONGITUDE, "eph": 4.5}
        for reports in (pi_output("gps"), changed_gps_reports(ordinary_fix)):
            details = server.gps_details(reports)
            # The whole answer is compared, so that a figure added later has to be considered here
            self.assertEqual({name: value for name, value in details.items() if value is not None},
                             {"fix": "3D", "time": details["time"], "directions": "removed", "positionHidden": True})

    def test_privacy_settings(self):
        for setting, level in (("", "no"), ("no", "no"), ("off", "no"), ("yes", "yes"), (" True ", "yes"),
                               ("1", "yes"), ("all", "all"), ("ALL", "all")):
            self.assertEqual(server.chosen_privacy_level(setting), level)

    def test_misspelt_privacy_setting_hides_everything(self):
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(server.chosen_privacy_level("yess"), "all")
        self.assertIn("Treating it as all", log.getvalue())


class DirectionSecret(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_is_made_once_and_kept_private(self):
        secret = server.load_direction_secret(self.folder)
        self.assertEqual(len(secret), 32)
        self.assertEqual(server.load_direction_secret(self.folder), secret)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["direction-secret"])
        if os.name == "posix":
            self.assertEqual((self.folder / "direction-secret").stat().st_mode & 0o777, 0o600)

    def test_damaged_secret_is_replaced(self):
        (self.folder / "direction-secret").write_bytes(b"")
        (self.folder / "direction-secret.new").write_bytes(b"left by a power cut")
        self.assertEqual(len(server.load_direction_secret(self.folder)), 32)

    def test_nowhere_to_keep_it(self):
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertIsNone(server.load_direction_secret(None))
            self.assertIsNone(server.load_direction_secret(self.folder / "missing"))
        self.assertEqual(log.getvalue().count("directions are left out"), 2)


class StatusFiles(unittest.TestCase):
    """The files the host's status service leaves for the container."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        server.STATUS_FILE = self.folder / "tracking"
        self.addCleanup(setattr, server, "STATUS_FILE", None)
        for report in ("tracking", "sources", "gps"):
            (self.folder / report).write_text(pi_output(report), encoding="utf-8")

    def details(self):
        return server.source_details(server.chrony_report("tracking"))

    def test_all_present(self):
        self.assertNotIn(None, self.details().values())

    def test_missing_or_stale_file_leaves_the_others(self):
        (self.folder / "gps").unlink()
        long_ago = time.time() - 60
        os.utime(self.folder / "sources", (long_ago, long_ago))
        details = self.details()
        self.assertIsNone(details["gps"])
        self.assertIsNone(details["sources"])
        self.assertEqual(details["tracking"]["referenceName"], "PPS")

    def test_no_files(self):
        for report in ("tracking", "sources", "gps"):
            (self.folder / report).unlink()
        self.assertEqual(self.details(), server.NO_DETAILS)


class SiteNames(unittest.TestCase):
    """The private details are given only under names that no outsider can own."""

    def test_familiar(self):
        for host in ("192.0.2.7", "192.0.2.7:8080", "[::1]:8080", "localhost:8080", "timepi", "TimePi.local:8080",
                     "timepi.local.", "timepi.lan", "timepi.home.arpa", None):
            self.assertTrue(server.is_familiar_name(host), host)

    def test_unfamiliar(self):
        for host in ("example.com", "example.com:8080", "timepi.local.example.com", "192.0.2.7.example.com",
                     "notlocal.example", "", ".", "[example.com]", "example.com."):
            self.assertFalse(server.is_familiar_name(host), host)

    def test_allowed(self):
        with mock.patch.object(server, "allowed_names", server.chosen_names(" Pi.example.com, other.example.org.")):
            self.assertTrue(server.is_familiar_name("pi.example.com:8443"))
            self.assertTrue(server.is_familiar_name("other.example.org"))
            self.assertFalse(server.is_familiar_name("www.pi.example.com"))
        self.assertEqual(server.chosen_names(" "), frozenset())


class TimeSource(unittest.TestCase):
    """TIME_SOURCE replaces the page's own setting, because a published image can't be edited."""

    def page_with(self, time_source):
        with mock.patch.multiple(server, time_source=time_source, _page=(None, b"", "")):
            return server.page()[0]

    def test_replaces_only_the_setting(self):
        original = server.PAGE.read_bytes()
        self.assertEqual(self.page_with(None), original)
        for choice in server.TIME_SOURCES:
            self.assertEqual(self.page_with(choice), original.replace(
                b'<meta name="time-source" content="auto">',
                b'<meta name="time-source" content="' + choice.encode() + b'">'))

    def test_reads_the_setting(self):
        self.assertIsNone(server.chosen_time_source(""))
        self.assertEqual(server.chosen_time_source(" Internet "), "internet")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(server.chosen_time_source("lcoal"), "local")


if __name__ == "__main__":
    unittest.main()

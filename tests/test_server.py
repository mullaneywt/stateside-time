"""Checks how server.py reads chrony's and gpsd's output, using output from a real Pi.

    python3 -m unittest discover tests

The files in tests/pi-output came from a Raspberry Pi on 2026-12-29 (Debian 12, chrony 4.3,
gpsd 3.22, a u-blox 7 receiver with PPS), and are cut down to one second of GPS reports.
Because this repository is public, the GPS dates, the satellites' directions and the
Earth-centred (ECEF) position in `gps` are made up: together the real ones would give away
where the receiver is. The latitude and longitude of exactly 0 are what the page showed.

The cases the Pi was not in (no fix, no satellites) are made here by changing its reports.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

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
        status = server.parse_chrony(pi_output("tracking"), 1798542240)
        self.assertEqual(status, {"synced": True, "source": "PPS", "stratum": 1, "errorMs": 0.01})

    def test_old_correction_is_not_synchronized(self):
        self.assertFalse(server.parse_chrony(pi_output("tracking"), 1798542234 + 700)["synced"])

    def test_tracking(self):
        details = server.tracking_details(pi_output("tracking"), 1798542240)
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
    def tearDown(self):
        server.HIDE_POSITION = False

    def test_fix_and_satellites(self):
        details = server.gps_details(pi_output("gps"))
        self.assertEqual(details["fix"], "3D")
        self.assertEqual((details["horizontalDilution"], details["positionDilution"]), (2.27, 5.07))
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
        self.assertEqual(details["horizontalErrorMeters"], 25.21)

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
        server.HIDE_POSITION = True
        for reports in (pi_output("gps"), changed_gps_reports({"lat": MADE_UP_LATITUDE, "lon": MADE_UP_LONGITUDE})):
            details = server.gps_details(reports)
            self.assertTrue(details["positionHidden"])
            self.assertIsNone(details["position"])
            for secret in ("12.5", "45.25", "ecef"):
                self.assertNotIn(secret, json.dumps(details))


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


if __name__ == "__main__":
    unittest.main()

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
import socket
import sys
import tempfile
import threading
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


class OddNumbers(unittest.TestCase):
    """Figures that are numbers to Python but can't be shown, or can't be sent as JSON."""

    def test_number_too_big_to_be_a_number(self):
        self.assertIsNone(server.clean_number(10 ** 400))
        for odd in ("nan", "inf", "-inf", "1e999", None, [], "12abc"):
            self.assertIsNone(server.clean_number(odd), odd)

    def test_huge_number_from_gpsd_leaves_the_rest(self):
        reports = changed_gps_reports({"eph": 10 ** 400, "ecefpAcc": 10 ** 400})
        details = server.gps_details(reports)
        self.assertEqual(details["fix"], "3D")
        self.assertIsNone(details["horizontalErrorMeters"])

    def test_chrony_figures_that_are_not_finite(self):
        fields = pi_output("tracking").split(",")
        for odd in ("nan", "inf"):
            fields[server.SYSTEM_TIME_OFFSET] = odd
            with self.assertRaises(ValueError):
                server.parse_chrony(",".join(fields), float(fields[server.LAST_UPDATE_TIME]))
            # and the clock is then reported as unknown, in JSON any browser can read
            with mock.patch.object(server, "STATUS_FILE", Path("unused")):
                json.dumps(server.clock_status(",".join(fields)), allow_nan=False)


class GpsOutput(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, server, "privacy_level", server.HIDE_NOTHING)
        self.addCleanup(setattr, server, "OFFSET_SEED", None)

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
            for private_text in ("12.5", "45.25", "ecef"):
                self.assertNotIn(private_text, json.dumps(details))


    def hidden_details(self, reports=None, seed=b"s" * 32):
        server.privacy_level, server.OFFSET_SEED = server.BLUR_SATELLITES, seed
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
        for seed in (b"s" * 32, None):
            details = self.hidden_details(seed=seed)
            self.assertEqual({satellite["number"] for satellite in details["satellites"]}, {None})
            # The order gpsd lists them in must make no difference to what is sent
            sky = json.loads(pi_output("gps").splitlines()[-1])
            backwards = changed_gps_reports(sky_changes={"satellites": sky["satellites"][::-1]})
            self.assertEqual(details, self.hidden_details(backwards, seed=seed))

    def test_shifts_depend_only_on_the_seed_and_the_satellite(self):
        first = self.hidden_details()["satellites"]
        self.assertEqual(first, self.hidden_details()["satellites"])
        self.assertNotEqual(first, self.hidden_details(seed=b"t" * 32)["satellites"])
        server.OFFSET_SEED = b"s" * 32
        directions = {server.approximate_direction(f"GPS {number}", 37.5, 97.5) for number in range(1, 33)}
        # Halfway between multiples of 15, so different shifts must round to all four corners
        self.assertEqual(directions, {(30, 90), (30, 105), (45, 90), (45, 105)})

    def test_directions_at_the_limits(self):
        server.OFFSET_SEED = b"s" * 32
        for number in range(1, 100):
            for elevation in (-90, -1, 0, 89, 90):
                for azimuth in (0, 1, 359, 360):
                    shown = server.approximate_direction(f"GPS {number}", elevation, azimuth)
                    self.assertIn(shown[0], range(0, 91, 15))
                    self.assertIn(shown[1], range(0, 360, 15))

    def test_hidden_position_without_a_seed_leaves_directions_out(self):
        details = self.hidden_details(seed=None)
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
        server.OFFSET_SEED = b"s" * 32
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


class OffsetSeed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_is_made_once_and_kept_private(self):
        seed = server.load_offset_seed(self.folder)
        self.assertEqual(len(seed), 32)
        self.assertEqual(server.load_offset_seed(self.folder), seed)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["offset-seed"])
        if os.name == "posix":
            self.assertEqual((self.folder / "offset-seed").stat().st_mode & 0o777, 0o600)

    def test_damaged_seed_is_replaced(self):
        (self.folder / "offset-seed").write_bytes(b"")
        (self.folder / "offset-seed.new").write_bytes(b"left by a power cut")
        self.assertEqual(len(server.load_offset_seed(self.folder)), 32)

    def test_seed_under_the_files_first_name_is_kept(self):
        # An install made before the file was renamed must keep its shifts
        (self.folder / "direction-secret").write_bytes(b"k" * 32)
        self.assertEqual(server.load_offset_seed(self.folder), b"k" * 32)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["offset-seed"])

    def test_nowhere_to_keep_it(self):
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertIsNone(server.load_offset_seed(None))
            self.assertIsNone(server.load_offset_seed(self.folder / "missing"))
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
        for host in ("192.0.2.7", "192.0.2.7:8080", "[::1]:8080", "[::1]", "localhost:8080", "timepi",
                     "TimePi.local:8080", "timepi.local.", "timepi.lan", "timepi.home.arpa", " timepi.local "):
            self.assertTrue(server.is_familiar_name([host]), host)
        self.assertTrue(server.is_familiar_name(None))  # only a program, never a browser, sends no Host

    def test_unfamiliar(self):
        for host in ("example.com", "example.com:8080", "timepi.local.example.com", "192.0.2.7.example.com",
                     "notlocal.example", "", ".", "[example.com]", "example.com."):
            self.assertFalse(server.is_familiar_name([host]), host)

    def test_malformed_hosts_are_unfamiliar(self):
        # Each of these looks like an address or a home-network name from one end only
        for host in ("[::1].example.com", "[::1]example.com", "example.com/.local", "example.com#.local",
                     "example.com?x.local", "timepi.local@example.com", "example.com\r\n .local",
                     "example.com .local", "[::1", "[]", "[::1]:8080:x", "example.com:80.local", "192.0.2.7,example.com"):
            self.assertFalse(server.is_familiar_name([host]), host)

    def test_two_host_headers_are_unfamiliar(self):
        self.assertFalse(server.is_familiar_name(["192.0.2.7", "example.com"]))
        self.assertFalse(server.is_familiar_name(["192.0.2.7", "192.0.2.7"]))

    def test_allowed(self):
        with mock.patch.object(server, "allowed_names", server.chosen_names(" Pi.example.com, other.example.org.")):
            self.assertTrue(server.is_familiar_name(["pi.example.com:8443"]))
            self.assertTrue(server.is_familiar_name(["other.example.org"]))
            self.assertFalse(server.is_familiar_name(["www.pi.example.com"]))
        self.assertEqual(server.chosen_names(" "), frozenset())
        # a port after a name is dropped, or the name could never match
        self.assertEqual(server.chosen_names("Pi.example.com:8080, timepi.example.org.:443 , . ,:80"),
                         frozenset({"pi.example.com", "timepi.example.org"}))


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


class StatusPage(unittest.TestCase):
    """STATUS_PAGE=no turns the Time source view off. LiveServer checks that /api/status is gone too."""

    def test_changes_only_the_pages_setting(self):
        original = server.PAGE.read_bytes()
        for offered, expected in ((True, original), (False, original.replace(
                b'<meta name="status-page" content="yes">', b'<meta name="status-page" content="no">'))):
            with mock.patch.multiple(server, status_page=offered, _page=(None, b"", "")):
                self.assertEqual(server.page()[0], expected)
        self.assertNotEqual(original, expected)

    def test_reads_the_setting(self):
        for setting, offered in (("", True), (" Yes ", True), ("on", True), ("no", False), ("OFF", False)):
            self.assertEqual(server.chosen_status_page(setting), offered, setting)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(server.chosen_status_page("nno"))

    def test_details_are_not_read_when_off(self):
        with mock.patch.multiple(server, status_page=False, chrony_report=mock.Mock(return_value=None)), \
                mock.patch.object(server, "source_details") as read_details, \
                mock.patch.object(server.Handler, "status", server.Handler.status):
            server.read_clock()
        read_details.assert_not_called()


class LiveServer(unittest.TestCase):
    """Starts the real server on a spare port and sends it requests no browser would."""

    @classmethod
    def setUpClass(cls):
        cls.server = server.Server(("127.0.0.1", 0), server.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def send(self, request, wait_seconds=5):
        """Sends raw bytes and returns everything the server answered before it hung up, or
        before `wait_seconds` passed (the answer then ends with b"<still open>")."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=wait_seconds) as connection:
            connection.sendall(request)
            answer = b""
            try:
                while chunk := connection.recv(65536):
                    answer += chunk
            except TimeoutError:
                answer += b"<still open>"
            except ConnectionError:
                pass  # hung up with our bytes unread
            return answer

    def status_reply(self, host_lines):
        return self.send(b"GET /api/status HTTP/1.1\r\n" + host_lines + b"Connection: close\r\n\r\n")

    def test_status_is_given_under_the_servers_own_address(self):
        self.assertTrue(self.status_reply(b"Host: 127.0.0.1:%d\r\n" % self.port).startswith(b"HTTP/1.1 200 "))

    def test_status_is_gone_when_the_status_page_is_off(self):
        with mock.patch.object(server, "status_page", False):
            self.assertTrue(self.status_reply(b"Host: 127.0.0.1\r\n").startswith(b"HTTP/1.1 404 "))

    def test_status_is_refused_under_names_made_to_look_familiar(self):
        for host_lines in (b"Host: website.example\r\n",
                           b"Host: 127.0.0.1\r\nHost: website.example\r\n",
                           b"Host: [::1].website.example\r\n",
                           b"Host: website.example/.local\r\n",
                           b"Host: website.example\r\n .local\r\n"):
            self.assertTrue(self.status_reply(host_lines).startswith(b"HTTP/1.1 403 "), host_lines)

    def test_request_in_the_oldest_form_is_answered(self):
        # "GET /path" with no version and no headers: HTTP as it was in 1991
        self.assertTrue(self.send(b"GET /api/status\r\n\r\n").startswith(b'{"tracking"'))

    def test_only_the_three_addresses_exist(self):
        for path in (b"/server.py", b"/../server.py", b"/.env", b"/index.html/", b"/api/status/x", b"/API/STATUS"):
            reply = self.send(b"GET " + path + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            self.assertTrue(reply.startswith(b"HTTP/1.1 404 "), path)

    def test_oversized_request_is_dropped(self):
        filler = b"X-Filler: " + b"a" * 8000 + b"\r\n"
        request = b"GET /api/time HTTP/1.1\r\nHost: 127.0.0.1\r\n" + filler * 20 + b"\r\n"
        self.assertGreater(len(request), server.REQUEST_MAX_BYTES)
        reply = self.send(request)
        self.assertNotIn(b"200 OK", reply)
        self.assertFalse(reply.endswith(b"<still open>"))

    def test_slow_request_is_dropped(self):
        with mock.patch.object(server, "REQUEST_SECONDS", 1):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
                started = time.monotonic()
                hung_up = False
                for byte in b"GET /api/time HTTP/1.1\r\nHost: 127.0.0.1\r\n":
                    try:
                        connection.sendall(bytes([byte]))
                        connection.settimeout(0.2)
                        try:
                            hung_up = connection.recv(100) == b""
                        except TimeoutError:
                            pass
                    except ConnectionError:
                        hung_up = True
                    if hung_up:
                        break
                self.assertTrue(hung_up, "the server kept a request that arrived a byte at a time")
                self.assertLess(time.monotonic() - started, 4)

    def test_each_request_on_a_connection_gets_its_own_allowance(self):
        # Together these are well over the size limit, but each one is small
        request = b"GET /api/time HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Filler: " + b"a" * 2000 + b"\r\n\r\n"
        count = server.REQUEST_MAX_BYTES // len(request) * 3
        last = b"GET /api/time HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        self.assertEqual(self.send(request * count + last).count(b"HTTP/1.1 200 OK"), count + 1)

    def test_refusals_are_plain_text_with_the_usual_headers(self):
        # What the library refuses itself (other methods, unreadable request lines) must not
        # come back as its own web page, which repeats part of the request.
        for request in (b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
                        b"<script>x</script> / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
                        b"GET / HTTP/9.9\r\n\r\n",
                        b"nonsense\r\n\r\n"):
            reply = self.send(request)
            self.assertNotIn(b"<", reply, request)
            self.assertRegex(reply, rb"^(HTTP/1\.[01] )?[45]\d\d ", request)
            if reply.startswith(b"HTTP/"):
                # (Python 3.11 answers an unknown HTTP version in the 1991 form: text and no headers)
                headers = reply.split(b"\r\n\r\n", 1)[0].lower()
                self.assertIn(b"content-type: text/plain", headers, request)
                self.assertIn(b"x-content-type-options: nosniff", headers, request)
            self.assertFalse(reply.endswith(b"<still open>"), request)

    def test_replies_are_not_for_other_sites(self):
        for path in (b"/", b"/api/time", b"/api/status", b"/nothing"):
            reply = self.send(b"GET " + path + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            self.assertIn(b"cross-origin-resource-policy: same-origin", reply.split(b"\r\n\r\n", 1)[0].lower(), path)


if __name__ == "__main__":
    unittest.main()

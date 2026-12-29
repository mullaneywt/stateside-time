#!/usr/bin/env python3
"""Serves the Stateside Time page and this machine's clock. Standard library only.

    python3 server.py [--port 8080] [--bind 0.0.0.0] [--status-file PATH]
                      [--time-source auto|local|internet] [--status-page yes|no]
                      [--hide-position [yes|all]] [--state-dir FOLDER]
                      [--allow-names NAME[,NAME...]]
                      [--version]

In a container, chrony and gpsd stay on the host. A service there
(stateside-time-status.service) writes their status to files every few seconds, and
--status-file names the first of them.

The clock is only as good as the system clock, so keep that disciplined with
chrony (or ntpd / systemd-timesyncd) using your GPS or NTP source.

There is no login and no encryption: run it on a network you trust.

What it serves, and nothing else:
    /  and  /index.html    the page (index.html beside this file)
    /api/time              this machine's clock and whether it is synchronized, as JSON
    /api/status            what chrony and the GPS receiver report, as JSON, for the
                           page's "Time source" view. Not served with --status-page no
                           or --time-source internet

How this file is laid out:
    1. Settings
    2. The page and its security policy
    3. Clock status      is this machine's clock synchronized, and to what?
    4. Source details    chrony's figures, its sources, and the GPS satellites
    5. Handler           answers one request
    6. Server            limits how many connections are open at once
    7. Startup
"""
import argparse
import base64
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ---------- 1. Settings ----------

VERSION = "0.1.0"      # a release is tagged with this number; see RELEASING.md
PAGE = Path(__file__).resolve().with_name("index.html")
STATUS_EVERY = 10      # seconds between clock status checks
STATUS_MAX_AGE = 45    # older than this, the status is reported as unknown
MAX_CONNECTIONS = 128  # in total
MAX_PER_CLIENT = 16    # from one address
# One request (its first line and its headers) must arrive within this many seconds and be no
# bigger than this. A browser's request is a few hundred bytes and arrives at once. Without
# these, one client could keep its connections open for ever by sending a byte now and then,
# or fill the memory with megabytes of headers. See RequestReader.
REQUEST_SECONDS = 20
REQUEST_MAX_BYTES = 32 * 1024
IDLE_SECONDS = 10      # how long a connection may stay silent, waiting for bytes either way
# What /api/time reports about the clock when this machine can't tell:
#   synced   True, False, or None for "can't tell"
#   source   what the clock is synchronized to ("PPS", "GPS", an address)
#   stratum  steps away from a reference clock: 1 is directly on GPS
#   errorMs  the most the clock is likely to be off, in milliseconds
UNKNOWN = {"synced": None, "source": None, "stratum": None, "errorMs": None}
# What /api/status reports when nothing is known. Each part is None until there is fresh data.
NO_DETAILS = {"tracking": None, "sources": None, "gps": None}
STATUS_FILE = None     # set by --status-file: where the host writes `chronyc -n -c tracking`

# How much of the GPS data /api/status gives away, set by --hide-position or HIDE_POSITION:
HIDE_NOTHING = "no"      # the position, and every satellite's number and exact direction
BLUR_SATELLITES = "yes"  # no position, no satellite numbers, and only approximate directions
HIDE_SATELLITES = "all"  # no position, and nothing about the satellites either
privacy_level = HIDE_NOTHING

# At the middle level, satellite directions are made approximate and satellite numbers
# are left out, because they can be worked back to the position. See approximate_direction.
DIRECTION_OFFSET = 10    # degrees: the most a direction is shifted either way
DIRECTION_ROUNDING = 15  # degrees: shifted directions are then rounded to a multiple of this
# Random bytes that decide the shifts, kept in the --state-dir folder. Anyone who learns them
# can undo the shifts, so they must stay private: never send, print or log them.
OFFSET_SEED = None
OFFSET_SEED_FILE = "offset-seed"
OLD_OFFSET_SEED_FILE = "direction-secret"  # the file's first name: still found, and then renamed


# Where the page takes its time from, set by --time-source or TIME_SOURCE. None leaves the
# page's own setting (the "time-source" line near the top of index.html) as it is.
TIME_SOURCES = ("auto", "local", "internet")
time_source = None

# Whether the page's "Time source" view and /api/status are offered, set by --status-page or
# STATUS_PAGE. Never with the time source "internet". When not, chrony's sources and the GPS receiver aren't even read.
status_page = True

# Names ending in these exist only on a home or office network: nobody can register one on
# the internet. See is_familiar_name for why that matters.
LOCAL_NAME_ENDINGS = ("localhost", "local", "lan", "home", "internal", "home.arpa", "localdomain")
allowed_names = frozenset()  # further names, set by --allow-names or ALLOWED_NAMES


# ---------- 2. The page and its security policy ----------

# The line in index.html that says where the page takes its time from. SETUP.md explains the choices.
TIME_SOURCE_LINE = re.compile(rb'<meta name="time-source" content="[^"]*">')

# The line in index.html that says whether it offers the "Time source" view
STATUS_PAGE_LINE = re.compile(rb'<meta name="status-page" content="[^"]*">')

# The page is read once and kept until the file changes: (file stamp, contents, security policy)
_page = (None, b"", "")


def page():
    """Returns (contents, security policy) for index.html.

    The policy (a Content-Security-Policy header) lists a fingerprint of every script
    in the file, so a browser will run those scripts and no others. It is worked out
    from the file itself, so editing index.html needs no change here.
    """
    global _page
    stat = PAGE.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    if _page[0] != stamp:
        data = PAGE.read_bytes()
        if time_source:
            chosen_line = f'<meta name="time-source" content="{time_source}">'.encode()
            data, lines_changed = TIME_SOURCE_LINE.subn(chosen_line, data, count=1)
            if not lines_changed:
                print("index.html has no time-source line, so TIME_SOURCE has no effect", file=sys.stderr, flush=True)
        if not status_page:  # only hides the link: what counts is that /api/status is gone
            data = STATUS_PAGE_LINE.sub(b'<meta name="status-page" content="no">', data, count=1)
        scripts = " ".join(
            "'sha256-" + base64.b64encode(hashlib.sha256(code).digest()).decode() + "'"
            for code in re.findall(rb"<script>(.*?)</script>", data, re.S))
        scripts = scripts or "'none'"
        policy = (f"default-src 'none'; script-src {scripts}; style-src 'unsafe-inline'; img-src data:; "
                  "connect-src 'self' https://www.cloudflare.com; base-uri 'none'; form-action 'none'; "
                  "frame-ancestors 'none'")
        _page = (stamp, data, policy)
    return _page[1], _page[2]


# ---------- 3. Clock status ----------

def run_command(*command):
    """Runs a program and returns what it printed, or None if it failed or took over 5 seconds."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


# The columns of `chronyc -c tracking`, which prints one comma-separated line.
# Only the ones used here are named; the numbers are positions in that line.
REFERENCE_ID = 0        # the source's ID in hexadecimal
REFERENCE_NAME = 1      # the source's name or address
STRATUM = 2
LAST_UPDATE_TIME = 3    # when the clock was last corrected, as Unix time
SYSTEM_TIME_OFFSET = 4  # how far the clock is from where chrony wants it, in seconds
LAST_OFFSET = 5         # the offset measured at the last correction, in seconds
RMS_OFFSET = 6          # the long-run average size of the offset, in seconds
FREQUENCY = 7           # how fast or slow the machine's crystal runs, in parts per million
RESIDUAL_FREQUENCY = 8  # the part of that not yet corrected, in parts per million
SKEW = 9                # how uncertain the frequency figure is, in parts per million
ROOT_DELAY = 10         # network delay to the reference clock, in seconds
ROOT_DISPERSION = 11    # accumulated uncertainty, in seconds
UPDATE_INTERVAL = 12    # seconds between corrections
LEAP_STATUS = 13        # "Normal", or "Not synchronised"

# Reference IDs that mean "no real source": none at all, and chrony's "local" mode
# (127.127.1.1), where it runs free on the machine's own crystal.
NO_REFERENCE_IDS = ("00000000", "7F7F0101")


def parse_chrony(line, now):
    """Reads one line of `chronyc -n -c tracking`. `now` is the current Unix time."""
    fields = line.split(",")
    has_source = fields[LEAP_STATUS] != "Not synchronised" and fields[REFERENCE_ID].upper() not in NO_REFERENCE_IDS
    # After its sources vanish (GPS antenna unplugged), chrony goes on naming the last
    # one. The age of the last correction shows the truth: once it is several update
    # intervals old (and at least ten minutes), the clock is coasting.
    seconds_since_update = now - float(fields[LAST_UPDATE_TIME])
    synced = has_source and seconds_since_update < max(600.0, 4 * float(fields[UPDATE_INTERVAL]))
    # chrony's own bound on the clock's error: the current offset, plus half the root
    # delay, plus the root dispersion
    error_seconds = abs(float(fields[SYSTEM_TIME_OFFSET])) + float(fields[ROOT_DELAY]) / 2 + float(fields[ROOT_DISPERSION])
    if not math.isfinite(error_seconds):
        # "nan" and "inf" count as numbers to float(), but can't be sent to the page as JSON
        raise ValueError("chrony's figures are not finite")
    return {
        "synced": synced,
        "source": clean_text(fields[REFERENCE_NAME]) if synced else None,
        "stratum": int(fields[STRATUM]) if synced else None,
        "errorMs": round(error_seconds * 1000, 3) if synced else None,
    }


def status_text(report, max_bytes):
    """Returns one of the files the host writes beside the status file ("tracking",
    "sources" or "gps"), or None if it is missing or stale. If the writer stops, the
    files go stale and we stop trusting them."""
    path = STATUS_FILE if report == "tracking" else STATUS_FILE.with_name(report)
    try:
        if abs(time.time() - path.stat().st_mtime) > STATUS_MAX_AGE:
            return None
        with path.open(encoding="utf-8", errors="replace") as status_file:
            return status_file.read(max_bytes).strip() or None
    except OSError:
        return None


def chrony_report(report):
    """Returns what `chronyc -n -c <report>` prints ("tracking" or "sources"), from the
    host's file in a container or by running chronyc here. None if there is no answer."""
    if STATUS_FILE:
        return status_text(report, 20000)
    if shutil.which("chronyc"):
        # -n: no reverse DNS lookup, which can hang on a network with no internet
        return run_command("chronyc", "-n", "-c", report) or None
    return None


def clock_status(tracking_line):
    """Returns the clock's status in the shape of UNKNOWN. `tracking_line` is chrony's
    tracking report, or None if chrony gave none."""
    if tracking_line:
        try:
            return parse_chrony(tracking_line, time.time())
        except (IndexError, ValueError):
            pass
    status = dict(UNKNOWN)
    if not STATUS_FILE and not shutil.which("chronyc"):
        # No chrony: systemd can at least say whether something is keeping the clock in step
        answer = run_command("timedatectl", "show", "-p", "NTPSynchronized", "--value")
        if answer in ("yes", "no"):
            status["synced"] = answer == "yes"
    return status


# ---------- 4. Source details ----------
# Everything here ends up on the page's "Time source" view. It comes from other
# programs, so every value is checked: numbers must be real numbers in a sane range,
# and text is cut down to plain characters.

def clean_text(value, max_length=40):
    """Returns `value` as short text with only plain characters."""
    return re.sub(r"[^\w .:()/+-]", "", str(value))[:max_length]


def clean_number(value, low=-1e9, high=1e9):
    """Returns `value` as a number if it is one and lies between `low` and `high`, else None."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):  # OverflowError: a whole number of hundreds of digits
        return None
    return number if math.isfinite(number) and low <= number <= high else None


def tracking_details(line, now):
    """Reads `chronyc -n -c tracking` in full, for display. `now` is the current Unix time."""
    fields = line.split(",")
    last_update = clean_number(fields[LAST_UPDATE_TIME], 0, 1e11)
    return {
        "referenceId": clean_text(fields[REFERENCE_ID], 8),
        "referenceName": clean_text(fields[REFERENCE_NAME]),
        "stratum": clean_number(fields[STRATUM], 0, 16),
        # zero means chrony has never corrected the clock
        "secondsSinceUpdate": round(now - last_update, 1) if last_update else None,
        "systemOffsetSeconds": clean_number(fields[SYSTEM_TIME_OFFSET]),
        "lastOffsetSeconds": clean_number(fields[LAST_OFFSET]),
        "rmsOffsetSeconds": clean_number(fields[RMS_OFFSET]),
        "frequencyPpm": clean_number(fields[FREQUENCY]),
        "residualFrequencyPpm": clean_number(fields[RESIDUAL_FREQUENCY]),
        "skewPpm": clean_number(fields[SKEW]),
        "rootDelaySeconds": clean_number(fields[ROOT_DELAY]),
        "rootDispersionSeconds": clean_number(fields[ROOT_DISPERSION]),
        "updateIntervalSeconds": clean_number(fields[UPDATE_INTERVAL]),
        "leapStatus": clean_text(fields[LEAP_STATUS]),
    }


# `chronyc -c sources` prints one comma-separated line per source. Its first two
# columns are single characters, spelled out here in words for the page.
SOURCE_KINDS = {"^": "server", "=": "peer", "#": "reference clock"}
SOURCE_STATES = {"*": "selected", "+": "combined", "-": "not combined",
                 "x": "may be wrong", "~": "too variable",
                 "?": "not selectable"}  # unreachable, still starting, or marked "noselect" in chrony.conf
MAX_SOURCES = 32


def sources_details(text):
    """Reads `chronyc -n -c sources`: a list with one entry per source."""
    sources = []
    for line in text.splitlines()[:MAX_SOURCES]:
        # kind, state, name, stratum, poll, reach, last heard, adjusted offset, measured offset, error
        fields = line.split(",")
        if len(fields) < 10:
            continue
        poll_exponent = clean_number(fields[4], -10, 24)  # the poll interval is 2 to this power, in seconds
        try:
            # "reach" is the last eight polls as octal digits, one bit per poll: 377 is all eight answered
            answers_of_last_8 = bin(int(fields[5], 8) & 0xFF).count("1")
        except ValueError:
            answers_of_last_8 = None
        sources.append({
            "kind": SOURCE_KINDS.get(fields[0], "source"),
            "state": SOURCE_STATES.get(fields[1], "unknown"),
            "name": clean_text(fields[2]),
            "stratum": clean_number(fields[3], 0, 16),
            "pollSeconds": 2.0 ** poll_exponent if poll_exponent is not None else None,
            "answersOfLast8": answers_of_last_8,
            "secondsSinceHeard": clean_number(fields[6], 0, 1e8),  # a source never heard reports a huge number
            "offsetSeconds": clean_number(fields[7]),
            "errorSeconds": clean_number(fields[9]),
        })
    return sources


# gpsd numbers each satellite system ("gnssid"). Older versions of gpsd leave it out.
SATELLITE_SYSTEMS = {0: "GPS", 1: "SBAS", 2: "Galileo", 3: "BeiDou", 4: "IMES", 5: "QZSS", 6: "GLONASS", 7: "NavIC"}
FIX_KINDS = {0: "none", 1: "none", 2: "2D", 3: "3D"}  # gpsd's "mode"
MAX_SATELLITES = 80


def gps_reports():
    """Returns gpsd's recent reports, one JSON object per line: from the host's file in a
    container, or by listening to gpsd here for a few seconds. None if there are none."""
    if STATUS_FILE:
        return status_text("gps", 400000)
    if not shutil.which("gpspipe"):
        return None
    try:
        # -w: gpsd's own JSON reports. -n 12: stop after twelve lines; with no receiver
        # attached that never comes, so the timeout ends it.
        output = subprocess.run(["gpspipe", "-w", "-n", "12"], capture_output=True, timeout=4).stdout
    except subprocess.TimeoutExpired as expired:
        output = expired.stdout or b""
    except OSError:
        return None
    return output.decode("utf-8", "replace").strip() or None


def latitude_longitude_from_ecef(x, y, z):
    """Converts a position given as metres from the centre of the Earth ("ECEF": x towards
    0° N 0° E, y towards 90° E, z towards the north pole) to latitude and longitude in
    degrees. Uses Bowring's formula, which is good to well under a millimetre on the ground.
    """
    equator_radius, flattening = 6378137.0, 1 / 298.257223563  # the WGS 84 Earth, which GPS uses
    polar_radius = equator_radius * (1 - flattening)
    eccentricity_squared = flattening * (2 - flattening)
    second_eccentricity_squared = eccentricity_squared / (1 - eccentricity_squared)
    distance_from_axis = math.hypot(x, y)
    angle = math.atan2(z * equator_radius, distance_from_axis * polar_radius)
    latitude = math.atan2(z + second_eccentricity_squared * polar_radius * math.sin(angle) ** 3,
                          distance_from_axis - eccentricity_squared * equator_radius * math.cos(angle) ** 3)
    return math.degrees(latitude), math.degrees(math.atan2(y, x))


def fix_position(fix):
    """Returns (position, horizontal error in metres) from a "TPV" report. Either can be None."""
    latitude = clean_number(fix.get("lat"), -90, 90)
    longitude = clean_number(fix.get("lon"), -180, 180)
    if latitude is not None and longitude is not None and (latitude, longitude) != (0, 0):
        return {
            "latitude": latitude,
            "longitude": longitude,
            "altitudeMeters": clean_number(fix.get("altMSL", fix.get("alt")), -1000, 100000),  # above sea level
        }, clean_number(fix.get("eph"), 0, 1e7)
    # gpsd 3.22 with a u-blox 7 was seen to report a 3D fix at exactly 0, 0 with an impossible
    # error (eph -0.001), while still giving an error for the ECEF position. So 0, 0 is never
    # believed, and the ECEF position is used if it is somewhere near the Earth's surface.
    x, y, z, error = (clean_number(fix.get(name)) for name in ("ecefx", "ecefy", "ecefz", "ecefpAcc"))
    if None in (x, y, z) or not 6.3e6 < math.hypot(x, y, z) < 6.5e6:
        return None, None
    latitude, longitude = latitude_longitude_from_ecef(x, y, z)
    # No height: the one gpsd gives belongs to 0, 0 as well
    return ({"latitude": round(latitude, 7), "longitude": round(longitude, 7), "altitudeMeters": None},
            clean_number(error, 0, 1e7))


def load_offset_seed(folder):
    """Returns the random seed behind the direction shifts, creating it on first use.

    It is kept in a file because the shifts must stay the same across restarts: every new
    set of shifts gives an observer another sample to average, which wears the protection
    away. Returns None if it can't be kept; directions are then left out altogether.
    """
    if folder is None:
        print("No --state-dir given, so satellite directions are left out", file=sys.stderr, flush=True)
        return None
    path = Path(folder) / OFFSET_SEED_FILE
    old_path = Path(folder) / OLD_OFFSET_SEED_FILE
    try:
        if not path.exists() and old_path.exists():
            # An install from before the file was renamed: keep its seed, so its shifts stay the same
            old_path.replace(path)
        if path.exists():
            seed = path.read_bytes()
            if len(seed) == 32:
                return seed
        # Missing or damaged. Written under another name first, so that a power cut
        # can't leave half a seed.
        seed = secrets.token_bytes(32)
        unfinished = path.with_suffix(".new")
        unfinished.unlink(missing_ok=True)
        with open(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as seed_file:
            seed_file.write(seed)
            seed_file.flush()
            os.fsync(seed_file.fileno())
        unfinished.replace(path)
        return seed
    except OSError as err:
        print(f"Can't keep the offset seed in {folder}, so satellite directions are left out: {err}",
              file=sys.stderr, flush=True)
        return None


def approximate_direction(satellite_name, elevation, azimuth):
    """Returns (elevation, azimuth) shifted and then rounded, for when the position is hidden.

    Each satellite has its own two shifts, worked out from the seed and its name, so they
    never change and can't be worked out from this public code. This makes locating the
    receiver harder, not impossible: SETUP.md says what is still given away.
    """
    if OFFSET_SEED is None or elevation is None:
        return None, None
    digest = hmac.new(OFFSET_SEED, satellite_name.encode(), hashlib.sha256).digest()
    # Two numbers spread evenly between -DIRECTION_OFFSET and +DIRECTION_OFFSET
    elevation_shift, azimuth_shift = (
        (int.from_bytes(part, "big") / 2 ** 64 * 2 - 1) * DIRECTION_OFFSET for part in (digest[:8], digest[8:16]))
    # The elevation stays between the horizon and straight up. The bearing wraps round at north.
    shifted_elevation = min(90, max(0, elevation + elevation_shift))
    rounded_elevation = round(shifted_elevation / DIRECTION_ROUNDING) * DIRECTION_ROUNDING
    if azimuth is None:
        return rounded_elevation, None
    return rounded_elevation, round((azimuth + azimuth_shift) / DIRECTION_ROUNDING) * DIRECTION_ROUNDING % 360


def chosen_privacy_level(setting):
    """Returns the privacy level that a HIDE_POSITION value asks for. A value that isn't
    understood gives the strictest level, so that a typing mistake can't reveal anything."""
    setting = setting.strip().lower()
    if setting in ("", "no", "0", "false", "off"):
        return HIDE_NOTHING
    if setting in ("yes", "1", "true", "on"):
        return BLUR_SATELLITES
    if setting != HIDE_SATELLITES:
        print("HIDE_POSITION should be no, yes or all. Treating it as all.", file=sys.stderr, flush=True)
    return HIDE_SATELLITES


def chosen_time_source(setting):
    """Returns the time source that a TIME_SOURCE value asks for, or None if it is empty. A
    value that isn't understood gives "local", the only one that never contacts an outside
    server, so that a typing mistake can't send visitors to one."""
    setting = setting.strip().lower()
    if not setting:
        return None
    if setting not in TIME_SOURCES:
        print("TIME_SOURCE should be auto, local or internet. Treating it as local.", file=sys.stderr, flush=True)
        return "local"
    return setting


def chosen_status_page(setting):
    """Returns whether a STATUS_PAGE value asks for the "Time source" view. Empty means yes. A
    value that isn't understood means no, so that a typing mistake can't reveal anything."""
    setting = setting.strip().lower()
    if setting in ("", "yes", "1", "true", "on"):
        return True
    if setting not in ("no", "0", "false", "off"):
        print("STATUS_PAGE should be yes or no. Treating it as no.", file=sys.stderr, flush=True)
    return False


def gps_details(text):
    """Reads gpsd's reports: the latest fix (a "TPV" report) and the latest list of
    satellites (a "SKY" report). Returns None if there is neither."""
    fix = sky = precision = None
    for line in text.splitlines()[-40:]:
        try:
            report = json.loads(line)
        except ValueError:
            continue
        if not isinstance(report, dict):
            continue
        if report.get("class") == "TPV":
            fix = report
        elif report.get("class") == "SKY":
            # Newer versions of gpsd split this in two: one report with the satellites,
            # another with only the precision figures.
            if isinstance(report.get("satellites"), list):
                sky = report
            if "hdop" in report:
                precision = report
    if fix is None and sky is None:
        return None
    fix, precision = fix or {}, precision or {}
    if privacy_level == HIDE_SATELLITES:
        # Built separately, so that a figure added below can't slip in here. Even the number of
        # satellites is left out: recorded over a day, it shows when they rise and set, which
        # depends on where the receiver is.
        return {
            "fix": FIX_KINDS.get(fix.get("mode")),
            "time": clean_text(fix.get("time", ""), 30) or None,
            "horizontalErrorMeters": None,
            "horizontalDilution": None,
            "positionDilution": None,
            "satellites": None,
            "directions": "removed",
            "positionHidden": True,
            "position": None,
        }

    satellites = []
    for satellite in (sky or {}).get("satellites", [])[:MAX_SATELLITES]:
        if not isinstance(satellite, dict):
            continue
        number = clean_number(satellite.get("PRN"), 0, 1000)
        system = SATELLITE_SYSTEMS.get(satellite.get("gnssid"))
        if system is None and number is not None:
            # No system given: the old numbering puts GPS at 1-32, SBAS at 33-64, GLONASS at 65-96
            system = "GPS" if number <= 32 else "SBAS" if number <= 64 else "GLONASS" if number <= 96 else "Other"
        system = system or "Other"
        number = clean_number(satellite.get("svid"), 0, 1000) or number  # its number within its own system
        elevation = clean_number(satellite.get("el"), -90, 90)
        # For a satellite whose direction isn't known yet, gpsd leaves out the elevation
        # but still gives an azimuth of 0, which means nothing.
        azimuth = clean_number(satellite.get("az"), 0, 360) if elevation is not None else None
        if privacy_level == BLUR_SATELLITES:
            elevation, azimuth = approximate_direction(f"{system} {number}", elevation, azimuth)
            number = None  # which satellites are overhead at a known time gives away the area
        satellites.append({
            "system": system,
            "number": number,
            "elevation": elevation,                                    # degrees above the horizon
            "azimuth": azimuth,                                        # degrees clockwise from north
            "signal": clean_number(satellite.get("ss"), 0, 100),       # signal to noise (C/N0) in dB-Hz
            "used": satellite.get("used") is True,                     # whether the fix uses it
        })

    if privacy_level == BLUR_SATELLITES:
        # gpsd lists satellites by number, so that order would hint at the numbers. This one
        # depends only on what is shown.
        satellites.sort(key=lambda satellite: [
            (value is None, value or 0) for value in (
                not satellite["used"], satellite["elevation"], satellite["azimuth"], satellite["signal"])
        ] + [satellite["system"]])

    has_fix = fix.get("mode") in (2, 3)
    position, horizontal_error = fix_position(fix) if has_fix else (None, None)
    # "dilution of precision": how well spread the satellites are. Lower is better; under 2 is good.
    horizontal_dilution = clean_number(precision.get("hdop"), 0, 100)
    position_dilution = clean_number(precision.get("pdop"), 0, 100)
    if privacy_level == BLUR_SATELLITES:
        # These are worked out from the satellites' exact directions, so exact figures would
        # help undo the approximate ones. The page shows only the one that is kept.
        horizontal_error = position_dilution = None
        if horizontal_dilution is not None:
            horizontal_dilution = math.ceil(horizontal_dilution)
    return {
        "fix": FIX_KINDS.get(fix.get("mode")),
        # gpsd's own estimate of the time error ("ept") is left out: gpsd 3.22 gives a fixed
        # 0.005 s when the receiver supplies none, which says nothing about this receiver.
        "time": clean_text(fix.get("time", ""), 30) or None,
        "horizontalErrorMeters": horizontal_error,
        "horizontalDilution": horizontal_dilution,
        "positionDilution": position_dilution,
        "satellites": satellites,
        # how the satellites' directions are given: "exact", "approximate" or "withheld" (or
        # "removed", above, when nothing about the satellites is given)
        "directions": "exact" if privacy_level == HIDE_NOTHING else "approximate" if OFFSET_SEED else "withheld",
        "positionHidden": privacy_level != HIDE_NOTHING,
        "position": position if privacy_level == HIDE_NOTHING else None,
    }


def source_details(tracking_line):
    """Returns everything /api/status reports, in the shape of NO_DETAILS. A part that
    can't be read is left as None; it never stops the others."""
    details = dict(NO_DETAILS)
    for part, read, text in (
            ("tracking", lambda text: tracking_details(text, time.time()), tracking_line),
            ("sources", sources_details, chrony_report("sources")),
            ("gps", gps_details, gps_reports())):
        if text:
            try:
                details[part] = read(text)
            except Exception:  # whatever is wrong with one program's output, the others are still shown
                pass
    return details


# ---------- 5. Handler ----------

def chosen_names(setting):
    """Returns the names in an ALLOWED_NAMES value, which are separated by commas or spaces.
    A port written after a name ("pi.example.com:8080") is dropped: names are allowed, whatever
    the port, and with the port left on the name would never match."""
    names = (re.sub(r":\d*$", "", name).rstrip(".").lower() for name in re.split(r"[,\s]+", setting))
    return frozenset(name for name in names if name)


# What a Host header may look like: an IPv6 address in square brackets or a plain name or IPv4
# address, then perhaps a colon and a port. Nothing before, between or after.
HOST_HEADER = re.compile(r"(?:\[(?P<ipv6>[0-9a-f:.%]+)\]|(?P<name>[a-z0-9._-]+))(?::[0-9]*)?", re.ASCII)


def is_familiar_name(host_headers):
    """Whether a request used an address or name that belongs to this server. `host_headers`
    is the list of its Host headers (normally one), or None if it had none.

    The owner of any website can make its name point at this machine. A browser on this
    network that has that website open would then let it read our replies as if they were its
    own ("DNS rebinding"). The browser still sends the website's name in the Host header, so
    the private details go only to requests with a name no outsider can own: an IP address,
    a single word such as "timepi", a home-network name such as "timepi.local", or one the
    owner of this server has allowed.

    A single word is trusted because home routers hand such names out. The few people who run
    a whole ending of the internet ("com") could in theory use theirs; that is accepted.
    """
    if not host_headers:
        return True  # browsers always send it, and only a browser can be tricked like this
    if len(host_headers) != 1:
        return False  # which one counts is anyone's guess, so neither does
    # The whole header must be a well-formed host. Otherwise something like "[::1].example.com"
    # or "example.com/.local" could look like an address or a home-network name from one end.
    match = HOST_HEADER.fullmatch(host_headers[0].strip().lower())
    if not match:
        return False
    if match["ipv6"]:
        try:
            ipaddress.IPv6Address(match["ipv6"])
            return True
        except ValueError:
            return False
    name = match["name"].rstrip(".")
    try:
        ipaddress.IPv4Address(name)
        return True
    except ValueError:
        pass
    return bool(name) and ("." not in name or name in allowed_names
                           or name.endswith(tuple("." + ending for ending in LOCAL_NAME_ENDINGS)))


UNFAMILIAR_NAME = (b"This server gives its status only under a name it knows. Open it by its IP address, "
                   b"or add the name you used to ALLOWED_NAMES (see SETUP.md).\n")


class RequestTooSlowOrBig(TimeoutError):
    """A request took longer than REQUEST_SECONDS or more than REQUEST_MAX_BYTES. It is a kind
    of TimeoutError because the library already answers that by hanging up quietly."""


class RequestReader(io.RawIOBase):
    """Reads a connection's incoming bytes, and gives up on a request that takes too long or
    grows too big. The library's own limits are far looser: a 10 second wait per byte, and
    about 6 MB of headers per request, which it holds in memory several times over."""

    def __init__(self, connection):
        super().__init__()
        self.connection = connection
        self.start_request()

    def start_request(self):
        """Called before each request on the connection: the time and size allowances start again."""
        self.deadline = time.monotonic() + REQUEST_SECONDS
        self.bytes_left = REQUEST_MAX_BYTES

    def readable(self):
        return True

    def readinto(self, buffer):
        """Fills `buffer` with what the client sent next and returns how many bytes that was;
        0 means the client hung up."""
        seconds_left = self.deadline - time.monotonic()
        if seconds_left <= 0 or self.bytes_left <= 0:
            raise RequestTooSlowOrBig
        self.connection.settimeout(min(IDLE_SECONDS, seconds_left))
        try:
            byte_count = self.connection.recv_into(buffer, min(len(buffer), self.bytes_left))
        finally:
            self.connection.settimeout(IDLE_SECONDS)  # replies get the usual allowance
        self.bytes_left -= byte_count
        return byte_count


class Handler(BaseHTTPRequestHandler):
    """Answers one request. GET and HEAD only; anything else gets a "501" from send_error."""
    protocol_version = "HTTP/1.1"  # keep-alive, so timing excludes connection setup
    disable_nagle_algorithm = True
    wbufsize = -1  # send headers and body together
    timeout = IDLE_SECONDS
    # Both are refreshed in the background by watch_clock, and read by every request
    status = (dict(UNKNOWN), 0.0)       # the clock's status, and when it was read (monotonic)
    details = (dict(NO_DETAILS), 0.0)   # the source details, and when they were read

    def version_string(self):
        return "StatesideTime"

    def setup(self):
        """Called once per connection: read it through a RequestReader instead of directly."""
        super().setup()
        self.rfile.close()  # the library's own reader, which is replaced
        self.request_reader = RequestReader(self.connection)
        self.rfile = io.BufferedReader(self.request_reader)

    def handle_one_request(self):
        self.request_reader.start_request()
        super().handle_one_request()

    def host_headers(self):
        """Returns the request's Host headers as a list, or None if it has none."""
        # A request in the 1991 form ("GET /" with no version) has no headers, and some
        # versions of the library then give a plain dict, which has no get_all.
        get_all = getattr(self.headers, "get_all", None)
        return get_all("Host") if get_all else None

    def do_GET(self):
        received = time.time_ns()  # first thing, so it is as close as possible to the request's arrival
        if self.headers.get("Content-Length", "0").strip() not in ("", "0") or "Transfer-Encoding" in self.headers:
            # A body would be read as the next request; refuse it and hang up.
            self.close_connection = True
            return self.reply(400, "text/plain", b"Requests here have no body\n")
        path = self.path.split("?", 1)[0]
        if path == "/api/time":
            status, read_at = Handler.status
            if time.monotonic() - read_at > STATUS_MAX_AGE:
                status = UNKNOWN
            # received and sent are this machine's clock in milliseconds. The page uses
            # the two, with its own send and receive times, to cancel out network delay.
            body = dict(status, received=received / 1e6)
            if not is_familiar_name(self.host_headers()):
                body["source"] = None  # it can be the address of a time server on this network
            body["sent"] = time.time_ns() / 1e6  # last thing before replying
            self.reply(200, "application/json", json.dumps(body).encode())
        elif path == "/api/status" and status_page:
            if not is_familiar_name(self.host_headers()):
                return self.reply(403, "text/plain", UNFAMILIAR_NAME)
            status, status_read_at = Handler.status
            details, details_read_at = Handler.details
            now = time.monotonic()
            body = dict(details if now - details_read_at <= STATUS_MAX_AGE else NO_DETAILS,
                        clock=status if now - status_read_at <= STATUS_MAX_AGE else UNKNOWN)
            self.reply(200, "application/json", json.dumps(body).encode())
        elif path in ("/", "/index.html"):
            try:
                data, policy = page()
                self.reply(200, "text/html; charset=utf-8", data, {
                    "Content-Security-Policy": policy,
                    "X-Frame-Options": "DENY",
                    "Referrer-Policy": "no-referrer",
                })
            except OSError:
                self.reply(500, "text/plain", b"index.html is missing or unreadable\n")
        else:
            self.reply(404, "text/plain", b"Not found\n")

    do_HEAD = do_GET

    def reply(self, code, content_type, body, extra_headers=None):
        """Sends a complete response. `body` is bytes."""
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if content_type == "application/json" else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        # Tells browsers not to hand this reply to a page from any other site
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        """Called by the library for what it refuses itself: a method other than GET or HEAD,
        or a request line it can't read. Its own answer is a small web page that repeats part
        of the request and has none of our headers; this sends plain text through reply()
        instead, so every answer carries the same headers. Then it hangs up."""
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Error"
        self.close_connection = True
        self.reply(code, "text/plain", f"{code} {phrase}\n".encode())

    def log_message(self, *args):
        pass  # routine requests would only wear out the SD card


# ---------- 6. Server ----------

class Server(ThreadingHTTPServer):
    """One thread per connection, with limits on how many may be open: in total, and from
    any one address. Without them a single client could hold every thread and lock everyone out."""
    daemon_threads = True

    def __init__(self, *args):
        super().__init__(*args)
        self.lock = threading.Lock()
        self.open_connections = {}  # client address -> how many connections it has open

    def process_request(self, request, client_address):
        """Called for each new connection: turn it away if a limit is reached, else serve it."""
        address = client_address[0]
        with self.lock:
            is_full = (sum(self.open_connections.values()) >= MAX_CONNECTIONS
                       or self.open_connections.get(address, 0) >= MAX_PER_CLIENT)
            if not is_full:
                self.open_connections[address] = self.open_connections.get(address, 0) + 1
        if is_full:
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)  # starts the connection's thread
        except Exception:
            self.forget_connection(address)
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        """Runs in the connection's own thread, until the connection closes."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.forget_connection(client_address[0])

    def forget_connection(self, address):
        """Counts one connection from `address` as closed."""
        with self.lock:
            remaining = self.open_connections.get(address, 1) - 1
            if remaining > 0:
                self.open_connections[address] = remaining
            else:
                self.open_connections.pop(address, None)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return  # a client went away: not worth a traceback in the journal
        super().handle_error(request, client_address)


# ---------- 7. Startup ----------

def read_clock():
    """Reads the clock's status and the source details once, and stores both for requests."""
    tracking_line = chrony_report("tracking")
    try:
        status = clock_status(tracking_line)
    except Exception as err:  # never leave a stale "synced" behind
        print(f"Clock status check failed: {err!r}", file=sys.stderr, flush=True)
        status = dict(UNKNOWN)
    Handler.status = (status, time.monotonic())  # stored first: listening to the GPS below takes seconds
    if not status_page:
        return  # nobody can ask for the details
    try:
        details = source_details(tracking_line)
    except Exception as err:
        print(f"Source details check failed: {err!r}", file=sys.stderr, flush=True)
        details = dict(NO_DETAILS)
    Handler.details = (details, time.monotonic())


def watch_clock():
    """Runs in the background, refreshing the stored status every STATUS_EVERY seconds.
    Requests read what is stored, so no request ever waits for chronyc or gpsd."""
    while True:
        time.sleep(STATUS_EVERY)
        read_clock()


def main():
    global STATUS_FILE, MAX_PER_CLIENT, time_source, status_page, privacy_level, OFFSET_SEED, allowed_names
    parser = argparse.ArgumentParser(description="Serve Stateside Time from this machine's clock.")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--bind", default="0.0.0.0", help="IPv4 address to listen on (default: all)")
    parser.add_argument("--status-file", type=Path, metavar="PATH",
                    help="read the clock status from this file (the output of `chronyc -n -c tracking`) "
                         "instead of running chronyc here; files named `sources` and `gps` beside it "
                         "are read too")
    parser.add_argument("--version", action="version", version=f"Stateside Time {VERSION}")
    # The environment variables are for containers, where they are easier to set than options.
    parser.add_argument("--time-source", choices=TIME_SOURCES,
                    default=chosen_time_source(os.environ.get("TIME_SOURCE", "")),
                    help="where the page takes its time from. local: only this server. internet: only Cloudflare. "
                         "auto: this server, or Cloudflare if the page came from somewhere with no time to "
                         "offer. Without this, the page's own setting applies. TIME_SOURCE in the environment "
                         "does the same")
    parser.add_argument("--status-page", type=chosen_status_page, metavar="yes|no",
                    default=chosen_status_page(os.environ.get("STATUS_PAGE", "")),
                    help="no: don't offer the page's Time source view, and don't answer /api/status, which is always "
                         "so with internet time. The clock still works, and still names what it is synced to. STATUS_PAGE in the environment "
                         "does the same")
    parser.add_argument("--hide-position", nargs="?", choices=(HIDE_NOTHING, BLUR_SATELLITES, HIDE_SATELLITES),
                    const=BLUR_SATELLITES, default=chosen_privacy_level(os.environ.get("HIDE_POSITION", "")),
                    help="yes (or no value): never send the GPS receiver's position to the page, leave out "
                         "satellite numbers and make their directions approximate. all: also send nothing "
                         "about the satellites. HIDE_POSITION in the environment does the same")
    parser.add_argument("--allow-names", type=chosen_names, metavar="NAME[,NAME...]",
                    default=chosen_names(os.environ.get("ALLOWED_NAMES", "")),
                    help="names besides IP addresses, single words and home-network names (such as timepi.local) "
                         "under which visitors may see the Time source details. ALLOWED_NAMES in the "
                         "environment does the same")
    # systemd sets STATE_DIRECTORY for a service that has a StateDirectory= line
    parser.add_argument("--state-dir", type=Path, metavar="FOLDER", default=os.environ.get("STATE_DIRECTORY") or None,
                    help="with --hide-position yes: a private, lasting folder for the seed that makes satellite "
                         "directions approximate; without one, directions are left out")
    parser.add_argument("--per-client", type=int, default=MAX_PER_CLIENT, metavar="N",
                    help=f"most connections from one address (default {MAX_PER_CLIENT}); raise it behind a proxy, "
                         "where every visitor arrives from the proxy's address")
    args = parser.parse_args()
    MAX_PER_CLIENT = max(1, args.per_client)
    STATUS_FILE = args.status_file
    time_source = args.time_source
    # The view explains where the time shown comes from, which with internet time isn't this machine
    status_page = args.status_page and time_source != "internet"
    allowed_names = args.allow_names
    privacy_level = args.hide_position
    if privacy_level == BLUR_SATELLITES:
        OFFSET_SEED = load_offset_seed(args.state_dir)

    def stop(*_):  # `docker stop` and systemd send SIGTERM; as process 1 in a container it is otherwise ignored
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    read_clock()
    threading.Thread(target=watch_clock, daemon=True).start()
    server = Server((args.bind, args.port), Handler)
    print(f"Stateside Time {VERSION} serving on http://{args.bind}:{args.port}  clock: {Handler.status[0]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

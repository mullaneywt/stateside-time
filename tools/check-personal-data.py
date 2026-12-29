#!/usr/bin/env python3
"""Looks for personal or secret data in the repository, which is public.

    python3 tools/check-personal-data.py

It checks the files as they are now, and every line and message ever committed on the
current branch, because a value deleted later can still be read in the history. It names
the place and the kind of data but never prints the value, since build logs are public too.
Exits with 1 if it finds anything.

What it looks for:
  - keys, tokens, passwords and private keys
  - email addresses, network addresses, and folders that contain a person's name
  - GPS positions, and recordings from a GPS receiver that have not been made anonymous

It cannot recognize everything, a street address or a screenshot for instance, so read
what you are about to publish as well. If it stops on something harmless, add that exact
value to the lists below.
"""
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
GPS_RECORDING = REPOSITORY / "tests" / "pi-output" / "gps"

# --- Values that are known to be harmless ---

ALLOWED_EMAILS = re.compile(r"(@users\.noreply\.github\.com|^noreply@(github|anthropic)\.com"
                            r"|^support@github\.com|@example\.(com|org|net))$", re.IGNORECASE)
# Examples in the documentation and the settings, not anyone's real network
EXAMPLE_ADDRESSES = {"192.168.1.10", "192.168.1.20", "192.168.0.0", "172.16.0.0", "10.0.0.0",
                     "100.64.0.0", "127.127.1.1", "fd00::"}
DOCUMENTATION_NETWORKS = [ipaddress.ip_network(network) for network in
                          ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]
# Made-up GPS values, as used in the tests. Zero is always allowed.
MADE_UP_GPS_VALUES = {12.5, -45.25, -33.5, 20.25, 1.0, 4384599.94, -4423030.73, 1371470.26}
MADE_UP_DATE = "2026-01-01T"

# --- What to look for ---

SECRETS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-ant-[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{16}|AIza[A-Za-z0-9_-]{35}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|dckr_pat_[A-Za-z0-9_-]{20,}|pypi-[A-Za-z0-9_-]{50,}|tskey-[A-Za-z0-9-]{10,})")
PASSWORDS = re.compile(r"\b(password|passwd|api[_-]?key|secret|access[_-]?token)\b[\"']?\s*[:=]\s*"
                       # a quoted text, or a bare word with a digit in it (not a variable or a call)
                       r"([\"'][^\s\"'$<{]{6,}[\"']|(?=[^\s]*\d)[\w+/=-]{6,}(?=\s|$))", re.IGNORECASE)
EMAILS = re.compile(r"[A-Za-z0-9._%+-]+(?:\[bot\])?@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
IPV4_ADDRESSES = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.]*\d)")
IPV6_ADDRESSES = re.compile(r"(?<![\w:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:])")
MAC_ADDRESSES = re.compile(r"(?<![\w:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![\w:-])")
PERSONAL_FOLDERS = re.compile(r"[A-Za-z]:\\+Users\\+\w|/Users/\w|/home/(?!user\b|pi\b)\w")
GPS_VALUES = re.compile(r"\"(?:lat|lon|latitude|longitude|ecef[xyz])\"\s*:\s*(-?\d+(?:\.\d+)?)")

# Map data, libraries and images embedded in index.html sit on very long lines, full of
# numbers that look like other things. On those lines only look for keys and tokens.
LONGEST_HANDWRITTEN_LINE = 2000


def is_real_address(text):
    """Whether this is a valid network address that could belong to someone."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    if address.is_loopback or address.is_unspecified or text in EXAMPLE_ADDRESSES:
        return False
    return not any(address in network for network in DOCUMENTATION_NETWORKS)


def kinds_found(line):
    """Returns the kinds of personal or secret data in one line of text."""
    kinds = set()
    if SECRETS.search(line):
        kinds.add("key or token")
    if len(line) > LONGEST_HANDWRITTEN_LINE:
        return kinds
    if PASSWORDS.search(line):
        kinds.add("password or key")
    if any(not ALLOWED_EMAILS.search(email) for email in EMAILS.findall(line)):
        kinds.add("email address")
    if any(is_real_address(text) for text in IPV4_ADDRESSES.findall(line) + IPV6_ADDRESSES.findall(line)):
        kinds.add("network address")
    if MAC_ADDRESSES.search(line):
        kinds.add("hardware address")
    if PERSONAL_FOLDERS.search(line):
        kinds.add("personal folder name")
    if any(float(value) != 0 and float(value) not in MADE_UP_GPS_VALUES for value in GPS_VALUES.findall(line)):
        kinds.add("GPS position")
    return kinds


def git(*arguments):
    return subprocess.run(["git", "-C", str(REPOSITORY), *arguments], check=True,
                          stdout=subprocess.PIPE).stdout.decode("utf-8", errors="replace")


def check_files():
    """Checks the files git knows about, plus new ones it does not ignore."""
    for name in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"):
        path = REPOSITORY / name
        if not name or not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for kind in kinds_found(line):
                yield f"{name}, line {number}: {kind}"


def check_history():
    """Checks each commit's author, message and added lines."""
    commit, place = "", "author or message"
    log = git("log", "-p", "--no-color", "--no-ext-diff", "--format=commit %H%n%an <%ae> %cn <%ce>%n%B")
    for line in log.split("\n"):
        if re.fullmatch(r"commit [0-9a-f]{40}", line):
            commit, place = line[7:15], "author or message"
        elif line.startswith("+++ "):
            place = line[4:].removeprefix("b/")
        elif place == "author or message" or line.startswith("+"):
            for kind in kinds_found(line):
                yield f"commit {commit}, {place}: {kind}"


def check_gps_recording():
    """The satellites in view, their directions and the precision figures give away roughly where
    a receiver is once the time is known. So the recording must have a made-up date, and
    satellites that are simply numbered from the first one up in each system."""
    first_numbers = {0: 1, 1: 120, 5: 1}  # by gpsd's "gnssid": GPS, SBAS, QZSS
    for number, line in enumerate(GPS_RECORDING.read_text(encoding="utf-8").splitlines(), 1):
        report = json.loads(line)
        if not report.get("time", MADE_UP_DATE).startswith(MADE_UP_DATE):
            yield f"{GPS_RECORDING.name} recording, line {number}: real date"
        next_numbers = dict(first_numbers)
        for satellite in report.get("satellites", []):
            system = satellite.get("gnssid")
            if satellite.get("svid") != next_numbers.get(system):
                yield f"{GPS_RECORDING.name} recording, line {number}: real satellite numbers"
                break
            next_numbers[system] += 1


def main():
    if git("rev-parse", "--is-shallow-repository").strip() == "true":
        sys.exit("This copy of the repository has only part of the history. Run: git fetch --unshallow")
    findings = sorted({*check_files(), *check_history(), *check_gps_recording()})
    for finding in findings:
        print(finding)
    print(f"{len(findings)} found" if findings else "No personal or secret data found.")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

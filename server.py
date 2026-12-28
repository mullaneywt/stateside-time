#!/usr/bin/env python3
"""Serves the Stateside Time page and this machine's clock. Standard library only.

    python3 server.py [--port 8080] [--bind 0.0.0.0] [--status-file PATH]

In a container, chrony stays on the host. Something there writes the output of
`chronyc -n -c tracking` to a file every few seconds, and --status-file reads it.

The clock is only as good as the system clock, so keep that disciplined with
chrony (or ntpd / systemd-timesyncd) using your GPS or NTP source.

There is no login and no encryption: run it on a network you trust.

What it serves, and nothing else:
    /  and  /index.html    the page (index.html beside this file)
    /api/time              this machine's clock and whether it is synchronized, as JSON

How this file is laid out:
    1. Settings
    2. The page and its security policy
    3. Clock status      is this machine's clock synchronized, and to what?
    4. Handler           answers one request
    5. Server            limits how many connections are open at once
    6. Startup
"""
import argparse
import base64
import hashlib
import json
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ---------- 1. Settings ----------

PAGE = Path(__file__).resolve().with_name("index.html")
STATUS_EVERY = 10      # seconds between clock status checks
STATUS_MAX_AGE = 45    # older than this, the status is reported as unknown
MAX_CONNECTIONS = 128  # in total
MAX_PER_CLIENT = 16    # from one address
# What /api/time reports about the clock when this machine can't tell:
#   synced   True, False, or None for "can't tell"
#   source   what the clock is synchronized to ("PPS", "GPS", an address)
#   stratum  steps away from a reference clock: 1 is directly on GPS
#   errorMs  the most the clock is likely to be off, in milliseconds
UNKNOWN = {"synced": None, "source": None, "stratum": None, "errorMs": None}


# ---------- 2. The page and its security policy ----------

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
    return {
        "synced": synced,
        "source": fields[REFERENCE_NAME] if synced else None,
        "stratum": int(fields[STRATUM]) if synced else None,
        "errorMs": round(error_seconds * 1000, 3) if synced else None,
    }


STATUS_FILE = None  # set by --status-file


def clock_status():
    """Returns the clock's status in the shape of UNKNOWN, by whichever means is available:
    the status file (containers), chrony, or failing that systemd's timedatectl."""
    if STATUS_FILE:
        # Written on the host. If the writer stops, the file goes stale and we stop trusting it.
        try:
            now = time.time()
            if abs(now - STATUS_FILE.stat().st_mtime) <= STATUS_MAX_AGE:
                with STATUS_FILE.open(encoding="utf-8", errors="replace") as status_file:
                    return parse_chrony(status_file.read(2000).strip(), now)
        except (OSError, IndexError, ValueError):
            pass
        return dict(UNKNOWN)
    if shutil.which("chronyc"):
        # -n: no reverse DNS lookup, which can hang on a network with no internet
        line = run_command("chronyc", "-n", "-c", "tracking")
        if line:
            try:
                return parse_chrony(line, time.time())
            except (IndexError, ValueError):
                pass
        return dict(UNKNOWN)  # chrony is installed but not answering
    status = dict(UNKNOWN)
    # No chrony: systemd can at least say whether something is keeping the clock in step
    answer = run_command("timedatectl", "show", "-p", "NTPSynchronized", "--value")
    if answer in ("yes", "no"):
        status["synced"] = answer == "yes"
    return status


# ---------- 4. Handler ----------

class Handler(BaseHTTPRequestHandler):
    """Answers one request. GET and HEAD only; anything else gets the library's "501"."""
    protocol_version = "HTTP/1.1"  # keep-alive, so timing excludes connection setup
    disable_nagle_algorithm = True
    wbufsize = -1  # send headers and body together
    timeout = 10
    status = (dict(UNKNOWN), 0.0)  # the status, and when it was read (monotonic)

    def version_string(self):
        return "StatesideTime"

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
            body["sent"] = time.time_ns() / 1e6  # last thing before replying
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
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *args):
        pass  # routine requests would only wear out the SD card


# ---------- 5. Server ----------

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


# ---------- 6. Startup ----------

def watch_clock():
    """Runs in the background, refreshing the clock status every STATUS_EVERY seconds.
    Requests read the stored status, so no request ever waits for chronyc."""
    while True:
        try:
            status = clock_status()
        except Exception as err:  # never let this thread die with a stale "synced"
            print(f"Clock status check failed: {err!r}", file=sys.stderr, flush=True)
            status = dict(UNKNOWN)
        Handler.status = (status, time.monotonic())
        time.sleep(STATUS_EVERY)


def main():
    global STATUS_FILE, MAX_PER_CLIENT
    parser = argparse.ArgumentParser(description="Serve Stateside Time from this machine's clock.")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--bind", default="0.0.0.0", help="IPv4 address to listen on (default: all)")
    parser.add_argument("--status-file", type=Path, metavar="PATH",
                    help="read the clock status from this file (the output of `chronyc -n -c tracking`) "
                         "instead of running chronyc here")
    parser.add_argument("--per-client", type=int, default=MAX_PER_CLIENT, metavar="N",
                    help=f"most connections from one address (default {MAX_PER_CLIENT}); raise it behind a proxy, "
                         "where every visitor arrives from the proxy's address")
    args = parser.parse_args()
    MAX_PER_CLIENT = max(1, args.per_client)
    STATUS_FILE = args.status_file

    def stop(*_):  # `docker stop` and systemd send SIGTERM; as process 1 in a container it is otherwise ignored
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    Handler.status = (clock_status(), time.monotonic())
    threading.Thread(target=watch_clock, daemon=True).start()
    server = Server((args.bind, args.port), Handler)
    print(f"Serving on http://{args.bind}:{args.port}  clock: {Handler.status[0]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

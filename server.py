#!/usr/bin/env python3
"""Serves the Stateside Time page and this machine's clock. Standard library only.

    python3 server.py [--port 8080] [--bind 0.0.0.0] [--status-file PATH]

In a container, chrony stays on the host. Something there writes the output of
`chronyc -n -c tracking` to a file every few seconds, and --status-file reads it.

The clock is only as good as the system clock, so keep that disciplined with
chrony (or ntpd / systemd-timesyncd) using your GPS or NTP source.

There is no login and no encryption: run it on a network you trust.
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

PAGE = Path(__file__).resolve().with_name("index.html")
STATUS_EVERY = 10      # seconds between clock status checks
STATUS_MAX_AGE = 45    # older than this, the status is reported as unknown
MAX_CONNECTIONS = 128  # in total
MAX_PER_CLIENT = 16    # from one address
UNKNOWN = {"synced": None, "source": None, "stratum": None, "errorMs": None}


_page = (None, b"", "")  # (file stamp, contents, security policy)


def page():
    """The page, with a policy that lets a browser run only the scripts the file really contains."""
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


def run(*cmd):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def parse_chrony(line, now):
    """Read one line of `chronyc -n -c tracking`. `now` is the current Unix time."""
    f = line.split(",")
    # 7F7F0101 is chrony's "local" mode: running free, with no real reference.
    locked = f[13] != "Not synchronised" and f[0].upper() not in ("00000000", "7F7F0101")
    # After its sources vanish, chrony goes on naming the last one. The age of the
    # last update shows the truth: past a few update intervals, it is coasting.
    age = now - float(f[3])
    synced = locked and age < max(600.0, 4 * float(f[12]))
    return {
        "synced": synced,
        "source": f[1] if synced else None,
        "stratum": int(f[2]) if synced else None,
        # chrony's own bound on the clock error: half the root delay plus dispersion
        "errorMs": round((abs(float(f[4])) + float(f[10]) / 2 + float(f[11])) * 1000, 3) if synced else None,
    }


STATUS_FILE = None  # set by --status-file


def clock_status():
    """synced is True, False, or None when this machine can't tell."""
    if STATUS_FILE:
        # Written on the host. If the writer stops, the file goes stale and we stop trusting it.
        try:
            now = time.time()
            if abs(now - STATUS_FILE.stat().st_mtime) <= STATUS_MAX_AGE:
                with STATUS_FILE.open(encoding="utf-8", errors="replace") as f:
                    return parse_chrony(f.read(2000).strip(), now)
        except (OSError, IndexError, ValueError):
            pass
        return dict(UNKNOWN)
    if shutil.which("chronyc"):
        # -n: no reverse DNS lookup, which can hang on a network with no internet
        line = run("chronyc", "-n", "-c", "tracking")
        if line:
            try:
                return parse_chrony(line, time.time())
            except (IndexError, ValueError):
                pass
        return dict(UNKNOWN)  # chrony is installed but not answering
    status = dict(UNKNOWN)
    flag = run("timedatectl", "show", "-p", "NTPSynchronized", "--value")
    if flag in ("yes", "no"):
        status["synced"] = flag == "yes"
    return status


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, so timing excludes connection setup
    disable_nagle_algorithm = True
    wbufsize = -1  # send headers and body together
    timeout = 10
    status = (dict(UNKNOWN), 0.0)  # the status, and when it was read (monotonic)

    def version_string(self):
        return "StatesideTime"

    def do_GET(self):
        received = time.time_ns()
        if self.headers.get("Content-Length", "0").strip() not in ("", "0") or "Transfer-Encoding" in self.headers:
            # A body would be read as the next request; refuse it and hang up.
            self.close_connection = True
            return self.reply(400, "text/plain", b"Requests here have no body\n")
        path = self.path.split("?", 1)[0]
        if path == "/api/time":
            status, read_at = Handler.status
            if time.monotonic() - read_at > STATUS_MAX_AGE:
                status = UNKNOWN
            body = dict(status, received=received / 1e6)
            body["sent"] = time.time_ns() / 1e6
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

    def reply(self, code, kind, body, more=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if kind == "application/json" else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (more or {}).items():
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *args):
        pass  # routine requests would only wear out the SD card


class Server(ThreadingHTTPServer):
    """Limits open connections, so one client can't use up every thread."""
    daemon_threads = True

    def __init__(self, *args):
        super().__init__(*args)
        self.lock = threading.Lock()
        self.open = {}  # address -> open connections

    def process_request(self, request, client_address):
        who = client_address[0]
        with self.lock:
            full = sum(self.open.values()) >= MAX_CONNECTIONS or self.open.get(who, 0) >= MAX_PER_CLIENT
            if not full:
                self.open[who] = self.open.get(who, 0) + 1
        if full:
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            self.release(who)
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.release(client_address[0])

    def release(self, who):
        with self.lock:
            left = self.open.get(who, 1) - 1
            if left > 0:
                self.open[who] = left
            else:
                self.open.pop(who, None)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return  # a client went away: not worth a traceback in the journal
        super().handle_error(request, client_address)


def watch_clock():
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
    ap = argparse.ArgumentParser(description="Serve Stateside Time from this machine's clock.")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="0.0.0.0", help="IPv4 address to listen on (default: all)")
    ap.add_argument("--status-file", type=Path, metavar="PATH",
                    help="read the clock status from this file (the output of `chronyc -n -c tracking`) "
                         "instead of running chronyc here")
    ap.add_argument("--per-client", type=int, default=MAX_PER_CLIENT, metavar="N",
                    help=f"most connections from one address (default {MAX_PER_CLIENT}); raise it behind a proxy, "
                         "where every visitor arrives from the proxy's address")
    args = ap.parse_args()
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

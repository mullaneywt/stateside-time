# Stateside Time

A single web page that shows the exact time: your local time and UTC side by side,
every U.S. time zone on a map, and a World Time page with a globe and your own list
of cities. It checks your device's clock against a time server and tells you how far
off it is.

- `index.html` is the whole page. It has no build step and works offline once loaded.
- `server.py` serves the page and the time from a machine with a good clock, such as a
  Raspberry Pi with a GPS receiver. It needs only Python 3.
- `stateside-time.service` runs the server under systemd.
- `Dockerfile`, `compose.yaml` and `Caddyfile` run it in Docker, with HTTPS as an option.
  `stateside-time-status.service` passes the host's chrony status to the container.
- `SETUP.md` is the Raspberry Pi guide.
- `tools/check-personal-data.py` checks the files and the history for personal data, passwords and keys.
- `tools/pi-check.sh` reports what a Pi has installed and how its clock is set up. It only reads.
- `tools/capture-time-source.sh` collects what chrony, gpsd and the page report on a Pi, with
  the position and network addresses replaced, for checking the Time source page.
- `tests/` checks how the server reads that output. Run `python -m unittest discover tests`.
- `THIRD-PARTY.txt` credits the map data and libraries embedded in the page.

## Try it

    python server.py --port 8080 --bind 127.0.0.1

Then open http://127.0.0.1:8080. Opened straight from disk, or from any other web
server, the page takes its time from Cloudflare instead.

## Status

- The Docker setup runs on a Raspberry Pi with a u-blox 7 GPS receiver (Debian 12, chrony 4.3,
  gpsd 3.22). The setup without Docker, HTTPS and other receivers are not yet tested on a Pi.
- The server has no login and no encryption. Keep it on your home network.
- When the Pi gives the time, a "Time source" link shows what chrony and the GPS
  receiver report, with a plot of the satellites overhead. It shows the receiver's
  position unless the server is started with `--hide-position`, which also leaves
  out satellite numbers and makes their directions approximate. That still gives away the area (see `SETUP.md`).
- On the Pi, set `time-source` to `local` in `index.html` (see `SETUP.md`).

## Licence

MIT; see `LICENSE`. The map data and libraries embedded in `index.html` keep their own
terms, listed in `THIRD-PARTY.txt`.

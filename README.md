# Stateside Time

A single web page that shows the exact time: your local time and UTC side by side,
every U.S. time zone on a map, and a World Time page with a globe and your own list
of cities. It checks your device's clock against a time server and tells you how far
off it is.

Each browser remembers its own list of cities. To go back to the starting list, type
`reset` in the World Time search box and press Enter.

- `index.html` is the whole page. It has no build step and works offline once loaded.
- `server.py` serves the page and the time from a machine with a good clock, such as a
  Raspberry Pi with a GPS receiver. It needs only Python 3.
- `stateside-time.service` runs the server under systemd.
- `Dockerfile`, `compose.yaml` and `Caddyfile` run it in Docker, with HTTPS as an option.
  `stateside-time-status.service` passes the host's chrony status to the container.
- `SETUP.md` is the Raspberry Pi guide.
- `tools/check-personal-data.py` checks the files and the history for personal data, passwords and keys.
- `tools/make-earth-picture.py` makes the globe's picture of the Earth. Only needed to change that picture.
- `tools/check-image.sh` checks what is in a container image, and that it runs, before a release.
- `tools/build-demo.py` makes the public demo: this page with its web host's time and no Time source view.
  `DEMO.md` says how it is published on GitHub Pages.
- `RELEASING.md` is how a version would get to Docker Hub. That is on hold.
- `tools/pi-check.sh` reports what a Pi has installed and how its clock is set up. It only reads.
- `tests/` checks how the server reads chrony's and gpsd's output. Run `python -m unittest discover tests`.
- `THIRD-PARTY.txt` credits the map data, picture and libraries embedded in the page.

## Try it

There is a [live demo](https://mullaneywt.github.io/stateside-time/). It takes its time from
its web host, and has no Time source view. To run the page yourself:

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
  out satellite numbers and makes their directions approximate. That still gives away the area;
  `--hide-position all` removes the satellites too, and `--status-page no` turns the whole
  view off (see `SETUP.md`).
- On a Pi, set `TIME_SOURCE=local` (see `SETUP.md`), so the page never falls back to internet time.
- Nothing is published on Docker Hub. Docker builds the image from this folder.

## Licence

MIT; see `LICENSE`. The map data and libraries embedded in `index.html` keep their own
terms, listed in `THIRD-PARTY.txt`.

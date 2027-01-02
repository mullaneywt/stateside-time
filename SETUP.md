# Running on a Raspberry Pi

The page shows the Pi's system clock, so there are two parts: keep that clock
right, then run the server.

## 1. Set the Pi's clock

    sudo apt install chrony

Edit `/etc/chrony/chrony.conf`, using whichever matches your setup.

**A separate GPS/NTP clock on your network** (use its address):

    server 192.168.1.10 iburst prefer

**A GPS receiver attached to this Pi**, with a PPS signal:

    refclock SHM 0 refid NMEA offset 0.2 precision 1e-1 noselect
    refclock PPS /dev/pps0 refid PPS lock NMEA

The `offset` value depends on your receiver and needs tuning. This also needs:

- gpsd installed and started with `-n`, so it reads the receiver without
  waiting for a client (`GPSD_OPTIONS="-n"` in `/etc/default/gpsd`)
- the PPS pin enabled, with `dtoverlay=pps-gpio,gpiopin=18` in
  `/boot/firmware/config.txt` (use your pin number), then a reboot.
  `/dev/pps0` should then exist.

To run with no internet time at all, also remove or comment out the default
`pool` lines and the two `sourcedir` lines, which otherwise pick up time
servers offered by your router.

Then restart and check:

    sudo systemctl restart chrony
    chronyc sources
    chronyc tracking

Give it a few minutes after a restart. Your source should have a `*` beside
it in `chronyc sources`, and `Leap status` should read `Normal`.

## 2. Install the page

Copy `index.html`, `server.py` and `stateside-time.service` to the Pi. From
that folder:

    sudo mkdir -p /opt/stateside-time
    sudo cp index.html server.py /opt/stateside-time/
    sudo chmod 644 /opt/stateside-time/*
    sudo cp stateside-time.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now stateside-time

Open `http://<pi address>:8080/` from any device on your network.

## The Time source view

When the Pi is giving the time, the page gains a "Time source" link. It shows what
chrony reports (what the clock follows, how far off it is, every source it watches) and,
with a GPS receiver, the fix, the position and a plot of the satellites overhead.

- Under "Clock, as kept by chrony", tap an item's name to see what it means.
- The GPS part needs gpsd running and its `gpspipe` tool: `sudo apt install gpsd-clients`.
  Without it the chrony part still works.
- "Signal to noise (C/N₀)" compares each satellite's signal with the noise in one hertz of
  bandwidth, so its unit is dB-Hz, not dB. It is the receiver's own figure. Under open sky most satellites are
  about 35 to 50. Mostly below 30 means the antenna is indoors or blocked; near a window or
  outside will help.
- If chrony lists the receiver's serial time (`NMEA` above) as "may be wrong", it is usually
  because that source is missing `noselect`. It only numbers the seconds for PPS, so the time
  is still right as long as PPS is "selected". With `noselect` it shows as "not selectable".
- **To choose how much it gives away**, see "Hiding where the receiver is" below.
- **To turn it off**, see the next section.
- The same figures are at `http://<pi address>:8080/api/status`.

## Turning the Time source view off

With `STATUS_PAGE=no` the link is gone, the server doesn't answer `/api/status`, and it doesn't
read the GPS receiver's reports or chrony's list of sources. The clocks still work.

- In Docker, put `STATUS_PAGE=no` in `.env` and run `sudo docker compose up -d`.
- Without Docker, add ` --status-page no` to the end of the `ExecStart` line in
  `/etc/systemd/system/stateside-time.service`, then run `sudo systemctl daemon-reload` and
  `sudo systemctl restart stateside-time`.

With `TIME_SOURCE=internet` this happens by itself: the time shown isn't the Pi's, and Cloudflare
reports nothing about its own clock that the page could show instead.

The line under the clocks still names what the Pi is synced to, such as PPS. `STATUS_PAGE` is set
on the Pi only, and nothing in the browser can change it. The default is `yes`, and a value the server
doesn't recognize counts as `no`.

## Hiding where the receiver is

Exact satellite directions can be worked back to a location, so hiding the coordinates
alone isn't enough. `HIDE_POSITION` has three levels:

| Setting | Position | Satellites |
|---|---|---|
| `no` (the default) | shown | plot and table, with numbers and exact directions |
| `yes` | hidden | plot and table, without numbers and with approximate directions |
| `all` | hidden | nothing: an empty plot with a banner across it, and no table, count, signal or HDOP |

The fix type, the time and the chrony section are shown at every level.

- In Docker, put `HIDE_POSITION=all` (or `yes`) in `.env` and run `sudo docker compose up -d`.
- Without Docker, add ` --hide-position all` (or `yes`) to the end of the `ExecStart` line in
  `/etc/systemd/system/stateside-time.service`, then run `sudo systemctl daemon-reload` and
  `sudo systemctl restart stateside-time`.

It is set on the Pi only, and nothing in the browser can change it. The hidden figures never
leave the Pi, so they aren't in `/api/status` either. A value the server doesn't recognize
counts as `all`.

**`yes` makes the receiver harder to find, not impossible.** Each direction is shifted by up to
10° and rounded to 15°, and HDOP is rounded. In our tests one look at the page still gave away
the region, with a best guess about 245 km off, and a day of recording narrowed it to roughly
15 km. Use `yes` for casual viewers, and `all` if someone who sees the page must not learn the
area. With `all`, `cgps` on the Pi itself still shows the satellites and their signal.

The shifts that `yes` uses come from a random seed the server makes for itself (a file named
`offset-seed`), and must not change. Keep that file private: with it, the shifts can be undone.
In Docker it is in the `private_state` volume, so avoid `docker compose down -v`, which
deletes it. Without Docker it is in `/var/lib/stateside-time`, which needs the `StateDirectory`
line in the current `stateside-time.service`. If the server can't keep the seed, it leaves
the directions out and says so in its log. (The file was first named `direction-secret`. The
server renames one it finds, so the shifts stay as they were.)

## Names the Time source view works under

The Time source view works when you open the page by IP address, by a single word (`timepi`),
or by a name ending in `.local`, `.lan`, `.home`, `.internal`, `.home.arpa`, `.localdomain` or
`.localhost`. In Docker, the HTTPS name in `SITE_ADDRESS` works too. Under any other name the
clock still works, but the view says the name isn't allowed. This stops a website you visit from
pointing its own name at the Pi and reading its position through your browser.

To allow another name, such as `pi.example.com`:

- In Docker, put `ALLOWED_NAMES=pi.example.com` in `.env` and run `sudo docker compose up -d`.
- Without Docker, add ` --allow-names pi.example.com` to the end of the `ExecStart` line in
  `/etc/systemd/system/stateside-time.service`, then run `sudo systemctl daemon-reload` and
  `sudo systemctl restart stateside-time`.

Put commas between several names. Allow only names you control.

## Choosing the time source

`TIME_SOURCE` says where the page takes its time from:

- `auto`: use the server that delivered the page if it offers time, otherwise Cloudflare
- `local`: only ever use the local server
- `internet`: always use Cloudflare

On the Pi, set this to `local`:

- In Docker, put `TIME_SOURCE=local` in `.env` and run `sudo docker compose up -d`.
- Without Docker, add ` --time-source local` to the end of the `ExecStart` line in
  `/etc/systemd/system/stateside-time.service`, then run `sudo systemctl daemon-reload` and
  `sudo systemctl restart stateside-time`.

If it isn't set, the `time-source` line near the top of `index.html` decides, and that says
`auto`. A value the server doesn't recognize counts as `local`. With `auto`, the page asks
Cloudflare when what delivered it has no time to offer: a plain web server, a copy opened as a
file, or a Pi whose answer it can't make sense of. That tells an outside company the page is in
use and can show internet time when you meant GPS time. A Pi that simply stops answering is not
replaced by Cloudflare, with either setting: the page says it couldn't reach the server and
keeps the last good reading. `local` makes sure Cloudflare is never asked at all.

When the page does ask Cloudflare, Cloudflare sees the visitor's public address, as any website
would, and the address the page was opened under (such as `http://timepi.local:8080`), which
the browser adds to the request. It is asked with at most ten small requests when the page opens
and every 30 minutes, and not while the page is out of sight. Nothing else is sent: no cookies, and nothing about the clock
or the GPS receiver.

Check what the server reports at `http://<pi address>:8080/api/time`.

## Keeping it private

The server has no login or encryption, so keep it on your own network:

- Don't forward port 8080 on your router.
- The service file ignores anything that isn't from a private address
  (10.x, 172.16-31.x, 192.168.x). If you reach the Pi another way, such as
  Tailscale, add that range to `IPAddressAllow` in the service file.
- It listens on IPv4 only. If `raspberrypi.local` is slow to connect, use the
  Pi's IPv4 address.
- In Docker, neither of the last two points holds: Docker offers the port on every address the Pi
  has, IPv6 included, to any sender, and it goes around a firewall such as `ufw`. To offer it on
  one address only, put that address in front of the port in `compose.yaml`, as the comment
  there shows.

The server drops a request that takes more than 20 seconds to arrive or is larger than 32 KB,
and allows one address 16 connections at a time (64 in Docker). That keeps one misbehaving
device from using up the Pi's memory, but several working together can still keep others out.

To see how tightly the service is locked down:

    systemd-analyze security stateside-time

## If the page says the clock isn't synchronized

The server reports "not synchronized" when chrony has no source, or when its
last update is more than about ten minutes old (longer for slow-polling
sources). Check `chronyc sources`: a GPS antenna or network cable is the usual
cause.

## Running it in Docker instead

This replaces step 2 above. Step 1 stays the same: chrony runs on the Pi itself, not in
the container, because a container shares the Pi's clock but shouldn't be allowed to set it.

    sudo apt install docker.io docker-compose-v2      # if Docker isn't installed yet
    git clone https://github.com/mullaneywt/stateside-time.git
    cd stateside-time

**1. Let the container see the status of chrony and the GPS.** A small service on the Pi
writes it to files in `/run/stateside-time` every 10 seconds, and the container reads them.

    sudo apt install gpsd-clients           # only with a GPS receiver on this Pi: provides gpspipe
    sudo cp stateside-time-status.service /etc/systemd/system/
    sudo systemctl enable --now stateside-time-status
    ls -l /run/stateside-time               # tracking and sources, plus gps with a receiver
    cat /run/stateside-time/tracking        # one line of numbers, refreshed every 10 s

Without this the page still shows the right time, but says it can't confirm that the
clock is synchronized. The same happens if the file stops being refreshed for 45 seconds.

**2. Start it.**

    sudo docker compose up -d --build
    sudo docker compose ps                  # should say "healthy" after half a minute

If Docker warns "Your kernel does not support memory limit capabilities", the container
still starts and works; only its memory cap is not enforced. Raspberry Pi OS leaves that
kernel feature off. To turn it on, add ` cgroup_enable=memory cgroup_memory=1` to the end
of the single line in `/boot/firmware/cmdline.txt` (`/boot/cmdline.txt` on older
releases), reboot, and the warning goes away.

The page is at `http://<pi address>:8080`. For a different port, put `HTTP_PORT=9000` (or
any free port) in a file named `.env` beside `compose.yaml`; `.env.example` lists the
settings. Put `TIME_SOURCE=local` there too, as described above. After changing `index.html`
or `server.py`, run the `up -d --build` line again.

### Updating

To build the newest version from source, in the `stateside-time` folder:

    git pull
    sudo docker compose up -d --build

If you once set `time-source` in `index.html` by hand, `git pull` may refuse to replace that
file. Run `git checkout index.html` first, and put `TIME_SOURCE=local` in `.env` instead.

`sudo docker compose logs stateside-time` shows the version in its first line. If
`stateside-time-status.service` has changed, copy it to `/etc/systemd/system/` again, then run
`sudo systemctl daemon-reload` and `sudo systemctl restart stateside-time-status`.

### HTTPS (optional)

A second container, Caddy, can sit in front and offer the page over HTTPS on port 443.
Port 8080 keeps working as before. `HTTPS_PORT` and `HTTP_REDIRECT_PORT` in `.env` move
it off ports 443 and 80.

    SITE_ADDRESS=timepi.local sudo -E docker compose --profile https up -d --build

Use the name people will type in the browser. On a home network Caddy signs its own
certificate, so each device shows a warning until it trusts Caddy's root certificate.
Copy it out and install it on each device as a trusted root:

    sudo docker compose cp https:/data/caddy/pki/authorities/local/root.crt caddy-root.crt

With a real domain name reachable from the internet, delete the `tls internal` line in
`Caddyfile` and Caddy gets a public certificate by itself. Putting the page on the
internet is a bigger step than HTTPS alone: read "Keeping it private" first.

HTTPS adds a hop between the browser and the clock. The page measures and removes the
delay either way, but expect its "read to within" figure to be a little larger than on
port 8080.

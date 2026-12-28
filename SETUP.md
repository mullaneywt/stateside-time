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

## Choosing the time source

Near the top of `index.html`:

    <meta name="time-source" content="auto">

- `auto`: use the server that delivered the page if it offers time, otherwise Cloudflare
- `local`: only ever use the local server
- `internet`: always use Cloudflare

On the Pi, set this to `local`. With `auto`, a browser that can't get an answer from the
Pi asks Cloudflare instead, which tells an outside company the page is in use and can show
internet time when you meant GPS time. With `local`, the page says it couldn't reach the
server and keeps the last good reading.

Check what the server reports at `http://<pi address>:8080/api/time`.

## Keeping it private

The server has no login or encryption, so keep it on your own network:

- Don't forward port 8080 on your router.
- The service file ignores anything that isn't from a private address
  (10.x, 172.16-31.x, 192.168.x). If you reach the Pi another way, such as
  Tailscale, add that range to `IPAddressAllow` in the service file.
- It listens on IPv4 only. If `raspberrypi.local` is slow to connect, use the
  Pi's IPv4 address.

To see how tightly the service is locked down:

    systemd-analyze security stateside-time

## If the page says the clock isn't synchronized

The server reports "not synchronized" when chrony has no source, or when its
last update is more than about ten minutes old (longer for slow-polling
sources). Check `chronyc sources`: a GPS antenna or network cable is the usual
cause.

#!/bin/sh
# Reports what this Raspberry Pi has installed and how its clock is set up, so the
# build and tests can be matched to it. It only reads: nothing is installed or changed.
#
#   sh tools/pi-check.sh > pi-check.txt 2>&1
#
# Left out on purpose: serial numbers, network addresses, the host name, and the
# GPS position. Look the output over before sharing it all the same.

say() { printf '\n== %s\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }
try() { if have "$1"; then "$@" 2>&1; else echo "$1: not installed"; fi; }

# Replaces network addresses and time server names. chrony also writes an IPv4 address as an
# eight-digit "reference ID", so that goes too when it stands beside an address.
hide_addresses() {
  sed -E '
    s/^([[:space:]]*(server|pool|peer|allow|deny|cmdallow|cmddeny|bindaddress|bindacqaddress|bindcmdaddress|initstepslew)[[:space:]]+).*/\1(left out)/
    s/([0-9]{1,3}\.){3}[0-9]{1,3}/(address)/g
    s/([0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}/(address)/g
    s/[0-9A-Fa-f:]*::[0-9A-Fa-f:.]*/(address)/g
    s/[0-9A-F]{8}( \(|,)\(address\)/(address)\1(address)/g'
}

{   # everything from here to the end goes through hide_addresses

say "Hardware and system"
tr -d '\0' < /proc/device-tree/model 2>/dev/null; echo
grep -E '^(PRETTY_NAME|VERSION_CODENAME)=' /etc/os-release
echo "kernel: $(uname -r)   machine: $(uname -m)   userland: $(getconf LONG_BIT)-bit"
echo "memory: $(awk '/MemTotal/ {printf "%d MB", $2/1024}' /proc/meminfo)   cores: $(nproc)"
echo "disk free on /: $(df -h / | awk 'NR==2 {print $4 " of " $2}')"
echo "up: $(uptime -p 2>/dev/null)"
try vcgencmd get_throttled

say "Python"
try python3 --version

say "Docker"
try docker --version
if have docker; then
  docker compose version 2>&1 | head -1
  docker info --format 'server {{.ServerVersion}}, {{.OSType}}/{{.Architecture}}, storage {{.Driver}}, cgroup v{{.CgroupVersion}}' 2>&1 | head -2
  echo "this user can run docker without sudo: $(docker ps >/dev/null 2>&1 && echo yes || echo no)"
  echo "containers running: $(docker ps -q 2>/dev/null | wc -l)"
fi
try git --version

say "Time services (which are installed and running)"
for unit in chrony chronyd gpsd gpsd.socket systemd-timesyncd ntp ntpsec; do
  state=$(systemctl is-active "$unit" 2>/dev/null); on=$(systemctl is-enabled "$unit" 2>/dev/null)
  [ -n "$on$state" ] && [ "$on" != "not-found" ] && echo "$unit: ${state:-?}, ${on:-?}"
done
timedatectl show -p NTPSynchronized -p Timezone -p LocalRTC 2>/dev/null | sed 's/^Timezone=.*/Timezone=(left out)/'

say "chrony"
try chronyc -n tracking
if have chronyc; then
  echo "-- the line the server reads:"; chronyc -n -c tracking 2>&1
  echo "-- sources:"; chronyc -n sources -v 2>&1 | tail -n +9
  echo "-- source statistics:"; chronyc -n sourcestats 2>&1
fi
echo "-- settings (comments, keys and passwords left out):"
for f in /etc/chrony/chrony.conf /etc/chrony.conf /etc/chrony/conf.d/*.conf /etc/chrony/sources.d/*.sources; do
  [ -r "$f" ] && { echo "[$f]"; grep -Ev '^[[:space:]]*(#|$)' "$f" | grep -Eiv 'key|password'; }
done

say "GPS receiver"
try gpsd -V
[ -r /etc/default/gpsd ] && grep -Ev '^[[:space:]]*(#|$)' /etc/default/gpsd
ls -l /dev/pps* /dev/ttyAMA* /dev/ttyS0 /dev/ttyACM* /dev/ttyUSB* /dev/serial* /dev/gps* 2>/dev/null
if have gpspipe; then
  # Fix type and satellite counts only; the position is not printed.
  timeout 8 gpspipe -w -n 12 2>/dev/null | python3 -c '
import json, sys
mode = used = seen = None
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    if m.get("class") == "TPV": mode = m.get("mode")
    if m.get("class") == "SKY" and "satellites" in m:
        seen = len(m["satellites"]); used = sum(1 for s in m["satellites"] if s.get("used"))
print("fix:", {0: "unknown", 1: "none", 2: "2D", 3: "3D"}.get(mode, mode), "  satellites used/seen:", used, "/", seen)
' 2>&1
else
  echo "gpspipe: not installed (comes with the gpsd-clients package)"
fi
echo "-- boot settings that concern the GPS:"
for f in /boot/firmware/config.txt /boot/config.txt; do
  [ -r "$f" ] && grep -Ei '^[[:space:]]*(dtoverlay=(pps|uart|disable-bt|miniuart)|enable_uart|init_uart)' "$f"
done
lsmod 2>/dev/null | grep -E '^pps' || echo "no pps kernel modules loaded"
if have ppstest && [ -e /dev/pps0 ]; then
  echo "-- to see the pulse itself, run:  sudo timeout 5 ppstest /dev/pps0"
fi

say "Ports already in use (listening)"
if have ss; then
  ss -Htln 2>/dev/null | awk '{n = split($4, a, ":"); print a[n]}' | sort -n | uniq | tr '\n' ' '; echo
  for p in 80 443 8080; do
    ss -Htln 2>/dev/null | awk '{n = split($4, a, ":"); print a[n]}' | grep -qx "$p" && echo "port $p: in use" || echo "port $p: free"
  done
fi
echo "chrony command port: $(ss -Hulpn 2>/dev/null | grep -c ':323 ') listener(s) on 323/udp"

say "Stateside Time, if already installed"
for unit in stateside-time stateside-time-status; do
  echo "$unit: $(systemctl is-active "$unit" 2>/dev/null || true)"
done
ls -l /run/stateside-time/ 2>/dev/null || echo "/run/stateside-time: not there yet"
have docker && docker ps --format '{{.Names}}: {{.Image}}, {{.Status}}, {{.Ports}}' 2>/dev/null | grep -i -E 'stateside|caddy' || true
for p in 8080 "${HTTP_PORT:-}"; do
  [ -n "$p" ] && have curl && { printf 'http://127.0.0.1:%s/api/time -> ' "$p"; curl -s -m 3 "http://127.0.0.1:$p/api/time" || echo "no answer"; echo; }
done

say "Firewall"
if have ufw; then echo "ufw is installed; for its rules run:  sudo ufw status"; else echo "ufw: not installed"; fi
have nft && echo "nftables is installed; for its rules run:  sudo nft list ruleset"

say "Done"
} | hide_addresses

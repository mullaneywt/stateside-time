#!/bin/sh
# Collects what chrony, gpsd and the Stateside Time container report on this Pi, for
# checking the Time source page. It changes nothing except writing ~/time-capture.txt.
#
#   sh tools/capture-time-source.sh [PORT]
#
# Run it in the stateside-time folder. PORT is the page's port, 8080 unless you chose another
#
# The position, height, precision figures, satellite numbers and directions, and network
# addresses are replaced with made-up values, because each of them says something about where
# the receiver is. A position of exactly 0 stays, because it is a fault worth seeing.
{
  echo "== versions"; grep PRETTY /etc/os-release; python3 -V; chronyc -v; gpspipe -V
  echo "== code"; git log -1 --oneline
  echo "== status files"; ls -l /run/stateside-time
  echo "== tracking"; chronyc -n -c tracking | awk -F, -v OFS=, '$2 ~ /[.:]/ {$1="C0000201"; $2="192.0.2.1"} 1'
  echo "== sources";  chronyc -n -c sources  | awk -F, -v OFS=, '$1 != "#" {$3="192.0.2." NR} 1'
  echo "== gps file"; cat /run/stateside-time/gps
  echo "== gps direct"; timeout 6 gpspipe -w -n 12
  echo "== page"; curl -sS -m 5 "http://127.0.0.1:${1:-8080}/api/status"; echo
} 2>&1 | sed -E '
  s/"(el|az|elevation|azimuth)":( ?)-?[0-9.]*[1-9][0-9.]*/"\1":\245.0/g
  s/"(PRN|svid|number)":( ?)[0-9]+/"\1":\21/g
  s/"([a-z]dop|horizontalDilution|positionDilution)":( ?)[0-9.]+/"\1":\21.0/g
  s/"(ep[a-z]|sep|ecef[pv]Acc|horizontalErrorMeters)":( ?-?)[0-9.]+/"\1":\21.0/g
  s/"lat":-?[0-9.]*[1-9][0-9.]*/"lat":12.5/g
  s/"lon":-?[0-9.]*[1-9][0-9.]*/"lon":-45.25/g
  s/"(alt[A-Za-z]*|ecef[xyz]|ecefv[xyz]|geoidSep|magvar|magtrack)":[^,}]+/"\1":1.0/g
  s/"(latitude|longitude|altitudeMeters)": -?[0-9.]*[1-9][0-9.]*/"\1": 1.0/g
  s/"sernum":"[^"]*"/"sernum":"x"/g
  s/([0-9]{1,3}\.){3}[0-9]{1,3}/192.0.2.1/g
  s/"(name|source|referenceName)": "[^"]*:[^"]*"/"\1": "address"/g
  s/"referenceId": "[^"]*"/"referenceId": "x"/g' > "$HOME/time-capture.txt"
echo "Wrote $HOME/time-capture.txt"

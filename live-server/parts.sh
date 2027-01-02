#!/usr/bin/env bash
# Splits each live into three parts a day. YouTube may not save a stream over 12 hours, and only counts a live's
# watch hours when it is saved as a public video, so one endless live can earn none.
#   sudo bash parts.sh                    switch it on: trains restart at 6am, 2pm and 10pm UK time, satellites ten minutes later
#   sudo live-parts test                  try it on a private stream first (8 minutes; the real lives are not touched)
#   sudo live-parts restart satellites    restart one live now, and say whether YouTube opened a new video
#   sudo live-parts status                when the next restarts are, and how the last ones went
#   sudo live-parts off                   switch it off again; the lives carry on without a break
# Both lives need Auto-start and Auto-stop ON in YouTube's Live Control Room. With Auto-stop off it stays one long video.
set -u
OFF_AIR=${OFF_AIR:-240}   # seconds off the air: long enough for YouTube to end one video before the next begins
CHECK=${CHECK:-30}        # seconds between looks at the channel afterwards, 12 looks at most
UNITS=${UNITS:-/etc/systemd/system}
SELF=${SELF:-/usr/local/sbin/live-parts}
CHANNEL=${CHANNEL:-https://www.youtube.com/@activityradaruk/streams}

# The ids of this live's videos that are on air now, from the channel's public page. Fails if the page can't be read.
on_air() {
  curl -fsSL -m 30 -b SOCS=CAI -H 'Accept-Language: en-GB' -A 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36' "$CHANNEL" 2>/dev/null |
    python3 -I -c '
import json, re, sys
found = re.search(r"var ytInitialData = (\{.*?\});</script>", sys.stdin.read(), re.S)
if not found: sys.exit(1)
def videos(x):
    if isinstance(x, dict):
        for key in ("videoRenderer", "lockupViewModel"):
            if key in x: yield x[key]
        for v in x.values(): yield from videos(v)
    elif isinstance(x, list):
        for v in x: yield from videos(v)
for v in videos(json.loads(found[1])):
    text = json.dumps(v)
    if re.search(r"BADGE_STYLE_LIVE|OVERLAY_STYLE_LIVE|\"style\": \"LIVE\"", text) and ("satellite" in text.lower()) == (sys.argv[1] == "satellites"):
        print(v.get("contentId") or v.get("videoId"))
' "$1"
}

restart() {
  local name=$1 before now new read=
  case $(systemctl is-active "live@$name") in
    inactive | failed) echo "$name: this live is switched off, so there is nothing to restart"; return 0 ;;
  esac
  before=$(on_air "$name")
  # Whatever happens to this script during the break, the live comes back (told once: a child stopped as it starts runs this too).
  trap '[ $BASHPID != $$ ] || systemctl start "live@$name"' EXIT
  trap 'kill $(jobs -p) 2>/dev/null; exit 1' TERM INT HUP
  echo "$name: off the air for $OFF_AIR seconds"
  systemctl stop "live@$name"
  sleep "$OFF_AIR" & wait $!
  systemctl start "live@$name"
  trap - EXIT TERM INT HUP
  echo "$name: started again"
  for _ in $(seq 12); do
    sleep "$CHECK"
    now=$(on_air "$name") || continue
    read=yes
    new=$(grep -vxF -- "${before:-none}" <<< "$now" | head -1)
    if [ -n "$new" ] && [ -n "$before" ]; then echo "$name: good, a new video is live: https://youtu.be/$new"; return 0; fi
  done
  if [ -z "$read" ]; then echo "$name: could not read the channel page, so look in YouTube Studio for a new live video"
  elif [ -z "$before" ] && [ -n "$now" ]; then echo "$name: live at https://youtu.be/$(head -1 <<< "$now") (the video before the break wasn't found, so check in Studio that this is a new one)"; return 0
  elif [ -n "$now" ]; then echo "$name: PROBLEM: YouTube carried on with the same video. Turn Auto-stop on in the Live Control Room"
  else echo "$name: PROBLEM: YouTube has not opened a new public video. Look in the Live Control Room now, and turn Auto-start on"; fi
  return 1
}

card() { # a test card to one stream key, for so many seconds
  ffmpeg -hide_banner -loglevel error -nostdin -re -f lavfi -i "testsrc2=s=1280x720:r=30" -f lavfi -i "anullsrc=r=44100:cl=stereo" -t "$2" \
    -c:v libx264 -preset ultrafast -b:v 2500k -maxrate 2500k -bufsize 5000k -g 60 -pix_fmt yuv420p -c:a aac -b:a 128k -f flv "${OUT:-rtmps://a.rtmps.youtube.com:443/live2/$1}" \
    2> >(sed -u -E 's#(live2/)[^ :]+#\1(key hidden)#g' >&2)
}

try() {
  local key on=${ON:-120}
  echo "In YouTube Studio, make a PRIVATE live stream with its own new stream key, and turn on Auto-start and Auto-stop."
  read -rsp "Paste that private stream's key (nothing shows, and it isn't kept): " key; echo
  key=${key//[[:space:]]/}
  [ -n "$key" ] || { echo "No key, so nothing was sent."; return 1; }
  for name in trains satellites; do
    if [ "$key" = "$(cat "/etc/live/$name.key" 2>/dev/null | tr -d '[:space:]')" ]; then echo "That is the real $name live's key. Use the private stream's own key."; return 1; fi
  done
  echo "Part 1: sending a test card for $on seconds";  card "$key" "$on" || { echo "YouTube did not accept it."; return 1; }
  echo "Off the air for $OFF_AIR seconds";             sleep "$OFF_AIR"
  echo "Part 2: sending again for $on seconds";        card "$key" "$on" || { echo "YouTube did not accept part 2."; return 1; }
  echo "Done. In Studio, Content, Live there should be TWO private videos. If there is only one, the real lives would not come back by themselves either."
}

switch_on() {
  [ -f "$UNITS/live@.service" ] || { echo "The lives aren't set up on this server (no live@.service), so nothing was changed."; return 1; }
  if [ ! "$0" -ef "$SELF" ]; then install -m 755 "$0" "$SELF"; fi
  cat > "$UNITS/live-part@.service" <<U
[Unit]
Description=Start a new part of the YouTube live: %i
[Service]
Type=oneshot
ExecStart=$SELF restart %i
U
  local pair
  for pair in trains:00 satellites:10; do
    cat > "$UNITS/live-part@${pair%:*}.timer" <<U
[Unit]
Description=Three parts a day for the YouTube live: ${pair%:*}
[Timer]
OnCalendar=*-*-* 06,14,22:${pair#*:}:00 Europe/London
AccuracySec=1s
[Install]
WantedBy=timers.target
U
  done
  systemctl daemon-reload
  systemctl enable -q --now live-part@trains.timer live-part@satellites.timer || return 1
  echo "On. The lives have not been touched yet. Next restarts:"
  systemctl list-timers --no-pager 'live-part@*'
}

switch_off() {
  systemctl disable -q --now live-part@trains.timer live-part@satellites.timer
  rm -f "$UNITS"/live-part@{trains,satellites}.timer
  systemctl daemon-reload
  echo "Off. The lives carry on without a break."
}

case ${1:-on}:${2:-} in status:) ;; *) [ "$(id -u)" = 0 ] || { echo "Put sudo in front of it."; exit 1; } ;; esac
case ${1:-on}:${2:-} in
  on:) switch_on ;;
  off:) switch_off ;;
  test:) try ;;
  restart:trains | restart:satellites) restart "$2" ;;
  status:) systemctl list-timers --no-pager 'live-part@*'; for n in trains satellites; do journalctl -u "live-part@$n" -n 4 --no-pager -o cat; done ;;
  *) echo "Use: live-parts on | off | test | status | restart trains | restart satellites"; exit 2 ;;
esac

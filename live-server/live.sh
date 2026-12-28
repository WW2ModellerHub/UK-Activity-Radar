#!/usr/bin/env bash
# One live, for as long as the server is on: a screen nobody sees, the page in Chrome, and ffmpeg sending it to YouTube with music.
#   live.sh trains | satellites
# Chrome is restarted by itself (once a day, and if it dies) while ffmpeg keeps sending, so YouTube never sees a gap.
# If ffmpeg stops, this script stops, and systemd starts it again five seconds later.
set -u
NAME=$1
HERE=$(cd "$(dirname "$0")" && pwd)
case $NAME in
  trains) SCREEN=51 URL=${URL:-https://activityradar.uk/tv} ;;
  satellites) SCREEN=52 URL=${URL:-http://127.0.0.1:8765/#stream} ;;
  *) echo "Use: live.sh trains | satellites"; exit 2 ;;
esac
KEYFILE=${KEYFILE:-/etc/live/$NAME.key}
CHROME=${CHROME:-google-chrome}
PROFILE=${PROFILE:-$HOME/chrome-$NAME}
MUSIC=${MUSIC:-$HERE/music}
RATE=${RATE:-4500}
SETTINGS=${SETTINGS:-$HERE/settings}
if [ -z "${OUT:-}" ]; then
  [ -s "$KEYFILE" ] || { echo "No stream key yet for $NAME. Run: sudo bash install.sh"; sleep 60; exit 1; }
  OUT="rtmps://a.rtmps.youtube.com:443/live2/$(tr -d '[:space:]' < "$KEYFILE")"
fi
export DISPLAY=:$SCREEN
trap 'trap - EXIT TERM INT; kill $(jobs -p) 2>/dev/null; pkill -f -- "--user-data-dir=$PROFILE( |$)" 2>/dev/null; wait; exit' EXIT TERM INT

rm -f "/tmp/.X$SCREEN-lock"
Xvfb ":$SCREEN" -screen 0 1280x720x24 -nolisten tcp >/dev/null 2>&1 &
XVFB=$!
sleep 2

# Chrome draws 60 pictures a second and we send 30. Its energy saver, switched on for good, holds it to 30: a third less work.
saver() {
  python3 - "$PROFILE" <<'P'
import json, os, sys
path = os.path.join(sys.argv[1], "Local State")
os.makedirs(sys.argv[1], exist_ok=True)
try:
    state = json.load(open(path))
except (OSError, ValueError):
    state = {}
state.setdefault("performance_tuning", {})["battery_saver_mode"] = {"state": 3}
json.dump(state, open(path, "w"))
P
}
browser() {
  while true; do
    rm -f "$PROFILE"/Singleton*
    saver
    # settings: how low Chrome's priority is, then extra switches. tune.sh finds the best for a server and saves them here.
    # Never --disable-dev-shm-usage: it moves Chrome's picture memory from RAM to the disk, for containers with no room in /dev/shm.
    read -r low extra < "$SETTINGS" 2>/dev/null || { low=0; extra=; }
    timeout -k 10 "${CHROME_FOR:-24h}" nice -n "$low" "$CHROME" --kiosk --force-device-scale-factor=0.66667 --test-type --user-data-dir="$PROFILE" --window-size=1920,1080 --window-position=0,0 \
      --no-first-run --no-default-browser-check --disable-session-crashed-bubble --noerrdialogs --disable-translate --mute-audio \
      --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows \
      --password-store=basic $extra ${CHROME_EXTRA:-} "$URL" >/dev/null 2>&1
    echo "$NAME: the page was restarted"
    sleep 2
  done
}
browser &
sleep "${WAIT:-20}"

# Every mp3 in the music folder, joined into one long track that goes round and round (joined again only when the folder changes).
# No mp3s: silence, because YouTube wants a sound track.
TRACK=$PROFILE-music.mp3
SONGS=("$MUSIC"/*.mp3)
if [ -f "${SONGS[0]}" ]; then
  NOW=$(stat -c '%n %s %Y' "${SONGS[@]}")
  if [ ! -s "$TRACK" ] || [ "$NOW" != "$(cat "$TRACK.list" 2>/dev/null)" ]; then
    echo "$NAME: joining ${#SONGS[@]} songs"
    for f in "${SONGS[@]}"; do ffmpeg -v error -nostdin -i "$f" -vn -f s16le -ar 44100 -ac 2 - || echo "$NAME: could not read $f" >&2; done |
      ffmpeg -v error -y -f s16le -ar 44100 -ac 2 -i - -c:a libmp3lame -b:a 192k "$TRACK" && printf '%s' "$NOW" > "$TRACK.list"
  fi
fi
if [ -s "$TRACK" ] && [ -f "${SONGS[0]}" ]; then SOUND=(-re -stream_loop -1 -i "$TRACK"); else SOUND=(-f lavfi -i "anullsrc=r=44100:cl=stereo"); echo "$NAME: no mp3s in $MUSIC, so no music"; fi

echo "$NAME: sending"
ffmpeg -hide_banner -loglevel error -nostdin -thread_queue_size 512 -f x11grab -draw_mouse 0 -video_size 1280x720 -framerate 30 -i ":$SCREEN" \
  -thread_queue_size 512 "${SOUND[@]}" -map 0:v -map 1:a -c:v libx264 -preset "${PRESET:-superfast}" -b:v "${RATE}k" -maxrate "${RATE}k" -bufsize "$((RATE * 2))k" \
  -g 60 -keyint_min 60 -sc_threshold 0 -pix_fmt yuv420p -af aresample=async=1000 -c:a aac -b:a 128k -ar 44100 -ac 2 -rw_timeout 20000000 -f flv "$OUT" \
  2> >(sed -u -E 's#(live2/)[^ :]+#\1(key hidden)#g' >&2) &
FF=$!
while kill -0 $FF 2>/dev/null && kill -0 $XVFB 2>/dev/null; do sleep 2; done
echo "$NAME: stopped sending, starting again"
exit 1

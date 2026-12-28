#!/usr/bin/env bash
# Tries ways of running Chrome on this server, measures how smooth both lives are with each, and keeps the best.
#   bash /opt/live/tune.sh      (about 3 minutes; the lives stay on, but the pages reload a few times)
HERE=$(cd "$(dirname "$0")" && pwd); SETTINGS=${SETTINGS:-$HERE/settings}
PAGES=${PAGES:---user-data-dir=/home/live/chrome-}
AS=(); id live >/dev/null 2>&1 && [ "$(id -u)" = 0 ] && AS=(runuser -u live --)
new() { "${AS[@]}" ffmpeg -hide_banner -nostdin -f x11grab -draw_mouse 0 -video_size 1280x720 -framerate 30 -i ":$1" -t 8 \
  -vf "mpdecimate=hi=200:lo=100:frac=0.0001,showinfo" -an -f null - 2>&1 | grep -c pts_time; }
best=-1
while IFS='|' read -r name set <&4; do
  echo "$set" > "$SETTINGS"; chmod 644 "$SETTINGS"
  pkill -f -- "$PAGES"; sleep "${SETTLE:-24}"
  exec 3< <(new 51); b=$(new 52); t=$(cat <&3); exec 3<&-
  printf '%-28s trains %3d of 240, satellites %3d of 240\n' "$name" "$t" "$b"
  if [ $((t + b)) -gt "$best" ]; then best=$((t + b)); keep=$set; kept=$name; fi
done 4<<'L'
As it was|15 --disable-dev-shm-usage
Picture memory in RAM|15
RAM, normal priority|0
RAM, no graphics emulation|0 --disable-gpu
RAM, fewer drawing threads|0 --disable-gpu --num-raster-threads=1
L
echo "$keep" > "$SETTINGS"; pkill -f -- "$PAGES"
echo "Kept: $kept"

#!/usr/bin/env bash
# How smooth is each live, and is the server or the line to YouTube holding it back?  bash /opt/live/check.sh   (about 30 seconds)
echo "Processors: $(nproc), $(top -bn2 -d 4 | awk '/Cpu/{l=$0} END{print l}' | sed -E 's/.*, *([0-9.]+) id.* ([0-9.]+) st.*/\1% spare, \2% taken by other customers/')"
for pair in trains:51 satellites:52; do
  name=${pair%:*}; screen=:${pair#*:}
  as=(); id live >/dev/null 2>&1 && [ "$(id -u)" = 0 ] && as=(runuser -u live --)
  "${as[@]}" ffmpeg -hide_banner -nostdin -f x11grab -draw_mouse 0 -video_size 1280x720 -framerate 30 -i "$screen" -t 8 -vf "mpdecimate=hi=200:lo=100:frac=0.0001,showinfo" -an -f null - 2>&1 |
    grep -oE 'pts_time:[0-9.]+' | cut -d: -f2 | awk -v n="$name" '{if(NR>1&&$1-p>g)g=$1-p;p=$1} END{if(!NR){print n": no picture";exit} printf "%s: %d of 240 pictures were new, longest freeze %.2f seconds\n",n,NR,g}'
done
echo "Line to YouTube (waiting = bytes queued on this server; near 0 is good):"
for i in 1 2 3; do ss -tnp state established '( dport = :443 or dport = :1935 )' 2>/dev/null | awk '/ffmpeg/{printf "  waiting %s",$2} END{print ""}'; sleep 2; done
ss -tinp state established '( dport = :443 or dport = :1935 )' 2>/dev/null | grep -A1 ffmpeg | grep -oE '(rtt|retrans|send|delivery_rate)[: ][^ ]+' | tr '\n' ' '; echo

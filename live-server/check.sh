#!/usr/bin/env bash
# How smooth is each live, and is the server or the line to YouTube holding it back?  bash /opt/live/check.sh   (about 30 seconds)
echo "Running for: $(ps -o etime=,args= -C Xvfb | awk '{print ($3==":51"?"trains ":"satellites ") $1}' | paste -sd, | sed "s/,/, /")"
echo "Processors: $(nproc), $(top -bn2 -d 4 | awk '/Cpu/{l=$0} END{print l}' | sed -E 's/.*, *([0-9.]+) id.* ([0-9.]+) st.*/\1% spare, \2% taken by other customers/')"
python3 - <<'P'
# A task that asks for a thousandth of a second's sleep, ahead of everything else on the server. If it wakes late, the server itself was paused.
import multiprocessing as m, os, time
def job(core, out):
    os.sched_setaffinity(0, {core})
    try: os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(50))
    except PermissionError: pass
    late, end = [], time.perf_counter() + 6
    while (t := time.perf_counter()) < end:
        time.sleep(.001); late.append(time.perf_counter() - t - .001)
    out.put((max(late), sum(x > .02 for x in late), sum(x for x in late if x > .005)))
q = m.Queue(); jobs = [m.Process(target=job, args=(c, q)) for c in os.sched_getaffinity(0)]
[j.start() for j in jobs]; got = [q.get() for _ in jobs]; [j.join() for j in jobs]
print(f"Server paused: longest {max(g[0] for g in got) * 1000:.0f} ms, {sum(g[1] for g in got)} pauses over 20 ms in 6 seconds, {sum(g[2] for g in got) / 6 / len(got) * 100:.1f}% of the time")
t = time.perf_counter(); sum(i * i for i in range(3_000_000)); print(f"One processor's speed: {(time.perf_counter() - t) * 1000:.0f} ms (lower is faster)")
P
for pair in trains:51 satellites:52; do
  name=${pair%:*}; screen=:${pair#*:}
  as=(); id live >/dev/null 2>&1 && [ "$(id -u)" = 0 ] && as=(runuser -u live --)
  "${as[@]}" ffmpeg -hide_banner -nostdin -f x11grab -draw_mouse 0 -video_size 1280x720 -framerate 30 -t 8 -i "$screen" -vf "showinfo@all,mpdecimate=hi=200:lo=100:frac=0.0001,showinfo@new" -an -f null - 2>&1 |
    awk -v n="$name" 'match($0,/pts_time:[0-9.]+/){p=substr($0,RSTART+9,RLENGTH-9); if($0~/showinfo@all/)a++; else{if(k&&p-q>g)g=p-q; q=p; k++}} END{if(!a){print n": no picture";exit} printf "%s: %d pictures taken, %d of them new, longest freeze %.2f seconds\n",n,a,k,g}'
done
echo "Line to YouTube (waiting = bytes queued on this server; near 0 is good):"
for i in 1 2 3; do ss -tnp state established '( dport = :443 or dport = :1935 )' 2>/dev/null | awk '/ffmpeg/{printf "  waiting %s",$2} END{print ""}'; sleep 2; done
ss -tinp state established '( dport = :443 or dport = :1935 )' 2>/dev/null | grep -A1 ffmpeg | grep -oE '(rtt|retrans|send|delivery_rate)[: ][^ ]+' | tr '\n' ' '; echo

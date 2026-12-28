# Both lives on a rented server

Runs the trains live and the satellites live around the clock on one server, so no home PC, OBS or Streamlabs is needed. Each live restarts itself if it stops, and both start again after a reboot.

**Server:** Ubuntu 24.04, Intel or AMD (not Arm), at least 6 processors and 8 GB of memory, unlimited traffic (two lives send about 4,000 GB a month). Anywhere in Europe is fine.

## Set up
1. `package.sh` makes `live-server.tar.gz`. Copy it and a folder of mp3s to the server.
2. On the server: `tar xzf live-server.tar.gz`, put the mp3s in `live-server/music`, then `sudo bash live-server/install.sh`.
3. Paste each stream key when asked. Keys are kept only on the server, in `/etc/live`.

Run `install.sh` again to change a key or add songs. Chat guessing on the satellite live needs `youtube.txt` in `/opt/live/above-you` (see `prototypes/above-you/README.md`).

## Look after it
| To | Run |
|---|---|
| Check how smooth they are | `bash /opt/live/check.sh` |
| Find the smoothest settings for this server | `bash /opt/live/tune.sh` |
| See how they are | `systemctl status live@trains live@satellites` |
| Read the last messages | `journalctl -u live@trains -n 30` |
| Restart one | `sudo systemctl restart live@trains` |
| Stop one | `sudo systemctl stop live@trains` |

The picture is 1280 x 720. At 1920 x 1080 a six-processor shared server juddered and YouTube called the stream poor. With both lives
running on 4 processors, 1080p used 94% and the trains page drew 519 of 763 frames; 720p used 71% and drew 806 of 807. The page also
is held to 30 pictures a second with Chrome's energy saver, because Chrome otherwise draws 60 and the server cannot spare that.

## When `check.sh` says the server is being paused

28 December 2026, Contabo Cloud VPS 6: 82 pauses over 20 ms in 6 seconds, the longest 324 ms, 19.2% of the time, while it reported 0% taken by
other customers. One processor took 394 ms for a sum another cloud machine did in 99 ms. That machine had no pause over 20 ms even with every
processor swamped, so the lives themselves don't cause this. Nothing here can fix it: ask the host to move the server to a less busy machine
(Contabo: control panel, Support, Contact Us, Technical), and give them these figures. Then run `check.sh` again.

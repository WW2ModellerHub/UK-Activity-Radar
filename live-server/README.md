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
| See how they are | `systemctl status live@trains live@satellites` |
| Read the last messages | `journalctl -u live@trains -n 30` |
| Restart one | `sudo systemctl restart live@trains` |
| Stop one | `sudo systemctl stop live@trains` |

Tested on a 4-processor machine with no graphics card: both lives at 1080p and 30 frames a second used about 80% of it. If a small server struggles, `PRESET=superfast` is lighter.

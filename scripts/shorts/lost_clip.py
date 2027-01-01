#!/usr/bin/env python3
"""Ready the opening clip of the film "lost": paint out the nonsense letters on the engine, and play its 24 pictures a second at 30.

    python3 scripts/shorts/lost_clip.py        # needs Pillow, numpy, ffmpeg; run before ten.js lost

Reads lost-clip.mp4; writes out/lost-clip/001.jpg and so on (not kept in git) and lost-clip.mp3.
"""
import pathlib
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageFilter

HERE = pathlib.Path(__file__).parent
OUT, SKIP = HERE / "out/lost-clip", 4
# Where the letters are: picture, middle across, middle down, half width, half height.
PLATE = np.array([[30, 570, 599, 24, 17], [38, 567, 588, 27, 18], [46, 565, 573, 29, 19], [54, 562, 555, 32, 20], [58, 563, 542, 36, 23], [62, 564, 527, 39, 25], [66, 567, 507, 43, 29], [70, 571, 481, 49, 32],
                  [74, 582, 450, 56, 37], [78, 602, 405, 66, 44], [82, 640, 343, 80, 54], [86, 702, 250, 100, 70], [88, 762, 175, 115, 85], [90, 830, 110, 130, 100], [92, 900, 40, 140, 110]], float)

shutil.rmtree(OUT, ignore_errors=True)
OUT.mkdir(parents=True)
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", HERE / "lost-clip.mp4", "-q:v", "2", f"{tmp}/%03d.jpg"], check=True)
    for n, file in enumerate(sorted(pathlib.Path(tmp).glob("*.jpg"))[SKIP:], 1):
        im, f = Image.open(file).convert("RGB"), n + SKIP
        if 31 <= f <= 92:
            x, y, w, h = (float(np.interp(f, PLATE[:, 0], PLATE[:, k])) for k in range(1, 5))
            left, top, right, low = max(0, int(x - w * 1.3)), max(0, int(y - h * 1.3)), min(im.width, int(x + w * 1.3)), min(im.height, int(y + h * 1.3))
            patch = im.crop((left, top, right, low))
            clean = patch
            for _ in range(max(2, int(w / 7))):       # the darkest dot nearby, a step at a time: pale letters shrink to nothing
                clean = clean.filter(ImageFilter.MinFilter(3))
            clean = np.asarray(clean.filter(ImageFilter.GaussianBlur(w / 9)), float)
            yy, xx = np.mgrid[top:low, left:right]
            edge = np.maximum(abs(xx - x) / w, abs(yy - y) / h)
            k = np.clip((1.12 - edge) / 0.14, 0, 1)[..., None] * np.clip((f - 30) / 4, 0, 1)
            im.paste(Image.fromarray((np.asarray(patch, float) * (1 - k) + clean * k).astype("uint8")), (left, top))
        im.save(OUT / f"{n:03d}.jpg", quality=94)
# The film starts 46 pictures in, with the engine already close, so the sound does too.
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{(SKIP + 46) / 24:.3f}", "-i", HERE / "lost-clip.mp4", "-vn", "-af", "atempo=1.25,afade=t=out:st=1.5:d=0.9", "-b:a", "160k", HERE / "lost-clip.mp3"], check=True)
print(n, "pictures")

# The new train pulling in (lost-arrive.mp4): nothing to paint out, just the pictures and the sound, a quarter faster.
ARRIVE = OUT.parent / "lost-arrive"
ARRIVE.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "lost-arrive.mp4", "-q:v", "2", str(ARRIVE / "%03d.jpg")], check=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "lost-arrive.mp4", "-vn", "-af", "atempo=1.25,afade=t=in:d=0.3,afade=t=out:st=3.5:d=0.6", "-b:a", "160k", "lost-arrive.mp3"], check=True)
print(len(list(ARRIVE.glob("*.jpg"))), "pictures of the new train")

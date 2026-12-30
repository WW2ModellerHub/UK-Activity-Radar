"""Refreshes photos/: the last clear Sentinel-2 picture of each town, from the
free Copernicus archive on Amazon's open data. Optional, and separate from the
stream because it needs two libraries:  pip install rasterio pillow mgrs
Then:  python photos.py            (about 5 minutes, a few hundred MB)
       python photos.py Leeds York (only these)
"""
import io
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import mgrs
import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.warp import transform
from rasterio.windows import Window

HERE = Path(__file__).resolve().parent
OUT = HERE / "photos"
ARCHIVE = "https://sentinel-cogs.s3.us-west-2.amazonaws.com"
KM = 12                                 # each picture is 12 km across: 1200 pixels of 10 m
BACK_DAYS = 300
# SCL classes that spoil a picture: no data, defective, shadow, cloud (medium, high), thin cloud, snow kept
SPOILED = (0, 1, 3, 8, 9, 10)
TOWNS = {
    "London": (51.503, -0.09), "Edinburgh": (55.95, -3.19), "Cardiff": (51.475, -3.17), "Belfast": (54.605, -5.91),
    "Glasgow": (55.86, -4.27), "Birmingham": (52.48, -1.90), "Manchester": (53.48, -2.25), "Liverpool": (53.41, -2.99),
    "Leeds": (53.80, -1.55), "Newcastle upon Tyne": (54.975, -1.60), "Bristol": (51.455, -2.61), "Sheffield": (53.38, -1.47),
    "Hull": (53.745, -0.31), "Plymouth": (50.37, -4.14), "Portsmouth": (50.81, -1.09), "Brighton": (50.83, -0.14),
    "Aberdeen": (57.15, -2.09), "Inverness": (57.485, -4.23), "Dundee": (56.46, -2.96), "Swansea": (51.62, -3.93),
    "Norwich": (52.63, 1.30), "Dover": (51.125, 1.32), "Blackpool": (53.82, -3.03), "Bath": (51.38, -2.36),
    "York": (53.96, -1.08), "Oxford": (51.75, -1.25), "Cambridge": (52.205, 0.12), "Milton Keynes": (52.04, -0.75),
    "Southend-on-Sea": (51.53, 0.72), "Derry": (55.00, -7.32),
}


def tiles(lat, lon):
    """The archive square holding a place, then its neighbours (they overlap)."""
    grid, out = mgrs.MGRS(), []
    for north, east in [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]:
        tile = grid.toMGRS(lat + north * 0.09, lon + east * 0.15, MGRSPrecision=0)
        if tile not in out:
            out.append(tile)
    return [re.match(r"(\d+)([A-Z])([A-Z]{2})", tile).groups() for tile in out]


def scenes(tile):
    """Folders of pictures of an archive square, newest first."""
    found, day = [], date.today()
    months = sorted({((day - timedelta(days=d)).year, (day - timedelta(days=d)).month) for d in range(0, BACK_DAYS, 10)}, reverse=True)
    for year, month in months:
        prefix = f"sentinel-s2-l2a-cogs/{int(tile[0])}/{tile[1]}/{tile[2]}/{year}/{month}/"
        with urllib.request.urlopen(f"{ARCHIVE}/?list-type=2&delimiter=/&prefix={prefix}", timeout=30) as reply:
            names = re.findall(rf"<Prefix>({re.escape(prefix)}[^<]+)</Prefix>", reply.read().decode())
        found += sorted(names, key=lambda n: re.search(r"_(\d{8})_", n).group(1), reverse=True)
    return found


def cut(url, lat, lon, metres, pixels):
    with rasterio.open(url) as image:
        (x,), (y,) = transform("EPSG:4326", image.crs, [lon], [lat])
        size = KM * 1000 / metres
        row, col = image.index(x, y)
        if not (size / 2 <= row <= image.height - size / 2 and size / 2 <= col <= image.width - size / 2):
            return None                 # the town is on the edge of this square
        return image.read(window=Window(col - size / 2, row - size / 2, size, size), out_shape=(image.count, pixels, pixels), resampling=Resampling.nearest if metres == 20 else Resampling.cubic)


def picture(item):
    name, (lat, lon) = item
    for tile in tiles(lat, lon):
        found = from_tile(name, lat, lon, tile)
        if found:
            return name, found
    return name, None


def from_tile(name, lat, lon, tile):
    for folder in scenes(tile):
        try:
            classes = cut(f"{ARCHIVE}/{folder}SCL.tif", lat, lon, 20, 150)
        except rasterio.RasterioIOError:
            continue
        if classes is None:
            return None
        if np.isin(classes, SPOILED).mean() > 0.02:
            continue
        colour = cut(f"{ARCHIVE}/{folder}TCI.tif", lat, lon, 10, 1080)
        sat, taken = re.search(r"/(S2[A-Z])_\w+?_(\d{8})_", folder).groups()
        slug = re.sub(r"[^a-z]+", "-", name.lower())
        # The archive's pictures are dark: lift them the same way for every town.
        bright = np.clip((colour.astype(float) / 255 * 1.45) ** 0.85, 0, 1) * 255
        out = io.BytesIO()
        Image.fromarray(np.moveaxis(bright.astype("uint8"), 0, -1)).save(out, "JPEG", quality=82, optimize=True)
        (OUT / f"{slug}.jpg").write_bytes(out.getvalue())
        return {"town": name, "file": f"photos/{slug}.jpg", "lat": lat, "lon": lon, "taken": f"{taken[:4]}-{taken[4:6]}-{taken[6:]}",
                      "sat": f"Sentinel-{sat[1:]}", "km": KM}
    return None


def main():
    OUT.mkdir(exist_ok=True)
    index = HERE / "photos.json"
    known = {p["town"]: p for p in (json.loads(index.read_text()) if index.exists() else [])}
    wanted = {n: TOWNS[n] for n in sys.argv[1:]} or TOWNS
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), ThreadPoolExecutor(6) as pool:
        for name, found in pool.map(picture, wanted.items()):
            print(f"{name}: {found['taken'] if found else 'no clear picture'}", flush=True)
            if found:
                known[name] = found
    index.write_text(json.dumps([known[n] for n in TOWNS if n in known], indent=1) + "\n")


if __name__ == "__main__":
    main()

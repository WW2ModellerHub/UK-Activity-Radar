"""The site's scripts, styles and other text files, packed once and sent from memory.

`npm run build` keeps a minified copy of each script and style in app/static/min.
At start-up every text file is compressed once, from that copy where it has one:
Brotli for browsers that take it, gzip for the rest. Before, half a megabyte of
script was compressed again for every visitor. A file that has changed since it
was packed or built is sent as it is, so nothing stale can go out.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import mimetypes
import os
from pathlib import Path
from typing import NamedTuple

from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.staticfiles import NotModifiedResponse, StaticFiles

PACKED_SUFFIXES = {".js", ".mjs", ".css", ".svg", ".json", ".webmanifest"}
SMALLEST = 1000              # below this, compressing saves nothing worth having
LARGEST = 4 * 1024 * 1024


class Packed(NamedTuple):
    stamp: tuple[int, int]   # the source file's time and size when it was packed
    media_type: str
    bodies: dict[str, bytes]
    etag: str


def _stamp(path: Path) -> tuple[int, int]:
    found = path.stat()
    return found.st_mtime_ns, found.st_size


class PackedStaticFiles(StaticFiles):
    """StaticFiles that sends a ready-made compressed copy where there is one."""

    def __init__(self, *, directory: Path, kept_in: Path | None = None) -> None:
        super().__init__(directory=directory)
        self.root = Path(directory)
        self.kept_in = kept_in       # Brotli copies, kept between restarts: a second or two of CPU to make
        self.packed: dict[str, Packed] = {}

    def _source(self, name: str, built: dict[str, str]) -> bytes:
        body = (self.root / name).read_bytes()
        small = self.root / "min" / name
        if built.get(name) == hashlib.sha256(body).hexdigest() and small.is_file():
            return small.read_bytes()
        return body

    def _brotli(self, body: bytes, digest: str) -> bytes | None:
        kept = self.kept_in / f"{digest}.br" if self.kept_in else None
        if kept and kept.is_file():
            return kept.read_bytes()
        try:
            import brotli
        except ImportError:
            return None
        packed = brotli.compress(body, quality=11)
        if kept:
            kept.parent.mkdir(parents=True, exist_ok=True)
            part = kept.with_suffix(".part")
            part.write_bytes(packed)
            part.replace(kept)
        return packed

    def pack(self) -> None:
        """Pack every text file. Run in the background: until a file is done it is sent as before."""
        try:
            built = json.loads((self.root / "min" / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            built = {}
        used = set()
        for path in sorted(self.root.rglob("*")):
            name = path.relative_to(self.root).as_posix()
            if path.suffix not in PACKED_SUFFIXES or name.startswith("min/") or not path.is_file():
                continue
            stamp = _stamp(path)
            if not SMALLEST <= stamp[1] <= LARGEST:
                continue
            body = self._source(name, built)
            digest = hashlib.sha256(body).hexdigest()[:32]
            used.add(f"{digest}.br")
            bodies = {"gzip": gzip.compress(body, 9, mtime=0)}
            smaller = self._brotli(body, digest)
            if smaller:
                bodies["br"] = smaller
            self.packed[name] = Packed(stamp, mimetypes.guess_type(name)[0] or "application/octet-stream", bodies, digest)
        if self.kept_in and self.kept_in.is_dir():
            for old in self.kept_in.glob("*.br"):
                if old.name not in used:
                    old.unlink(missing_ok=True)

    async def get_response(self, path: str, scope) -> Response:
        name = path.replace(os.sep, "/")
        packed = self.packed.get(name)
        if packed is None or scope["method"] != "GET":
            return await super().get_response(path, scope)
        asked = Headers(scope=scope)
        accepted = {part.split(";")[0].strip().lower() for part in asked.get("accept-encoding", "").split(",") if "q=0" not in part.replace("q=0.", "")}
        encoding = next((kind for kind in ("br", "gzip") if kind in accepted and kind in packed.bodies), None)
        try:
            current = encoding and "range" not in asked and _stamp(self.root / name) == packed.stamp
        except OSError:
            current = False
        if not current:
            return await super().get_response(path, scope)
        response = Response(packed.bodies[encoding], media_type=packed.media_type, headers={
            "Content-Encoding": encoding, "Vary": "Accept-Encoding", "ETag": f'"{packed.etag}-{encoding}"'})
        return NotModifiedResponse(response.headers) if self.is_not_modified(response.headers, asked) else response

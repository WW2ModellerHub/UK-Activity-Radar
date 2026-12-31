"""Scripts and styles: minified by `npm run build`, compressed once, never stale."""
import gzip
import hashlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.static_files import PackedStaticFiles

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_every_script_and_style_has_an_up_to_date_minified_copy():
    built = json.loads((STATIC / "min" / "manifest.json").read_text())
    sources = {p.name for p in STATIC.iterdir() if p.suffix in {".js", ".css"} and p.name != "service-worker.js"}
    assert set(built) == sources
    for name, made_from in built.items():
        assert hashlib.sha256((STATIC / name).read_bytes()).hexdigest() == made_from, f"{name} changed: run `npm run build`"
        assert (STATIC / "min" / name).is_file()


@pytest.fixture
def site(tmp_path):
    static = tmp_path / "static"
    (static / "min").mkdir(parents=True)
    source = "function hello ( name ) {  return name  }\n" * 60
    (static / "app.js").write_text(source)
    (static / "min" / "app.js").write_text("function hello(n){return n}" * 60)
    (static / "old.js").write_text(source)
    (static / "min" / "old.js").write_text("made from an earlier old.js" * 60)
    (static / "tiny.js").write_text("1")
    (static / "min" / "manifest.json").write_text(json.dumps({"app.js": hashlib.sha256(source.encode()).hexdigest(), "old.js": "0" * 64}))
    files = PackedStaticFiles(directory=static, kept_in=tmp_path / "kept")
    app = FastAPI()
    app.mount("/static", files)
    return static, files, TestClient(app)


def test_the_minified_copy_is_sent_compressed_once(site):
    static, files, client = site
    before = client.get("/static/app.js")
    assert before.text == (static / "app.js").read_text()                    # not packed yet: as it is
    files.pack()
    for accepts, encoding in (("br, gzip", "br"), ("gzip, deflate", "gzip"), ("br;q=0, gzip", "gzip")):
        got = client.get("/static/app.js?v=1", headers={"Accept-Encoding": accepts})
        assert got.headers["content-encoding"] == encoding and got.headers["vary"] == "Accept-Encoding"
        assert "javascript" in got.headers["content-type"]
    assert gzip.decompress(files.packed["app.js"].bodies["gzip"]).decode() == (static / "min" / "app.js").read_text()
    assert client.get("/static/app.js", headers={"Accept-Encoding": "identity"}).text == (static / "app.js").read_text()
    again = client.get("/static/app.js", headers={"Accept-Encoding": "gzip", "If-None-Match": got.headers["etag"]})
    assert again.status_code == 304 and not again.content
    assert client.get("/static/tiny.js").text == "1"
    assert client.get("/static/none.js").status_code == 404
    assert client.get("/static/../kept/x.br").status_code == 404


def test_a_file_changed_since_it_was_built_or_packed_is_sent_as_it_is(site):
    static, files, client = site
    files.pack()
    assert client.get("/static/old.js").text == (static / "old.js").read_text()      # built from another version: never sent
    (static / "app.js").write_text("changed" * 300)
    assert client.get("/static/app.js").text == "changed" * 300


def test_brotli_copies_are_kept_between_restarts_and_old_ones_dropped(site, tmp_path, monkeypatch):
    brotli = pytest.importorskip("brotli")
    static, files, _client = site
    files.pack()
    kept = set(p.name for p in (tmp_path / "kept").iterdir())
    assert kept
    monkeypatch.setattr(brotli, "compress", lambda *a, **k: pytest.fail("compressed again"))
    again = PackedStaticFiles(directory=static, kept_in=tmp_path / "kept")
    again.pack()
    assert again.packed["app.js"].bodies == files.packed["app.js"].bodies
    monkeypatch.undo()
    (static / "app.js").write_text("changed" * 300)
    again.pack()
    assert "app.js" in again.packed and set(p.name for p in (tmp_path / "kept").iterdir()) != kept

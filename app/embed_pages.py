"""A live departures board other websites can put on their pages.

Local news sites, community groups, offices and pubs near a station add
``/embed/station/<slug>`` in an iframe. The board is self-contained (inline
CSS, no script: it reloads itself every minute) and the only page on the site
that may be framed.

The code people copy also has a plain link to the station page *outside* the
iframe: a link inside a frame counts for the framed page, not for the site
showing it, so that outside link is the one that helps the station page in
search. It is ordinary, followed and visible, with honest anchor text.
"""
from __future__ import annotations

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .seo_pages import _clock, _status, tidy_name

LONDON = ZoneInfo("Europe/London")
DEFAULT_ROWS, MIN_ROWS, MAX_ROWS = 6, 3, 10
THEMES = ("light", "dark", "auto")
REFRESH_SECONDS = 60


def embed_path(station: dict) -> str:
    return "/embed" + station["path"]


def clamp_rows(value) -> int:
    try:
        return max(MIN_ROWS, min(MAX_ROWS, int(value)))
    except (TypeError, ValueError):
        return DEFAULT_ROWS


def clean_theme(value) -> str:
    value = str(value or "").strip().lower()
    return value if value in THEMES else "light"


def snippet(origin: str, station: dict, rows: int = DEFAULT_ROWS, theme: str = "light") -> str:
    """The code to copy: the board, then a plain link to the station page."""
    name = station["name"]
    query = "&".join(part for part in (f"rows={rows}" if rows != DEFAULT_ROWS else "",
                                       f"theme={theme}" if theme != "light" else "") if part)
    src = origin + embed_path(station) + (f"?{query}" if query else "")
    height = 96 + rows * 44
    return (f'<iframe src="{escape(src, quote=True)}" title="{escape(name, quote=True)} live train departures" '
            f'width="100%" height="{height}" style="border:0;max-width:520px" loading="lazy"></iframe>\n'
            f'<p style="margin:4px 0;font:13px/1.4 sans-serif"><a href="{escape(origin + station["path"], quote=True)}">'
            f'{escape(name)} live train times</a> from Activity Radar</p>')


_CSS = """
:root{--bg:#fff;--fg:#14171f;--muted:#5b6474;--line:#e6e8ee;--good:#137a3f;--late:#a35a00;--bad:#b3261e;--accent:#1652f0}
.dark{--bg:#12151c;--fg:#eef1f6;--muted:#9aa3b2;--line:#262b36;--good:#4cc47e;--late:#f0a541;--bad:#ff6b5f;--accent:#7ea2ff}
@media (prefers-color-scheme:dark){.auto{--bg:#12151c;--fg:#eef1f6;--muted:#9aa3b2;--line:#262b36;--good:#4cc47e;--late:#f0a541;--bad:#ff6b5f;--accent:#7ea2ff}}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.35 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{padding:12px 14px}header{display:flex;align-items:baseline;justify-content:space-between;gap:8px;margin-bottom:6px}
h1{font-size:16px;margin:0;font-weight:650}.now{color:var(--muted);font-size:12px;white-space:nowrap}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--good);margin-right:5px;vertical-align:1px}
table{width:100%;border-collapse:collapse}td{padding:7px 4px;border-top:1px solid var(--line);vertical-align:top}
td.t{font-variant-numeric:tabular-nums;font-weight:600;width:3.2em}td.p{color:var(--muted);text-align:center;width:2.6em}
td.s{text-align:right;white-space:nowrap;font-size:13px}.good{color:var(--good)}.late{color:var(--late)}.bad{color:var(--bad);font-weight:600}
small{display:block;color:var(--muted);font-size:11.5px}.none{color:var(--muted);padding:10px 0;border-top:1px solid var(--line)}
footer{margin-top:6px;font-size:12px;color:var(--muted);display:flex;justify-content:space-between;gap:8px}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
"""


def embed_board(origin: str, station: dict, board: dict | None, *, rows: int = DEFAULT_ROWS, theme: str = "light",
                now: datetime | None = None) -> str:
    name, crs = station["name"], station["crs"]
    now = now or datetime.now(LONDON)
    departures = [row for row in (board or {}).get("departures") or [] if int(row.get("minutes") or 0) >= -1][:rows]
    lines = []
    for row in departures:
        status, tone = _status(row)
        platform = row.get("platform") or ""
        lines.append(
            f'<tr><td class="t">{escape(_clock(row.get("scheduled")))}</td>'
            f'<td>{escape(tidy_name(row.get("destination") or ""))}<small>{escape(row.get("operator_name") or "")}</small></td>'
            f'<td class="p">{f"<small>Plat</small>{escape(str(platform))}" if platform else ""}</td><td class="s {tone}">{escape(status)}</td></tr>')
    if lines:
        content = f"<table>{''.join(lines)}</table>"
    elif board is None:
        content = '<p class="none">Departures are loading. This board refreshes every minute.</p>'
    else:
        content = f'<p class="none">No departures from {escape(name)} in the next few hours.</p>'
    page = origin + station["path"]
    return f"""<!doctype html><html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH_SECONDS}">
<meta name="robots" content="noindex">
<link rel="canonical" href="{escape(page, quote=True)}">
<title>{escape(name)} live departures</title><style>{_CSS}</style></head>
<body class="{escape(theme)}"><div class="wrap">
<header><h1>{escape(name)} departures</h1><span class="now"><span class="dot"></span>Live · {escape(now.strftime('%H:%M'))}</span></header>
{content}
<footer><a href="{escape(page, quote=True)}" target="_blank" rel="noopener">All {escape(name)} ({escape(crs)}) trains</a>
<a href="{escape(origin, quote=True)}/" target="_blank" rel="noopener">Activity Radar</a></footer>
</div></body></html>"""


def embed_section(origin: str, station: dict) -> str:
    """On the station page: how to put this board on your own site."""
    name = station["name"]
    code = snippet(origin, station)
    return (f'<section class="embed-offer"><h2>Put live {escape(name)} departures on your website</h2>'
            f'<p>Free for local news sites, community groups, businesses and anyone near {escape(name)}. '
            f'The board updates itself every minute. Copy this code into your page:</p>'
            f'<textarea readonly rows="5" style="width:100%;font:12px/1.4 ui-monospace,monospace" '
            f'aria-label="Embed code for the {escape(name, quote=True)} departures board">{escape(code)}</textarea>'
            f'<p><a href="{escape(embed_path(station))}">Preview the board</a> · '
            f'<a href="/widgets">Sizes, dark mode and more</a></p></section>')


def widgets_page_body(origin: str, example: dict | None) -> str:
    sample = snippet(origin, example) if example else ""
    preview = (f'<iframe src="{escape(origin + embed_path(example), quote=True)}" title="Example live departures board" '
               f'width="100%" height="{96 + DEFAULT_ROWS * 44}" style="border:0;max-width:520px" loading="lazy"></iframe>'
               if example else "")
    return f"""<p class="eyebrow">Free for your website</p>
<h1>Live train departures for your website</h1>
<p class="lede">Put a live departures board for any station in Great Britain on your website, free. It shows the next trains,
platforms, delays and cancellations, and updates itself every minute.</p>
{preview}
<h2>How to add it</h2>
<ol><li>Find your station in the <a href="/stations">station list</a>.</li>
<li>On the station page, copy the code under <strong>Put live departures on your website</strong>.</li>
<li>Paste it into your page as HTML (in WordPress, use a <em>Custom HTML</em> block).</li></ol>
{f'<p>The code looks like this:</p><textarea readonly rows="5" style="width:100%;font:12px/1.4 ui-monospace,monospace" aria-label="Example embed code">{escape(sample)}</textarea>' if sample else ''}
<h2>Options</h2>
<ul><li><strong>Number of trains:</strong> add <code>rows=3</code> up to <code>rows=10</code> to the address (6 by default).</li>
<li><strong>Dark mode:</strong> add <code>theme=dark</code>, or <code>theme=auto</code> to follow your visitor's setting.</li>
<li>Both together: <code>?rows=8&amp;theme=auto</code>. Make the frame's height about 96 pixels plus 44 per train.</li></ul>
<h2>Good to know</h2>
<ul><li>Times come from the published Network Rail timetable with live running where the train is matched.</li>
<li>No cookies, no tracking and no adverts inside the board.</li>
<li>Please keep the link under the board: it is how people find the full live map.</li></ul>"""

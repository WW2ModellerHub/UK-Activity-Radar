"""High-intent acquisition pages for the public Activity Radar site."""
from __future__ import annotations

from html import escape

from .seo_pages import _breadcrumbs, _shell

_PAGES = {
    "/live-trains/birmingham-new-street": {"title": "Live trains at Birmingham New Street | UK Activity Radar", "description": "See live trains at Birmingham New Street: departures, delays, operators and trains moving through the station right now.", "heading": "Live trains at Birmingham New Street", "intro": "Watch trains moving through Birmingham New Street, with live positions, lateness, cancellations and the next departures.", "bullets": ["Live departures and delays", "CrossCountry, Avanti West Coast, West Midlands Railway and more", "Open any train to see its route, formation and facilities when published"], "map": "/?utm_source=seo&utm_medium=organic&utm_campaign=birmingham-new-street-trains"},
    "/planes-over/birmingham": {"title": "Planes over Birmingham right now | UK Activity Radar", "description": "See aircraft flying over Birmingham right now, including altitude, speed, route and aircraft type on a live map.", "heading": "Planes over Birmingham right now", "intro": "Find aircraft above Birmingham and the West Midlands on a live map, including commercial, military, rescue and notable aircraft.", "bullets": ["Live aircraft positions around Birmingham", "Altitude, speed, route and aircraft type", "Tap an aircraft for its live story and shareable map link"], "map": "/?lat=52.48&lon=-1.90&zoom=9&utm_source=seo&utm_medium=organic&utm_campaign=planes-over-birmingham"},
    "/live-buses/leicester": {"title": "Live buses in Leicester | UK Activity Radar", "description": "See live buses in Leicester, bus routes, stops and next departures on one map, with service updates when available.", "heading": "Live buses in Leicester", "intro": "Check buses moving around Leicester, find nearby stops and open a route for its timetable, next departures and live vehicles.", "bullets": ["Live bus positions where the operator feed is available", "Routes, stops and next departures", "Service and cancellation information when published"], "map": "/?lat=52.6369&lon=-1.1398&zoom=11&utm_source=seo&utm_medium=organic&utm_campaign=leicester-buses"},
    "/uk-train-cancellations": {"title": "UK train cancellations and delays today | UK Activity Radar", "description": "Check UK train cancellations, delays, platform changes and disruption on a live map, with station departures and route details.", "heading": "UK train cancellations and delays today", "intro": "See reported UK rail disruption alongside live trains and station boards, so you can check what is happening before you travel.", "bullets": ["Cancelled and late services shown on the map", "Station boards and line status", "Open a train for its route, calling points and published notices"], "map": "/?utm_source=seo&utm_medium=organic&utm_campaign=train-cancellations"},
}

def marketing_paths() -> tuple[str, ...]:
    return tuple(_PAGES)

def marketing_page(origin: str, path: str) -> str:
    page = _PAGES["/" + str(path or "").strip("/")]
    canonical = origin.rstrip("/") + "/" + str(path or "").strip("/")
    bullets = "".join(f"<li>{escape(item)}</li>" for item in page["bullets"])
    body = f'''<article class="guide marketing-landing"><p class="eyebrow">UK Activity Radar</p><h1>{escape(page["heading"])}</h1><p class="lead">{escape(page["intro"])}</p><p><a class="cta" href="{escape(page["map"])}">Open the live map</a></p><h2>What you can check</h2><ul class="feature-list">{bullets}</ul><p class="source">Activity is shown from live transport and aircraft feeds where available. Always check the operator before travelling.</p><p><a href="/">Explore the whole UK map</a> · <a href="/guides">How live tracking works</a></p></article>'''
    return _shell(title=page["title"], description=page["description"], canonical=canonical, body=body, json_ld={"@context": "https://schema.org", "@graph": [{"@type": "WebPage", "name": page["title"], "url": canonical, "description": page["description"]}, _breadcrumbs(origin.rstrip("/"), canonical, [("Home", "/"), (page["heading"], "/" + str(path or "").strip("/"))])]})

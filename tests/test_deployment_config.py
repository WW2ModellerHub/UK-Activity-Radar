from pathlib import Path

from app.product import ProductAnalytics
from app.config import Settings, _commercial_source


ROOT = Path(__file__).resolve().parents[1]


def test_render_blueprint_uses_single_worker_port_health_and_persistent_data():
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")

    assert "plan: 1c-2g" in blueprint
    assert "numInstances: 1" in blueprint
    assert "--host 0.0.0.0" in blueprint
    assert "--port $PORT" in blueprint
    assert "--workers 1" in blueprint
    # The health check needs no worker thread, so a busy moment is not
    # mistaken for a dead server.
    assert "healthCheckPath: /api/health/runtime" in blueprint
    assert "mountPath: /opt/render/project/src/data" in blueprint
    assert "sizeGB: 30" in blueprint            # as in the dashboard: a smaller figure fails every sync
    assert 'key: RADAR_DATA_DIR\n        value: "/opt/render/project/src/data"' in blueprint
    assert "python -m compileall -q app" in blueprint
    # Longer than Render's proxy keeps idle connections, or it reuses one the
    # app has just closed and the visitor gets an instant 502.
    assert "--timeout-keep-alive 120" in blueprint
    assert 'key: PUBLIC_DEPLOYMENT\n        value: "true"' in blueprint
    assert 'key: COMMERCIAL_MODE\n        value: "true"' in blueprint


def test_render_blueprint_prompts_for_secrets_instead_of_storing_values():
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")
    secret_names = {
        "NETWORK_RAIL_USERNAME",
        "NETWORK_RAIL_PASSWORD",
        "BODS_API_KEY",
        "FLYITALYADSB_API_KEY",
        "ADSB_LOL_API_KEY",
        "NATIONAL_HIGHWAYS_API_KEY",
        "MAPBOX_PUBLIC_TOKEN",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "STRIPE_PLUS_PRICE_ID",
        "BILLING_TOKEN_PEPPER",
        "SELLER_LEGAL_NAME",
        "SUPPORT_EMAIL",
    }

    for name in secret_names:
        assert f"- key: {name}\n        sync: false" in blueprint


def test_render_blueprint_arms_radar_plus_with_public_price():
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")

    assert 'key: BILLING_ENABLED\n        value: "true"' in blueprint
    assert 'key: PUBLIC_BASE_URL\n        value: "https://activityradar.uk"' in blueprint
    assert 'domains:\n      - activityradar.uk' in blueprint
    assert 'key: RADAR_PLUS_PRICE_DISPLAY\n        value: "£3.99/month"' in blueprint


def test_render_commercial_profile_disables_unlicensed_or_unclear_sources():
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")
    disabled = {
        "AISSTREAM_ENABLED", "RNLI_ENABLED", "LONDON_FIRE_ENABLED",
        "MET_OFFICE_ENABLED", "NOMINATIM_ENABLED", "COVERAGE_ENABLED",
        "BGS_EARTHQUAKES_ENABLED", "WAVENET_ENABLED", "UK_AIR_ENABLED", "TFL_LIVE_ENABLED",
        "GBFS_ENABLED", "ISS_ENABLED", "POWER_OUTAGES_ENABLED",
        "GRITTER_ENABLED",
    }
    for name in disabled:
        assert f'- key: {name}\n        value: "false"' in blueprint


def test_commercial_source_guard_cannot_be_bypassed_by_an_enabled_feed_flag(monkeypatch):
    monkeypatch.setenv("COMMERCIAL_MODE", "true")
    monkeypatch.setenv("BGS_EARTHQUAKES_ENABLED", "true")
    assert _commercial_source("BGS_EARTHQUAKES_ENABLED") is False


def test_render_python_version_matches_ci_major_minor():
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.13"


def test_disabled_product_analytics_is_a_no_write_noop(tmp_path: Path):
    database = tmp_path / "nested" / "product.sqlite"
    store = ProductAnalytics(database, enabled=False)

    assert store.record("browser-session", "app_open", "web") is True
    assert store.record("browser-session", "unsupported_event", "web") is False
    assert store.summary() == {
        "enabled": False,
        "anonymous_sessions": 0,
        "events": {},
        "pricing_interest": {},
        "note": "Anonymous product analytics are disabled for this deployment.",
    }
    assert not database.exists()
    assert not database.parent.exists()


def test_product_analytics_is_opt_in_by_default(monkeypatch):
    monkeypatch.delenv("PRODUCT_ANALYTICS_ENABLED", raising=False)
    assert Settings().product_analytics_enabled is False


def test_google_analytics_is_consent_gated_and_opt_in_by_default(monkeypatch):
    monkeypatch.delenv("GA4_ENABLED", raising=False)
    assert Settings().ga4_enabled is False
    source = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "loadGoogleAnalytics" in source
    assert "analyticsChoice()==='granted'" in source
    assert "googletagmanager.com/gtag/js" in source


def test_render_enables_consent_gated_google_analytics():
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")

    assert 'key: GA4_ENABLED\n        value: "true"' in blueprint
    assert 'key: GTM_CONTAINER_ID\n        value: "GTM-WNFTM4MK"' in blueprint


def test_public_deployment_mode_is_opt_in_for_local_installs(monkeypatch):
    monkeypatch.delenv("PUBLIC_DEPLOYMENT", raising=False)
    assert Settings().public_deployment is False


def test_basic_train_route_details_are_not_hidden_behind_subscription():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    activity_route = source[source.index("def activity_rail("):source.index("def rail_schedule(")]
    schedule_route = source[source.index("def rail_schedule("):source.index("def locate_rail_service(")]
    assert '_require_plus(request, "advanced_transport")' not in activity_route
    assert '_require_plus(request, "advanced_transport")' not in schedule_route
    locate_route = source[source.index("def locate_rail_service("):source.index("def activity_bus(")]
    assert '_require_plus(request, "advanced_transport")' not in locate_route
    bus_route = source[source.index("def activity_bus("):source.index("def activity_detail(")]
    assert '_require_plus(request, "advanced_transport")' not in bus_route


def test_paid_launch_requires_public_seller_name_and_support_email():
    assert Settings(seller_legal_name="", support_email="").seller_details_ready is False
    assert Settings(seller_legal_name="Example Operator", support_email="not-an-email").seller_details_ready is False
    assert Settings(seller_legal_name="Example Operator", support_email="support@example.com").seller_details_ready is True


def test_main_uses_configurable_persistent_data_directory():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert 'os.getenv("RADAR_DATA_DIR"' in source
    assert "GZipMiddleware" in source
    assert 'response.headers.setdefault("Cache-Control", "private, no-store")' in source
    assert '"Content-Security-Policy"' in source
    assert '"Cross-Origin-Opener-Policy", "same-origin"' in source


def test_public_readiness_has_no_credential_rotation_warning_or_blocker():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "credential_rotation" not in source
    launch_checks = source[source.index("launch_checks = {"):source.index("launch_blockers =")]
    assert "credential_rotation" not in launch_checks
    assert "tomtom" not in launch_checks.casefold()


def test_commercial_public_pages_and_footer_are_present():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    index = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    terms = (ROOT / "app" / "legal" / "terms.html").read_text(encoding="utf-8")
    privacy = (ROOT / "app" / "legal" / "privacy.html").read_text(encoding="utf-8")

    assert '@app.get("/terms"' in main
    assert '@app.get("/privacy"' in main
    assert 'page.replace("{{SELLER_LEGAL_NAME}}"' in main
    assert 'href="/terms"' in index
    assert 'href="/privacy"' in index
    assert 'href="/data-licences"' in index
    assert 'issues/new?template=bug_report.yml' in index
    assert 'Report a bug' in index
    assert (ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml").exists()
    assert "not an official transport, navigation, emergency or safety service" in terms
    assert "£3.99 per month" in terms
    assert "{{SELLER_LEGAL_NAME}}" in terms
    assert "Radar+ subscriptions and Stripe" in privacy
    assert "Full card numbers" in privacy
    assert "UK Activity Radar v1.5.0" in privacy


def test_hosted_smoke_monitor_is_opt_in_and_uses_real_https_site():
    workflow = (ROOT / ".github" / "workflows" / "hosted-smoke.yml").read_text(encoding="utf-8")
    config = (ROOT / "playwright.hosted.config.js").read_text(encoding="utf-8")
    spec = (ROOT / "e2e" / "hosted-smoke.spec.js").read_text(encoding="utf-8")

    assert "vars.RADAR_BASE_URL != ''" in workflow
    assert "npm run test:hosted" in workflow
    assert "RADAR_BASE_URL must be the deployed HTTPS origin" in config
    assert "readiness.launch.ready" in spec
    assert "health.storage_healthy" in spec


def test_public_profile_hides_bulk_and_diagnostic_routes():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "def _require_local_debug_route()" in source
    for function in ("diagnostics", "vehicles", "events", "activities", "unmapped"):
        marker = f"def {function}("
        start = source.index(marker)
        assert "_require_local_debug_route()" in source[start:start + 260]


def test_long_lived_service_rechecks_schedule_and_reference_data():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "async def _schedule_sync_loop()" in source
    # The timetable every 6 hours; the day indexes (station calls, engineering works) every ten minutes.
    assert "for _ in range(36):" in source and "await asyncio.sleep(600)" in source
    assert "await asyncio.to_thread(_keep_day_indexes)" in source
    assert "asyncio.create_task(_schedule_sync_loop())" in source
    assert "async def _reference_sync_loop()" in source
    assert "await asyncio.sleep(24 * 3600)" in source
    assert "asyncio.create_task(_reference_sync_loop())" in source


def test_versioned_shell_assets_do_not_leave_mobile_clients_on_stale_css():
    index = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    worker = (ROOT / "app" / "static" / "service-worker.js").read_text(encoding="utf-8")
    assert "/static/app.css?v=16815" in index
    assert "/static/map-markers.css?v=16822" in index
    assert "/static/app.js?v=16822" in index
    assert "/static/motion-engine.js?v=16822" in index
    # The renderer loads through a file, not an inline script (blocked by CSP).
    assert "/static/renderer-loader.js?v=16822" in index
    loader = (ROOT / "app" / "static" / "renderer-loader.js").read_text(encoding="utf-8")
    assert "/static/live-object-renderer.js?v=16822" in loader
    # The v1.5 stylesheets were replaced by the flat redesign.
    for retired in ("styles.css", "refinements.css", "movement-history.css"):
        assert f"/static/{retired}" not in index
        assert f"/static/{retired}" not in worker
        assert not (ROOT / "app" / "static" / retired).exists()
    assert "NETWORK_FIRST_ASSETS" not in worker
    assert "/static/app.css?v=16815" in worker
    assert "/static/map-markers.css?v=16822" in worker
    assert "/static/app.js?v=16822" in worker
    assert "/static/motion-engine.js?v=16822" in worker
    assert "/static/live-object-renderer.js?v=16822" in worker
    assert "uk-activity-radar-shell-v1.5.0-r289" in worker


def test_sparse_reporting_interval_does_not_grey_live_trains():
    app = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")

    assert app.count("staleTrain=a.type==='train'&&a.restored_snapshot===true") == 2
    assert "restored_snapshot===true||ageMinutes" not in app
    assert "background:#53606b" not in app
    assert "marker-stale" not in app


def test_paid_transport_detail_is_labelled_as_radar_plus():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")

    assert "response.status===402" in app_js
    assert "Available with Radar+" in app_js


def test_map_provider_configuration_cannot_pin_the_old_fallback_in_cache():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    map_route = main[main.index("def _map_browser_config("):main.index("def map_config(")]
    index = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")

    assert "fetch('/api/map/config',{cache:'no-store'" in app_js
    assert "document.body?.dataset?.mapConfig" in app_js
    assert 'data-map-config="{{MAP_BROWSER_CONFIG}}"' in index
    assert 'page.replace(\n        "{{MAP_BROWSER_CONFIG}}"' in main
    assert "if(!configAvailable)" in app_js
    assert "window.setTimeout(configureBaseMap,retryDelay)" in app_js
    assert "mapNode.dataset.mapProvider='loading'" in app_js
    assert '"Cache-Control": "no-store"' in main[main.index("def map_config("):main.index("def map_config(") + 600]
    assert '"base_map_provider": "Mapbox" if settings.mapbox_public_token' in main
    # A pale base map (Mapbox Light), the same with or without trains; only
    # buses get Mapbox Streets (road names), under the same commercial licence.
    assert "mapbox/light-v11" in map_route
    assert map_route.count("streets-v12") == 1 and '"bus_tile_url": (' in map_route
    assert '"rail_tile_url": None' in map_route


def test_aircraft_provider_keys_remain_server_side_and_attribution_is_visible():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    licences = (ROOT / "app" / "static" / "data-licences.html").read_text(encoding="utf-8")

    assert "FLYITALYADSB_API_KEY" not in app_js
    assert '"aircraft_attribution"' in main
    assert "config.aircraft_attribution" in app_js
    assert "FlyItalyADSB" in licences
    assert "CC BY-SA 4.0" in licences


def test_no_live_traffic_speeds_are_offered_and_tomtom_is_gone():
    """TomTom's free terms are for evaluation only; there is no open source
    of live speeds, so the layer is not offered."""
    index = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    licences = (ROOT / "app" / "static" / "data-licences.html").read_text(encoding="utf-8")

    assert "<strong>Live traffic</strong>" not in index and 'id="traffic-quick"' not in index
    assert "tomtom" not in index.casefold() and "tomtom" not in licences.casefold()


def test_map_has_a_max_zoom_before_marker_clusters_are_attached():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")

    map_setup = app_js[:app_js.index("const markerGroup")]
    assert "maxZoom: 20" in map_setup


def test_aircraft_are_never_grouped_behind_a_number():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")

    assert "const aerialMarkerGroup = L.layerGroup();" in app_js
    assert "className:'aerial-cluster'" not in app_js
    assert "Last confirmed railway report" not in app_js
    assert "How the movement works" not in app_js


def test_non_rail_stream_deltas_use_the_incremental_marker_path():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")

    assert "function renderMapDelta(changedIds)" in app_js
    assert "let visibleActivityIds = new Set()" in app_js
    assert "if(a.type==='train')return false" in app_js
    assert "renderAll(latestSources,isDelta&&!deltaHasTrain?deltaIds:null)" in app_js
    assert "const visible=[...visibleActivityIds].map(activityById).filter(Boolean)" in app_js


def test_the_app_page_has_no_inline_scripts_the_csp_would_block():
    import re
    index = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    for attrs, body in re.findall(r"<script([^>]*)>(.*?)</script>", index, flags=re.S):
        # Only data blocks (structured data) may be inline; code must be a file.
        assert 'src="' in attrs or "application/ld+json" in attrs, attrs
    assert (ROOT / "app" / "static" / "vendor" / "maplibre" / "maplibre-gl-worker.mjs").exists()


def test_text_boxes_are_large_enough_that_iphone_does_not_zoom_in():
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    rule = css[css.index("@media (pointer: coarse) {\n  input:not("):]
    assert "font-size: 16px !important" in rule.split("}")[0]


def test_a_changed_asset_always_gets_a_new_version():
    # app.css changed without its ?v= moving, so phones kept the cached copy
    # (served as immutable) and the journey search animation had no styles.
    # asset-versions.json pairs each version with the file's fingerprint:
    # change the file, and both must be updated together.
    import hashlib
    import json
    import re
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "app" / "static"
    index = (static / "index.html").read_text(encoding="utf-8")
    recorded = json.loads((static / "asset-versions.json").read_text(encoding="utf-8"))
    for name, entry in recorded.items():
        live = re.search(rf"/static/{re.escape(name)}\?v=(\d+)", index).group(1)
        # GitHub checks out LF while Windows may present the same tracked text
        # files as CRLF; hash the repository bytes consistently on both hosts.
        digest = hashlib.sha256((static / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert live == entry["version"], f"{name}: index.html says v={live}, asset-versions.json says {entry['version']}"
        assert digest == entry["sha256"], (
            f"{name} changed: give it a new ?v= in index.html and service-worker.js, then update asset-versions.json")


def test_the_blueprint_disk_is_never_smaller_than_the_live_one():
    # render.yaml said 10 GB after the disk was raised to 30 GB in the
    # dashboard: Render cannot shrink a disk, so every Blueprint sync failed.
    import re
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "render.yaml").read_text(encoding="utf-8")
    assert int(re.search(r"sizeGB:\s*(\d+)", text).group(1)) >= 30


def test_every_surface_links_to_the_x_account():
    follow = 'href="https://x.com/ActivityRadarUK"'
    for page in ("index.html", "about.html", "data-licences.html", "share.html"):
        assert follow in (ROOT / "app" / "static" / page).read_text(encoding="utf-8"), page
    index = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert index.count(follow) == 2                      # the More menu and the footer
    assert '"sameAs":["https://x.com/ActivityRadarUK"]' in index
    from app.seo_pages import _shell
    assert follow in _shell(title="t", description="d", canonical="https://x.test/a", body="")


def test_bus_stops_are_drawn_above_the_buses():
    # In a city most stops sat under buses and their route labels and could
    # not be tapped (Leeds: 7 of 55). Leaflet's vehicle markers are at 600.
    app = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "map.getPane('busStopPane').style.zIndex = '615'" in app
    assert "pane:p.place_type==='bus_stop'?'busStopPane':'placePane'" in app


def test_on_phones_the_chip_rows_sit_on_a_backdrop_not_on_the_markers():
    css = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert ".map-panel::before" in css
    assert ".map-panel:has(#sub-chips:not([hidden]))::before" in css
    block = css[css.index(".map-panel::before"):]
    assert "pointer-events: none" in block[:400] and "z-index: 790" in block[:400]


def test_no_trains_in_view_notice_is_rechecked_when_trains_arrive() -> None:
    """Hinckley: the notice stayed up over a train that loaded after the one check."""
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    render = app_js[app_js.index("function renderMap(changedIds=null)"):]
    render = render[:render.index("syncAirports();")]
    assert "syncNothingInView()" in render
    check = app_js[app_js.index("function syncNothingInView()"):]
    check = check[:check.index("if(!show)")]
    assert "activities.length>0" in check

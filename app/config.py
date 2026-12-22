from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _commercial_source(name: str, default: bool = True) -> bool:
    """Enable a source only outside the monetised/public commercial build.

    These sources either lack a published commercial redistribution grant or
    depend on a public/community endpoint that is unsuitable for a paid site.
    A future provider agreement should get a dedicated, reviewed integration
    rather than an environment-variable bypass here.
    """
    commercial = _bool("COMMERCIAL_MODE", _bool("PUBLIC_DEPLOYMENT", False))
    return (not commercial) and _bool(name, default)


def _adsb_poll_default() -> int:
    """Choose a quota-safe default for the configured aircraft provider.

    ADSB.lol's anonymous allowance is shared by every visitor behind the
    server's egress IP, so the old 12-second national poll exhausted a full
    day of requests in about 100 minutes. FlyItalyADSB's authenticated free
    plan permits 30 requests/minute and 300,000/month. One regional request
    every 15 seconds is only four/minute and refreshes all four UK regions
    once a minute; explicit nearby lookups remain independently cached.
    """
    if os.getenv("FLYITALYADSB_API_KEY", "").strip():
        return 15
    if os.getenv("ADSB_LOL_API_KEY", "").strip():
        return 180
    return 360


def _adsb_poll_seconds() -> int:
    raw = os.getenv("ADSB_SAR_POLL_SECONDS", "").strip()
    try:
        return max(10, int(raw)) if raw else _adsb_poll_default()
    except ValueError:
        return _adsb_poll_default()


@dataclass(frozen=True)
class Settings:
    # Architecture migration controls. ``all`` preserves today's single
    # process. ``ingest`` and ``web`` are activated only after the shared-state
    # bridge has completed its shadow soak and a second Render service exists.
    process_role: str = os.getenv("RADAR_PROCESS_ROLE", "all").strip().lower()
    shared_state_url: str = os.getenv("RADAR_SHARED_STATE_URL", "").strip()
    shared_state_publish_seconds: float = max(0.5, float(os.getenv("RADAR_SHARED_STATE_PUBLISH_SECONDS", "2")))
    network_rail_username: str = os.getenv("NETWORK_RAIL_USERNAME", "").strip()
    network_rail_password: str = os.getenv("NETWORK_RAIL_PASSWORD", "").strip()
    network_rail_client_id: str = os.getenv("NETWORK_RAIL_CLIENT_ID", "uk-activity-radar-dev").strip()
    network_rail_host: str = os.getenv("NETWORK_RAIL_HOST", "publicdatafeeds.networkrail.co.uk").strip()
    network_rail_port: int = int(os.getenv("NETWORK_RAIL_PORT", "61618"))

    trust_topic: str = os.getenv("NETWORK_RAIL_TRUST_TOPIC", "/topic/TRAIN_MVT_ALL_TOC").strip()
    td_topic: str = os.getenv("NETWORK_RAIL_TD_TOPIC", "/topic/TD_ALL_SIG_AREA").strip()
    vstp_topic: str = os.getenv("NETWORK_RAIL_VSTP_TOPIC", "/topic/VSTP_ALL").strip()

    # Rail Data Marketplace experience APIs. Each subscription issues its own
    # server-side x-apikey value; none of these values is ever sent to the
    # browser. The existing Network Rail live feeds remain the movement source
    # while RDM adds authoritative station, disruption and performance context.
    rdm_stations_api_key: str = os.getenv("RDM_STATIONS_API_KEY", "").strip()
    rdm_disruptions_api_key: str = os.getenv("RDM_DISRUPTIONS_API_KEY", "").strip()
    rdm_query_api_key: str = os.getenv("RDM_QUERY_API_KEY", "").strip()
    rdm_hsp_api_key: str = os.getenv("RDM_HSP_API_KEY", "").strip()
    rdm_performance_api_key: str = os.getenv("RDM_PERFORMANCE_API_KEY", "").strip()
    rdm_performance_reference_api_key: str = os.getenv("RDM_PERFORMANCE_REFERENCE_API_KEY", "").strip()
    rdm_reference_api_key: str = os.getenv("RDM_REFERENCE_API_KEY", "").strip()
    rdm_timeout_seconds: float = max(2.0, min(float(os.getenv("RDM_TIMEOUT_SECONDS", "8")), 20.0))

    network_rail_enabled_flag: bool = _bool("NETWORK_RAIL_ENABLED", True)
    td_enabled: bool = _bool("TD_ENABLED", True)
    # Rail Data Marketplace copy of TD over Kafka (Confluent Cloud); used when all are set.
    raildata_td_kafka_bootstrap: str = os.getenv("RAILDATA_TD_KAFKA_BOOTSTRAP", "pkc-z3p1v0.europe-west2.gcp.confluent.cloud:9092").strip()
    raildata_td_kafka_topic: str = os.getenv("RAILDATA_TD_KAFKA_TOPIC", "TD_ALL_SIG_AREA").strip()
    raildata_td_kafka_group: str = os.getenv("RAILDATA_TD_KAFKA_GROUP", "").strip()
    raildata_td_kafka_username: str = os.getenv("RAILDATA_TD_KAFKA_USERNAME", "").strip()
    raildata_td_kafka_password: str = os.getenv("RAILDATA_TD_KAFKA_PASSWORD", "").strip()
    # TRUST train activations, movements and cancellations over the RDM Kafka
    # product. It feeds the same position engine as Network Rail STOMP and
    # takes over only while records are arriving.
    raildata_trust_kafka_bootstrap: str = os.getenv("RAILDATA_TRUST_KAFKA_BOOTSTRAP", "pkc-z3p1v0.europe-west2.gcp.confluent.cloud:9092").strip()
    raildata_trust_kafka_topic: str = os.getenv("RAILDATA_TRUST_KAFKA_TOPIC", "TRAIN_MVT_ALL_TOC").strip()
    raildata_trust_kafka_group: str = os.getenv("RAILDATA_TRUST_KAFKA_GROUP", "").strip()
    raildata_trust_kafka_username: str = os.getenv("RAILDATA_TRUST_KAFKA_USERNAME", "").strip()
    raildata_trust_kafka_password: str = os.getenv("RAILDATA_TRUST_KAFKA_PASSWORD", "").strip()
    raildata_allocation_kafka_bootstrap: str = os.getenv("RAILDATA_ALLOCATION_KAFKA_BOOTSTRAP", "pkc-z3p1v0.europe-west2.gcp.confluent.cloud:9092").strip()
    raildata_allocation_kafka_topic: str = os.getenv("RAILDATA_ALLOCATION_KAFKA_TOPIC", "prod-1033-Passenger-Train-Allocation-and-Consist-1_0").strip()
    raildata_allocation_kafka_group: str = os.getenv("RAILDATA_ALLOCATION_KAFKA_GROUP", "").strip()
    raildata_allocation_kafka_username: str = os.getenv("RAILDATA_ALLOCATION_KAFKA_USERNAME", "").strip()
    raildata_allocation_kafka_password: str = os.getenv("RAILDATA_ALLOCATION_KAFKA_PASSWORD", "").strip()
    # Darwin real-time service forecasts from Rail Data Marketplace. These
    # credentials belong to the Darwin subscription and are deliberately not
    # shared with the separate Train Describer product.
    raildata_darwin_kafka_bootstrap: str = os.getenv("RAILDATA_DARWIN_KAFKA_BOOTSTRAP", "pkc-z3p1v0.europe-west2.gcp.confluent.cloud:9092").strip()
    raildata_darwin_kafka_topic: str = os.getenv("RAILDATA_DARWIN_KAFKA_TOPIC", "prod-1010-Darwin-Train-Information-Push-Port-IIII2_0-JSON").strip()
    raildata_darwin_kafka_group: str = os.getenv("RAILDATA_DARWIN_KAFKA_GROUP", "").strip()
    raildata_darwin_kafka_username: str = os.getenv("RAILDATA_DARWIN_KAFKA_USERNAME", "").strip()
    raildata_darwin_kafka_password: str = os.getenv("RAILDATA_DARWIN_KAFKA_PASSWORD", "").strip()
    vstp_enabled: bool = _bool("VSTP_ENABLED", True)
    demo_mode: bool = _bool("DEMO_MODE", False)
    public_deployment: bool = _bool("PUBLIC_DEPLOYMENT", False)
    commercial_mode: bool = _bool("COMMERCIAL_MODE", _bool("PUBLIC_DEPLOYMENT", False))
    public_tile_requests_per_minute: int = max(30, int(os.getenv("PUBLIC_TILE_REQUESTS_PER_MINUTE", "240")))
    public_tile_global_per_minute: int = max(60, int(os.getenv("PUBLIC_TILE_GLOBAL_PER_MINUTE", "1200")))
    public_lookup_requests_per_minute: int = max(10, int(os.getenv("PUBLIC_LOOKUP_REQUESTS_PER_MINUTE", "60")))
    public_lookup_global_per_minute: int = max(20, int(os.getenv("PUBLIC_LOOKUP_GLOBAL_PER_MINUTE", "300")))
    # The local prototype can collect coarse, pseudonymous usage events. Public
    # deployments should leave this disabled until there is an explicit consent
    # flow and a protected operator-only reporting path.
    product_analytics_enabled: bool = _bool("PRODUCT_ANALYTICS_ENABLED", False)
    # Optional public search/measurement integrations. GA4 remains fail-closed
    # and the browser does not load Google's tag until the visitor consents.
    google_site_verification: str = os.getenv("GOOGLE_SITE_VERIFICATION", "").strip()
    # Opens /stats (the cookieless visit counts). A secret: set only in the
    # host's environment. Unset, /stats does not exist.
    stats_token: str = os.getenv("STATS_TOKEN", "").strip()
    # Bus timetable builds on Render Workflows (app/remote_builds.py). All
    # three set, or the web server builds them itself as before. The task is
    # "<workflow slug>/build_bus_region"; the API key and token are secrets.
    bus_build_task: str = os.getenv("BUS_BUILD_TASK", "").strip()
    render_api_key: str = os.getenv("RENDER_API_KEY", "").strip()
    bus_build_token: str = os.getenv("BUS_BUILD_TOKEN", "").strip()
    ga4_enabled: bool = _bool("GA4_ENABLED", False)
    ga4_measurement_id: str = os.getenv("GA4_MEASUREMENT_ID", "").strip().upper()
    # Google Tag Manager instead of (or as well as) a bare GA4 id. Public, not
    # a secret; it too loads only after the visitor allows analytics, and only
    # while GA4_ENABLED is on.
    gtm_container_id: str = os.getenv("GTM_CONTAINER_ID", "").strip().upper()
    # Public Partnerize/Trainline tracking URL. The CTA is omitted unless a
    # real HTTPS affiliate link is configured, so an ordinary link is never
    # presented as commission earning.
    trainline_affiliate_url: str = os.getenv("TRAINLINE_AFFILIATE_URL", "").strip()
    national_express_affiliate_url: str = os.getenv("NATIONAL_EXPRESS_AFFILIATE_URL", "").strip()
    websocket_refresh_seconds: float = max(0.5, float(os.getenv("WEBSOCKET_REFRESH_SECONDS", "1.0")))

    # Radar+ is fail-closed. Enabling it without every required Stripe secret,
    # HTTPS origin and a strong token pepper stops startup rather than silently
    # exposing paid features or accepting an unverifiable payment.
    billing_enabled: bool = _bool("BILLING_ENABLED", False)
    public_base_url: str = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    stripe_secret_key: str = os.getenv("STRIPE_SECRET_KEY", "").strip()
    stripe_webhook_secret: str = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    stripe_plus_price_id: str = os.getenv("STRIPE_PLUS_PRICE_ID", "").strip()
    stripe_plus_yearly_price_id: str = os.getenv("STRIPE_PLUS_YEARLY_PRICE_ID", "").strip()
    # Stripe's customer-portal sign-in page (Settings > Billing > Customer
    # portal > Login link). Public; lets a subscriber cancel from any device
    # by email, even one Radar+ was never turned on.
    stripe_portal_login_url: str = os.getenv("STRIPE_PORTAL_LOGIN_URL", "").strip()
    radar_plus_trial_days: int = max(0, min(30, int(os.getenv("RADAR_PLUS_TRIAL_DAYS", "7") or 0)))
    radar_plus_yearly_price_display: str = os.getenv("RADAR_PLUS_YEARLY_PRICE_DISPLAY", "£24.99/year").strip()
    billing_token_pepper: str = os.getenv("BILLING_TOKEN_PEPPER", "").strip()
    billing_cookie_secure: bool = _bool("BILLING_COOKIE_SECURE", True)
    radar_plus_price_display: str = os.getenv("RADAR_PLUS_PRICE_DISPLAY", "£3.99/month").strip()
    # A strong, private launch-preview code can grant this browser Radar+
    # without creating a Stripe customer. It is deliberately separate from
    # billing and should be removed once launch testing is complete.
    radar_plus_preview_key: str = os.getenv("RADAR_PLUS_PREVIEW_KEY", "").strip()
    seller_legal_name: str = os.getenv("SELLER_LEGAL_NAME", "").strip()
    support_email: str = os.getenv("SUPPORT_EMAIL", "").strip()
    min_free_disk_mb: int = max(256, int(os.getenv("MIN_FREE_DISK_MB", "1024")))

    @property
    def seller_details_ready(self) -> bool:
        email = self.support_email
        return bool(
            self.seller_legal_name
            and email
            and "@" in email
            and not any(character.isspace() for character in email)
        )

    # Browser Web Push. VAPID keys are generated once for the hosted service
    # and remain server-side; only the public key is returned to browsers.
    push_alerts_enabled: bool = _bool("PUSH_ALERTS_ENABLED", False)
    vapid_public_key: str = os.getenv("VAPID_PUBLIC_KEY", "").strip()
    vapid_private_key: str = os.getenv("VAPID_PRIVATE_KEY", "").strip()
    vapid_subject: str = os.getenv("VAPID_SUBJECT", "").strip()
    push_poll_seconds: int = max(30, int(os.getenv("PUSH_POLL_SECONDS", "90")))

    @property
    def push_alerts_ready(self) -> bool:
        return (
            self.push_alerts_enabled
            and self.public_base_url.startswith("https://")
            and (self.vapid_subject.startswith("mailto:") or self.vapid_subject.startswith("https://"))
            and bool(self.vapid_public_key and self.vapid_private_key)
        )

    auto_sync_schedule: bool = _bool("AUTO_SYNC_SCHEDULE", True)
    auto_sync_reference: bool = _bool("AUTO_SYNC_REFERENCE", True)
    refresh_schedule: bool = _bool("REFRESH_SCHEDULE", False)
    refresh_reference_data: bool = _bool("REFRESH_REFERENCE_DATA", False)

    # DfT Bus Open Data Service (BODS). Public live vehicle data is free/open.
    bods_enabled: bool = _bool("BODS_ENABLED", True)
    bods_api_key: str = os.getenv("BODS_API_KEY", "").strip()
    bods_bulk_url: str = os.getenv(
        "BODS_BULK_URL", "https://data.bus-data.dft.gov.uk/avl/download/bulk_archive"
    ).strip()
    # BODS changed enough over earlier builds that old .env files can contain
    # the metadata endpoint (/api/v1/datafeed/) instead of the live GTFS-RT
    # vehicle endpoint. Normalise it here so upgrading the app repairs that
    # stale configuration automatically.
    _bods_api_url_raw: str = os.getenv(
        "BODS_API_URL", "https://data.bus-data.dft.gov.uk/api/v1/gtfsrtdatafeed/"
    ).strip()

    @property
    def bods_api_url(self) -> str:
        raw = (self._bods_api_url_raw or "").rstrip("/") + "/"
        if "/api/v1/datafeed/" in raw and "/gtfsrtdatafeed/" not in raw:
            return "https://data.bus-data.dft.gov.uk/api/v1/gtfsrtdatafeed/"
        return raw
    # BODS refuses a live request for the whole country with no filter (403,
    # "add some parameters"), so the live feeds ask for a box around Great
    # Britain: minLon,minLat,maxLon,maxLat.
    bods_bounding_box: str = os.getenv("BODS_BOUNDING_BOX", "-8.7,49.8,1.8,60.9").strip()
    bods_siri_url: str = os.getenv(
        "BODS_SIRI_URL", "https://data.bus-data.dft.gov.uk/api/v1/datafeed/"
    ).strip()
    bods_disruptions_url: str = os.getenv("BODS_DISRUPTIONS_URL", "https://data.bus-data.dft.gov.uk/api/v1/siri-sx").strip()
    bods_cancellations_url: str = os.getenv("BODS_CANCELLATIONS_URL", "https://data.bus-data.dft.gov.uk/api/v1/siri-sx/cancellations").strip()
    bods_sx_enabled: bool = _bool("BODS_SX_ENABLED", True)
    bods_sx_poll_seconds: int = max(30, int(os.getenv("BODS_SX_POLL_SECONDS", "60")))
    # BODS GTFS-RT positions are light enough to refresh every 15 seconds.
    # The collector automatically slows the much larger bulk fallback feed.
    bods_poll_seconds: int = max(10, int(os.getenv("BODS_POLL_SECONDS", "15")))
    bods_max_age_seconds: int = max(60, int(os.getenv("BODS_MAX_AGE_SECONDS", "300")))
    train_min_map_zoom: float = float(os.getenv("TRAIN_MIN_MAP_ZOOM", "7"))
    train_max_stream: int = max(100, int(os.getenv("TRAIN_MAX_STREAM", "2000")))
    bus_min_map_zoom: float = float(os.getenv("BUS_MIN_MAP_ZOOM", "7"))
    bus_max_stream: int = max(100, int(os.getenv("BUS_MAX_STREAM", "2500")))

    # OpenTripPlanner runs as a separate service with its own OSM + public
    # transport graph.  An empty URL keeps the app fully usable without OTP.
    otp_graphql_url: str = os.getenv("OTP_GRAPHQL_URL", "").strip()
    otp_timeout_seconds: float = max(2.0, min(float(os.getenv("OTP_TIMEOUT_SECONDS", "12")), 30.0))

    # National Highways Road & Lane Closures v2.0. Registration and an API
    # subscription key are free; never expose this key to browser JavaScript.
    national_highways_enabled: bool = _bool("NATIONAL_HIGHWAYS_ENABLED", True)
    national_highways_api_key: str = os.getenv("NATIONAL_HIGHWAYS_API_KEY", "").strip()
    national_highways_base_url: str = os.getenv(
        "NATIONAL_HIGHWAYS_BASE_URL", "https://api.data.nationalhighways.co.uk/roads/v2.0"
    ).rstrip("/")
    national_highways_poll_seconds: int = max(30, int(os.getenv("NATIONAL_HIGHWAYS_POLL_SECONDS", "60")))
    national_highways_include_planned: bool = _bool("NATIONAL_HIGHWAYS_INCLUDE_PLANNED", True)
    # Digital VMS is a separate subscription from Road & Lane Closures. Keep
    # the full operation URL configurable because the portal may revise it.
    national_highways_vms_enabled: bool = _bool("NATIONAL_HIGHWAYS_VMS_ENABLED", False)
    national_highways_vms_url: str = os.getenv("NATIONAL_HIGHWAYS_VMS_URL", "").strip()
    national_highways_speed_enabled: bool = _bool("NATIONAL_HIGHWAYS_SPEED_ENABLED", False)
    national_highways_speed_url: str = os.getenv("NATIONAL_HIGHWAYS_SPEED_URL", "").strip()
    national_highways_speed_poll_seconds: int = max(60, int(os.getenv("NATIONAL_HIGHWAYS_SPEED_POLL_SECONDS", "120")))
    national_highways_features_enabled: bool = _bool("NATIONAL_HIGHWAYS_FEATURES_ENABLED", False)
    national_highways_features_url: str = os.getenv("NATIONAL_HIGHWAYS_FEATURES_URL", "").strip()
    national_highways_feature_types: tuple[str, ...] = tuple(
        value.strip() for value in os.getenv("NATIONAL_HIGHWAYS_FEATURE_TYPES", "emergencyTelephone,busStop").split(",") if value.strip()
    )
    national_highways_features_poll_seconds: int = max(900, int(os.getenv("NATIONAL_HIGHWAYS_FEATURES_POLL_SECONDS", "3600")))

    # DfT Street Manager public open data is delivered to a registered HTTPS
    # callback by AWS SNS; it is not a pollable nationwide REST endpoint.
    street_manager_enabled: bool = _bool("STREET_MANAGER_ENABLED", False)
    street_manager_auto_confirm: bool = _bool("STREET_MANAGER_AUTO_CONFIRM", True)

    # Public, read-only browser token for the commercial Mapbox basemap.
    mapbox_public_token: str = os.getenv("MAPBOX_PUBLIC_TOKEN", "").strip()

    # YouTube Live, for the TV screen's viewer count and chat. A YouTube Data
    # API key (server-side only) and either the live video's id or the
    # channel's id (the live video is then looked up). Chat on screen can be
    # turned off and the viewer count kept.
    youtube_api_key: str = os.getenv("YOUTUBE_API_KEY", "").strip()
    youtube_video_id: str = os.getenv("YOUTUBE_LIVE_VIDEO_ID", "").strip()
    youtube_channel_id: str = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
    youtube_chat_on_screen: bool = _bool("YOUTUBE_CHAT_ON_SCREEN", True)
    # Other programmes live on the same channel: a stream with one of these
    # words in its title (comma-separated) is not this screen's.
    youtube_skip_titles: str = os.getenv("YOUTUBE_LIVE_SKIP_TITLES", "satellite").strip()
    # Posting in the live chat as the channel needs its OAuth sign-in (scope
    # youtube.force-ssl): a client id and secret, and a refresh token for the
    # channel's account. Off until all three are set. A post costs 50 of the
    # day's 10,000 quota units, so a few dozen a day at most.
    youtube_client_id: str = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    youtube_client_secret: str = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    youtube_refresh_token: str = os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip()
    youtube_chat_posts_per_day: int = int(os.getenv("YOUTUBE_CHAT_POSTS_PER_DAY", "24") or 24)

    # Environment Agency current flood warnings/alerts. No account or key.
    ea_floods_enabled: bool = _bool("EA_FLOODS_ENABLED", True)
    ea_floods_url: str = os.getenv(
        "EA_FLOODS_URL", "https://environment.data.gov.uk/flood-monitoring/id/floods"
    ).strip()
    ea_flood_areas_url: str = os.getenv(
        "EA_FLOOD_AREAS_URL", "https://environment.data.gov.uk/flood-monitoring/id/floodAreas"
    ).rstrip("/")
    ea_floods_poll_seconds: int = max(60, int(os.getenv("EA_FLOODS_POLL_SECONDS", "300")))


    # AISStream live maritime positions. The service is free but requires a
    # free account/API key. Keep the key server-side only.
    aisstream_enabled: bool = _commercial_source("AISSTREAM_ENABLED")
    aisstream_api_key: str = os.getenv("AISSTREAM_API_KEY", "").strip()
    aisstream_url: str = os.getenv("AISSTREAM_URL", "wss://stream.aisstream.io/v0/stream").strip()
    maritime_min_map_zoom: float = float(os.getenv("MARITIME_MIN_MAP_ZOOM", "6"))
    maritime_max_stream: int = max(100, int(os.getenv("MARITIME_MAX_STREAM", "1800")))

    @property
    def aisstream_bounding_boxes(self) -> list[list[list[float]]]:
        raw = os.getenv("AISSTREAM_BOUNDING_BOXES", "").strip()
        if raw:
            try:
                import json
                parsed = json.loads(raw)
                if isinstance(parsed, list) and parsed:
                    return parsed
            except Exception:
                pass
        # AISStream bounding boxes are [[north, west], [south, east]].
        # This covers UK/Ireland and surrounding coastal waters.
        return [[[61.5, -13.0], [48.5, 4.0]]]

    @property
    def aisstream_ready(self) -> bool:
        return self.aisstream_enabled and bool(self.aisstream_api_key)


    # Open ADS-B feeds for relevant UK SAR / air-ambulance aircraft and the
    # explicit "what is above me?" lookup. FlyItalyADSB's free key permits
    # commercial use and has enough quota for a public deployment; ADSB.lol
    # remains the ODbL fallback and can use an optional key of its own.
    adsb_sar_enabled: bool = _bool("ADSB_SAR_ENABLED", True)
    adsb_lol_base_url: str = os.getenv("ADSB_LOL_BASE_URL", "https://api.adsb.lol").rstrip("/")
    adsb_lol_api_key: str = os.getenv("ADSB_LOL_API_KEY", "").strip()
    flyitaly_adsb_base_url: str = os.getenv(
        "FLYITALYADSB_BASE_URL", "https://api.flyitalyadsb.com/v2"
    ).rstrip("/")
    flyitaly_adsb_api_key: str = os.getenv("FLYITALYADSB_API_KEY", "").strip()
    # Rail Data Marketplace: rail replacement bus stop locations (product 1018).
    raildata_replacement_api_key: str = os.getenv("RAILDATA_REPLACEMENT_API_KEY", "").strip()
    # One regional request per interval. The default adapts to provider quota;
    # operators with a contracted allowance can still override it explicitly.
    adsb_sar_poll_seconds: int = _adsb_poll_seconds()
    # Every aircraft on the map, not only military/rescue/rare ones (those still stand out).
    all_aircraft_enabled: bool = os.getenv("ALL_AIRCRAFT_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}

    @property
    def adsb_sar_points(self) -> list[tuple[float, float, int]]:
        # Overlapping circles cover the UK and nearby coastal waters.
        return [
            (50.8, -3.5, 220),
            (52.7, -1.5, 220),
            (55.0, -3.0, 230),
            (57.5, -4.5, 230),
        ]

    # Official RNLI latest-launch API. No account/key required.
    rnli_enabled: bool = _commercial_source("RNLI_ENABLED")
    rnli_launches_url: str = os.getenv("RNLI_LAUNCHES_URL", "https://services.rnli.org/api/launches").strip()
    rnli_poll_seconds: int = max(60, int(os.getenv("RNLI_POLL_SECONDS", "120")))

    # London Fire Brigade public incident pages — free, no key.
    london_fire_enabled: bool = _commercial_source("LONDON_FIRE_ENABLED")
    london_fire_url: str = os.getenv("LONDON_FIRE_URL", "https://www.london-fire.gov.uk/incidents/?initialLoad=True").strip()
    london_fire_poll_seconds: int = max(60, int(os.getenv("LONDON_FIRE_POLL_SECONDS", "180")))


    # Free public mirror of Met Office NSWWS warning polygons. No key. The
    # mirror refreshes hourly; official Met Office links remain authoritative.
    met_office_enabled: bool = _commercial_source("MET_OFFICE_ENABLED")
    # EUMETNET OPERA radar composite: CC BY 4.0, so allowed in the commercial build.
    rain_radar_enabled: bool = _bool("RAIN_RADAR_ENABLED", True)
    met_office_arcgis_item: str = os.getenv("MET_OFFICE_ARCGIS_ITEM", "23e51204bd3348f1a37b50786b8abdea").strip()
    met_office_poll_seconds: int = max(300, int(os.getenv("MET_OFFICE_POLL_SECONDS", "900")))

    # Free OpenStreetMap Nominatim fallback for one-off map searches such as
    # "M1 J20" or "A5 Hinckley". The server caches and rate-limits requests.
    nominatim_enabled: bool = _commercial_source("NOMINATIM_ENABLED")
    nominatim_url: str = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search").strip()

    # Free Wikimedia Commons image lookup used for optional detail-card photos.
    # Click-driven, openly licensed reference imagery. Exact-identity rules in
    # ``media.py`` prevent a plausible-looking image being presented as the
    # live object when the feed does not identify it precisely.
    wikimedia_enabled: bool = _bool("WIKIMEDIA_ENABLED", True)
    wikimedia_api_url: str = os.getenv("WIKIMEDIA_API_URL", "https://commons.wikimedia.org/w/api.php").strip()

    # Free related-coverage discovery. No GDELT key is required. X is linked
    # via its normal public search page rather than a paid API.
    coverage_enabled: bool = _commercial_source("COVERAGE_ENABLED")
    gdelt_url: str = os.getenv(
        "GDELT_URL", "https://api.gdeltproject.org/api/v2/doc/doc"
    ).strip()


    # --- v1.2 UK live-world layers: all free/open endpoints where practical ---
    # The public BGS feed is useful locally, but its website/feed terms do not
    # provide the same explicit commercial reuse grant as our OGL/ODbL feeds.
    # Commercial/public builds therefore fail closed unless the operator has
    # separately confirmed permission and explicitly opts it in.
    bgs_earthquakes_enabled: bool = _commercial_source("BGS_EARTHQUAKES_ENABLED")
    bgs_earthquakes_url: str = os.getenv("BGS_EARTHQUAKES_URL", "https://quakes.bgs.ac.uk/feeds/MhSeismology.xml").strip()
    bgs_earthquakes_poll_seconds: int = max(120, int(os.getenv("BGS_EARTHQUAKES_POLL_SECONDS", "300")))

    ea_levels_enabled: bool = _bool("EA_LEVELS_ENABLED", True)
    ea_stations_url: str = os.getenv("EA_STATIONS_URL", "https://environment.data.gov.uk/flood-monitoring/id/stations").strip()
    ea_readings_url: str = os.getenv("EA_READINGS_URL", "https://environment.data.gov.uk/flood-monitoring/data/readings?latest").strip()
    ea_levels_poll_seconds: int = max(300, int(os.getenv("EA_LEVELS_POLL_SECONDS", "900")))
    ea_levels_max_points: int = max(100, int(os.getenv("EA_LEVELS_MAX_POINTS", "1200")))

    wavenet_enabled: bool = _commercial_source("WAVENET_ENABLED")
    wavenet_map_url: str = os.getenv("WAVENET_MAP_URL", "https://wavenet.cefas.co.uk/map").strip()
    wavenet_poll_seconds: int = max(600, int(os.getenv("WAVENET_POLL_SECONDS", "1800")))
    wavenet_max_sites: int = max(10, int(os.getenv("WAVENET_MAX_SITES", "60")))

    carbon_intensity_enabled: bool = _bool("CARBON_INTENSITY_ENABLED", True)
    carbon_intensity_url: str = os.getenv("CARBON_INTENSITY_URL", "https://api.carbonintensity.org.uk/regional").strip()
    carbon_intensity_poll_seconds: int = max(300, int(os.getenv("CARBON_INTENSITY_POLL_SECONDS", "1800")))

    uk_air_enabled: bool = _commercial_source("UK_AIR_ENABLED")
    uk_air_base_url: str = os.getenv("UK_AIR_BASE_URL", "https://uk-air.defra.gov.uk/latest/measurement-summary-map").strip()
    uk_air_poll_seconds: int = max(900, int(os.getenv("UK_AIR_POLL_SECONDS", "3600")))

    tfl_live_enabled: bool = _commercial_source("TFL_LIVE_ENABLED")
    tfl_api_base: str = os.getenv("TFL_API_BASE", "https://api.tfl.gov.uk").rstrip("/")
    tfl_app_key: str = os.getenv("TFL_APP_KEY", "").strip()
    tfl_poll_seconds: int = max(60, int(os.getenv("TFL_POLL_SECONDS", "120")))

    gbfs_enabled: bool = _commercial_source("GBFS_ENABLED")
    gbfs_systems_url: str = os.getenv("GBFS_SYSTEMS_URL", "https://raw.githubusercontent.com/MobilityData/gbfs/master/systems.csv").strip()
    gbfs_poll_seconds: int = max(120, int(os.getenv("GBFS_POLL_SECONDS", "300")))
    gbfs_max_systems: int = max(1, int(os.getenv("GBFS_MAX_SYSTEMS", "12")))
    gbfs_max_points: int = max(100, int(os.getenv("GBFS_MAX_POINTS", "1500")))

    space_weather_enabled: bool = _bool("SPACE_WEATHER_ENABLED", True)
    noaa_kp_url: str = os.getenv("NOAA_KP_URL", "https://services.swpc.noaa.gov/json/planetary_k_index_1m.json").strip()
    noaa_aurora_url: str = os.getenv("NOAA_AURORA_URL", "https://services.swpc.noaa.gov/json/ovation_aurora_latest.json").strip()
    space_weather_poll_seconds: int = max(120, int(os.getenv("SPACE_WEATHER_POLL_SECONDS", "300")))

    iss_enabled: bool = _commercial_source("ISS_ENABLED")
    iss_tle_url: str = os.getenv("ISS_TLE_URL", "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE").strip()
    iss_poll_seconds: int = max(10, int(os.getenv("ISS_POLL_SECONDS", "20")))
    iss_tle_refresh_seconds: int = max(1800, int(os.getenv("ISS_TLE_REFRESH_SECONDS", "21600")))

    power_outages_enabled: bool = _commercial_source("POWER_OUTAGES_ENABLED")
    nged_powercuts_url: str = os.getenv("NGED_POWERCUTS_URL", "https://connecteddata.nationalgrid.co.uk/dataset/d6672e1e-c684-4cea-bb78-c7e5248b62a2/resource/a1365982-4e05-463c-8304-8323a2ba0ccd/download/live_detailed_power_cuts.csv").strip()
    ssen_outage_metadata_url: str = os.getenv("SSEN_OUTAGE_METADATA_URL", "https://ckan-prod.sse.datopian.com/dataset/real_time_outage.jsonld").strip()
    power_outages_poll_seconds: int = max(300, int(os.getenv("POWER_OUTAGES_POLL_SECONDS", "900")))

    gritter_enabled: bool = _commercial_source("GRITTER_ENABLED")
    gritter_arcgis_item: str = os.getenv("GRITTER_ARCGIS_ITEM", "a256a6b57fa440daa50fc2974d80f219").strip()
    gritter_poll_seconds: int = max(60, int(os.getenv("GRITTER_POLL_SECONDS", "120")))

    interesting_aircraft_enabled: bool = _bool("INTERESTING_AIRCRAFT_ENABLED", True)

    # Optional free/registration-only official traffic feeds. Configure these when approved URLs are supplied.
    traffic_scotland_datex_url: str = os.getenv("TRAFFIC_SCOTLAND_DATEX_URL", "").strip()
    traffic_wales_datex_url: str = os.getenv("TRAFFIC_WALES_DATEX_URL", "").strip()
    ntis_datex_url: str = os.getenv("NTIS_DATEX_URL", "").strip()

    @property
    def credentials_present(self) -> bool:
        return bool(self.network_rail_username and self.network_rail_password)

    @property
    def raildata_td_kafka_ready(self) -> bool:
        return bool(self.raildata_td_kafka_bootstrap and self.raildata_td_kafka_topic and self.raildata_td_kafka_group
                    and self.raildata_td_kafka_username and self.raildata_td_kafka_password)

    @property
    def raildata_trust_kafka_ready(self) -> bool:
        return bool(
            self.raildata_trust_kafka_bootstrap and self.raildata_trust_kafka_topic
            and self.raildata_trust_kafka_group and self.raildata_trust_kafka_username
            and self.raildata_trust_kafka_password
        )

    @property
    def raildata_allocation_kafka_ready(self) -> bool:
        return bool(
            self.raildata_allocation_kafka_bootstrap and self.raildata_allocation_kafka_topic
            and self.raildata_allocation_kafka_group and self.raildata_allocation_kafka_username
            and self.raildata_allocation_kafka_password
        )

    @property
    def raildata_darwin_kafka_ready(self) -> bool:
        return bool(
            self.raildata_darwin_kafka_bootstrap and self.raildata_darwin_kafka_topic
            and self.raildata_darwin_kafka_group and self.raildata_darwin_kafka_username
            and self.raildata_darwin_kafka_password
        )

    @property
    def network_rail_enabled(self) -> bool:
        return self.network_rail_enabled_flag and self.credentials_present

    @property
    def national_highways_ready(self) -> bool:
        return self.national_highways_enabled and bool(self.national_highways_api_key)


settings = Settings()

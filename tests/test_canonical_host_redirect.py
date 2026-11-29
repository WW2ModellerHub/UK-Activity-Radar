from fastapi.testclient import TestClient

from app import main


def test_render_hostname_redirects_to_public_site_with_path_and_query():
    client = TestClient(main.app, base_url="https://uk-activity-radar.onrender.com")
    response = client.get("/station/rugby-rug?view=departures&from=map", follow_redirects=False)

    assert response.status_code == 308
    assert response.headers["location"] == (
        "https://activityradar.uk/station/rugby-rug?view=departures&from=map"
    )


def test_custom_domain_is_not_redirected():
    client = TestClient(main.app, base_url="https://activityradar.uk")
    response = client.get("/robots.txt", follow_redirects=False)

    assert response.status_code == 200
    assert "location" not in response.headers


def test_render_health_probe_stays_on_the_service():
    client = TestClient(main.app, base_url="https://uk-activity-radar.onrender.com")
    response = client.get("/api/health/runtime", follow_redirects=False)

    assert response.status_code == 200
    assert "location" not in response.headers

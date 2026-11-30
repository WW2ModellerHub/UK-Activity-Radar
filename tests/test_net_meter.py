"""Downloads are counted by host, so the costliest feed can be seen in /api/health."""
import requests

from app import net_meter


class _Adapter(requests.adapters.BaseAdapter):
    def send(self, request, **kwargs):
        response = requests.Response()
        response.status_code, response._content, response.url = 200, b"x" * 200_000, request.url
        response.request = request
        return response

    def close(self):
        pass


def test_downloads_are_counted_by_host():
    net_meter.install()
    session = requests.Session()
    session.mount("https://", _Adapter())
    before = {row["host"]: row for row in net_meter.summary(50)["top"]}.get("feed.example", {"requests": 0})
    session.get("https://feed.example/a")
    session.get("https://feed.example/b")
    after = {row["host"]: row for row in net_meter.summary(50)["top"]}["feed.example"]
    assert after["requests"] == before["requests"] + 2 and after["mb"] >= 0.4

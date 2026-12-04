"""Phase 11: serving the built web app from FastAPI without changing API behaviour."""

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from app.security.http import SecurityHeadersMiddleware
from app.web import mount_frontend


@pytest.fixture
def site(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    (dist / "assets" / "app-1a2b.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("TOP-SECRET", encoding="utf-8")

    app = FastAPI()
    router = APIRouter(prefix="/api")

    @router.get("/ping")
    def ping() -> dict:
        return {"ok": True}

    app.include_router(router)
    app.add_middleware(SecurityHeadersMiddleware)
    assert mount_frontend(app, dist)
    return TestClient(app)


@pytest.mark.parametrize("path", ["/", "/chat", "/orders/ORD-10001", "/admin/kb"])
def test_client_routes_load_the_app_with_csp(site, path):
    r = site.get(path)
    assert r.status_code == 200 and r.text == "<html>SPA</html>"
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp
    assert r.headers["x-frame-options"] == "DENY"


def test_static_files(site):
    asset = site.get("/assets/app-1a2b.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert site.get("/favicon.svg").text == "<svg/>"


def test_api_behaviour_is_unchanged(site):
    assert site.get("/api/ping").json() == {"ok": True}
    for method in ("get", "post", "delete"):
        r = getattr(site, method)("/api/does-not-exist")
        assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    assert site.post("/chat").status_code == 404  # only GET/HEAD load the app


@pytest.mark.parametrize(
    "path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"]
)
def test_files_outside_dist_are_never_served(site, path):
    assert "TOP-SECRET" not in site.get(path).text


def test_missing_build_is_reported_not_fatal(tmp_path):
    assert mount_frontend(FastAPI(), tmp_path / "nope") is False

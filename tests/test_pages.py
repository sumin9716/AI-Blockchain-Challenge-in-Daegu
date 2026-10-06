"""화면 경로·보안 헤더·/demo 이전(APP_SPLIT 3.5 · 3.6 · 5.1 · 7장, 8.2 의 WP5 줄).

세 앱(/app · /admin · /pos)과 입구(/)는 CSP 로 닫고, 기존 통합 화면(/demo)은 화면·동작을 그대로 둔 채
frame-ancestors 만 건다. 옛 녹화 주소(/?present=1)는 /demo?present=1 로 옮겨 간다.
"""
import dataclasses
import re

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.api import guards
from app.main import WEB, app

NEW_PAGES = ("/", "/app", "/admin", "/pos")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_security_headers(client):
    """새 화면 넷에는 CSP·Referrer-Policy·COOP·Permissions-Policy, /demo 에는 frame-ancestors 만."""
    for path in NEW_PAGES:
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html"), path
        h = r.headers
        assert h["content-security-policy"] == guards.CSP_APP, path
        assert "script-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
        assert h["referrer-policy"] == "no-referrer", path
        assert h["cross-origin-opener-policy"] == "same-origin", path
        assert h["permissions-policy"] == "camera=(), microphone=(), geolocation=()", path
        assert h["x-content-type-options"] == "nosniff", path
    # 새 화면이 쓰는 정적 파일도 같은 헤더(같은 출처의 지갑 DB 를 지키는 CSP)
    for path in ("/static/app/app.js", "/static/admin/admin.js", "/static/pos/pos.js", "/static/shared/ui.js",
                 "/static/shared/wallet.js", "/static/entrance.css", "/static/vendor/ethers.umd.min.js"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-security-policy"] == guards.CSP_APP, path

    for path in ("/demo", "/static/demo/app.js", "/static/demo/style.css"):
        h = client.get(path).headers
        assert h["content-security-policy"] == "frame-ancestors 'none'", path
        assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff", path
        assert "referrer-policy" not in h and "permissions-policy" not in h, path


def test_new_pages_follow_csp_markup():
    """CSP(script-src·style-src 'self')를 어기는 마크업이 없다 — 인라인 스크립트·on* 속성·style 속성·외부 출처."""
    pages = {"/": WEB / "index.html", "/app": WEB / "app" / "index.html",
             "/admin": WEB / "admin" / "index.html", "/pos": WEB / "pos" / "index.html"}
    for path, file in pages.items():
        html = file.read_text(encoding="utf-8")
        for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S):
            assert "src=" in m.group(1) and not m.group(2).strip(), f"{path}: 인라인 스크립트"
        assert not re.search(r"<style\b", html), f"{path}: 인라인 <style>"
        assert not re.search(r"\sstyle\s*=", html), f"{path}: style 속성"
        assert not re.search(r"\son[a-z]+\s*=", html), f"{path}: on* 속성"
        assert not re.search(r"(src|href)\s*=\s*\"(https?:)?//", html), f"{path}: 외부 출처"
    entrance = pages["/"].read_text(encoding="utf-8")
    for href, testid in (("/app", "entry-app"), ("/admin", "entry-admin"), ("/pos", "entry-pos"), ("/demo", "entry-demo")):
        assert f'href="{href}" data-testid="{testid}"' in entrance, testid


def test_demo_page_and_legacy_paths(client):
    """/demo 는 옛 화면 그대로(정적 경로 두 줄만 바뀜), 옛 녹화 주소는 307 로 옮겨 간다."""
    r = client.get("/demo")
    assert r.status_code == 200
    html = r.text
    assert "<title>대구 증명지갑</title>" in html and "덜 보여주고, 더 받는다" in html
    assert '<script src="/static/demo/app.js"></script>' in html and 'href="/static/demo/style.css"' in html
    assert "fonts.googleapis.com" in html          # /demo 는 지금처럼 Google Fonts 를 쓴다(3.1)
    js = client.get("/static/demo/app.js")
    assert js.status_code == 200 and "const flowItems" in js.text and "/api/demo/reset" in js.text
    assert client.get("/static/demo/style.css").status_code == 200
    # 옮기기 전 경로의 정적 파일은 더 없다
    assert client.get("/static/app.js").status_code == 404 and client.get("/static/style.css").status_code == 404

    for query in ("present=1", "present=0", "present=1&x=2"):
        r = client.get("/?" + query, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == "/demo?" + query, query
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200 and 'data-testid="entry-demo"' in r.text          # 쿼리 없는 / 는 입구
    assert client.get("/?present=1").url.path == "/demo"                           # 따라가면 옛 화면


def test_selftest_served_only_when_enabled(client, monkeypatch):
    """지갑 자체 점검 화면은 SERVE_SELFTEST=1 일 때만(같은 출처의 지갑 DB 를 건드리는 시험 화면)."""
    # 개발자 .env 의 SERVE_SELFTEST 와 관계없이 꺼진 상태에서 시작한다
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, serve_selftest=False))
    r = client.get(guards.SELFTEST_PATH)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    for path in ("/static//shared/selftest.html", "/static/shared//selftest.html"):   # 정적 파일은 겹친 빗금도 같은 파일로 내준다
        assert client.get(path).status_code == 404, path
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, serve_selftest=True))
    r = client.get(guards.SELFTEST_PATH)
    assert r.status_code == 200 and 'name="daegu-wallet-db" content="daegu-wallet-selftest"' in r.text
    assert r.headers["content-security-policy"] == guards.CSP_APP

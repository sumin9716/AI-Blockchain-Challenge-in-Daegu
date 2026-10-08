"""Hugging Face Space 배포(deploy/hf-space) — 앱 쪽 동작 · 시작 스크립트 · 코드 받기 · Space 올리기.

- 앱: SPACE_HOST 가 있을 때만 Space 페이지(https://huggingface.co)의 iframe 을 허용, 그 밖에는 기존 정책 그대로.
  리버스 프록시 뒤 https 공개 주소면 세션 쿠키에 Secure. start.sh 의 TRUSTED_PROXY 기본값으로 uvicorn 이 X-Forwarded-*
  를 읽을 때 손님이 지어 보낸 X-Forwarded-For 앞쪽 값으로 로그인 잠금을 피할 수 없다.
- start.sh: GITHUB_TOKEN 을 앱에 물려주지 않고, PUBLIC_ORIGIN · TRUSTED_PROXY · DEMO_API_ENABLED 기본값을 정한다.
- fetch_source.py: 가짜 GitHub API(로컬 http)로 압축본을 받아 실행에 필요한 파일만 꺼낸다. 토큰은 API 요청에만 실린다.
- publish.py: huggingface_hub 대신 가짜 API 로 무엇을 올리는지 본다.
네트워크 · Docker 없이 돈다.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.api import guards
from app.main import app

REPO = Path(__file__).resolve().parents[1]
SPACE = REPO / "deploy" / "hf-space"
START = SPACE / "start.sh"
HF = "https://huggingface.co"
SPACE_HOST = "example-daegu.hf.space"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"hf_space_{name}", SPACE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fetch_source = _load("fetch_source")
publish = _load("publish")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _settings(monkeypatch, **changes):
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, **changes))


def _start_sh_default(name: str) -> str:
    m = re.search(rf'^\s*{name}="([^"$]+)"\s*$', START.read_text(encoding="utf-8"), re.M)
    assert m, name
    return m.group(1)


# ── 앱: iframe · 쿠키 · 프록시 ─────────────────────────────────────


def test_space_host_setting(monkeypatch):
    from app.config import load_settings

    monkeypatch.setenv("SPACE_HOST", " Example-Daegu.hf.space ")
    assert load_settings().space_host == SPACE_HOST
    monkeypatch.delenv("SPACE_HOST")
    assert load_settings().space_host == ""


def test_frame_ancestors_only_on_space(client, monkeypatch):
    """Space 에서만 huggingface.co 한 곳에 iframe 을 허용한다. CSP 의 나머지와 /demo 밖의 헤더는 그대로다."""
    before = {p: client.get(p).headers for p in ("/", "/app", "/admin", "/pos", "/demo", "/api/citizen/residents")}
    assert all("frame-ancestors 'none'" in before[p]["content-security-policy"] for p in before)
    assert before["/demo"]["x-frame-options"] == "DENY"
    assert guards.headers_for("/app") == guards.headers_for("/app", main.world.settings)   # SPACE_HOST 없으면 기존 정책

    _settings(monkeypatch, space_host=SPACE_HOST)
    for path in ("/", "/app", "/admin", "/pos", "/api/citizen/residents", "/static/shared/ui.js"):
        h = client.get(path).headers
        assert h["content-security-policy"] == guards.CSP_APP.replace("frame-ancestors 'none'", f"frame-ancestors {HF}"), path
        assert h["cross-origin-opener-policy"] == "same-origin" and h["referrer-policy"] == "no-referrer", path
        assert "x-frame-options" not in h, path
    for path in ("/demo", "/static/demo/app.js"):
        h = client.get(path).headers
        assert h["content-security-policy"] == f"frame-ancestors {HF}" and "x-frame-options" not in h, path
    assert "content-security-policy" not in client.get("/api/state").headers
    r = client.get("/app", headers={"Host": "evil.example"})                       # 오류 응답에도 같은 헤더
    assert r.status_code == 400 and f"frame-ancestors {HF}" in r.headers["content-security-policy"]


def test_rejected_host_is_logged_once(client, monkeypatch, caplog):
    """프록시가 공개 주소와 다른 Host 를 넘기면 손님은 400 만 본다 — 서버 로그에 그 Host 를 (값마다 한 번, 5개까지) 남긴다."""
    monkeypatch.setattr(guards, "_bad_hosts_logged", set())
    with caplog.at_level("WARNING", logger="daegu-wallet"):
        for host in ("10.1.2.3:7860", "10.1.2.3:7860", "a.example", "b.example", "c.example", "d.example", "e.example"):
            assert client.get("/app", headers={"Host": host}).status_code == 400
        assert client.get("/app").status_code == 200
    lines = [r.getMessage() for r in caplog.records if "허용하지 않는 Host" in r.getMessage()]
    assert len(lines) == guards.BAD_HOST_LOG_LIMIT == 5
    assert "'10.1.2.3:7860'" in lines[0] and "PUBLIC_HOST" in lines[0] and not any("e.example" in x for x in lines)


def _cookie_after_login(c, host: str) -> str:
    r = c.post("/api/admin/session", headers={"Host": host},
               json={"role": "auditor", "password": main.world.settings.admin_password("auditor"), "staff_name": "감사 시험담당"})
    assert r.status_code == 200, r.text
    return r.headers["set-cookie"].lower()


def test_cookie_secure_behind_https_public_origin(client, monkeypatch):
    """프록시가 X-Forwarded-Proto 를 넘기지 않아도, https 공개 주소의 Host 로 들어온 요청이면 Secure."""
    c = TestClient(app, client=("10.9.0.1", 1))
    assert "secure" not in _cookie_after_login(c, "testserver")
    _settings(monkeypatch, public_origin=f"https://{SPACE_HOST}")
    assert "secure" in _cookie_after_login(c, SPACE_HOST)
    assert "secure" not in _cookie_after_login(c, "127.0.0.1:7860")         # 컨테이너 안에서 http 로 연 경우
    r = c.delete("/api/admin/session", headers={"Host": SPACE_HOST})
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()
    _settings(monkeypatch, public_origin=f"http://{SPACE_HOST}")
    assert "secure" not in _cookie_after_login(c, SPACE_HOST)


def test_trusted_proxy_default_reads_forwarded_headers_safely(client, monkeypatch):
    """start.sh 의 TRUSTED_PROXY(사설망) 뒤에서: X-Forwarded-Proto=https 면 Secure, 손님 키는 오른쪽 첫 공인 주소.

    손님이 X-Forwarded-For 앞쪽을 바꿔 보내도 로그인 잠금을 피하지 못하고, 다른 손님은 잠기지 않는다.
    """
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    from app.services import clock

    trusted = _start_sh_default("TRUSTED_PROXY")
    assert trusted == "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
    _settings(monkeypatch, public_origin=f"https://{SPACE_HOST}", space_host=SPACE_HOST)
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    proxied = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=trusted), client=("10.20.0.5", 4000),
                         base_url=f"http://{SPACE_HOST}")

    def login(xff: str, password: str):
        return proxied.post("/api/admin/session", headers={"X-Forwarded-For": xff, "X-Forwarded-Proto": "https"},
                            json={"role": "city", "password": password, "staff_name": "대구시 시험담당"})

    good = main.world.settings.admin_password("city")
    r = login("203.0.113.9", good)
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()
    for spoof in ("1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4", "5.5.5.5"):
        assert login(f"{spoof}, 203.0.113.9, 10.20.0.7", "틀린 비밀번호").json()["error"]["code"] == "BAD_LOGIN"
    r = login("9.9.9.9, 203.0.113.9", good)                                  # 앞쪽을 또 바꿔도 같은 손님
    assert r.status_code == 429 and r.json()["error"]["code"] == "LOGIN_LOCKED"
    assert login("1.1.1.1, 198.51.100.7", good).status_code == 200           # 다른 손님은 잠기지 않는다
    # 기존 /api/* 는 프록시를 거친 요청이면 여전히 막힌다(손님 주소를 127.0.0.1 로 지어 보내도)
    r = proxied.get("/api/state", headers={"X-Forwarded-For": "127.0.0.1"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "DEMO_LOCAL_ONLY"


# ── start.sh ───────────────────────────────────────────────────────

needs_sh = pytest.mark.skipif(sys.platform.startswith("win") or not shutil.which("sh"), reason="POSIX sh 가 필요합니다")

FAKE_PYTHON = """#!/bin/sh
exec "{exe}" -c 'import json, os, sys; print("ENV=" + json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ)}}))' "$@"
"""


def _run_start(tmp_path, env: dict, cwd: Path = None, real_python: bool = False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "python"
    if real_python:
        fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    else:
        fake.write_text(FAKE_PYTHON.format(exe=sys.executable), encoding="utf-8")
    fake.chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL", "SYSTEMROOT", "TMPDIR")}
    full = {**base, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", "PYTHONIOENCODING": "utf-8", **env}
    proc = subprocess.run(["sh", str(START)], cwd=str(cwd or tmp_path), env=full, capture_output=True, text=True,
                          encoding="utf-8", timeout=120)
    seen = None
    for line in proc.stdout.splitlines():
        if line.startswith("ENV="):
            seen = json.loads(line[4:])
    return proc, seen


@needs_sh
def test_start_sh_space_defaults(tmp_path):
    (tmp_path / "REVISION").write_text("owner/repo@claude/deploy-hf 0123456789abcdef0123456789abcdef01234567\n", encoding="utf-8")
    proc, seen = _run_start(tmp_path, {"SPACE_HOST": SPACE_HOST, "GITHUB_TOKEN": "ghp_should_not_leak_123"})
    assert proc.returncode == 0, proc.stderr
    env = seen["env"]
    assert seen["argv"] == ["-m", "app"]
    assert "GITHUB_TOKEN" not in env                                        # 빌드 토큰은 앱에 물려주지 않는다
    assert env["PUBLIC_ORIGIN"] == f"https://{SPACE_HOST}"
    assert env["TRUSTED_PROXY"] == "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
    assert env["DEMO_API_ENABLED"] == "0"
    assert "코드: owner/repo@claude/deploy-hf 0123456789" in proc.stdout
    assert "저장소는 메모리입니다" in proc.stdout and "ghp_should_not_leak_123" not in proc.stdout + proc.stderr


@needs_sh
def test_start_sh_keeps_explicit_values_and_needs_space(tmp_path):
    proc, seen = _run_start(tmp_path, {"SPACE_HOST": SPACE_HOST, "PUBLIC_ORIGIN": "https://wallet.example",
                                       "TRUSTED_PROXY": "10.1.2.3", "DEMO_API_ENABLED": "1"})
    assert proc.returncode == 0, proc.stderr
    env = seen["env"]
    assert (env["PUBLIC_ORIGIN"], env["TRUSTED_PROXY"], env["DEMO_API_ENABLED"]) == ("https://wallet.example", "10.1.2.3", "1")
    proc, seen = _run_start(tmp_path, {})                                    # Space 밖(docker run 등): 주소를 지어내지 않는다
    env = seen["env"]
    assert "PUBLIC_ORIGIN" not in env and "TRUSTED_PROXY" not in env and env["DEMO_API_ENABLED"] == "0"
    assert "코드:" not in proc.stdout


@needs_sh
def test_start_sh_refuses_default_passwords(tmp_path):
    """공개 배포(HOST=0.0.0.0)에서 기본 관리자 비밀번호 · 기본 단말 PIN 이면 앱의 시작 검사가 켜지 않는다."""
    env = {"SPACE_HOST": SPACE_HOST, "HOST": "0.0.0.0", "PORT": "7860", "CHAIN_MODE": "local", "MATCHING_ENGINE": "rule",
           "ADMIN_PASSWORD_ISSUER": "", "ADMIN_PASSWORD_OPERATOR": "", "ADMIN_PASSWORD_CITY": "", "ADMIN_PASSWORD_AUDITOR": "",
           "POS_PIN": ""}
    proc, _ = _run_start(tmp_path, env, cwd=REPO, real_python=True)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "ADMIN_PASSWORD_*" in proc.stdout and "POS_PIN" in proc.stdout


# ── fetch_source.py ────────────────────────────────────────────────

TOKEN = "github_pat_TESTTOKEN_0123456789"
SHA = "0123456789abcdef0123456789abcdef01234567"
TOP = "owner-repo-0123456"


def _tarball(extra: dict = None, links: dict = None) -> bytes:
    """GitHub 압축본 모양(전역 pax 머리의 comment = 커밋, 최상위 폴더 하나)."""
    files = {
        "app/__main__.py": "print('main')\n", "app/main.py": "app = None\n", "app/web/index.html": "<!doctype html>\n",
        "requirements.txt": "fastapi\n", "contracts/build/CredentialRegistry.json": "{}", "contracts/build/PurposeVoucher.json": "{}",
        "contracts/PurposeVoucher.sol": "// 원본", "data/snapshots/daegu_mealcard_merchants.json": "{}",
        "data/samples/daegu_welfare_services.sample.json": "[]",
        # 꺼내면 안 되는 것
        ".env": "OPERATOR_PRIVATE_KEY=0xdead\n", "deployments/amoy.issuer.json": "{\"key\": 1}", "deployments/amoy.json": "{}",
        "app/.env": "X=1\n", "data/amoy.issuer.json": "{}", "app/__pycache__/main.cpython-311.pyc": "x",
        "tests/test_x.py": "", "docs/presentation/deck.md": "", "scripts/train_supervised.py": "", "README.md": "",
        ".git/config": "[credential]\n", ".github/workflows/tests.yml": "",
    }
    files.update(extra or {})
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": SHA}) as tar:
        info = tarfile.TarInfo(TOP + "/")
        info.type = tarfile.DIRTYPE
        tar.addfile(info)
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(f"{TOP}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(f"{TOP}/{name}")
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


class FakeGitHub:
    """/repos/<repo>/tarball/<ref> → 302 → /codeload/…(서명된 주소 흉내). 받은 Authorization 을 기록한다."""

    def __init__(self, body: bytes, status: int = 302):
        self.body, self.status, self.seen = body, status, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):   # 시험 출력 조용히
                pass

            def do_GET(self):   # noqa: N802
                fake.seen.append((self.path, self.headers.get("Authorization")))
                if self.path.startswith("/repos/"):
                    if fake.status != 302:
                        self.send_response(fake.status)
                        self.end_headers()
                        return
                    self.send_response(302)
                    self.send_header("Location", f"/codeload/{TOP}.tar.gz?token=SIGNED-TEMP")
                    self.end_headers()
                elif self.path.startswith("/codeload/"):
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-gzip")
                    self.send_header("Content-Length", str(len(fake.body)))
                    self.end_headers()
                    self.wfile.write(fake.body)
                else:
                    self.send_response(404)
                    self.end_headers()

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def github():
    servers = []

    def make(body: bytes = None, status: int = 302):
        s = FakeGitHub(_tarball() if body is None else body, status)
        servers.append(s)
        return s

    yield make
    for s in servers:
        s.close()


def _fetch(tmp_path, gh, token: str = TOKEN, **env):
    tmp_path.mkdir(parents=True, exist_ok=True)
    token_file = tmp_path / "token"
    token_file.write_text(token + "\n", encoding="utf-8")
    out = tmp_path / "out"
    base = {"GIT_REPO": "owner/repo", "GIT_REF": "claude/deploy-hf", "SOURCE_SHA": "", "GITHUB_API": gh.url}
    old = {k: os.environ.get(k) for k in ("NO_PROXY", "no_proxy")}
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"          # 로컬 가짜 API 를 프록시로 보내지 않게
    try:
        code = fetch_source.main(["--out", str(out), "--token-file", str(token_file)], environ={**base, **env})
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return code, out


def _tree(root: Path) -> set:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_fetch_source_keeps_only_runtime_files(tmp_path, github, capsys):
    gh = github()
    code, out = _fetch(tmp_path, gh)
    printed = capsys.readouterr()
    assert code == 0, printed.err
    assert _tree(out) == {
        "app/__main__.py", "app/main.py", "app/web/index.html", "requirements.txt", "REVISION",
        "contracts/build/CredentialRegistry.json", "contracts/build/PurposeVoucher.json",
        "data/snapshots/daegu_mealcard_merchants.json", "data/samples/daegu_welfare_services.sample.json",
    }
    assert (out / "REVISION").read_text(encoding="utf-8").strip() == f"owner/repo@claude/deploy-hf {SHA}"
    # 토큰은 API 요청에만 실리고, 넘겨받은 codeload 주소에는 실리지 않는다
    assert gh.seen == [("/repos/owner/repo/tarball/claude/deploy-hf", f"Bearer {TOKEN}"),
                       (f"/codeload/{TOP}.tar.gz?token=SIGNED-TEMP", None)]
    for p in out.rglob("*"):
        if p.is_file():
            assert TOKEN not in p.read_text(encoding="utf-8", errors="replace"), p
    assert TOKEN not in printed.out + printed.err and "SIGNED-TEMP" not in printed.out + printed.err


def test_fetch_source_pins_commit_and_reports_errors_without_secrets(tmp_path, github, capsys):
    gh = github()
    code, out = _fetch(tmp_path / "a", gh, SOURCE_SHA=SHA.upper())
    assert code == 0 and gh.seen[0][0] == f"/repos/owner/repo/tarball/{SHA}"
    assert (out / "REVISION").read_text(encoding="utf-8").strip() == f"owner/repo@{SHA}"

    denied = github(status=404)
    code, _ = _fetch(tmp_path / "b", denied)
    err = capsys.readouterr().err
    assert code == 1 and "HTTP 404" in err and "GITHUB_TOKEN" in err and TOKEN not in err

    cases = [
        ({"GIT_REPO": "owner/repo; rm -rf /"}, "GIT_REPO"),
        ({"GIT_REF": "../../etc"}, "GIT_REF"),
        ({"SOURCE_SHA": "abc"}, "SOURCE_SHA"),
        ({"GITHUB_API": "http://api.github.com"}, "https"),                  # 토큰을 평문으로 보내지 않는다
    ]
    for i, (env, word) in enumerate(cases):
        code, _ = _fetch(tmp_path / f"c{i}", gh, **env)
        err = capsys.readouterr().err
        assert code == 1 and word in err and TOKEN not in err, (env, err)
    code, _ = _fetch(tmp_path / "d", gh, token="")
    assert code == 1 and "GITHUB_TOKEN" in capsys.readouterr().err
    missing = fetch_source.main(["--out", str(tmp_path / "e"), "--token-file", str(tmp_path / "없음")],
                                environ={"GIT_REPO": "owner/repo", "GIT_REF": "main", "GITHUB_API": gh.url})
    assert missing == 1 and "Space 설정" in capsys.readouterr().err


def test_fetch_source_refuses_links_traversal_and_missing_files(tmp_path, github, capsys):
    for i, body in enumerate((_tarball(links={"app/evil.py": "/etc/passwd"}),
                              _tarball(extra={"app/../../escape.txt": "x"}))):
        code, _ = _fetch(tmp_path / f"x{i}", github(body))
        err = capsys.readouterr().err
        assert code == 1 and ("링크" in err or "저장소 밖" in err), err
    # 실행에 필요한 파일이 빠지면 멈춘다
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo(f"{TOP}/app/main.py")
        info.size = 1
        tar.addfile(info, io.BytesIO(data))
    code, _ = _fetch(tmp_path / "y", github(buf.getvalue()))
    err = capsys.readouterr().err
    assert code == 1 and "requirements.txt" in err and "contracts/build/PurposeVoucher.json" in err


def test_keep_rules_cover_what_the_app_reads():
    """실행 중 읽는 파일은 모두 꺼내고, 비밀 · 개발 파일은 꺼내지 않는다."""
    for p in sorted((REPO / "app").rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            assert fetch_source.wanted(p.relative_to(REPO).as_posix()), p
    for rel in ("contracts/build/PurposeVoucher.json", "contracts/build/CredentialRegistry.json",
                "data/snapshots/daegu_mealcard_merchants.json", "data/samples/daegu_welfare_services.sample.json",
                "requirements.txt"):
        assert fetch_source.wanted(rel) and (REPO / rel).is_file(), rel
        assert rel in fetch_source.REQUIRED
    for rel in (".env", ".env.example", "deployments/amoy.issuer.json", "deployments/amoy.json", "tests/conftest.py",
                "docs/ai/AI_평가.md", "scripts/deploy_amoy.py", "tools/solcjs/package.json", "README.md",
                "requirements-dev.txt", "contracts/PurposeVoucher.sol", "app/__pycache__/main.cpython-311.pyc", ".git/config"):
        assert not fetch_source.wanted(rel), rel


# ── Dockerfile · README 머리말 ──────────────────────────────────────


def test_space_files_follow_hf_docs():
    readme = (SPACE / "README.md").read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", readme, re.S)
    assert m, "README.md 는 YAML 머리말로 시작해야 합니다"
    meta = dict(line.split(": ", 1) for line in m.group(1).splitlines())
    assert meta["sdk"] == "docker" and meta["app_port"] == "7860" and meta["pinned"] == "false"
    colors = {"red", "yellow", "green", "blue", "indigo", "purple", "pink", "gray"}
    assert meta["colorFrom"] in colors and meta["colorTo"] in colors
    assert len(meta["short_description"]) <= 60 and meta["title"]

    docker = (SPACE / "Dockerfile").read_text(encoding="utf-8")
    assert "RUN --mount=type=secret,id=GITHUB_TOKEN,mode=0444,required=true" in docker
    assert "useradd -m -u 1000 user" in docker and "\nUSER user\n" in docker
    assert re.search(r"^ARG SOURCE_SHA=$", docker, re.M)                     # publish.py 가 커밋을 박는 자리
    assert "PORT=7860" in docker and "CHAIN_MODE=local" in docker and "MATCHING_ENGINE=rule" in docker
    assert not re.search(r"^\s*(ENV|ARG)\s+[^\n]*TOKEN", docker, re.M | re.I)    # 토큰을 ENV · ARG 로 넘기지 않는다
    copies = re.findall(r"^COPY .*$", docker, re.M)
    assert all("--from=source" in c or c.split()[-2] in ("fetch_source.py", "start.sh") for c in copies), copies
    assert 'CMD ["sh", "/home/user/start.sh"]' in docker


# ── publish.py ─────────────────────────────────────────────────────


class FakeApi:
    calls: list = []

    def __init__(self, token):
        FakeApi.calls.append(("init", token))

    def create_repo(self, repo_id, **kw):
        FakeApi.calls.append(("create_repo", repo_id, kw))

    def upload_folder(self, **kw):
        folder = Path(kw["folder_path"])
        files = {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}
        FakeApi.calls.append(("upload_folder", kw["repo_id"], kw["repo_type"], files))
        return type("Info", (), {"oid": "abc123"})()


def test_publish_uploads_space_files_pinned_to_commit(capsys):
    FakeApi.calls = []
    env = {"HF_TOKEN": "hf_test", "HF_SPACE": "someone/daegu-wallet", "GITHUB_SHA": SHA}
    assert publish.main(env, api_factory=FakeApi) == 0
    (_, token), (_, space, kw), (_, repo_id, repo_type, files) = FakeApi.calls
    assert token == "hf_test" and space == repo_id == "someone/daegu-wallet" and repo_type == "space"
    assert kw == {"repo_type": "space", "space_sdk": "docker", "private": False, "exist_ok": True}
    assert set(files) == {"README.md", "Dockerfile", "start.sh", "fetch_source.py"}       # publish.py 는 올리지 않는다
    assert f"\nARG SOURCE_SHA={SHA}\n" in files["Dockerfile"]
    assert files["README.md"] == (SPACE / "README.md").read_text(encoding="utf-8")
    assert "hf_test" not in capsys.readouterr().out


def test_publish_skips_without_settings_and_rejects_bad_values(capsys):
    FakeApi.calls = []
    assert publish.main({"HF_TOKEN": "", "HF_SPACE": "someone/x"}, api_factory=FakeApi) == 0
    assert publish.main({"HF_TOKEN": "hf_x"}, api_factory=FakeApi) == 0
    assert FakeApi.calls == [] and "건너뜁니다" in capsys.readouterr().out
    assert publish.main({"HF_TOKEN": "hf_x", "HF_SPACE": "no-slash"}, api_factory=FakeApi) == 1
    assert publish.main({"HF_TOKEN": "hf_x", "HF_SPACE": "a/b", "GITHUB_SHA": "zz"}, api_factory=FakeApi) == 1
    with pytest.raises(ValueError):
        publish.pin_dockerfile("FROM x\n", SHA)

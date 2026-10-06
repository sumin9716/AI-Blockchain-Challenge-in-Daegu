"""저장소에 넣은 브라우저 라이브러리(app/web/vendor)가 받은 그대로인가 — 설계 6.2 · 8.2(WP2).

ethers 6.17.0 UMD 의 sha256 을 고정하고, 그 파일을 부르는 화면의 SRI(integrity) 값이 같은 파일의 sha384 인지 본다.
파일을 바꾸면 이 시험과 app/web/vendor/README.md 의 표를 함께 고친다.
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "app" / "web"
VENDOR = WEB / "vendor"
ETHERS = VENDOR / "ethers.umd.min.js"

ETHERS_SHA256 = "532950515fd29ae9f7a21ceb2b68100815024d7944c3d5a92246d5b900bd703b"
ETHERS_SIZE = 526551
ETHERS_SRI = "sha384-lApM4ELRuFNT7NgNqnXB2zFWgSDdhVvmnOHov2DPJz/2zuNpZImXBeklFr18ilvi"

_SCRIPT = re.compile(r"<script\b[^>]*>", re.IGNORECASE | re.DOTALL)
_ATTR = re.compile(r"""([\w-]+)\s*=\s*("([^"]*)"|'([^']*)')""", re.DOTALL)


def _attrs(tag: str) -> dict:
    return {m.group(1).lower(): (m.group(3) if m.group(3) is not None else m.group(4)) for m in _ATTR.finditer(tag)}


def _pages_loading_ethers():
    """app/web 아래(옛 통합 화면 demo/ 제외) HTML 중 ethers 를 부르는 <script> 태그."""
    out = []
    for html in sorted(WEB.rglob("*.html")):
        if "demo" in html.relative_to(WEB).parts:
            continue
        for tag in _SCRIPT.findall(html.read_text(encoding="utf-8")):
            a = _attrs(tag)
            if a.get("src", "").endswith("ethers.umd.min.js"):
                out.append((html.relative_to(ROOT).as_posix(), a))
    return out


def test_vendored_ethers_is_pinned():
    """sha256·크기·버전·라이선스가 받은 6.17.0 그대로이고, 화면의 SRI 가 이 파일의 sha384 와 같다."""
    data = ETHERS.read_bytes()
    assert len(data) == ETHERS_SIZE
    assert hashlib.sha256(data).hexdigest() == ETHERS_SHA256
    assert ETHERS_SRI == "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode("ascii")
    assert b'const version="6.17.0"' in data
    # CSP(script-src 'self', 'unsafe-eval' 없음) 아래에서 돌아야 한다 — eval·new Function 이 없다
    assert not re.search(rb"(?<![\w.$])eval\(", data)
    assert not re.search(rb"new Function\(", data)

    lic = (VENDOR / "ETHERS_LICENSE.md").read_text(encoding="utf-8")
    assert lic.startswith("MIT License") and "Richard Moore" in lic
    readme = (VENDOR / "README.md").read_text(encoding="utf-8")
    assert ETHERS_SHA256 in readme and ETHERS_SRI in readme and "npm pack ethers@6.17.0" in readme

    pages = _pages_loading_ethers()
    assert any(p.endswith("app/web/shared/selftest.html") for p, _ in pages), "자체 점검 화면이 ethers 를 불러야 한다"
    for page, attrs in pages:
        assert attrs["src"] == "/static/vendor/ethers.umd.min.js", page
        assert attrs.get("integrity") == ETHERS_SRI, f"{page} 의 SRI 가 저장소 파일과 다릅니다"


def test_wallet_scripts_follow_csp():
    """공용 지갑 코어·화면 도우미는 CSP 를 지킨다 — eval·new Function·innerHTML·document.write 를 쓰지 않는다."""
    for name in ("ui.js", "sdjwt.js", "wallet.js", "selftest.js"):
        src = (WEB / "shared" / name).read_text(encoding="utf-8")
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", src, flags=re.DOTALL)   # 주석의 설명 문구는 빼고 본다
        for bad in (r"\beval\(", r"new Function\(", r"\.innerHTML\s*=", r"\.outerHTML\s*=", r"document\.write\(",
                    r"insertAdjacentHTML", r"setAttribute\(\s*['\"]style['\"]"):
            assert not re.search(bad, code), f"{name}: {bad}"
    html = (WEB / "shared" / "selftest.html").read_text(encoding="utf-8")
    assert not re.search(r"<script\b(?![^>]*\bsrc=)[^>]*>", html), "인라인 스크립트가 있습니다"
    assert not re.search(r"\sstyle\s*=|\son[a-z]+\s*=", html), "style 속성이나 인라인 이벤트 처리기가 있습니다"

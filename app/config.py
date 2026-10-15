"""설정. .env 파일이나 환경변수에서 읽는다. 값이 없으면 로컬 시연용 기본값을 쓴다.

체인 관련 값은 NETWORK 프로필(app/chain.py NETWORKS)이 기본값을 준다. RPC_URL·EXPLORER_URL 을 비워 두면
프로필 값을 쓰고, 채우면 그 값이 우선한다. 대구체인은 DAEGUCHAIN_* 로만 채울 수 있다(공개된 기본값이 없다).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]

# 관리자 역할별 개발용 기본 비밀번호와 단말 공용 PIN(4.6). 기본값이면 로그인 응답에 dev_password / dev_pin 이 켜지고,
# HOST 가 이 컴퓨터(루프백)가 아니면 서버가 시작하지 않는다(app/__main__.py).
ADMIN_ROLES = ("issuer", "operator", "city", "auditor")
DEFAULT_ADMIN_PASSWORDS = {"issuer": "dev-seogu", "operator": "dev-imbank", "city": "dev-daegu", "auditor": "dev-audit"}
DEFAULT_POS_PIN = "0000"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


# Render(render.com) 앞단: 손님 → Cloudflare → Render 내부 프록시(10.x) → 앱. 각 단계가 X-Forwarded-For 끝에 자기 앞 주소를
# 덧붙인다(실측: "손님이 지어 보낸 값, 손님, Cloudflare, 10.x"). uvicorn 은 오른쪽부터 믿는 주소를 건너뛰고 처음 만나는 주소를
# 손님으로 보므로, Render 내부망과 Cloudflare 대역만 믿으면 손님이 앞쪽에 지어 넣은 값은 쓰이지 않는다.
# 앱에 직접 붙는 상대가 10.x 라는 것은 X-Forwarded-For 끝값으로 본 것이라, 내부망이 다른 사설 대역이어도 맞게 사설·공유
# 대역(RFC 1918 · RFC 6598 100.64/10 · IPv6 ULA)을 모두 믿는다 — 인터넷의 손님은 사설 주소로 앱에 직접 붙을 수 없다.
# 첫 배포 뒤 서버 로그의 "프록시 진단" 한 줄(app/api/guards.note_proxy)이 "공인 주소 · scheme=https" 인지 확인한다.
# Cloudflare 대역 출처: https://www.cloudflare.com/ips-v4 · https://www.cloudflare.com/ips-v6 (2026-10-08 확인)
RENDER_PROXIES = (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7",
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18", "108.162.192.0/18",
    "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
)


def expand_trusted_proxy(text: str) -> str:
    """TRUSTED_PROXY 값 정리 — 항목 사이 공백을 지우고, "render" 항목은 RENDER_PROXIES 로 바꾼다."""
    out = []
    for item in (text or "").split(","):
        item = item.strip()
        if not item:
            continue
        for x in (RENDER_PROXIES if item.lower() == "render" else (item,)):
            if x not in out:
                out.append(x)
    return ",".join(out)


# Claude API 자격 증명·주소는 프로세스 환경에 올리지 않는다 — app/llm_client.py 가 .env 를 직접 읽는다.
# (환경에 올리면 이 프로세스가 띄우는 모든 하위 프로세스가 키를 물려받는다.)
_DOTENV_SKIP_PREFIXES = ("DAEGU_ANTHROPIC_", "ANTHROPIC_")


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith(_DOTENV_SKIP_PREFIXES):
                continue
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))


def _int_or_none(text: str) -> Optional[int]:
    text = (text or "").strip()
    return int(text) if text else None


def _flag(text: str, default: bool) -> bool:
    text = (text or "").strip().lower()
    if not text:
        return default
    return text not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class Settings:
    chain_mode: str = "local"                 # local | rpc (rpc 는 NETWORK 프로필에 붙는다)
    rpc_url: str = ""                         # 비우면 프로필 값
    operator_private_key: str = ""
    explorer_url: str = ""                    # 비우면 프로필 값
    network: str = "amoy"                     # amoy | daeguchain
    program_name: str = "대구 아동급식 지원"
    monthly_amount: int = 150000
    max_per_payment: int = 9000
    program_days: int = 90
    whitelist_gungu: str = "서구"
    # 대구체인 — API·RPC 정보가 확보되면 채운다 (app/adapters.py, docs/ADAPTERS.md)
    daeguchain_rpc_url: str = ""
    daeguchain_chain_id: Optional[int] = None
    daeguchain_explorer_url: str = ""
    daeguchain_api_url: str = ""              # D마일 게이트웨이 (app/dmile.py)
    daeguchain_api_key: str = ""
    # 실데이터 — 부정사용 탐지 입력을 합성 거래 대신 실제 결제 파일로 (app/realdata.py, docs/REALDATA.md)
    real_payments_csv: str = ""
    real_payments_map: str = ""
    real_pseudonym_key: str = ""
    # 새 앱(시민 앱 · 관리자 콘솔 · 가맹점 단말) — APP_SPLIT 4.6
    host: str = "127.0.0.1"
    port: int = 8700
    admin_password_issuer: str = DEFAULT_ADMIN_PASSWORDS["issuer"]
    admin_password_operator: str = DEFAULT_ADMIN_PASSWORDS["operator"]
    admin_password_city: str = DEFAULT_ADMIN_PASSWORDS["city"]
    admin_password_auditor: str = DEFAULT_ADMIN_PASSWORDS["auditor"]
    pos_pin: str = DEFAULT_POS_PIN
    kb_leeway_seconds: int = 60               # KB-JWT·키 소유 증명의 iat 가 서버 벽시계보다 앞서도 받아 주는 폭(6.1)
    demo_api_enabled: bool = True             # False 면 /demo 와 기존 /api/* 17개를 404 로 닫는다
    public_host: str = ""                     # 폰에서 여는 주소의 호스트 — Host 허용 목록과 기대 Origin 에 들어간다
    public_origin: str = ""                   # 기대 Origin 을 직접 정할 때(리버스 프록시 뒤 등)
    trusted_proxy: str = ""                   # 리버스 프록시 주소·대역(쉼표로 여럿, "render" 는 RENDER_PROXIES) — 이 상대가 보낸 X-Forwarded-* 만 믿는다
    program_budget: int = 30_000_000          # 사업 예산(원) — 시연 기본값. 0 이면 예산 숫자를 숨긴다
    ssl_certfile: str = ""
    ssl_keyfile: str = ""
    serve_selftest: bool = False              # True 면 /static/shared/selftest.html 을 제공한다(E2E 전용)
    # 공개 시연(인터넷에 연 서버 하나를 여러 방문자가 함께 쓸 때) — app/services/public_demo.py. Render 에서는 기본으로 켜진다
    public_demo: bool = False
    public_demo_reset_hour: int = 4           # 매일 이 시각(한국 시간)에 시연 세계를 처음 상태로 — -1 이면 끈다
    public_demo_end_reset_minutes: int = 20   # 사업 종료·유출 대응 키 교체·과거 키 폐기 뒤 이만큼 지나면 처음 상태로 — 0 이면 끈다
    public_demo_restore_minutes: int = 15     # 발급기관 정지·가맹점 이용 정지를 이만큼 뒤 자동으로 되돌린다 — 0 이면 끈다

    def admin_password(self, role: str) -> str:
        return getattr(self, f"admin_password_{role}")

    @property
    def local_only(self) -> bool:
        """서버가 이 컴퓨터(루프백)에서만 열려 있는가 — 시작 검사(app/__main__.py)의 기준."""
        return self.host in LOOPBACK_HOSTS

    @property
    def deployment_file(self) -> Path:
        return ROOT / "deployments" / f"{self.network}.json"

    @property
    def issuer_file(self) -> Path:
        """서구청 서명키 파일 — 비밀. deployments/*.issuer.json 은 .gitignore 에 있다."""
        return self.deployment_file.with_name(f"{self.network}.issuer.json")


def load_settings() -> Settings:
    _load_dotenv()
    from .chain import network_profile  # config 를 가볍게 두려고 여기서 읽는다

    e = os.environ.get
    network = e("NETWORK", "amoy")
    profile = network_profile(network, os.environ)
    return Settings(
        chain_mode=e("CHAIN_MODE", "local"),
        rpc_url=e("RPC_URL", "") or (profile.get("rpc_url") or ""),
        operator_private_key=e("OPERATOR_PRIVATE_KEY", ""),
        explorer_url=e("EXPLORER_URL", "") or (profile.get("explorer_url") or ""),
        network=network,
        program_name=e("PROGRAM_NAME", "대구 아동급식 지원"),
        # 아래 금액은 시연용 설정값이다. 실제 지원 단가는 해당 사업 공고를 따른다.
        monthly_amount=int(e("PROGRAM_MONTHLY_AMOUNT", "150000")),
        max_per_payment=int(e("PROGRAM_MAX_PER_PAYMENT", "9000")),
        program_days=int(e("PROGRAM_DAYS", "90")),
        whitelist_gungu=e("WHITELIST_GUNGU", "서구"),
        daeguchain_rpc_url=e("DAEGUCHAIN_RPC_URL", ""),
        daeguchain_chain_id=_int_or_none(e("DAEGUCHAIN_CHAIN_ID", "")),
        daeguchain_explorer_url=e("DAEGUCHAIN_EXPLORER_URL", ""),
        daeguchain_api_url=e("DAEGUCHAIN_API_URL", ""),
        daeguchain_api_key=e("DAEGUCHAIN_API_KEY", ""),
        real_payments_csv=e("REAL_PAYMENTS_CSV", ""),
        real_payments_map=e("REAL_PAYMENTS_MAP", ""),
        real_pseudonym_key=e("REAL_PSEUDONYM_KEY", ""),
        host=e("HOST", "127.0.0.1"),
        port=int(e("PORT", "8700")),
        admin_password_issuer=e("ADMIN_PASSWORD_ISSUER", "") or DEFAULT_ADMIN_PASSWORDS["issuer"],
        admin_password_operator=e("ADMIN_PASSWORD_OPERATOR", "") or DEFAULT_ADMIN_PASSWORDS["operator"],
        admin_password_city=e("ADMIN_PASSWORD_CITY", "") or DEFAULT_ADMIN_PASSWORDS["city"],
        admin_password_auditor=e("ADMIN_PASSWORD_AUDITOR", "") or DEFAULT_ADMIN_PASSWORDS["auditor"],
        pos_pin=e("POS_PIN", "") or DEFAULT_POS_PIN,
        kb_leeway_seconds=int(e("KB_LEEWAY_SECONDS", "60")),
        demo_api_enabled=_flag(e("DEMO_API_ENABLED", ""), True),
        public_host=e("PUBLIC_HOST", "").strip(),
        # 리버스 프록시 뒤 공개 주소. 비어 있으면 Render 가 정하는 RENDER_EXTERNAL_URL(https://<이름>.onrender.com)을 쓴다
        public_origin=(e("PUBLIC_ORIGIN", "").strip() or e("RENDER_EXTERNAL_URL", "").strip()).rstrip("/"),
        trusted_proxy=expand_trusted_proxy(e("TRUSTED_PROXY", "")),
        program_budget=int(e("PROGRAM_BUDGET", "30000000")),
        ssl_certfile=e("SSL_CERTFILE", "").strip(),
        ssl_keyfile=e("SSL_KEYFILE", "").strip(),
        serve_selftest=_flag(e("SERVE_SELFTEST", ""), False),
        public_demo=_flag(e("PUBLIC_DEMO", ""), bool(e("RENDER", ""))),
        public_demo_reset_hour=int(e("PUBLIC_DEMO_RESET_HOUR", "4")),
        public_demo_end_reset_minutes=int(e("PUBLIC_DEMO_END_RESET_MINUTES", "20")),
        public_demo_restore_minutes=int(e("PUBLIC_DEMO_RESTORE_MINUTES", "15")),
    )

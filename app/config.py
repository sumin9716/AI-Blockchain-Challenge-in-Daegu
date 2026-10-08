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
    trusted_proxy: str = ""                   # 리버스 프록시 주소(쉼표로 여럿) — 이 상대가 보낸 X-Forwarded-For 만 믿는다
    program_budget: int = 30_000_000          # 사업 예산(원) — 시연 기본값. 0 이면 예산 숫자를 숨긴다
    ssl_certfile: str = ""
    ssl_keyfile: str = ""
    serve_selftest: bool = False              # True 면 /static/shared/selftest.html 을 제공한다(E2E 전용)
    space_host: str = ""                      # Hugging Face Space 가 정하는 SPACE_HOST — 있으면 Space 페이지(huggingface.co) iframe 을 허용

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
        public_origin=e("PUBLIC_ORIGIN", "").strip().rstrip("/"),
        trusted_proxy=e("TRUSTED_PROXY", "").strip(),
        program_budget=int(e("PROGRAM_BUDGET", "30000000")),
        ssl_certfile=e("SSL_CERTFILE", "").strip(),
        ssl_keyfile=e("SSL_KEYFILE", "").strip(),
        serve_selftest=_flag(e("SERVE_SELFTEST", ""), False),
        space_host=e("SPACE_HOST", "").strip().lower(),
    )

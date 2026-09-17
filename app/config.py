"""설정. .env 파일이나 환경변수에서 읽는다. 값이 없으면 로컬 시연용 기본값을 쓴다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    chain_mode: str
    rpc_url: str
    operator_private_key: str
    explorer_url: str
    network: str
    program_name: str
    monthly_amount: int
    max_per_payment: int
    program_days: int
    whitelist_gungu: str

    @property
    def deployment_file(self) -> Path:
        return ROOT / "deployments" / f"{self.network}.json"


def load_settings() -> Settings:
    _load_dotenv()
    e = os.environ.get
    return Settings(
        chain_mode=e("CHAIN_MODE", "local"),
        rpc_url=e("RPC_URL", "https://rpc-amoy.polygon.technology"),
        operator_private_key=e("OPERATOR_PRIVATE_KEY", ""),
        explorer_url=e("EXPLORER_URL", "https://amoy.polygonscan.com"),
        network=e("NETWORK", "amoy"),
        program_name=e("PROGRAM_NAME", "대구 아동급식 지원"),
        # 아래 금액은 시연용 설정값이다. 실제 지원 단가는 해당 사업 공고를 따른다.
        monthly_amount=int(e("PROGRAM_MONTHLY_AMOUNT", "150000")),
        max_per_payment=int(e("PROGRAM_MAX_PER_PAYMENT", "9000")),
        program_days=int(e("PROGRAM_DAYS", "90")),
        whitelist_gungu=e("WHITELIST_GUNGU", "서구"),
    )

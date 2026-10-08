"""서비스 모듈이 함께 쓰는 작은 도우미 — 한국 시간대, 처리 기록 모양, 사유 길이, 주소 정규화, 허용 가맹점 목록.

여러 모듈에 같은 함수가 따로 있던 것을 한곳에 모았다(동작은 그대로다). HTTP 를 모른다.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import Optional

from web3 import Web3

from . import codes

KST = timezone(timedelta(hours=9))


def tx_view(tx: Optional[dict]) -> Optional[dict]:
    """응답에 싣는 처리 기록 — 해시 · 블록 · 탐색기 주소만."""
    return None if not tx else {"hash": tx["hash"], "block": tx["block"], "explorer": tx.get("explorer")}


def note_ok(text) -> bool:
    """사유·메모 칸 — 앞뒤 공백을 빼고 5자 이상."""
    return isinstance(text, str) and len(text.strip()) >= 5


def checksum(address) -> str:
    """EIP-55 로 정규화. 주소 형식이 아니면 BAD_REQUEST."""
    if not isinstance(address, str) or not Web3.is_address(address):
        raise codes.error("BAD_REQUEST", "지갑 주소 형식이 올바르지 않습니다.")
    return Web3.to_checksum_address(address)


def directory(world) -> dict:
    """허용 가맹점: 공공데이터 서구 화이트리스트 + 시연 중 등록한 모의·실데이터 가맹점(shop_id → 가게)."""
    return {**world.merchants.whitelist, **world.merchants.extra}


def source_label(m: dict) -> str:
    """가게 출처 글자 — 실데이터 · 모의 · 공공데이터."""
    return "실데이터" if m.get("real") else "모의" if m.get("simulated") else "공공데이터"

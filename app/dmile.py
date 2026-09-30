"""D마일(대구체인 마일리지) 게이트웨이 — 봉사·지역화폐 확장의 연결 지점.

제안서의 다음 단계는 봉사 활동 증명을 D마일로 적립하고, 급식 지원금처럼 지정 가맹점에서 쓰는 것이다.
대구체인의 D마일 API 명세는 아직 받지 못했다. 그래서
  - `DMileGateway`         World 가 마일리지에 기대는 연산 세 가지(적립 · 잔액 · 사용)
  - `MockDMileGateway`     메모리 장부. 테스트와 화면 설명용
  - `DaeguChainDMileGateway`  HTTP 호출 뼈대. 경로·메서드는 `_ENDPOINTS` 한 곳, 응답 해석은 `_map_response` 한 곳에
                           모아 두어 명세를 받으면 그 두 곳만 고친다
아직 시연 흐름에는 연결하지 않았다(describe_adapters 가 상태만 보고한다). 가명은 급식 지원금과 같은 사업 전용
가명 번호를 쓰며, INFO 로그에 가명과 점수를 함께 남기지 않는다(둘이 합쳐지면 적립 이력이 사람과 이어질 수 있다).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from .adapters import AdapterNotConfigured

log = logging.getLogger("daegu-wallet.dmile")


@runtime_checkable
class DMileGateway(Protocol):
    def credit(self, pseudonym: str, points: int, reason: str) -> dict: ...

    def balance(self, pseudonym: str) -> int: ...

    def redeem(self, pseudonym: str, points: int, merchant_ref: str) -> dict: ...


def _check_points(points: int) -> None:
    if not isinstance(points, int) or isinstance(points, bool) or points <= 0:
        raise ValueError("마일리지는 1점 이상의 정수여야 합니다.")


@dataclass
class MockDMileGateway:
    """메모리 장부. 호출 기록(calls)을 남겨 테스트가 순서를 확인할 수 있다."""

    ledger: dict = field(default_factory=dict)   # 가명 → 잔액
    calls: list = field(default_factory=list)
    name: str = "모의 D마일 (메모리 장부)"

    def credit(self, pseudonym: str, points: int, reason: str) -> dict:
        _check_points(points)
        self.ledger[pseudonym] = self.ledger.get(pseudonym, 0) + points
        rec = {"op": "credit", "pseudonym": pseudonym, "points": points, "reason": reason, "at": int(time.time())}
        self.calls.append(rec)
        return {"ok": True, "balance": self.ledger[pseudonym], "ref": f"mock-credit-{len(self.calls)}", "mock": True}

    def balance(self, pseudonym: str) -> int:
        self.calls.append({"op": "balance", "pseudonym": pseudonym, "at": int(time.time())})
        return self.ledger.get(pseudonym, 0)

    def redeem(self, pseudonym: str, points: int, merchant_ref: str) -> dict:
        _check_points(points)
        have = self.ledger.get(pseudonym, 0)
        if have < points:
            raise ValueError(f"마일리지가 부족합니다(잔액 {have:,}점, 요청 {points:,}점).")
        self.ledger[pseudonym] = have - points
        rec = {"op": "redeem", "pseudonym": pseudonym, "points": points, "merchant_ref": merchant_ref, "at": int(time.time())}
        self.calls.append(rec)
        return {"ok": True, "balance": self.ledger[pseudonym], "ref": f"mock-redeem-{len(self.calls)}", "mock": True}


class DaeguChainDMileGateway:
    """대구체인 D마일 HTTP 게이트웨이(뼈대). 명세를 받으면 _ENDPOINTS 와 _map_response 만 고친다.

    경로와 필드 이름은 **추정값**이다. 실제 명세와 다르면 여기서만 바꾼다.
    """

    # 연산 → (HTTP 메서드, 경로). {pseudonym} 은 호출 때 채운다.
    _ENDPOINTS = {
        "credit": ("POST", "/v1/mileage/credit"),
        "balance": ("GET", "/v1/mileage/{pseudonym}/balance"),
        "redeem": ("POST", "/v1/mileage/redeem"),
    }
    name = "대구체인 D마일 API"

    def __init__(self, base_url: str, api_key: str, timeout: float = 10):
        if not base_url or not api_key:
            raise AdapterNotConfigured("D마일 게이트웨이 설정이 없습니다(API 확보 대기). .env 에 DAEGUCHAIN_API_URL, "
                                       "DAEGUCHAIN_API_KEY 를 채워 주세요. 비워 두면 모의 게이트웨이를 씁니다.")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.timeout = timeout

    # ── 연산 ─────────────────────────────────────────

    def credit(self, pseudonym: str, points: int, reason: str) -> dict:
        _check_points(points)
        log.info("D마일 적립 요청 (%d점)", points)  # 가명은 함께 남기지 않는다
        return self._call("credit", pseudonym, json={"pseudonym": pseudonym, "points": points, "reason": reason})

    def balance(self, pseudonym: str) -> int:
        return int(self._call("balance", pseudonym)["balance"])

    def redeem(self, pseudonym: str, points: int, merchant_ref: str) -> dict:
        _check_points(points)
        log.info("D마일 사용 요청 (%d점, 가맹점 %s)", points, merchant_ref)
        return self._call("redeem", pseudonym, json={"pseudonym": pseudonym, "points": points, "merchant_ref": merchant_ref})

    # ── 내부 ─────────────────────────────────────────

    def _call(self, op: str, pseudonym: str, json: dict = None) -> dict:
        import httpx

        method, path = self._ENDPOINTS[op]
        url = self.base_url + path.format(pseudonym=pseudonym)
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.request(method, url, headers=headers, json=json)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"D마일 API 호출 실패({op}): {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise RuntimeError(f"D마일 API 오류({op}): HTTP {resp.status_code}")
        return self._map_response(op, resp.json())

    @staticmethod
    def _map_response(op: str, payload: dict) -> dict:
        """응답을 우리 형식으로. 필드 이름은 추정값 — 명세를 받으면 여기서 맞춘다."""
        if op == "balance":
            return {"balance": int(payload.get("balance", payload.get("points", 0)))}
        return {"ok": bool(payload.get("ok", payload.get("success", True))),
                "balance": int(payload.get("balance", 0)), "ref": str(payload.get("ref", payload.get("txId", ""))), "mock": False}


def make_gateway(settings) -> DMileGateway:
    """DAEGUCHAIN_API_URL 이 있으면 실제 게이트웨이, 없으면 모의 장부."""
    if settings.daeguchain_api_url:
        return DaeguChainDMileGateway(settings.daeguchain_api_url, settings.daeguchain_api_key)
    return MockDMileGateway()


def describe(settings) -> dict:
    configured = bool(settings.daeguchain_api_url and settings.daeguchain_api_key)
    return {
        "mode": "daeguchain" if settings.daeguchain_api_url else "mock",
        "name": DaeguChainDMileGateway.name if settings.daeguchain_api_url else MockDMileGateway.name,
        "kind": "http-api" if settings.daeguchain_api_url else "in-memory",
        "status": ("설정됨" if configured else "DAEGUCHAIN_API_KEY 필요") if settings.daeguchain_api_url else "API 확보 대기 (모의)",
        "configured": configured,
        "wired": False,   # 시연 흐름에는 아직 연결하지 않았다
    }

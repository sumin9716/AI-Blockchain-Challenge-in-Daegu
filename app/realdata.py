"""실데이터 적재 — 합성 한 달치 거래를 실제 결제 내역(대구로 등)으로 바꾸는 입구.

DIP 빅데이터활용센터의 대구로 거래 데이터(CHILD_GBN 포함)가 반출 승인되면, 파일과 매핑만 바꿔서
같은 부정사용 탐지기(app/fraud.py)에 넣는다. 아무도 아직 그 파일을 받지 못했으므로
`default_mapping()` 의 컬럼명은 **추정값**이다. 실제 헤더를 보고 매핑 JSON에서 고친다.

정규 필드
  tx_id     결제 식별자(승인번호). 없으면 행 번호로 만든다
  subject   가명 키의 원본 — 카드 토큰·회원 ID. 메모리 밖으로 나가지 않는다
  shop_id   가맹점 식별자
  amount    금액(원)
  paid_at   ISO 8601 · epoch 초(밀리초) · "YYYY-MM-DD HH:MM:SS"(KST) · "YYYYMMDDHHMMSS"
  child_gbn (선택) 아동 수·구분 코드 → 1·2·3 버킷
  shop_name · shop_type · gungu (선택) 가맹점 표시용

개인정보 정책
  - 매핑에 없는 컬럼은 CSV 파서의 행 dict 밖으로 읽지 않는다. 행은 필드를 뽑은 즉시 버린다.
  - subject 는 HMAC-SHA256(가명 키, subject) 의 앞 40자리 hex 를 "0x" 뒤에 붙인 주소꼴 가명으로 바꾼다.
    원본 subject 는 어떤 결과·보고서·예외 메시지·로그에도 쓰지 않는다.
  - 가명 키는 인자 → 환경변수 REAL_PSEUDONYM_KEY → 실행마다 새 난수 순으로 정한다.
    난수 키면 실행 간 가명이 달라지므로(연결 불가) 보고서에 표시한다.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import secrets
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Optional, Union
from zoneinfo import ZoneInfo

from app import fraud

ENV_CSV = "REAL_PAYMENTS_CSV"
ENV_MAP = "REAL_PAYMENTS_MAP"
ENV_KEY = "REAL_PSEUDONYM_KEY"

REQUIRED = ("subject", "shop_id", "amount", "paid_at")
OPTIONAL = ("tx_id", "child_gbn", "shop_name", "shop_type", "gungu")
CANONICAL = REQUIRED + OPTIONAL
DEFAULT_PREFIX = "real:"
DEFAULT_TZ = "Asia/Seoul"
DROP_REASONS = ("subject", "shop", "amount", "time", "duplicate_tx")

_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
                 "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z",
                 "%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y%m%d %H%M%S", "%Y.%m.%d %H:%M:%S")


class RealDataset(NamedTuple):
    payments: list       # fraud.Payment, source="real"
    children: dict       # 가명 주소 → 아동 수(1..3). child_gbn 을 모르면 비어 있다
    merchants: dict      # shop_id → {"shop_id", "name", "type", "gungu", "real": True}
    report: dict         # 집계만. 원본 subject 는 없다


def default_mapping() -> dict:
    """DIP 대구로 반출본의 컬럼명 **추정**. 실제 파일 헤더를 확인하기 전까지는 맞다고 가정하지 않는다."""
    return {
        "note": "DIP 빅데이터활용센터 대구로 반출본 컬럼명 추정값 — 실제 헤더를 보고 columns 를 고친다",
        "columns": {
            "tx_id": "승인번호",
            "subject": "회원식별키",
            "shop_id": "가맹점ID",
            "shop_name": "가맹점명",
            "shop_type": "업종명",
            "gungu": "구군",
            "amount": "승인금액",
            "paid_at": "승인일시",
            "child_gbn": "CHILD_GBN",
        },
        # 원본 코드 → 지원 대상 아동 수 버킷. 목록에 없는 코드는 '모름'으로 두고 아동 수 특징에서 뺀다
        "child_gbn_values": {"1": 1, "2": 2, "3": 3},
        "shop_id_prefix": DEFAULT_PREFIX,
        "timezone": DEFAULT_TZ,
    }


def load_mapping(mapping: Union[None, str, Path, dict]) -> dict:
    """None → 추정 매핑, 경로 → JSON 파일, dict → 그대로. columns 안의 필수 필드가 없으면 ValueError."""
    if mapping is None:
        m = default_mapping()
    elif isinstance(mapping, dict):
        m = dict(mapping)
    else:
        m = json.loads(Path(mapping).read_text(encoding="utf-8"))
    cols = m.get("columns")
    if not isinstance(cols, dict):
        raise ValueError("매핑 JSON에 'columns' 객체가 없습니다 (정규 필드 → 원본 컬럼명)")
    missing = [k for k in REQUIRED if not cols.get(k)]
    if missing:
        raise ValueError(f"매핑 columns 에 필수 필드가 없습니다: {', '.join(missing)}")
    m["columns"] = {k: v for k, v in cols.items() if k in CANONICAL and v}
    m.setdefault("shop_id_prefix", DEFAULT_PREFIX)
    m.setdefault("timezone", DEFAULT_TZ)
    m["child_gbn_values"] = {str(k): int(v) for k, v in (m.get("child_gbn_values") or {}).items()}
    return m


def pseudonym(key: bytes, subject: str) -> str:
    """HMAC-SHA256 앞 160비트 → 주소꼴 가명. 키를 모르면 원본으로 되돌릴 수 없다."""
    return "0x" + hmac.new(key, subject.encode("utf-8"), hashlib.sha256).hexdigest()[:40]


def key_from_env() -> Optional[bytes]:
    """REAL_PSEUDONYM_KEY — 32자리 이상 hex 면 바이트로, 아니면 문자열 그대로 키로 쓴다."""
    raw = os.environ.get(ENV_KEY, "").strip()
    if not raw:
        return None
    h = raw.removeprefix("0x")
    if len(h) >= 32 and len(h) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in h):
        return bytes.fromhex(h)
    return raw.encode("utf-8")


# ── 파싱 ───────────────────────────────────────────────


def _text(v) -> str:
    return "" if v is None else str(v).strip()


def parse_amount(text: str) -> int:
    s = _text(text).replace(",", "").replace("원", "").strip()
    if not s:
        raise ValueError("빈 금액")
    v = float(s)
    if v <= 0 or v != int(v):
        raise ValueError("금액이 양의 정수가 아님")
    return int(v)


def parse_time(text: str, tz: ZoneInfo) -> int:
    s = _text(text)
    if not s:
        raise ValueError("빈 시각")
    if s.isdigit():
        if len(s) == 10:
            return int(s)
        if len(s) == 13:
            return int(s) // 1000
        if len(s) == 8:
            raise ValueError("날짜만 있고 시각이 없음")  # 시간대 특징을 못 쓰므로 버린다
    d = None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        for fmt in _TIME_FORMATS:
            try:
                d = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
    if d is None:
        raise ValueError("시각 형식을 알 수 없음")
    if d.tzinfo is None:
        d = d.replace(tzinfo=tz)
    return int(d.timestamp())


def _child_bucket(code: str, values: dict) -> Optional[int]:
    c = _text(code)
    if not c:
        return None
    if values:
        v = values.get(c)
    else:
        v = int(c) if c.isdigit() else None
    return v if v in (1, 2, 3) else None


def _read_rows(path: Path) -> tuple:
    """CSV(utf-8-sig → cp949) 또는 JSON 배열. (행 iterable, 헤더, 형식, 인코딩)"""
    raw = path.read_bytes()
    try:
        text, enc = raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        text, enc = raw.decode("cp949"), "cp949"
    stripped = text.lstrip()
    if not stripped:
        raise ValueError(f"파일이 비어 있습니다: {path.name}")
    if path.suffix.lower() == ".json" or stripped[:1] in ("[", "{"):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("records") or data.get("rows") or data.get("data") or []
        if not isinstance(data, list):
            raise ValueError("JSON 입력은 객체 배열이어야 합니다")
        header = sorted({k for r in data if isinstance(r, dict) for k in r})
        return data, header, "json", enc
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    reader.fieldnames = header
    return reader, header, "csv", enc


# ── 적재 ───────────────────────────────────────────────


def load_payments(path: Union[str, Path], mapping: Union[None, str, Path, dict] = None, *,
                  pseudonym_key: Optional[bytes] = None) -> RealDataset:
    """실제 결제 파일을 탐지 입력으로 바꾼다. 결과 어디에도 원본 subject 는 없다."""
    path = Path(path)
    m = load_mapping(mapping)
    cols = m["columns"]
    tz = ZoneInfo(m["timezone"])
    prefix = m["shop_id_prefix"]
    gbn_values = m["child_gbn_values"]

    env_key = key_from_env()
    if pseudonym_key is not None:
        key, key_source = pseudonym_key, "given"
    elif env_key is not None:
        key, key_source = env_key, "env"
    else:
        key, key_source = secrets.token_bytes(32), "random"

    rows, header, fmt, enc = _read_rows(path)
    absent = [(k, c) for k, c in cols.items() if c not in header]
    if absent:
        raise ValueError("매핑된 컬럼이 파일 헤더에 없습니다: "
                         + ", ".join(f"{c}({k})" for k, c in absent) + f" — 파일 헤더: {header}")

    payments: list = []
    children_raw: dict = {}
    merchants: dict = {}
    dropped: Counter = Counter()
    seen_tx: set = set()
    rows_in = 0
    for i, row in enumerate(rows, 1):
        rows_in += 1

        def get(k: str, row: dict = row) -> str:
            return _text(row.get(cols[k])) if k in cols else ""  # 매핑된 컬럼만 읽는다

        subject = get("subject")
        if not subject:
            dropped["subject"] += 1
            continue
        raw_shop = get("shop_id")
        if not raw_shop:
            dropped["shop"] += 1
            continue
        try:
            amount = parse_amount(get("amount"))
        except ValueError:
            dropped["amount"] += 1
            continue
        try:
            ts = parse_time(get("paid_at"), tz)
        except ValueError:
            dropped["time"] += 1
            continue
        tx = get("tx_id") or f"real-{i}"
        if tx in seen_tx:
            dropped["duplicate_tx"] += 1
            continue
        seen_tx.add(tx)

        benef = pseudonym(key, subject)
        shop_id = prefix + raw_shop
        payments.append(fraud.Payment(tx=tx, beneficiary=benef, shop_id=shop_id, amount=amount, ts=ts, source="real"))
        if shop_id not in merchants:
            merchants[shop_id] = {"shop_id": shop_id, "name": get("shop_name") or shop_id,
                                  "type": get("shop_type") or "기타", "gungu": get("gungu"), "real": True}
        bucket = _child_bucket(get("child_gbn"), gbn_values) if "child_gbn" in cols else None
        if bucket is not None:
            children_raw[benef] = max(children_raw.get(benef, 0), bucket)  # 값이 엇갈리면 큰 쪽 (초과 판정을 보수적으로)

    payments.sort(key=lambda p: p.ts)
    if payments:
        start = datetime.fromtimestamp(payments[0].ts, fraud.KST).isoformat()
        end = datetime.fromtimestamp(payments[-1].ts, fraud.KST).isoformat()
    else:
        start = end = None
    children = dict(children_raw)
    report = {
        "source_file": path.name,
        "format": fmt,
        "encoding": enc,
        "rows_in": rows_in,
        "rows_out": len(payments),
        "dropped": {k: dropped[k] for k in DROP_REASONS if dropped[k]},
        "date_range": [start, end],
        "merchants": len(merchants),
        "beneficiaries": len({p.beneficiary for p in payments}),
        "children_known": bool(children),
        "children_covered": len(children),
        "pseudonym_key_source": key_source,
        "pseudonym_note": ("실행마다 새 난수 키를 썼습니다. 다른 실행과 가명이 이어지지 않습니다 — "
                           f"이어지게 하려면 {ENV_KEY} 를 설정하세요." if key_source == "random" else
                           "가명 키는 저장하지 않습니다. 원본 subject 는 메모리 밖으로 나가지 않았습니다."),
        "mapping_used": {"columns": dict(cols), "child_gbn_values": dict(gbn_values),
                         "shop_id_prefix": prefix, "timezone": m["timezone"]},
        "guess": "컬럼명은 DIP 반출본 추정값" if mapping is None else None,
    }
    return RealDataset(payments, children, merchants, report)


def window_end(ds: RealDataset) -> int:
    """탐지 창의 끝 — 마지막 결제 시각. 월말 특징이 실제 데이터의 마지막 날을 기준으로 잡히게 한다."""
    return ds.payments[-1].ts if ds.payments else 0


# ── 서버 연결용 ─────────────────────────────────────────


def configured() -> bool:
    return bool(os.environ.get(ENV_CSV, "").strip())


def load_from_env() -> Optional[RealDataset]:
    """REAL_PAYMENTS_CSV(필수) · REAL_PAYMENTS_MAP(선택) · REAL_PSEUDONYM_KEY(선택) 로 적재. 설정이 없으면 None."""
    if not configured():
        return None
    csv_path = os.environ[ENV_CSV].strip()
    map_path = os.environ.get(ENV_MAP, "").strip() or None
    return load_payments(csv_path, map_path)

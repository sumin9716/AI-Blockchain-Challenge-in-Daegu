"""공공데이터를 받아 data/snapshots/ 에 정규화된 JSON으로 저장한다.

  python scripts/fetch_public_data.py mealcard-file   # 키 없이: 공공데이터포털 파일데이터(2022-11-01 기준)
  python scripts/fetch_public_data.py mealcard-api    # 키 필요: 최신 가맹점(휴·폐업 상태 포함)
  python scripts/fetch_public_data.py welfare-api     # 키 필요: 복지로 지자체 복지서비스(대구)

키는 .env 의 DATA_GO_KR_SERVICE_KEY (공공데이터포털 > 마이페이지 > 일반 인증키, Decoding 값).

저장 원칙: 가맹점 대표자명·전화번호·사업자번호는 받자마자 버린다. 이 서비스에 필요 없는 정보이기 때문이다.
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SNAP = ROOT / "data" / "snapshots"
UA = {"User-Agent": "daegu-wallet-prototype/0.1 (AI Blockchain Challenge in Daegu)"}

SHOP_TYPE = {"10": "일반음식점", "20": "편의점", "30": "기타"}
BS_TYPE = {
    "10": "치킨/찜닭", "11": "중식", "12": "분식", "13": "한식", "14": "찜/탕", "15": "피자", "16": "족발/보쌈",
    "17": "패스트푸드", "18": "돈까스/일식", "19": "도시락/죽", "20": "카페/디저트", "21": "아시안/양식",
    "22": "반찬/신선", "23": "편의점",
}
JOB_STATE = {"01": "계속", "02": "휴업", "03": "폐업"}
MEAL_TIME = {"1": "아침", "3": "점심", "5": "저녁"}


def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def normalize_merchant(r: dict) -> dict:
    """CSV 헤더(한글)와 API 필드(영문)를 같은 형태로 맞춘다. 개인정보 컬럼은 여기서 버린다."""
    g = lambda *keys: next((str(r[k]).strip() for k in keys if r.get(k) not in (None, "")), "")
    split = lambda s: [x for x in s.replace(",", "+").split("+") if x]
    lat, lon = g("위도", "shopLat"), g("경도", "shopLon")
    return {
        "shop_id": g("가맹점ID", "shopId"),
        "name": g("가맹점명", "shopName"),
        "type": SHOP_TYPE.get(g("가맹점유형코드", "shopType"), "기타"),
        "gungu": g("시군구명", "gunguName"),
        "road_address": g("소재지도로명주소", "shopRoadAddr"),
        "franchise": g("프랜차이즈명", "coFrNm") or None,
        "categories": [BS_TYPE.get(c, c) for c in split(g("음식점분류", "shopBsType"))],
        "meal_times": [MEAL_TIME.get(c, c) for c in split(g("아침점심저녁구분", "mealType"))],
        "delivery": g("배달가능여부", "deliverYn") == "Y",
        "business_state": JOB_STATE.get(g("사업자상태", "coJobSt"), "미상"),
        "lat": float(lat) if lat else None,
        "lon": float(lon) if lon else None,
        "managed_by": g("관리기관", "mngGoNm"),
        "as_of": g("데이터기준일자", "insDate")[:10],
    }


class FetchError(SystemExit):
    """API가 오류를 돌려줬다. 기존 스냅샷은 건드리지 않는다."""


def _gateway_error(text: str) -> str | None:
    """공공데이터포털 게이트웨이 오류(인증키 미등록·트래픽 초과 등)는 XML/JSON 모두 cmmMsgHeader 로 온다."""
    if "cmmMsgHeader" not in text:
        return None
    import re

    code = re.search(r"returnReasonCode\W+(\d+)", text)
    msg = re.search(r"returnAuthMsg\W+([^<\"]+)", text) or re.search(r"errMsg\W+([^<\"]+)", text)
    return f"{msg.group(1).strip() if msg else '알 수 없는 오류'} (코드 {code.group(1) if code else '?'})"


def save(name: str, records: list, source: dict) -> None:
    if not records:
        raise FetchError(f"받은 데이터가 0건이라 {name} 을 저장하지 않았습니다. 기존 파일은 그대로입니다.")
    SNAP.mkdir(parents=True, exist_ok=True)
    out = SNAP / name
    out.write_text(json.dumps({
        "source": source,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(records),
        "records": records,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(records):,}건 → {out.relative_to(ROOT)}")


# ── 급식카드 가맹점: 파일데이터(키 불필요) ─────────────────


def mealcard_file() -> None:
    page = "https://www.data.go.kr/data/15109950/fileData.do"
    with httpx.Client(timeout=60, headers={**UA, "Referer": page}, follow_redirects=True) as c:
        meta = c.post(
            "https://www.data.go.kr/tcs/dss/selectFileDataDownload.do",
            data={"publicDataDetailPk": "uddi:1f78fe49-78b4-4784-a5f0-e2c8a60515b4", "publicDataPk": "15109950",
                  "atchFileId": "", "fileDetailSn": "1", "publicDataTyCode": "PR0051"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        ).json()
        file_id, sn = meta["atchFileId"], meta["fileDetailSn"]
        limit = c.post("https://www.data.go.kr/cmm/cmm/check-limit.json", data={"atchFileId": file_id, "fileDetailSn": sn}).json()
        if limit.get("needCaptcha"):
            sys.exit(f"공공데이터포털이 보안문자를 요구합니다. 브라우저에서 직접 받아 주세요: {page}\n"
                     "받은 CSV 경로를 인자로 주면 변환만 합니다: python scripts/fetch_public_data.py mealcard-file <파일.csv>")
        raw = c.get("https://www.data.go.kr/cmm/cmm/fileDownload.do",
                    params={"atchFileId": file_id, "fileDetailSn": sn, "dataNm": "대구광역시_아동급식카드가맹점정보"}).content
    _convert_mealcard_csv(raw, page)


def _convert_mealcard_csv(raw: bytes, page: str) -> None:
    text = raw.decode("cp949") if not raw.startswith(b"\xef\xbb\xbf") else raw.decode("utf-8-sig")
    records = [normalize_merchant(r) for r in csv.DictReader(io.StringIO(text))]
    save("daegu_mealcard_merchants.json", records, {
        "name": "대구광역시_아동급식카드가맹점정보", "provider": "대구광역시 교육청소년과",
        "portal": page, "kind": "파일데이터", "license": "이용허락범위 제한 없음",
        "dropped_columns": ["전화번호", "사업자번호", "종사업자번호", "대표자명"],
    })


# ── 급식카드 가맹점: 오픈API(키 필요) ─────────────────────


def mealcard_api(key: str) -> None:
    url = "https://apis.data.go.kr/6270000/dgMealCardShop/getShopList"
    records, page = [], 1
    with httpx.Client(timeout=60, headers=UA) as c:
        while True:
            body = _call_json(c, url, {"serviceKey": key, "type": "json", "numOfRows": 1000, "pageNo": page})
            items = _items(body)
            records += [normalize_merchant(i) for i in items]
            total = int(body.get("totalCount") or 0)
            print(f"  {page}쪽: 누적 {len(records):,}/{total:,}")
            if not items or len(records) >= total:
                break
            page += 1
            time.sleep(0.2)
    save("daegu_mealcard_merchants.json", records, {
        "name": "대구광역시_아동급식카드가맹점정보조회서비스", "provider": "대구광역시",
        "portal": "https://www.data.go.kr/data/15109168/openapi.do", "kind": "오픈API",
        "dropped_columns": ["shopTel", "coRegNo", "coSubRegNo", "coOwnNm"],
    })


# ── 복지로 지자체 복지서비스(키 필요) ─────────────────────


def welfare_api(key: str) -> None:
    base = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations"
    records, page = [], 1
    with httpx.Client(timeout=60, headers=UA) as c:
        while True:
            body = _call_xml(c, f"{base}/LcgvWelfarelist",
                             {"serviceKey": key, "pageNo": page, "numOfRows": 500, "ctpvNm": "대구광역시"})
            items = body["items"]
            records += items
            print(f"  {page}쪽: 누적 {len(records):,}/{body['total']:,}")
            if not items or len(records) >= body["total"]:
                break
            page += 1
            time.sleep(0.2)
    save("daegu_welfare_services.json", records, {
        "name": "한국사회보장정보원_지자체복지서비스", "provider": "한국사회보장정보원(복지로)",
        "portal": "https://www.data.go.kr (검색: 한국사회보장정보원_지자체복지서비스)", "kind": "오픈API",
        "filter": {"ctpvNm": "대구광역시"},
    })


KEY_HINT = "인증키가 활용신청 승인된 키인지, Decoding 키를 넣었는지 확인하세요. 승인 직후에는 반영까지 시간이 걸릴 수 있습니다."


def _call_json(client: httpx.Client, url: str, params: dict) -> dict:
    res = client.get(url, params=params)
    gw = _gateway_error(res.text)
    if gw:
        raise FetchError(f"API 인증 오류: {gw}\n{KEY_HINT}")
    if res.status_code != 200 or not res.text.lstrip().startswith("{"):
        raise FetchError(f"API 호출 실패 (HTTP {res.status_code}): {res.text[:300]}\n{KEY_HINT}")
    data = res.json()
    root = data.get("response", data)
    header = root.get("header", {})
    if str(header.get("resultCode", "00")) not in ("00", "0"):
        raise FetchError(f"API 오류 {header.get('resultCode')}: {header.get('resultMsg')}")
    return root.get("body", root)


def _items(body: dict) -> list:
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or []
    return [items] if isinstance(items, dict) else items


def _call_xml(client: httpx.Client, url: str, params: dict) -> dict:
    import xml.etree.ElementTree as ET

    res = client.get(url, params=params)
    gw = _gateway_error(res.text)
    if gw:
        raise FetchError(f"API 인증 오류: {gw}\n{KEY_HINT}")
    if res.status_code != 200:
        raise FetchError(f"API 호출 실패 (HTTP {res.status_code}): {res.text[:300]}")
    try:
        root = ET.fromstring(res.content)
    except ET.ParseError:
        raise FetchError(f"응답을 해석할 수 없습니다: {res.text[:300]}") from None
    code = root.findtext(".//resultCode")
    if code not in (None, "0", "00"):
        raise FetchError(f"API 오류 {code}: {root.findtext('.//resultMessage') or root.findtext('.//resultMsg')}")
    items = [{child.tag: (child.text or "").strip() for child in node} for node in root.iter("servList")]
    return {"items": items, "total": int(root.findtext(".//totalCount") or 0)}


def main() -> None:
    load_env()
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "mealcard-file":
        if len(sys.argv) > 2:
            _convert_mealcard_csv(Path(sys.argv[2]).read_bytes(), "https://www.data.go.kr/data/15109950/fileData.do")
        else:
            mealcard_file()
    elif cmd in ("mealcard-api", "welfare-api"):
        key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
        if not key:
            sys.exit(".env 에 DATA_GO_KR_SERVICE_KEY 를 넣어 주세요.")
        (mealcard_api if cmd == "mealcard-api" else welfare_api)(key)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()

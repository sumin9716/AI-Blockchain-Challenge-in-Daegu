"""공공데이터 API가 오류를 돌려줄 때 기존 스냅샷을 망가뜨리지 않는지 확인한다.
응답 본문은 2026-09-16 실제로 잘못된 키로 호출해 받은 그대로다."""
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch_public_data", ROOT / "scripts" / "fetch_public_data.py")
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)

XML_UNREGISTERED = """<?xml version="1.0" encoding="UTF-8"?>
<OpenAPI_ServiceResponse>
<cmmMsgHeader>
  <errMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</errMsg>
  <returnAuthMsg>등록되지 않은 서비스키</returnAuthMsg>
  <returnReasonCode>30</returnReasonCode>
</cmmMsgHeader>
</OpenAPI_ServiceResponse>"""
JSON_UNREGISTERED = json.dumps({"OpenAPI_ServiceResponse": {"cmmMsgHeader": {
    "errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnAuthMsg": "등록되지 않은 서비스키", "returnReasonCode": "30"}}},
    ensure_ascii=False)


def client(status, body, ctype):
    return httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(status, text=body, headers={"content-type": ctype})))


@pytest.mark.parametrize("status", [403, 200])
def test_xml_gateway_error_stops(status):
    with pytest.raises(fetch.FetchError) as e:
        fetch._call_xml(client(status, XML_UNREGISTERED, "application/xml"), "https://x/LcgvWelfarelist", {})
    assert "등록되지 않은 서비스키" in str(e.value) and "30" in str(e.value)


@pytest.mark.parametrize("status", [403, 200])
def test_json_gateway_error_stops(status):
    with pytest.raises(fetch.FetchError) as e:
        fetch._call_json(client(status, JSON_UNREGISTERED, "application/json"), "https://x/getShopList", {})
    assert "등록되지 않은 서비스키" in str(e.value)


def test_empty_result_never_overwrites_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "SNAP", tmp_path)
    existing = tmp_path / "daegu_welfare_services.json"
    existing.write_text('{"records": [1]}', encoding="utf-8")
    with pytest.raises(fetch.FetchError):
        fetch.save("daegu_welfare_services.json", [], {})
    assert existing.read_text(encoding="utf-8") == '{"records": [1]}'


def test_valid_welfare_xml_is_parsed():
    body = """<response><resultCode>0</resultCode><totalCount>1</totalCount>
      <servList><servId>WLF1</servId><servNm>아동급식 지원</servNm><sggNm>서구</sggNm></servList></response>"""
    out = fetch._call_xml(client(200, body, "application/xml"), "https://x", {})
    assert out == {"items": [{"servId": "WLF1", "servNm": "아동급식 지원", "sggNm": "서구"}], "total": 1}


def test_empty_real_snapshot_falls_back_to_sample(tmp_path, monkeypatch):
    from app import matching

    (tmp_path / "data" / "snapshots").mkdir(parents=True)
    (tmp_path / "data" / "samples").mkdir(parents=True)
    (tmp_path / "data" / "snapshots" / "daegu_welfare_services.json").write_text('{"source": {}, "records": []}', encoding="utf-8")
    sample = (ROOT / "data" / "samples" / "daegu_welfare_services.sample.json").read_text(encoding="utf-8")
    (tmp_path / "data" / "samples" / "daegu_welfare_services.sample.json").write_text(sample, encoding="utf-8")
    monkeypatch.setattr(matching, "ROOT", tmp_path)
    records, source = matching.load_services()
    assert len(records) == 8 and source["sample"] is True

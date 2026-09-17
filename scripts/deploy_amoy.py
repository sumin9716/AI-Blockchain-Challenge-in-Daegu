"""Polygon Amoy 테스트넷에 컨트랙트를 배포하고 서구청·가맹점 화이트리스트를 등록한다.

준비
  1) 테스트넷 전용 새 지갑을 만든다 (실제 자산이 든 지갑을 쓰지 말 것).
       .venv/bin/python -c "from eth_account import Account; a=Account.create(); print(a.address, a.key.hex())"
  2) Polygon Amoy 파우셋에서 그 주소로 테스트 POL을 받는다.
  3) .env 에 OPERATOR_PRIVATE_KEY=<키>, RPC_URL, EXPLORER_URL 을 넣는다.
실행
  .venv/bin/python scripts/deploy_amoy.py
  → deployments/amoy.json (주소·트랜잭션 해시), deployments/amoy.issuer.json (서구청 발급키 — 공유 금지)
그다음 .env 에 CHAIN_MODE=rpc 로 바꾸고 서버를 켜면 모든 기록이 테스트넷에 남는다.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eth_account import Account  # noqa: E402
from web3 import Web3  # noqa: E402

from app import sdjwt  # noqa: E402
from app.chain import Chain, to_bytes32  # noqa: E402
from app.config import ROOT, load_settings  # noqa: E402
from app.world import IssuerOffice, MerchantDirectory  # noqa: E402

MIN_BALANCE_POL = 0.5


def main() -> None:
    s = load_settings()
    if not s.operator_private_key:
        sys.exit(__doc__)
    w3 = Web3(Web3.HTTPProvider(s.rpc_url, request_kwargs={"timeout": 30}))
    if not w3.is_connected():
        sys.exit(f"RPC에 연결할 수 없습니다: {s.rpc_url}")
    acct = Account.from_key(s.operator_private_key)
    balance = w3.eth.get_balance(acct.address)
    print(f"네트워크 chain {w3.eth.chain_id} · 배포 계정 {acct.address} · 잔액 {Web3.from_wei(balance, 'ether')} POL")
    if balance < Web3.to_wei(MIN_BALANCE_POL, "ether"):
        sys.exit(f"테스트 POL이 부족합니다(최소 {MIN_BALANCE_POL}). Polygon Amoy 파우셋에서 {acct.address} 로 받아 주세요.")

    dep_file = s.deployment_file
    issuer_file = dep_file.with_name(f"{s.network}.issuer.json")
    if dep_file.exists():
        sys.exit(f"이미 배포 기록이 있습니다: {dep_file.relative_to(ROOT)} — 새로 배포하려면 파일을 옮긴 뒤 다시 실행하세요.")

    roles = {"governor": acct.address, "issuer": acct.address, "operator": acct.address}
    chain = Chain(w3, roles, None, None, network=s.network, explorer=s.explorer_url, signer=acct)
    valid_until = int(time.time()) + s.program_days * 86400

    chain.registry = chain._deploy("CredentialRegistry", [], acct.address)
    print(f"  CredentialRegistry {chain.registry.address}")
    chain.voucher = chain._deploy("PurposeVoucher", [s.program_name, chain.registry.address, acct.address, s.max_per_payment, valid_until], acct.address)
    print(f"  PurposeVoucher     {chain.voucher.address}")
    chain._index_errors()

    issuer = IssuerOffice(kid="daegu-seogu", name="대구광역시 서구청", gungu="서구")
    chain.transact("서구청을 발급기관 신뢰 목록에 등록",
                   chain.registry.functions.registerIssuer(issuer.issuer_id, acct.address, issuer.thumbprint, issuer.name), "governor")
    print("  서구청 신뢰 목록 등록")

    merchants = MerchantDirectory.load(s.whitelist_gungu)
    rows = merchants.eligible_for_whitelist()
    for i in range(0, len(rows), 100):
        chunk = rows[i:i + 100]
        chain.transact(
            f"공공데이터 가맹점 화이트리스트 반영 ({i + 1}–{i + len(chunk)})",
            chain.voucher.functions.setMerchants(
                [MerchantDirectory.address(m["shop_id"]) for m in chunk],
                [to_bytes32(f"mealcard:{m['shop_id']}") for m in chunk],
                [to_bytes32(m["type"]) for m in chunk],
                True,
            ),
            "operator",
        )
        print(f"  가맹점 {i + len(chunk)}/{len(rows)}")

    dep_file.parent.mkdir(exist_ok=True)
    dep_file.write_text(json.dumps({
        "network": s.network,
        "chain_id": w3.eth.chain_id,
        "CredentialRegistry": chain.registry.address,
        "PurposeVoucher": chain.voucher.address,
        "operator": acct.address,
        "valid_until": valid_until,
        "issuer_kid": issuer.kid,
        "whitelist_gungu": s.whitelist_gungu,
        "whitelist_shop_ids": [m["shop_id"] for m in rows],
        "deployed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "transactions": [{"label": t["label"], "hash": t["hash"], "explorer": t["explorer"]} for t in chain.log],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    issuer_file.write_text(json.dumps({"kid": issuer.kid, "private_jwk": sdjwt.private_jwk(issuer.key)}, indent=1), encoding="utf-8")
    print(f"\n완료 → {dep_file.relative_to(ROOT)}")
    for t in chain.log:
        print(f"  {t['label']}: {t['explorer']}")


if __name__ == "__main__":
    main()

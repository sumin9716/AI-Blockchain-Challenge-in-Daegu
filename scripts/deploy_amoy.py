"""테스트넷(기본 Polygon Amoy · 준비되면 대구체인)에 컨트랙트를 배포하고 서구청·가맹점 화이트리스트를 등록한다.

준비
  1) 테스트넷 전용 새 지갑을 만든다 (실제 자산이 든 지갑을 쓰지 말 것).
       .venv/bin/python -c "from eth_account import Account; a=Account.create(); print(a.address, a.key.hex())"
  2) 파우셋에서 그 주소로 테스트 코인을 받는다 (amoy: POL, https://faucet.polygon.technology).
  3) .env 에 OPERATOR_PRIVATE_KEY=<키> 를 넣는다. RPC_URL·EXPLORER_URL 은 비우면 NETWORK 프로필 값을 쓴다.
     대구체인은 DAEGUCHAIN_RPC_URL · DAEGUCHAIN_CHAIN_ID (· DAEGUCHAIN_EXPLORER_URL) 를 채워야 한다.
실행
  .venv/bin/python scripts/deploy_amoy.py                    # NETWORK(기본 amoy)
  .venv/bin/python scripts/deploy_amoy.py --network daeguchain
  → deployments/<network>.json (주소·배포 블록·트랜잭션), deployments/<network>.issuer.json (서구청 서명키 — 공유 금지)
그다음 .env 에 CHAIN_MODE=rpc (·NETWORK) 로 바꾸고 서버를 켜면 모든 기록이 그 체인에 남는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eth_account import Account  # noqa: E402
from web3 import Web3  # noqa: E402

from app import sdjwt  # noqa: E402
from app.chain import NETWORKS, Chain, http_web3, profile_for_settings, to_bytes32  # noqa: E402
from app.config import ROOT, Settings, load_settings  # noqa: E402
from app.world import IssuerOffice, MerchantDirectory, write_private  # noqa: E402

# 가스 추정(로컬 EVM 실측): 컨트랙트 2개 배포 + 서구청 등록 + 가맹점 259곳(100곳씩 3회) ≈ 15.3M gas.
# Amoy 는 우선순위 수수료 하한이 있어 30 gwei 로 잡으면 ≈ 0.46 POL, 시연(지급·결제·폐기·정지 등) ≈ 0.2 POL 이 더 든다.
# 파우셋은 하루 몇 POL 을 주므로 1 POL 이상을 요구해 배포 중간에 멈추지 않게 한다.
MIN_BALANCE_POL = 1.2


def deploy(chain: Chain, s: Settings, *, network: str, dep_file: Path, issuer_file: Path,
           say: Callable[[str], None] = print) -> dict:
    """배포 본체. `chain` 은 registry·voucher 가 비어 있고 signer 가 있는 Chain(테스트는 eth-tester 로 만든다).

    deployments/<network>.json 과 <network>.issuer.json 을 쓰고, 배포 기록(dict)을 돌려준다.
    """
    w3 = chain.w3
    acct_address = chain.roles["operator"]
    valid_until = int(time.time()) + s.program_days * 86400

    chain.registry = chain._deploy("CredentialRegistry", [], acct_address)
    deploy_block = int(chain.log[-1]["block"])
    say(f"  CredentialRegistry {chain.registry.address} (블록 {deploy_block})")
    chain.voucher = chain._deploy("PurposeVoucher", [s.program_name, chain.registry.address, acct_address, s.max_per_payment, valid_until], acct_address)
    say(f"  PurposeVoucher     {chain.voucher.address}")
    chain._index_errors()

    issuer = IssuerOffice(kid="daegu-seogu", name="대구광역시 서구청", gungu="서구")
    chain.transact("서구청을 발급기관 신뢰 목록에 등록",
                   chain.registry.functions.registerIssuer(issuer.issuer_id, acct_address, issuer.thumbprint, issuer.name), "governor")
    say("  서구청 신뢰 목록 등록")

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
        say(f"  가맹점 {i + len(chunk)}/{len(rows)}")

    dep = {
        "network": network,
        "chain_id": int(w3.eth.chain_id),
        "deploy_block": deploy_block,
        "CredentialRegistry": chain.registry.address,
        "PurposeVoucher": chain.voucher.address,
        "operator": acct_address,
        "valid_until": valid_until,
        "issuer_kid": issuer.kid,
        "whitelist_gungu": s.whitelist_gungu,
        "whitelist_shop_ids": [m["shop_id"] for m in rows],
        "deployed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_gas": sum(int(t["gas_used"]) for t in chain.log),
        "transactions": [{"label": t["label"], "hash": t["hash"], "block": t["block"], "gas_used": t["gas_used"],
                          "at": t["at"], "explorer": t["explorer"]} for t in chain.log],
    }
    dep_file.parent.mkdir(exist_ok=True)
    dep_file.write_text(json.dumps(dep, ensure_ascii=False, indent=1), encoding="utf-8")
    # 새 형식: 현재 키 + 모든 키(교체 이력) + 가명 번호 비밀. 서버가 키를 교체하면 이 파일을 다시 쓴다.
    write_private(issuer_file, json.dumps({
        "kid": issuer.kid, "private_jwk": sdjwt.private_jwk(issuer.key),
        "keys": [sdjwt.private_jwk(k) for k in issuer.keys.values()],
        "pseudonym_secret": issuer.secret.hex(),
    }, indent=1))   # 소유자만 읽는 파일(0600)
    return dep


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--network", choices=sorted(NETWORKS), help="배포할 네트워크 프로필 (기본 .env 의 NETWORK, 없으면 amoy)")
    a = ap.parse_args(argv)

    s = load_settings()
    if a.network and a.network != s.network:
        # NETWORK 를 바꾸면 RPC_URL·EXPLORER_URL 의 프로필 기본값도 그 네트워크 것이어야 한다 (명시한 env 값만 남긴다)
        s = replace(s, network=a.network, rpc_url=os.environ.get("RPC_URL", ""), explorer_url=os.environ.get("EXPLORER_URL", ""))
    profile = profile_for_settings(s)

    if s.network == "daeguchain" and not (profile["rpc_url"] and profile["chain_id"]):
        sys.exit("대구체인 연결 정보가 없습니다(API 확보 대기). .env 에 DAEGUCHAIN_RPC_URL, DAEGUCHAIN_CHAIN_ID "
                 "(선택: DAEGUCHAIN_EXPLORER_URL) 를 채운 뒤 다시 실행하세요. 절차: docs/ADAPTERS.md")
    if not profile["rpc_url"]:
        sys.exit(f"{profile['name']} 의 RPC 주소가 없습니다. RPC_URL 을 설정하세요.")
    if not s.operator_private_key:
        sys.exit(__doc__)

    w3 = http_web3(profile["rpc_url"])   # PoA 미들웨어 포함 — Polygon 블록은 extraData 가 길다
    if not w3.is_connected():
        sys.exit(f"RPC에 연결할 수 없습니다: {profile['rpc_url']}")
    chain_id = int(w3.eth.chain_id)
    if profile.get("chain_id") and chain_id != int(profile["chain_id"]):
        sys.exit(f"RPC 노드의 chain id({chain_id})가 {profile['name']} 프로필({profile['chain_id']})과 다릅니다. RPC_URL 을 확인하세요.")
    acct = Account.from_key(s.operator_private_key)
    balance = w3.eth.get_balance(acct.address)
    native = profile.get("native") or "코인"
    print(f"{profile['name']} · chain {chain_id} · 배포 계정 {acct.address} · 잔액 {Web3.from_wei(balance, 'ether')} {native}")
    if balance < Web3.to_wei(MIN_BALANCE_POL, "ether"):
        hint = f"파우셋({profile['faucet']})에서 {acct.address} 로 받아 주세요." if profile.get("faucet") else "운영 계정에 코인(또는 가스 허가)을 채워 주세요."
        sys.exit(f"{native} 이 부족합니다(최소 {MIN_BALANCE_POL}). {hint}")

    dep_file, issuer_file = s.deployment_file, s.issuer_file
    if dep_file.exists():
        sys.exit(f"이미 배포 기록이 있습니다: {dep_file.relative_to(ROOT)} — 새로 배포하려면 파일을 옮긴 뒤 다시 실행하세요.")

    roles = {"governor": acct.address, "issuer": acct.address, "operator": acct.address}
    chain = Chain(w3, roles, None, None, network=s.network, explorer=profile.get("explorer_url") or None, signer=acct)
    dep = deploy(chain, s, network=s.network, dep_file=dep_file, issuer_file=issuer_file)

    print(f"\n완료 → {dep_file.relative_to(ROOT)} (배포 블록 {dep['deploy_block']}, 총 가스 {dep['total_gas']:,})")
    print(f"     → {issuer_file.relative_to(ROOT)} (서구청 서명키 — 비밀, 저장소에 올리지 않음)")
    for t in chain.log:
        print(f"  {t['label']}: {t['explorer'] or t['hash']}")
    net = "" if s.network == "amoy" else f" NETWORK={s.network}"
    print("\n다음 단계")
    print(f"  1) .env 에 CHAIN_MODE=rpc{net} 를 넣고 서버를 켭니다:  CHAIN_MODE=rpc{net} .venv/bin/python -m app")
    print(f"  2) 시연을 한 바퀴 돌린 뒤 기록 표를 만듭니다:        NETWORK={s.network} .venv/bin/python scripts/testnet_evidence.py")


if __name__ == "__main__":
    main()

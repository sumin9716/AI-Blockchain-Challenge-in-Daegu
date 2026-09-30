# deployments/ — 배포 기록

`scripts/deploy_amoy.py` 가 네트워크 프로필마다 파일 두 개를 만든다. 서버는 `CHAIN_MODE=rpc` 일 때 `NETWORK` 에 맞는 파일을 읽어 기존 배포에 붙는다(다시 배포하지 않는다).

| 파일 | 내용 | 저장소 |
|---|---|---|
| `<network>.json` | 컨트랙트 주소, chain id, 배포 블록(`deploy_block`), 사업 종료 시각, 화이트리스트 가맹점 ID, 트랜잭션별 해시·블록·가스·시각·탐색기 링크 | 올려도 된다 (공개 정보) |
| `<network>.issuer.json` | 서구청 SD-JWT 서명키 — 현재 키(`private_jwk`), 교체 이력을 포함한 모든 키(`keys`), 가명 번호 비밀(`pseudonym_secret`) | **비밀. `.gitignore`(`deployments/*.issuer.json`)에 있어 올라가지 않는다** |
| `daeguchain.json.example` | 대구체인 배포 기록의 모양. 주소는 자리표시자, `chain_id` 는 `null`(DAEGUCHAIN_CHAIN_ID 로 정해진다) | 예시 |

- `amoy.json` — Polygon Amoy 테스트넷. `.venv/bin/python scripts/deploy_amoy.py`
- `daeguchain.json` — 대구체인. API 확보 후 `DAEGUCHAIN_RPC_URL` · `DAEGUCHAIN_CHAIN_ID` 를 채우고 `.venv/bin/python scripts/deploy_amoy.py --network daeguchain`. 절차는 [docs/ADAPTERS.md](../docs/ADAPTERS.md).

서버가 rpc 모드에서 서명키를 교체·폐기하면 `<network>.issuer.json` 을 다시 쓴다(현재 키 + 모든 키). 파일을 잃으면 그 배포의 발급기관 키를 복구할 수 없으므로 새로 배포해야 한다. 노드의 chain id 가 `<network>.json` 의 값과 다르면 서버는 `WRONG_NETWORK` 로 켜지지 않는다.

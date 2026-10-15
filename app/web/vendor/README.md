# app/web/vendor — 저장소에 넣은 외부 파일

빌드 단계 없이 Python 만으로 켜지게(README "실행하기") 브라우저 라이브러리는 받은 파일을 그대로 넣는다.
화면은 SRI(`integrity`)로 불러, 파일이 실수로 바뀌면 브라우저가 실행하지 않는다. 서버가 일부러 바꾼 파일은
SRI 로도 막지 못한다(같은 서버가 준 HTML 안에 해시가 있다 — 설계 APP_SPLIT 10.1 L17).

## ethers.umd.min.js

| 항목 | 값 |
|---|---|
| 패키지 | `ethers` 6.17.0 (npm) — 파일은 `package/dist/ethers.umd.min.js` 그대로 |
| 라이선스 | MIT — `ETHERS_LICENSE.md`(패키지의 `LICENSE.md` 그대로) |
| 크기 | 526,551 바이트 |
| sha256 | `532950515fd29ae9f7a21ceb2b68100815024d7944c3d5a92246d5b900bd703b` |
| SRI(sha384) | `sha384-lApM4ELRuFNT7NgNqnXB2zFWgSDdhVvmnOHov2DPJz/2zuNpZImXBeklFr18ilvi` |
| npm 묶음 `ethers-6.17.0.tgz` | `dist.integrity` = `sha512-BpyrpIPJ3ydEVow8zGaz1DuPS7YU8DcWxuBnY9a0UA/lvAPwrMr+EPXsfrul628SRaekPNeIM4UFh/91GWZang==` (레지스트리 값과 같음을 확인) |
| 전역 이름 | `ethers` (UMD — 모듈 시스템이 없으면 `globalThis.ethers`) |

`eval`·`new Function` 호출이 없다(문자열 `new Function` 은 `new FunctionFragment` 뿐). 그래서 `script-src 'self'` CSP
아래에서 돈다. `tests/test_vendor.py` 가 sha256 과 화면의 SRI 값을 고정한다 — 파일을 바꾸면 그 시험과 이 표를 함께 고친다.

받는 명령(빈 폴더에서):

```sh
npm pack ethers@6.17.0                     # ethers-6.17.0.tgz
tar -xzf ethers-6.17.0.tgz package/dist/ethers.umd.min.js package/LICENSE.md
sha256sum package/dist/ethers.umd.min.js   # 위 sha256 과 같아야 한다
openssl dgst -sha384 -binary package/dist/ethers.umd.min.js | openssl base64 -A   # SRI 값
cp package/dist/ethers.umd.min.js  <저장소>/app/web/vendor/ethers.umd.min.js
cp package/LICENSE.md              <저장소>/app/web/vendor/ETHERS_LICENSE.md
```

화면에서 부르는 법(인라인 스크립트 없이, 지갑 코어보다 먼저):

```html
<script src="/static/vendor/ethers.umd.min.js"
        integrity="sha384-lApM4ELRuFNT7NgNqnXB2zFWgSDdhVvmnOHov2DPJz/2zuNpZImXBeklFr18ilvi"></script>
<script src="/static/shared/sdjwt.js"></script>
<script src="/static/shared/wallet.js"></script>
```

이 앱이 ethers 에서 쓰는 것은 결제 키 만들기·서명(`Wallet`·`signTypedData`·`signMessage`)과 주소 계산
(`keccak256`·`getAddress`·`dataSlice`)뿐이다. 노드 연결(`JsonRpcProvider` 등)은 쓰지 않는다 — 체인에는 서버가 대신 제출한다.

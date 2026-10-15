/* 지갑 코어 자체 점검 화면(selftest.html)의 스크립트. 서버를 부르지 않고 이 브라우저 안에서만 확인한다.
 *
 * 서버가 받아들이는지는 자동 시험(tests/e2e/test_wallet_core.py)이 이 화면을 열어 page.evaluate 로 DaeguWallet 을
 * 부르고 파이썬 sdjwt.verify · chain.recover_payment_signer 로 확인한다. 그 시험이 쓰는 도우미를 window.SelfTest 로 둔다.
 *
 * 점검용 DB(daegu-wallet-selftest)가 아니면 아무것도 하지 않는다 — 다른 화면에 실수로 붙어도 시민 지갑을 지우지 않게.
 */
(function (global) {
  "use strict";

  const W = global.DaeguWallet;
  const SELFTEST_DB = "daegu-wallet-selftest";
  if (!W || W.dbName !== SELFTEST_DB) return;
  const { h, fill } = global.DaeguUI;

  /** 점검용 DB 의 kv 저장소에서 읽는다. DB 가 없으면 만들지 않고 empty 를 돌려준다
   *  (버전 없이 open 하면 저장소 없는 빈 DB 가 생겨 지갑이 그 DB 를 못 쓰게 되므로 upgradeneeded 에서 취소한다). */
  function rawRead(read, empty) {
    return new Promise((resolve, reject) => {
      const req = global.indexedDB.open(SELFTEST_DB);
      req.onupgradeneeded = () => { req.transaction.abort(); };
      req.onerror = (ev) => {
        if (req.error && req.error.name === "AbortError") { ev.preventDefault(); resolve(empty); return; }
        reject(req.error);
      };
      req.onsuccess = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("kv")) { db.close(); resolve(empty); return; }
        const g = read(db.transaction("kv", "readonly").objectStore("kv"));
        g.onsuccess = () => { db.close(); resolve(g.result); };
        g.onerror = () => { db.close(); reject(g.error); };
      };
    });
  }

  /** 점검용 DB 의 kv 저장소를 그대로 읽는다(시험이 "키를 꺼낼 수 없다"·"암호문만 있다"를 확인할 때). */
  const rawGet = (key) => rawRead((store) => store.get(key), undefined);
  const rawKeys = async () => (await rawRead((store) => store.getAllKeys(), [])).map(String);

  async function expectRefusal(fn, check) {
    try {
      await fn();
    } catch (e) {
      if (e && e.code === "WALLET_REFUSED" && (!check || e.check === check)) return `거부함(${e.check})`;
      throw new Error(`다른 이유로 실패: ${e && (e.code || e.message)}`);
    }
    throw new Error("서명해 버렸습니다");
  }

  /** 이 브라우저 안에서만 하는 점검. 결과 [{name, ok, detail}] */
  async function run() {
    const out = [];
    async function step(name, fn) {
      try {
        const detail = await fn();
        out.push({ name, ok: true, detail: detail === undefined ? "" : String(detail) });
      } catch (e) {
        out.push({ name, ok: false, detail: (e && (e.code ? `${e.code}: ${e.message}` : e.message)) || String(e) });
      }
    }
    const nowSec = Math.floor(Date.now() / 1000);

    await step("지갑을 쓸 수 있는 환경", async () => {
      const s = await W.status();
      if (!s.ok) throw new Error(`쓸 수 없음: ${s.reason}`);
      return `보안 연결 · 저장소 · 라이브러리 준비됨`;
    });
    await step("지갑 만들기(없으면)", async () => {
      const s = await W.status();
      if (!s.exists) await W.create();
      return `주소 ${await W.address()}`;
    });
    await step("보유자 키는 꺼낼 수 없다", async () => {
      const rec = await rawGet("holderKey");
      if (!rec || rec.privateKey.extractable !== false) throw new Error("extractable");
      try {
        await global.crypto.subtle.exportKey("jwk", rec.privateKey);
      } catch (e) {
        return `exportKey 거부(${e.name})`;
      }
      throw new Error("exportKey 가 성공했습니다");
    });
    await step("감싸기 키는 꺼낼 수 없다", async () => {
      const key = await rawGet("wrapKey");
      if (!key || key.extractable !== false) throw new Error("extractable");
      try {
        await global.crypto.subtle.exportKey("raw", key);
      } catch (e) {
        return `exportKey 거부(${e.name})`;
      }
      throw new Error("exportKey 가 성공했습니다");
    });
    await step("결제 키는 암호문으로만 저장", async () => {
      const rec = await rawGet("paymentKey");
      const keys = Object.keys(rec || {}).sort().join(",");
      if (keys !== "address,createdAt,ct,iv") throw new Error(`저장 항목: ${keys}`);
      if (rec.ct.byteLength !== 48) throw new Error(`암호문 길이 ${rec.ct.byteLength}`);
      return "주소 · iv · 암호문(48바이트)";
    });
    await step("키 소유 증명 서명이 내 공개키로 확인된다", async () => {
      const jwk = await W.holderPublicJwk();
      const jwt = await W.signProofJwt({ nonce: "selftest-nonce-0001", aud: "https://selftest.invalid/issuer", server_time: nowSec });
      const head = JSON.parse(new TextDecoder().decode(global.DaeguSdJwt.b64uDecode(jwt.split(".")[0])));
      if (head.typ !== "openid4vci-proof+jwt" || head.jwk.x !== jwk.x) throw new Error("헤더가 다릅니다");
      if (!(await global.DaeguSdJwt.verifyJws(jwt, jwk))) throw new Error("서명 확인 실패");
      return `지갑 확인 번호 ${W.checkNumber(await W.holderThumbprint())}`;
    });

    const me = await W.address().catch(() => null);
    const voucher = "0x" + "11".repeat(20);
    const shopId = "SELFTEST-1";
    const typed = (over) => ({
      domain: { name: "DaeguPurposeVoucher", version: "1", chainId: 31337, verifyingContract: voucher },
      types: { Payment: [{ name: "beneficiary", type: "address" }, { name: "merchant", type: "address" },
        { name: "amount", type: "uint256" }, { name: "nonce", type: "uint256" },
        { name: "deadline", type: "uint256" }, { name: "receiptRef", type: "bytes32" }] },
      primaryType: "Payment",
      message: Object.assign({ beneficiary: me, merchant: me ? W.util.merchantAddress(shopId) : null, amount: 8000, nonce: 0,
        deadline: nowSec + 180, receiptRef: "0x" + "ab".repeat(32) }, over || {}),
    });
    const expect = { lookup: { amount: 8000, chain_now: nowSec, merchant: { shop_id: shopId } }, program: { chain: { chain_id: 31337, voucher } } };

    await step("결제 서명에서 내 주소가 복원된다", async () => {
      const t = typed();
      const sig = await W.signPayment(t, expect);
      const who = global.ethers.verifyTypedData(t.domain, t.types, t.message, sig);
      if (who !== me) throw new Error(`복원 주소 ${who}`);
      return `65바이트 서명 · v=${parseInt(sig.slice(-2), 16)}`;
    });
    await step("기한이 너무 먼 결제는 서명하지 않는다", () => expectRefusal(() => W.signPayment(typed({ deadline: nowSec + 601 }), expect), "deadline"));
    await step("다른 가게 주소의 결제는 서명하지 않는다", () => expectRefusal(() => W.signPayment(typed({ merchant: voucher }), expect), "merchant"));
    await step("다른 주소의 요청 번호로는 제시하지 않는다", () => expectRefusal(
      () => W.present("x.y.z~", ["resident_of"], { nonce: "abcdefgh." + voucher, aud: "urn:selftest", server_time: nowSec }), "nonce_address"));
    return out;
  }

  async function renderStatus() {
    const s = await W.status();
    const rows = [
      ["보안 연결", s.secure ? "예" : "아니오"],
      ["저장소", s.storage ? "쓸 수 있음" : "쓸 수 없음"],
      ["DB", s.dbName],
      ["지갑", s.exists ? "있음" : "없음"],
      ["주소", s.address || "—"],
      ["지갑 확인 번호", s.checkNumber || "—"],
    ];
    fill(document.getElementById("st-status"),
      rows.map(([k, v]) => h("div", { class: "spread" }, h("dt", { class: "muted" }, k), h("dd", { class: "mono" }, v))));
    return s;
  }

  async function onRun() {
    const results = await run();
    const failed = results.filter((r) => !r.ok).length;
    fill(document.getElementById("st-results"), results.map((r) =>
      h("li", { "data-testid": "selftest-item", "data-ok": r.ok ? "1" : "0" },
        h("span", { class: "chip " + (r.ok ? "ok" : "fail") }, r.ok ? "통과" : "실패"), " ", h("strong", null, r.name),
        r.detail ? h("div", { class: "small muted mono" }, r.detail) : null)));
    const sum = document.getElementById("st-summary");
    sum.className = "banner " + (failed ? "danger" : "ok");
    sum.textContent = failed ? `${results.length}개 중 ${failed}개 실패` : `${results.length}개 모두 통과`;
    sum.hidden = false;
    await renderStatus();
    return results;
  }

  global.SelfTest = Object.freeze({ run, rawGet, rawKeys, renderStatus, dbName: SELFTEST_DB });

  document.getElementById("st-run").addEventListener("click", (e) => global.DaeguUI.busy(e.currentTarget, onRun));
  document.getElementById("st-wipe").addEventListener("click", (e) => global.DaeguUI.busy(e.currentTarget, async () => {
    await W.reset();
    fill(document.getElementById("st-results"));
    document.getElementById("st-summary").hidden = true;
    await renderStatus();
  }));
  renderStatus();
})(globalThis);

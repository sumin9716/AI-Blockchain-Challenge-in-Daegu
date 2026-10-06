/* 시민 지갑 코어 — 보유자 키(P-256)·결제 키(secp256k1)를 이 브라우저 안에서 만들고 보관하며 서명만 내보낸다. 전역 `DaeguWallet`.
 *
 * 먼저 불러야 하는 것: /static/vendor/ethers.umd.min.js(SRI) → /static/shared/sdjwt.js → 이 파일.
 *
 * 보관(IndexedDB, 설계 9장 WP2 · 6.5):
 *   DB "daegu-wallet"(자체 점검 화면은 <meta name="daegu-wallet-db" content="daegu-wallet-selftest">) 버전 1,
 *   객체 저장소 "kv" 하나:
 *     meta            {schema: 1, createdAt}
 *     holderKey       {privateKey: CryptoKey(ECDSA P-256, extractable=false), publicJwk: {kty, crv, x, y}, createdAt}
 *     wrapKey         CryptoKey(AES-GCM 256, extractable=false) — 결제 키와 증명을 감싸는 키
 *     paymentKey      {address, iv, ct, createdAt} — 결제 개인키 32바이트의 AES-GCM 암호문
 *     credentials     [{id, iv, ct}] — 평문 {sdJwt, issuerName, issuerKid, statusIdx, vct, receivedAt, requestId,
 *                                            chain: {chainId, registry}, archivedAt}
 *     presentationLog [{id, at, to, aud, names, labels, result}] — 보낸 항목 이름만(값은 남기지 않는다)
 *
 * 지키는 것:
 *   - 어떤 함수도 개인키를 돌려주지 않는다. 보유자 키는 꺼낼 수 없게(non-extractable) 만들고, 결제 키는 서명하는 순간에만
 *     복호화해 ethers.Wallet 을 만들고 버린다(자바스크립트 문자열은 지울 수 없다 — 설계 10.1 L5).
 *   - present 는 요청 번호 끝이 이 지갑 주소가 아니면 서명하지 않는다(6.3). signAddressProof 는 서버가 준 문장이 아니라
 *     스스로 같은 틀로 만든 문장에 서명한다. signPayment 는 6.2 의 여섯 가지 확인 중 하나라도 어긋나면 서명하지 않는다.
 *   - 증명은 cnf.jwk 가 이 지갑의 보유자 키일 때만 저장한다(6.1 "받은 증명 확인").
 *
 * 오류는 Error 에 code 를 붙여 던진다(e.code, e.message, 필요하면 e.check): INSECURE_CONTEXT · NO_STORAGE · NO_LIBRARY ·
 * NO_WALLET · WALLET_EXISTS · WALLET_REFUSED(e.check = 어긋난 확인) · NOT_MY_CREDENTIAL · MISSING_CLAIM · BAD_CHALLENGE ·
 * BAD_INPUT · NOT_FOUND · WALLET_CORRUPT.
 *
 * 남는 한계(설계 L5·L17): 이 코드를 서버가 내려준다. 서버가 바꾼 코드를 내려보내면 이 규칙은 지켜지지 않는다.
 */
(function (global) {
  "use strict";

  const SCHEMA = 1;
  const STORE = "kv";
  const DB_NAMES = ["daegu-wallet", "daegu-wallet-selftest"];
  const DB_NAME = (() => {
    const m = global.document && global.document.querySelector('meta[name="daegu-wallet-db"]');
    const want = m && m.getAttribute("content");
    return DB_NAMES.indexOf(want) >= 0 ? want : DB_NAMES[0];
  })();

  // 서버 규칙과 같아야 하는 값들
  const PAYMENT_DOMAIN = { name: "DaeguPurposeVoucher", version: "1" };
  const PAYMENT_FIELDS = [
    ["beneficiary", "address"], ["merchant", "address"], ["amount", "uint256"],
    ["nonce", "uint256"], ["deadline", "uint256"], ["receiptRef", "bytes32"],
  ];
  const MAX_DEADLINE_AHEAD = 600;   // 서버가 먼 미래의 기한으로 서명을 받아 두지 못하게(6.2 확인 5)
  const AAD_PAYMENT = "daegu-wallet/paymentKey/";
  const AAD_CREDENTIAL = "daegu-wallet/credential/";

  const SD = () => {
    if (!global.DaeguSdJwt) throw fail("NO_LIBRARY", "지갑 프로그램을 불러오지 못했습니다. 앱을 새로고침해 주세요.");
    return global.DaeguSdJwt;
  };
  const E = () => {
    if (!global.ethers) throw fail("NO_LIBRARY", "지갑 프로그램을 불러오지 못했습니다. 앱을 새로고침해 주세요.");
    return global.ethers;
  };

  function fail(code, message, extra) {
    const e = new Error(message);
    e.name = "WalletError";
    e.code = code;
    if (extra) Object.assign(e, extra);
    return e;
  }

  const refuse = (check, message) => fail("WALLET_REFUSED", message, { check });

  function secureCrypto() {
    return !!(global.isSecureContext && global.crypto && global.crypto.subtle);
  }

  function subtle() {
    if (!secureCrypto()) {
      throw fail("INSECURE_CONTEXT", "이 주소에서는 지갑을 만들 수 없습니다. https 주소나 이 컴퓨터(127.0.0.1)에서 열어 주세요.");
    }
    return global.crypto.subtle;
  }

  const utf8 = (s) => new TextEncoder().encode(String(s));

  // ── IndexedDB ──────────────────────────────────────────

  let dbPromise = null;

  function storageError(err) {
    return fail("NO_STORAGE", "이 브라우저에서는 지갑을 저장할 수 없습니다. 사생활 보호 모드를 끄고 다시 열어 주세요.",
      { cause: err || null });
  }

  function openAt(version) {
    return new Promise((resolve, reject) => {
      let req;
      try {
        if (!global.indexedDB) throw new Error("indexedDB 없음");
        req = version === undefined ? global.indexedDB.open(DB_NAME) : global.indexedDB.open(DB_NAME, version);
      } catch (e) {
        reject(storageError(e));
        return;
      }
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(storageError(req.error));
    });
  }

  function openDb() {
    if (dbPromise) return dbPromise;
    dbPromise = (async () => {
      let db;
      try {
        db = await openAt(SCHEMA);
      } catch (e) {
        if (!(e && e.cause && e.cause.name === "VersionError")) throw e;
        db = await openAt(undefined);   // 아래의 복구로 버전이 1 보다 올라가 있다
      }
      if (!db.objectStoreNames.contains(STORE)) {
        // 다른 스크립트가 버전 없이 열어 저장소 없는 빈 DB 를 만들어 둔 경우 — 버전을 올려 저장소를 만든다
        const v = db.version + 1;
        db.close();
        db = await openAt(v);
      }
      db.onversionchange = () => { db.close(); dbPromise = null; };   // 다른 탭이 지갑을 지우면 연결을 놓는다
      db.onclose = () => { dbPromise = null; };
      return db;
    })();
    dbPromise.catch(() => { dbPromise = null; });
    return dbPromise;
  }

  /** 트랜잭션 하나 안에서 fn(store) 를 부른다. fn 은 요청을 동기적으로 걸고, 끝나면 그 결과(요청이면 .result)를 돌려준다.
   *  WebCrypto 같은 다른 비동기 작업은 트랜잭션 밖에서 미리 끝낸다(안에서 기다리면 트랜잭션이 자동으로 끝난다). */
  async function withStore(mode, fn) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      let t;
      try {
        t = db.transaction(STORE, mode);
      } catch (e) {
        reject(storageError(e));
        return;
      }
      let out;
      let thrown = null;
      try {
        out = fn(t.objectStore(STORE), t);
      } catch (e) {
        thrown = e;
        try { t.abort(); } catch (_) { /* 이미 끝남 */ }
      }
      t.oncomplete = () => resolve(out && typeof out === "object" && "readyState" in out ? out.result : out);
      // 요청 하나가 실패하면 트랜잭션 전체가 취소된다 — create() 의 add("meta") 가 ConstraintError 면 이미 지갑이 있는 것이다
      t.onabort = () => reject(thrown || (t.error && t.error.name === "ConstraintError"
        ? fail("WALLET_EXISTS", "이 기기에는 이미 지갑이 있습니다.") : storageError(t.error)));
    });
  }

  async function getMany(keys) {
    return withStore("readonly", (store) => {
      const reqs = keys.map((k) => store.get(k));
      return { get readyState() { return "done"; }, get result() { return reqs.map((r) => r.result); } };
    });
  }

  const getOne = async (key) => (await getMany([key]))[0];

  /** 배열 값(credentials·presentationLog)을 한 트랜잭션 안에서 읽고 고쳐 쓴다 — 두 탭이 동시에 써도 잃지 않게. */
  function updateArray(key, mutate) {
    return withStore("readwrite", (store) => {
      const box = { value: undefined };
      const req = store.get(key);
      req.onsuccess = () => {
        const list = Array.isArray(req.result) ? req.result.slice() : [];
        box.value = mutate(list);
        store.put(list, key);
      };
      return { get readyState() { return "done"; }, get result() { return box.value; } };
    });
  }

  // ── 환경 확인 ──────────────────────────────────────────

  function libraryLoaded() {
    return !!(global.ethers && global.ethers.Wallet && global.DaeguSdJwt);
  }

  /**
   * 지갑을 쓸 수 있는지와 이 기기의 지갑 요약. 서버를 부르지 않는다.
   * → {ok, reason: null | "insecure" | "no_storage" | "no_library", secure, storage, library,
   *    exists, address, thumbprint, checkNumber, createdAt, persisted, dbName, schema}
   * reason 이 있으면 지갑을 만들거나 쓸 수 없다. persisted 는 저장 공간 보존(navigator.storage.persisted) 결과(모르면 null).
   */
  async function status() {
    const out = {
      ok: false, reason: null, secure: secureCrypto(), storage: false, library: libraryLoaded(),
      exists: false, address: null, thumbprint: null, checkNumber: null, createdAt: null, persisted: null,
      dbName: DB_NAME, schema: SCHEMA,
    };
    let rec = null;
    try {
      rec = await getMany(["meta", "holderKey", "paymentKey", "wrapKey"]);
      out.storage = true;
    } catch (_) {
      out.storage = false;
    }
    if (!out.secure) out.reason = "insecure";
    else if (!out.storage) out.reason = "no_storage";
    else if (!out.library) out.reason = "no_library";
    if (rec) {
      const [meta, holder, pay, wrap] = rec;
      out.exists = !!(meta && holder && pay && wrap);
      if (out.exists) {
        out.address = pay.address;
        out.createdAt = meta.createdAt || null;
        if (out.secure && out.library) {
          out.thumbprint = await SD().thumbprint(holder.publicJwk);
          out.checkNumber = checkNumber(out.thumbprint);
        }
      }
    }
    try {
      if (global.navigator && global.navigator.storage && global.navigator.storage.persisted) {
        out.persisted = await global.navigator.storage.persisted();
      }
    } catch (_) {
      out.persisted = null;
    }
    out.ok = !out.reason;
    return out;
  }

  /** 상태 확인과 DB 열기. 화면은 시작할 때 한 번 부른다. → status() */
  async function open() {
    try { await openDb(); } catch (_) { /* status 가 이유를 알려 준다 */ }
    return status();
  }

  function requireUsable() {
    subtle();
    E();
    SD();
  }

  async function requireWallet() {
    const [meta, holder, pay, wrap] = await getMany(["meta", "holderKey", "paymentKey", "wrapKey"]);
    if (!(meta && holder && pay && wrap)) throw fail("NO_WALLET", "이 기기에 지갑이 없습니다. 지갑을 먼저 만들어 주세요.");
    return { meta, holder, pay, wrap };
  }

  /** 지문 16진 앞 8자리를 4자리씩: "3F9A 1C2E" — 전화 문의 때 서구청 담당자와 대조하는 지갑 확인 번호(6.1). */
  function checkNumber(thumbHex) {
    const t = String(thumbHex || "").slice(0, 8).toUpperCase();
    return t.length === 8 ? `${t.slice(0, 4)} ${t.slice(4)}` : null;
  }

  // ── 만들기 · 지우기 ────────────────────────────────────

  async function newPaymentKey(wrapKey) {
    const ethers = E();
    // 복구 문구(니모닉)를 만들지 않으려고 createRandom 대신 32바이트 난수로 바로 만든다(설계 N11 — 복구 문구를 요구하지 않는다).
    let bytes = null;
    let address = null;
    for (let i = 0; i < 8 && !address; i++) {
      bytes = global.crypto.getRandomValues(new Uint8Array(32));
      try {
        address = new ethers.Wallet(ethers.hexlify(bytes)).address;
      } catch (_) {
        bytes.fill(0);   // 2^-128 확률로 곡선 범위 밖 — 다시 뽑는다
      }
    }
    if (!address) throw fail("WALLET_CORRUPT", "결제 키를 만들지 못했습니다.");
    const iv = global.crypto.getRandomValues(new Uint8Array(12));
    const ct = new Uint8Array(await subtle().encrypt({ name: "AES-GCM", iv, additionalData: utf8(AAD_PAYMENT + address) }, wrapKey, bytes));
    bytes.fill(0);
    return { address, iv, ct };
  }

  /**
   * 이 기기에 지갑을 만든다. 서버를 부르지 않는다. 이미 있으면 WALLET_EXISTS(덮어쓰지 않는다).
   * → {address, thumbprint, checkNumber, publicJwk, persisted}
   */
  async function create() {
    requireUsable();
    const s = subtle();
    const holder = await s.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
    const raw = await s.exportKey("jwk", holder.publicKey);
    const publicJwk = { kty: raw.kty, crv: raw.crv, x: raw.x, y: raw.y };   // ext·key_ops 는 버린다(지문이 서버와 같게)
    const wrapKey = await s.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    const pay = await newPaymentKey(wrapKey);
    const now = Date.now();
    await withStore("readwrite", (store) => {
      store.add({ schema: SCHEMA, createdAt: now }, "meta");   // 이미 있으면 ConstraintError → 전체 취소(WALLET_EXISTS)
      store.add({ privateKey: holder.privateKey, publicJwk, createdAt: now }, "holderKey");
      store.add(wrapKey, "wrapKey");
      store.add({ address: pay.address, iv: pay.iv, ct: pay.ct, createdAt: now }, "paymentKey");
      store.add([], "credentials");
      store.add([], "presentationLog");
    });
    let persisted = null;
    try {
      if (global.navigator && global.navigator.storage && global.navigator.storage.persist) {
        persisted = await global.navigator.storage.persist();
      }
    } catch (_) {
      persisted = null;
    }
    const thumb = await SD().thumbprint(publicJwk);
    return { address: pay.address, thumbprint: thumb, checkNumber: checkNumber(thumb), publicJwk: Object.assign({}, publicJwk), persisted };
  }

  /** 이 기기 지갑 지우기 — 키·증명·기록을 모두 지운다. 다른 DB(예: 자체 점검용)는 건드리지 않는다. → {ok: true} */
  async function reset() {
    try {
      await withStore("readwrite", (store) => { store.clear(); });
    } catch (e) {
      if (e && e.code !== "NO_STORAGE") throw e;
    }
    // 빈 저장소만 남기지 않고 DB 자체도 지운다(다른 탭이 열고 있으면 그 탭이 닫을 때까지 기다리지 않는다)
    try {
      const db = await dbPromise;
      if (db) db.close();
    } catch (_) { /* 열지 못했던 DB */ }
    dbPromise = null;
    await new Promise((resolve) => {
      let req;
      try { req = global.indexedDB.deleteDatabase(DB_NAME); } catch (_) { resolve(); return; }
      const timer = setTimeout(resolve, 1500);
      const done = () => { clearTimeout(timer); resolve(); };
      req.onsuccess = done;
      req.onerror = done;
      req.onblocked = done;
    });
    return { ok: true };
  }

  // ── 공개 정보 ─────────────────────────────────────────

  async function holderPublicJwk() {
    const { holder } = await requireWallet();
    const j = holder.publicJwk;
    return { kty: j.kty, crv: j.crv, x: j.x, y: j.y };
  }

  async function holderThumbprint() {
    return SD().thumbprint(await holderPublicJwk());
  }

  /** 결제 키의 주소(EIP-55). 복호화하지 않는다. */
  async function address() {
    const { pay } = await requireWallet();
    return pay.address;
  }

  // ── 보유자 키 서명 ─────────────────────────────────────

  /**
   * 키 소유 증명 JWT(발급 신청 · 증명 받기). challenge = POST /api/citizen/office/challenge 응답 그대로.
   * opts.requestId 는 받기(pickup)일 때만.
   */
  async function signProofJwt(challenge, opts) {
    requireUsable();
    const { holder } = await requireWallet();
    return SD().proofJwt(holder.privateKey, holder.publicJwk, challenge, opts && opts.requestId);
  }

  const nonceTail = (nonce) => {
    const s = String(nonce || "");
    const i = s.lastIndexOf(".");
    return i < 0 ? null : s.slice(i + 1);
  };

  async function credentialIsMine(sdJwt, holder) {
    let jwk = null;
    try {
      jwk = (SD().issuerPayload(sdJwt).cnf || {}).jwk;
    } catch (_) {
      return false;
    }
    if (!jwk) return false;
    try {
      return (await SD().thumbprint(jwk)) === (await SD().thumbprint(holder.publicJwk));
    } catch (_) {
      return false;
    }
  }

  /**
   * 제시물(KB-JWT 포함). challenge = POST /api/citizen/applications/challenge 응답 그대로({nonce, aud, server_time}).
   * 요청 번호 끝(마지막 '.' 뒤)이 이 지갑 주소(EIP-55 그대로)가 아니면 서명하지 않는다 — 보유자 키의 서명이 지급 주소를 덮게(6.3).
   * names: 보낼 항목 이름(응답의 required).
   */
  async function present(sdJwt, names, challenge) {
    requireUsable();
    const { holder, pay } = await requireWallet();
    if (nonceTail(challenge && challenge.nonce) !== pay.address) {
      throw refuse("nonce_address", "요청 번호가 이 지갑 주소로 발급되지 않아 제시하지 않았습니다.");
    }
    if (!(await credentialIsMine(sdJwt, holder))) {
      throw fail("NOT_MY_CREDENTIAL", "이 증명은 이 지갑 것이 아닙니다. 서구청에 문의해 주세요.");
    }
    return SD().present(sdJwt, names, holder.privateKey, challenge);
  }

  // ── 결제 키 서명 ───────────────────────────────────────

  /** 결제 키를 복호화해 fn(wallet) 에 잠깐 빌려주고 버린다. fn 은 서명만 돌려준다. */
  async function withPaymentWallet(fn) {
    requireUsable();
    const ethers = E();
    const { pay, wrap } = await requireWallet();
    let bytes;
    try {
      bytes = new Uint8Array(await subtle().decrypt({ name: "AES-GCM", iv: pay.iv, additionalData: utf8(AAD_PAYMENT + pay.address) }, wrap, pay.ct));
    } catch (_) {
      throw fail("WALLET_CORRUPT", "지갑 키를 읽지 못했습니다. 재발급을 신청해 주세요.");
    }
    let w = new ethers.Wallet(ethers.hexlify(bytes));
    bytes.fill(0);
    try {
      if (w.address !== pay.address) throw fail("WALLET_CORRUPT", "지갑 키를 읽지 못했습니다. 재발급을 신청해 주세요.");
      return await fn(w);
    } finally {
      w = null;
    }
  }

  /** 지원 신청 주소 주인 서명 문장(6.3). 서버 app/services/enrollment.py 의 address_message 와 같은 틀이다. */
  function addressMessage(addr, nonce, aud) {
    return `대구 증명지갑 지원 신청\n받는 주소: ${addr}\n요청 번호: ${nonce}\n받는 곳: ${aud}`;
  }

  /** 결제 취소 서명 문장(5.3). */
  function declineMessage(code, requestId, addr) {
    return `대구 증명지갑 결제 취소\n결제 번호: ${code}\n요청: ${requestId}\n지갑 주소: ${addr}`;
  }

  /**
   * 지원 신청의 주소 주인 서명(EIP-191 personal_sign). challenge = 지원 신청 요청 번호 응답 그대로.
   * 문장은 스스로 만든다. 응답에 address_message 가 있으면 같은 문장일 때만 서명한다(서버가 다른 문장에 서명을 받아 가지 못하게).
   */
  async function signAddressProof(challenge) {
    const c = challenge || {};
    const { pay } = await requireWallet();
    if (typeof c.nonce !== "string" || !/^[A-Za-z0-9_.-]{8,200}$/.test(c.nonce) || nonceTail(c.nonce) !== pay.address) {
      throw refuse("nonce_address", "요청 번호가 이 지갑 주소로 발급되지 않아 서명하지 않았습니다.");
    }
    if (typeof c.aud !== "string" || !/^[\x21-\x7e]{1,200}$/.test(c.aud)) throw fail("BAD_CHALLENGE", "받는 곳(aud) 형식이 잘못됐습니다.");
    const msg = addressMessage(pay.address, c.nonce, c.aud);
    if (c.address_message !== undefined && c.address_message !== msg) {
      throw refuse("address_message", "서버가 보낸 서명 문장이 지갑이 만든 문장과 달라 서명하지 않았습니다.");
    }
    return withPaymentWallet((w) => w.signMessage(msg));
  }

  /** 가맹점 번호 → 정산 주소. 서버 규칙(app/chain.py merchant_address("mealcard:" + shop_id))을 지갑이 다시 계산한다(6.2 확인 4). */
  function merchantAddress(shopId) {
    const ethers = E();
    return ethers.getAddress(ethers.dataSlice(ethers.keccak256(ethers.toUtf8Bytes("merchant:mealcard:" + String(shopId))), 12));
  }

  const sameKeys = (obj, keys) => !!obj && typeof obj === "object" && !Array.isArray(obj)
    && Object.keys(obj).length === keys.length && keys.every((k) => Object.prototype.hasOwnProperty.call(obj, k));

  function asUint(v) {
    if (typeof v === "number") return Number.isSafeInteger(v) && v >= 0 ? BigInt(v) : null;
    if (typeof v === "string" && /^(0|[1-9][0-9]{0,77})$/.test(v)) return BigInt(v);
    if (typeof v === "bigint") return v >= 0n ? v : null;
    return null;
  }

  function sameAddress(a, b) {
    try {
      return E().getAddress(String(a)) === E().getAddress(String(b));
    } catch (_) {
      return false;
    }
  }

  /** 6.2 의 확인. 어긋나면 WALLET_REFUSED(check = 어느 확인인지). */
  function checkPayment(typed, expect, myAddress) {
    const t = typed || {};
    const x = expect || {};
    const lookup = x.lookup || {};
    const program = x.program || {};
    const chain = program.chain || {};

    // 1. 도메인 — 이름·버전, 체인 번호·컨트랙트가 GET /api/citizen/program 과 같은가
    const d = t.domain;
    if (!sameKeys(d, ["name", "version", "chainId", "verifyingContract"])) throw refuse("domain", "결제 정보의 형식이 달라 서명하지 않았습니다.");
    if (d.name !== PAYMENT_DOMAIN.name || d.version !== PAYMENT_DOMAIN.version) throw refuse("domain", "다른 서비스의 결제 요청이라 서명하지 않았습니다.");
    const chainId = asUint(d.chainId);
    const wantChainId = asUint(chain.chain_id);
    if (chainId === null || wantChainId === null || chainId !== wantChainId) throw refuse("domain", "다른 체인의 결제 요청이라 서명하지 않았습니다.");
    if (!chain.voucher || !sameAddress(d.verifyingContract, chain.voucher)) throw refuse("domain", "다른 컨트랙트의 결제 요청이라 서명하지 않았습니다.");

    // 2. 타입 — Payment 하나뿐(EIP712Domain 없음), 필드 이름·순서·타입이 정확히 같은가
    if (t.primaryType !== "Payment" || !sameKeys(t.types, ["Payment"]) || !Array.isArray(t.types.Payment)
      || t.types.Payment.length !== PAYMENT_FIELDS.length
      || !t.types.Payment.every((f, i) => sameKeys(f, ["name", "type"]) && f.name === PAYMENT_FIELDS[i][0] && f.type === PAYMENT_FIELDS[i][1])) {
      throw refuse("types", "결제 정보의 형식이 달라 서명하지 않았습니다.");
    }

    // 3. 받는 사람 = 이 지갑, 금액 = 확인 화면에 보인 금액
    const m = t.message;
    if (!sameKeys(m, PAYMENT_FIELDS.map((f) => f[0]))) throw refuse("types", "결제 정보의 형식이 달라 서명하지 않았습니다.");
    if (typeof m.beneficiary !== "string" || !sameAddress(m.beneficiary, myAddress)) throw refuse("beneficiary", "이 지갑의 결제 요청이 아니라 서명하지 않았습니다.");
    const shown = asUint(x.amount !== undefined ? x.amount : lookup.amount);
    const amount = asUint(m.amount);
    if (shown === null || amount === null || amount === 0n || amount !== shown) throw refuse("amount", "화면의 금액과 결제 금액이 달라 서명하지 않았습니다.");

    // 4. 가맹점 주소 = 화면에 보인 가게의 번호로 다시 계산한 주소
    const shopId = x.shopId !== undefined ? x.shopId : lookup.merchant && lookup.merchant.shop_id;
    if (!shopId || typeof m.merchant !== "string" || !sameAddress(m.merchant, merchantAddress(shopId))) {
      throw refuse("merchant", "화면의 가게와 결제 받을 곳이 달라 서명하지 않았습니다.");
    }

    // 5. 기한 — 체인 시계(chain_now) + 받은 뒤 지난 초 = t 일 때 t < deadline ≤ t + 600
    const base = asUint(x.chainNow !== undefined ? x.chainNow : lookup.chain_now);
    const t0 = typeof x.t0 === "number" ? x.t0 : typeof lookup.receivedAt === "number" ? lookup.receivedAt : undefined;
    const nowMs = global.performance ? global.performance.now() : Date.now();
    const elapsed = BigInt(typeof t0 === "number" && t0 <= nowMs ? Math.floor((nowMs - t0) / 1000) : 0);
    const deadline = asUint(m.deadline);
    if (base === null || deadline === null) throw refuse("deadline", "결제 기한을 확인하지 못해 서명하지 않았습니다.");
    const now = base + elapsed;
    if (!(now < deadline)) throw refuse("deadline", "결제 시간이 지났습니다. 가게에 다시 요청해 주세요.");
    if (deadline > now + BigInt(MAX_DEADLINE_AHEAD)) throw refuse("deadline", "결제 기한이 너무 길어 서명하지 않았습니다.");

    // 6. 영수증 번호 32바이트, 결제 순번 0 이상의 정수
    if (typeof m.receiptRef !== "string" || !/^0x[0-9a-fA-F]{64}$/.test(m.receiptRef)) throw refuse("format", "결제 정보의 형식이 달라 서명하지 않았습니다.");
    if (asUint(m.nonce) === null) throw refuse("format", "결제 정보의 형식이 달라 서명하지 않았습니다.");
  }

  /**
   * 결제 의사(EIP-712) 서명. typed = GET /api/citizen/pay/{code} 응답의 typed_data,
   * expect = {lookup: 그 응답, program: GET /api/citizen/program 응답}(금액을 따로 정하려면 amount).
   * 확인(6.2)을 모두 통과해야 서명한다. → 65바이트 서명 "0x…"(v 27·28, low-s — ethers 기본)
   */
  async function signPayment(typed, expect) {
    requireUsable();
    const { pay } = await requireWallet();
    checkPayment(typed, expect, pay.address);
    // 확인한 값만 새 객체로 옮겨 서명한다(확인 뒤 원본이 바뀌어도 서명에 섞이지 않게)
    const domain = { name: typed.domain.name, version: typed.domain.version, chainId: typed.domain.chainId, verifyingContract: typed.domain.verifyingContract };
    const types = { Payment: PAYMENT_FIELDS.map(([name, type]) => ({ name, type })) };
    const message = {};
    for (const [name] of PAYMENT_FIELDS) message[name] = typed.message[name];
    return withPaymentWallet((w) => w.signTypedData(domain, types, message));
  }

  /**
   * 고객 취소 서명(EIP-191). lookup = 결제 번호 조회 응답({code, request_id}) 또는 (code, requestId).
   * 문장은 지갑이 스스로 만든다(5.3).
   */
  async function signDecline(lookupOrCode, requestId) {
    const code = typeof lookupOrCode === "object" && lookupOrCode ? lookupOrCode.code : lookupOrCode;
    const rid = typeof lookupOrCode === "object" && lookupOrCode ? lookupOrCode.request_id : requestId;
    if (typeof code !== "string" || !/^\d{6}$/.test(code)) throw fail("BAD_INPUT", "결제 번호 형식이 잘못됐습니다.");
    if (typeof rid !== "string" || !/^[A-Za-z0-9-]{1,40}$/.test(rid)) throw fail("BAD_INPUT", "결제 요청 번호 형식이 잘못됐습니다.");
    const { pay } = await requireWallet();
    const msg = declineMessage(code, rid, pay.address);
    return withPaymentWallet((w) => w.signMessage(msg));
  }

  // ── 증명 보관 ─────────────────────────────────────────

  function randomId() {
    return "c-" + SD().hex(global.crypto.getRandomValues(new Uint8Array(8)));
  }

  async function seal(wrap, id, plain) {
    const iv = global.crypto.getRandomValues(new Uint8Array(12));
    const ct = new Uint8Array(await subtle().encrypt({ name: "AES-GCM", iv, additionalData: utf8(AAD_CREDENTIAL + id) }, wrap, utf8(JSON.stringify(plain))));
    return { id, iv, ct };
  }

  async function unseal(wrap, item) {
    try {
      const raw = await subtle().decrypt({ name: "AES-GCM", iv: item.iv, additionalData: utf8(AAD_CREDENTIAL + item.id) }, wrap, item.ct);
      return JSON.parse(new TextDecoder().decode(raw));
    } catch (_) {
      throw fail("WALLET_CORRUPT", "저장된 증명을 읽지 못했습니다. 재발급을 신청해 주세요.");
    }
  }

  /** 저장된 평문 + 증명에서 바로 읽을 수 있는 값(서명키 kid, 유효기간, 상태 목록 주소). 담긴 항목 값은 펼치지 않는다. */
  function view(id, plain) {
    const out = Object.assign({ id }, plain);
    try {
      const p = SD().issuerPayload(plain.sdJwt);
      out.keyId = SD().issuerHeader(plain.sdJwt).kid || null;   // credential-status 의 kid(예: daegu-seogu#ab12…)
      out.issuedAt = typeof p.iat === "number" ? p.iat : null;
      out.expiresAt = typeof p.exp === "number" ? p.exp : null;  // 증명 유효기간 — 지원금 사용 기한(program.valid_until)과 다르다
      out.statusUri = (p.status && p.status.status_list && p.status.status_list.uri) || null;
    } catch (_) {
      out.keyId = out.issuedAt = out.expiresAt = out.statusUri = null;
    }
    if (out.archivedAt === undefined) out.archivedAt = null;
    return out;
  }

  /** "evm:{chain_id}:{registry}#{kid}" → {chainId, registry} */
  function chainFromStatus(uri) {
    const m = /^evm:(\d+):(0x[0-9a-fA-F]{40})#/.exec(String(uri || ""));
    return m ? { chainId: Number(m[1]), registry: m[2] } : null;
  }

  const credentials = Object.freeze({
    /** 모든 증명(복호화), 받은 순서의 역순. 각 항목: {id, sdJwt, issuerName, issuerKid, statusIdx, vct, receivedAt, requestId,
     *  chain, archivedAt, keyId, issuedAt, expiresAt, statusUri}. 보관 처리(archive)한 것도 archivedAt 과 함께 들어 있다. */
    async list() {
      requireUsable();
      const { wrap } = await requireWallet();
      const items = (await getOne("credentials")) || [];
      const out = [];
      for (const item of items) out.push(view(item.id, await unseal(wrap, item)));
      out.sort((a, b) => (b.receivedAt || 0) - (a.receivedAt || 0));
      return out;
    },

    /** 보관 처리하지 않은 가장 최근 증명 하나(없으면 null). */
    async current() {
      return (await credentials.list()).find((c) => !c.archivedAt) || null;
    },

    /**
     * 받은 증명을 암호화해 저장한다. credential = 받기(pickup) 응답의 credential({sd_jwt, status_idx, issuer_name, issuer_kid, vct, …}).
     * opts = {requestId, chain: {chainId, registry}}(chain 은 증명의 상태 목록 주소에서 읽고, 없을 때만 opts 값을 쓴다).
     * cnf.jwk 가 이 지갑 보유자 키가 아니면 저장하지 않는다(NOT_MY_CREDENTIAL). 같은 증명을 두 번 넣으면 처음 것을 돌려준다.
     */
    async add(credential, opts) {
      requireUsable();
      const c = credential || {};
      const o = opts || {};
      const sdJwt = c.sd_jwt || c.sdJwt;
      const { holder, wrap } = await requireWallet();
      let payload;
      try {
        payload = SD().issuerPayload(sdJwt);
      } catch (_) {
        throw fail("BAD_INPUT", "증명을 저장하지 못했습니다. [증명 다시 받기]를 눌러 주세요.");
      }
      if (!(await credentialIsMine(sdJwt, holder))) throw fail("NOT_MY_CREDENTIAL", "이 증명은 이 지갑 것이 아닙니다. 서구청에 문의해 주세요.");
      const status = (payload.status && payload.status.status_list) || {};
      const statusIdx = Number.isSafeInteger(status.idx) ? status.idx : Number(c.status_idx !== undefined ? c.status_idx : c.statusIdx);
      if (c.status_idx !== undefined && Number(c.status_idx) !== statusIdx) {
        throw fail("BAD_INPUT", "증명 번호가 맞지 않아 저장하지 않았습니다. 서구청에 문의해 주세요.");
      }
      const issuerKid = c.issuer_kid || c.issuerKid || String(SD().issuerHeader(sdJwt).kid || "").split("#")[0] || null;
      const existing = (await credentials.list()).find((x) => x.statusIdx === statusIdx && x.issuerKid === issuerKid);
      if (existing) return existing;
      const plain = {
        sdJwt,
        issuerName: c.issuer_name || c.issuerName || null,
        issuerKid,
        statusIdx,
        vct: payload.vct || c.vct || null,
        receivedAt: Math.floor(Date.now() / 1000),
        requestId: o.requestId || c.request_id || c.requestId || null,
        chain: chainFromStatus(status.uri) || (o.chain ? { chainId: Number(o.chain.chainId), registry: String(o.chain.registry) } : null),
        archivedAt: null,
      };
      const sealed = await seal(wrap, randomId(), plain);
      await updateArray("credentials", (list) => { list.push(sealed); });
      return view(sealed.id, plain);
    },

    /** 증명을 보관 처리한다(재발급 뒤 예전 증명 등). 지우지는 않는다. → 바뀐 항목 */
    async archive(id) {
      requireUsable();
      const { wrap } = await requireWallet();
      const items = (await getOne("credentials")) || [];
      const item = items.find((x) => x.id === id);
      if (!item) throw fail("NOT_FOUND", "그 증명이 이 지갑에 없습니다.");
      const plain = await unseal(wrap, item);
      if (!plain.archivedAt) plain.archivedAt = Math.floor(Date.now() / 1000);
      const sealed = await seal(wrap, id, plain);
      await updateArray("credentials", (list) => {
        const i = list.findIndex((x) => x.id === id);
        if (i >= 0) list[i] = sealed;
      });
      return view(id, plain);
    },
  });

  // ── 보낸 정보 기록 ─────────────────────────────────────

  const strList = (v) => (Array.isArray(v) ? v.filter((s) => typeof s === "string").map((s) => s.slice(0, 80)).slice(0, 40) : []);

  const log = Object.freeze({
    /** 제시 기록 한 줄. {to: "iM뱅크", aud, names: [항목 이름…], labels: [항목 라벨…], result, at(Unix 초)}.
     *  항목 값은 받지 않는다 — 다른 키는 버린다. → 저장한 항목 */
    async add(entry) {
      const e = entry || {};
      const item = {
        id: "p-" + Math.random().toString(36).slice(2, 10),
        at: Number.isSafeInteger(e.at) ? e.at : Math.floor(Date.now() / 1000),
        to: typeof e.to === "string" ? e.to.slice(0, 80) : null,
        aud: typeof e.aud === "string" ? e.aud.slice(0, 200) : null,
        names: strList(e.names),
        labels: strList(e.labels),
        result: typeof e.result === "string" ? e.result.slice(0, 40) : null,
      };
      await requireWallet();
      await updateArray("presentationLog", (list) => { list.push(item); if (list.length > 500) list.splice(0, list.length - 500); });
      return Object.assign({}, item);
    },
    /** 제시 기록 전체, 최근 것부터. */
    async list() {
      const items = (await getOne("presentationLog")) || [];
      return items.slice().sort((a, b) => b.at - a.at).map((x) => Object.assign({}, x));
    },
  });

  global.DaeguWallet = Object.freeze({
    dbName: DB_NAME,
    schema: SCHEMA,
    open, status, create, reset,
    holderPublicJwk, holderThumbprint, checkNumber, address,
    signProofJwt, present, signAddressProof, signPayment, signDecline,
    credentials, log,
    util: Object.freeze({ addressMessage, declineMessage, merchantAddress, chainFromStatus }),
  });
})(globalThis);

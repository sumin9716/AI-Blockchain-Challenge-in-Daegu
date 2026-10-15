/* 브라우저 쪽 SD-JWT 도우미 — 서버 app/sdjwt.py 와 같은 결과를 WebCrypto 로 만든다(설계 6.1). 전역 `DaeguSdJwt`.
 *
 * - b64u: 패딩 없는 base64url. 디코드는 [A-Za-z0-9_-] 만 받는다.
 * - disclosure: [salt, 이름, 값] 의 UTF-8 JSON 을 base64url 로 감싼 것. 이름·값에 한국어가 있다.
 * - KB-JWT: 헤더 {"alg":"ES256","typ":"kb+jwt"}, 페이로드 {iat, aud, nonce, sd_hash}.
 *   sd_hash = 고른 disclosure 를 SD-JWT 순서 그대로 붙인 `발급자JWT~d1~d2~` (끝의 ~ 포함) ASCII 의 SHA-256.
 *   서명은 WebCrypto ECDSA P-256 + SHA-256 의 출력(IEEE P1363 r‖s 64바이트) 그대로 — JWS ES256 형식이라 바꾸지 않는다.
 * - 키 소유 증명: 헤더 {"alg":"ES256","typ":"openid4vci-proof+jwt","jwk":{kty,crv,x,y}}, 페이로드 {aud, nonce, iat[, request_id]}.
 * - iat 는 폰 시계가 아니라 서버가 준 server_time + 받은 뒤 지난 초다. PyJWT 는 iat 가 서버 시계보다 앞서면 거절하므로
 *   폰 시계가 1초만 빨라도 실패하기 때문이다(설계 6.1 표).
 *
 * 이 파일의 함수는 보유자 키(CryptoKey)를 인자로 받아 서명만 한다. 키를 만들거나 보관하는 일은 wallet.js 몫이다.
 */
(function (global) {
  "use strict";

  const enc = new TextEncoder();
  const dec = new TextDecoder("utf-8", { fatal: true });

  function fail(code, message, extra) {
    const e = new Error(message);
    e.name = "WalletError";
    e.code = code;
    if (extra) Object.assign(e, extra);
    return e;
  }

  function subtle() {
    const s = global.isSecureContext && global.crypto && global.crypto.subtle;
    if (!s) {
      throw fail("INSECURE_CONTEXT", "이 주소에서는 지갑을 쓸 수 없습니다. https 주소나 이 컴퓨터(127.0.0.1)에서 열어 주세요.");
    }
    return s;
  }

  // ── 인코딩 ─────────────────────────────────────────────

  function toBytes(data) {
    if (data instanceof Uint8Array) return data;
    if (data instanceof ArrayBuffer) return new Uint8Array(data);
    if (ArrayBuffer.isView(data)) return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
    throw fail("BAD_INPUT", "바이트가 아닙니다.");
  }

  function b64u(data) {
    const bytes = toBytes(data);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return global.btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function b64uDecode(text) {
    if (typeof text !== "string" || !/^[A-Za-z0-9_-]*$/.test(text) || text.length % 4 === 1) {
      throw fail("BAD_ENCODING", "base64url 형식이 아닙니다.");
    }
    const bin = global.atob(text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4));
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  const utf8 = (s) => enc.encode(String(s));

  /** 서명 입력은 ASCII 여야 한다(base64url · '.' · '~' 뿐). 다른 글자가 섞이면 서버와 해시가 어긋나므로 멈춘다. */
  function ascii(s) {
    const text = String(s);
    for (let i = 0; i < text.length; i++) {
      if (text.charCodeAt(i) > 0x7e || text.charCodeAt(i) < 0x20) throw fail("BAD_ENCODING", "서명 입력에 ASCII 가 아닌 글자가 있습니다.");
    }
    return enc.encode(text);
  }

  const jsonSegment = (obj) => b64u(utf8(JSON.stringify(obj)));

  function parseSegment(seg) {
    try {
      return JSON.parse(dec.decode(b64uDecode(seg)));
    } catch (e) {
      throw fail("MALFORMED", "증명 형식이 잘못됐습니다.");
    }
  }

  const hex = (bytes) => Array.from(toBytes(bytes), (b) => b.toString(16).padStart(2, "0")).join("");

  async function sha256(bytes) {
    return new Uint8Array(await subtle().digest("SHA-256", bytes));
  }

  // ── SD-JWT 읽기 ───────────────────────────────────────

  /** "발급자JWT~d1~d2~[KB]" → {issuerJwt, disclosures, kb} */
  function split(sdJwt) {
    if (typeof sdJwt !== "string" || sdJwt.indexOf("~") < 0) throw fail("MALFORMED", "증명 형식이 잘못됐습니다.");
    const parts = sdJwt.split("~");
    const issuerJwt = parts[0];
    if (issuerJwt.split(".").length !== 3) throw fail("MALFORMED", "증명 형식이 잘못됐습니다.");
    const kb = parts[parts.length - 1] || null;
    return { issuerJwt, disclosures: parts.slice(1, -1).filter((d) => d), kb };
  }

  const issuerHeader = (sdJwt) => parseSegment(split(sdJwt).issuerJwt.split(".")[0]);
  /** 발급자 JWT 페이로드(서명 확인 없이 펼친다 — 보유자가 자기 증명을 보는 용도). cnf.jwk · exp · status 등. */
  const issuerPayload = (sdJwt) => parseSegment(split(sdJwt).issuerJwt.split(".")[1]);

  /** disclosure 하나 → [salt, 이름, 값]. 이름·값은 UTF-8 로 읽는다. */
  function decodeDisclosure(d) {
    const v = parseSegment(d);
    if (!Array.isArray(v) || v.length !== 3 || typeof v[1] !== "string") throw fail("BAD_DISCLOSURE", "형식이 잘못된 항목이 있습니다.");
    return v;
  }

  /** 지갑용: 증명에 담긴 모든 항목을 펼친다 {이름: 값}. 화면에 보일 때만 부른다(값은 이 폰 밖으로 나가지 않는다). */
  function listClaims(sdJwt) {
    const out = {};
    for (const d of split(sdJwt).disclosures) {
      const [, name, value] = decodeDisclosure(d);
      out[name] = value;
    }
    return out;
  }

  /** RFC 7638 지문(16진 64자): {"crv","kty","x","y"} 사전순·공백 없음의 SHA-256. 서버 sdjwt.jwk_thumbprint 와 같다. */
  async function thumbprint(jwk) {
    if (!jwk || jwk.kty !== "EC" || jwk.crv !== "P-256" || typeof jwk.x !== "string" || typeof jwk.y !== "string") {
      throw fail("BAD_KEY", "P-256 공개키가 아닙니다.");
    }
    const canonical = JSON.stringify({ crv: jwk.crv, kty: jwk.kty, x: jwk.x, y: jwk.y });
    return hex(await sha256(utf8(canonical)));
  }

  // ── 서명 ───────────────────────────────────────────────

  /** server_time + 받은 뒤 지난 초. t0 은 challenge 를 받은 순간의 performance.now()(ms) — 없으면 지금. */
  function iatFrom(serverTime, t0) {
    const base = Number(serverTime);
    if (!Number.isSafeInteger(base) || base <= 0) throw fail("BAD_CHALLENGE", "서버 시각(server_time)이 없습니다.");
    const now = global.performance ? global.performance.now() : Date.now();
    const elapsed = typeof t0 === "number" && t0 <= now ? Math.floor((now - t0) / 1000) : 0;
    return base + elapsed;
  }

  /** 압축 JWS(ES256). 서명은 WebCrypto 출력(r‖s 64바이트) 그대로 붙인다. */
  async function signJws(privateKey, header, payload) {
    const signingInput = jsonSegment(header) + "." + jsonSegment(payload);
    const sig = await subtle().sign({ name: "ECDSA", hash: "SHA-256" }, privateKey, ascii(signingInput));
    return signingInput + "." + b64u(sig);
  }

  /** 압축 JWS(ES256)의 서명을 공개키(JWK)로 확인한다 — 자체 점검 화면용. */
  async function verifyJws(token, publicJwk) {
    const parts = String(token).split(".");
    if (parts.length !== 3) return false;
    const { kty, crv, x, y } = publicJwk;
    const key = await subtle().importKey("jwk", { kty, crv, x, y }, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
    return subtle().verify({ name: "ECDSA", hash: "SHA-256" }, key, b64uDecode(parts[2]), ascii(parts[0] + "." + parts[1]));
  }

  function readChallenge(ch) {
    const c = ch || {};
    const nonce = c.nonce;
    const aud = c.aud;
    if (typeof nonce !== "string" || !/^[A-Za-z0-9_.-]{8,200}$/.test(nonce)) throw fail("BAD_CHALLENGE", "요청 번호 형식이 잘못됐습니다.");
    if (typeof aud !== "string" || !/^[\x21-\x7e]{1,200}$/.test(aud)) throw fail("BAD_CHALLENGE", "받는 곳(aud) 형식이 잘못됐습니다.");
    const serverTime = c.serverTime !== undefined ? c.serverTime : c.server_time;
    const t0 = typeof c.t0 === "number" ? c.t0 : typeof c.receivedAt === "number" ? c.receivedAt : undefined;
    return { nonce, aud, iat: iatFrom(serverTime, t0) };
  }

  /**
   * 제시물 = 고른 disclosure 를 붙인 SD-JWT + KB-JWT. 서버 sdjwt.present 와 같은 모양이다.
   * names: 보낼 항목 이름(배열·Set). 증명에 없는 이름이 있으면 거부한다(서버 present 와 같은 규칙).
   * challenge: {nonce, aud, server_time | serverTime, receivedAt | t0}
   */
  async function present(sdJwt, names, holderKey, challenge) {
    const want = new Set(Array.from(names || [], String));
    if (!want.size) throw fail("BAD_INPUT", "보낼 항목이 없습니다.");
    const { nonce, aud, iat } = readChallenge(challenge);
    const { issuerJwt, disclosures } = split(sdJwt);
    const chosen = disclosures.filter((d) => want.has(decodeDisclosure(d)[1]));
    const have = new Set(chosen.map((d) => decodeDisclosure(d)[1]));
    const missing = Array.from(want).filter((n) => !have.has(n));
    if (missing.length) throw fail("MISSING_CLAIM", `증명에 없는 항목입니다: ${missing.join(", ")}`, { missing });
    const sdPart = issuerJwt + "~" + chosen.map((d) => d + "~").join("");
    const sdHash = b64u(await sha256(ascii(sdPart)));
    const kb = await signJws(holderKey, { alg: "ES256", typ: "kb+jwt" }, { iat, aud, nonce, sd_hash: sdHash });
    return sdPart + kb;
  }

  /** 키 소유 증명(openid4vci-proof+jwt) — 발급 신청·증명 받기 공용. requestId 는 받기(pickup)일 때만. */
  async function proofJwt(holderKey, publicJwk, challenge, requestId) {
    const { nonce, aud, iat } = readChallenge(challenge);
    const { kty, crv, x, y } = publicJwk;
    const payload = { aud, nonce, iat };
    if (requestId !== undefined && requestId !== null) {
      if (typeof requestId !== "string" || !/^[A-Za-z0-9-]{1,40}$/.test(requestId)) throw fail("BAD_INPUT", "신청 번호 형식이 잘못됐습니다.");
      payload.request_id = requestId;
    }
    return signJws(holderKey, { alg: "ES256", typ: "openid4vci-proof+jwt", jwk: { kty, crv, x, y } }, payload);
  }

  global.DaeguSdJwt = Object.freeze({
    b64u, b64uDecode, utf8, ascii, hex, sha256, fail,
    split, issuerHeader, issuerPayload, decodeDisclosure, listClaims, thumbprint,
    iatFrom, signJws, verifyJws, present, proofJwt,
  });
})(globalThis);

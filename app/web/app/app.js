/* 시민 앱(/app) — 박서연이 아동급식 지원금을 받고 쓰는 화면(설계 2.1 S1–S13, 3.2, 3.2.1 상태 기계, 3.7 data-testid, 부록 A).
 *
 * 먼저 불러야 하는 것(index.html): ethers(SRI) → shared/sdjwt.js → shared/wallet.js → shared/ui.js → 이 파일.
 *
 * 무엇을 어디에 두는가:
 *   - 지갑 열쇠·증명 원본·보낸 정보 기록은 DaeguWallet(IndexedDB)에만 있다. 이 파일은 개인키를 만지지 않고 서명만 부탁한다.
 *   - 서버가 기준인 것(잔액·막힘 사유·이용 내역·신청 처리 상태)은 매번 /api/citizen/* 에서 다시 읽는다.
 *   - localStorage(DaeguUI.pref)에는 진행 표시용 값만 둔다: 진행 중인 신청 번호와 종류(새 신청/재발급), 증명을 받을 때의
 *     시연 환경 번호(world_id), 이용 내역의 마지막 탭. 이름·증명·키는 넣지 않는다(설계 6.5).
 *
 * 홈의 "다음에 할 일"은 snapshot() 이 고른 상태(3.2.1)대로 바뀐다:
 *   NO_WALLET → READY → REQUEST_PENDING(재발급이면 RECOVERING) → [자동 저장] → HAS_CREDENTIAL → ENROLLED
 *   자동 저장 실패면 CREDENTIAL_READY. HAS_CREDENTIAL·ENROLLED 위에 덧씌우는 상태(overlay):
 *   REVOKED · MOVED_AWAY · KEY_UNTRUSTED · ISSUER_SUSPENDED · PROGRAM_ENDED · WORLD_RESET.
 *
 * CSP: DOM 은 DaeguUI.h()(textContent)로만 만든다. style 속성·innerHTML·인라인 처리기를 쓰지 않는다.
 * 문구는 시민이 보는 그대로 쓰고(부록 A 는 messages.ko.json), "증명"·"보유자 키" 같은 말은 [자세히]와 "내 증명"에만 쓴다.
 */
(function () {
  "use strict";

  const UI = window.DaeguUI;
  const W = window.DaeguWallet;
  const { h, fill, api, url, toast, confirmDialog, busy, poll, pref, won, num, date, fullDate, dateYear, dateTime, groupDigits } = UI;

  // ── 고정 값 ───────────────────────────────────────────

  // 증명에 담긴 10가지 — 서버 app/world.py CLAIM_LABELS 와 같은 이름(내 증명 화면·보내지 않는 정보 목록에 쓴다)
  const CLAIM_LABELS = {
    guardian_name: "보호자 이름",
    child_name: "아이 이름",
    child_birth_year: "아이 출생연도",
    district: "사는 구·군",
    resident_of: "사는 시·도",
    household_income_band: "가구 소득 구간",
    single_parent_household: "한부모 가구",
    child_meal_eligible: "아동급식 지원 대상",
    program_pseudonym: "사업 전용 가명 번호",
    eligible_children: "지원 대상 아동 수",
  };
  const CLAIM_ORDER = Object.keys(CLAIM_LABELS);
  const GUNGU = ["중구", "동구", "서구", "남구", "북구", "수성구", "달서구", "달성군", "군위군"];
  const HOUSEHOLD_TAGS = ["저소득", "한부모·조손", "다자녀", "장애인", "맞벌이"];
  const PLACE_TYPES = [["", "전체"], ["일반음식점", "일반음식점"], ["편의점", "편의점"]];
  const REISSUE_REASONS = [
    ["phone_lost", "폰을 잃어버렸어요"],
    ["phone_changed", "폰을 바꿨어요"],
    ["browser_reset", "브라우저 데이터가 지워졌어요"],
  ];
  // 지원 신청 [자세히] — iM뱅크가 확인한 6단계를 쉬운 말로(서버 VERIFY_STEPS 의 key)
  const STEP_WORDS = {
    trust: "서구청이 대구시가 믿는 발급기관 목록에 있습니다.",
    signature: "증명에 서구청 서명이 그대로 있고 유효기간 안입니다.",
    disclosures: "보낸 정보가 서구청이 서명한 값 그대로입니다.",
    holder: "이 폰의 지갑이 방금 직접 낸 것입니다(복사해 다시 쓴 것이 아닙니다).",
    revocation: "서구청이 증명을 폐기하지 않았습니다.",
    requirements: "지원에 꼭 필요한 정보가 모두 들어 있습니다.",
  };
  const STEP_STATE = { ok: ["맞음", "ok"], fail: ["맞지 않음", "fail"], pending: ["확인하지 않음", ""] };
  // 새 요청 번호로 한 번 자동 재시도하는 거절(시간 초과·서명 문제 — 2.1 실패 경우)
  const RETRY_CODES = new Set(["BAD_KB", "STALE", "REPLAY", "CHALLENGE_UNKNOWN", "CHALLENGE_EXPIRED", "BAD_CHALLENGE"]);
  const DESK = "서구청 아동급식 담당 (시연)";
  const PICKUP_POLL_MS = 3000;   // 서구청 처리 확인 — 화면이 보일 때만(설계 WP3)
  const HOME_POLL_MS = 6000;     // 홈의 잔액·막힘 사유 다시 읽기
  const MINUS = "−";

  // ── 앱 상태(메모리) ───────────────────────────────────

  const S = {
    msgs: {},              // messages.ko.json — 코드 → 시민 문구
    program: null,         // GET /api/citizen/program
    status: null,          // DaeguWallet.status()
    pollers: [],
    timers: [],
    pickup: { busy: false, error: null, tried: null },
    applyIntent: false,    // [동의하고 신청]을 눌러 결과 화면에서 신청을 보내야 하는가
    applying: false,       // 결과 화면이 지금 신청을 보내는 중인가 — 더블탭·hashchange 로 다시 그려져도 ③ 결과를 건너뛰지 않게
    lastApply: null,       // 마지막 지원 신청 결과 {res | error, mode}
    find: { form: { gungu: "서구", ages: "9", tags: new Set(["저소득", "한부모·조손"]),
      story: "아이 아빠가 일하다 다쳐서 수입이 끊겼어요. 아이가 학교 안 가는 날엔 점심을 거를 때가 많습니다." }, result: null },
    places: { q: "", type: "", limit: 30 },
    pay: null,             // 결제 화면 진행 {phase, code, lookup, result, error}
  };

  const VIEW = document.getElementById("view");
  const TABBAR = document.getElementById("tabbar");

  // ── 화면 설정(localStorage) ───────────────────────────

  const J_KEY = "citizen.journey";        // {mode: new|recover|key_rotated, requestId, kind, reason, reportLost, worldId}
  const CW_KEY = "citizen.credWorld";     // {증명 id: 받을 때의 world_id} — 로컬 EVM 의 시연 초기화 감지(아래 isWorldReset)

  function journey() {
    const j = pref(J_KEY);
    return j && typeof j === "object" ? j : {};
  }
  function setJourney(patch) {
    const j = Object.assign({}, journey(), patch);
    pref(J_KEY, j);
    return j;
  }
  function credWorlds() {
    const m = pref(CW_KEY);
    return m && typeof m === "object" ? m : {};
  }
  function rememberCredWorld(id, worldId) {
    const m = credWorlds();
    m[id] = worldId;
    pref(CW_KEY, m);
  }
  function clearLocal() {
    pref(J_KEY, null);
    pref(CW_KEY, null);
    S.lastApply = null;
    S.applyIntent = false;
    S.applying = false;
    S.pay = null;
    S.pickup = { busy: false, error: null, tried: null };
  }

  // ── 문구 ─────────────────────────────────────────────

  /** 오류 → 시민 문구(부록 A 먼저, 없으면 서버·지갑 message). vars 는 {prev}·{balance} 자리 표시 값. */
  function say(err, vars) {
    return UI.messageFor(err, S.msgs, vars);
  }
  const isAuthError = (e) => !!e && (e.code === "AUTH_REQUIRED" || e.code === "SESSION_EXPIRED");
  const signed = (n) => `${n >= 0 ? "+" : MINUS}${num(Math.abs(n))}원`;
  const claimLabel = (name) => CLAIM_LABELS[name] || name;

  function claimValue(name, v) {
    if (typeof v === "boolean") return v ? "예" : "아니오";
    if (v === null || v === undefined) return "—";
    if (name === "program_pseudonym") return UI.short(String(v), 8, 6);
    if (name === "eligible_children") return `${v}명`;
    if (name === "child_birth_year") return `${v}년`;
    return String(v);
  }

  // ── 화면 틀 ──────────────────────────────────────────

  function leave() {
    for (const p of S.pollers) p.stop();
    S.pollers = [];
    for (const t of S.timers) { clearTimeout(t); clearInterval(t); }
    S.timers = [];
  }
  const keepPoller = (p) => { S.pollers.push(p); return p; };
  const keepTimer = (t) => { S.timers.push(t); return t; };

  function setTabs(tab) {
    const show = !!(tab && S.status && S.status.exists);
    TABBAR.hidden = !show;
    document.body.classList.toggle("has-tabs", show);
    for (const a of TABBAR.querySelectorAll("a[data-tab]")) {
      if (a.dataset.tab === tab) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
  }

  /** 화면 하나를 시작한다: 앞 화면의 폴링·타이머를 끄고 제목·아래 탭을 맞추고 "불러오는 중"을 보인다. */
  function screen(title, tab) {
    leave();
    document.title = `${title} · 대구 증명지갑`;
    setTabs(tab || null);
    fill(VIEW, h("p", { class: "muted loading", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), " 불러오는 중…"));
  }

  /** 내용을 그리고 제목(h1)으로 초점을 옮긴다(화면 읽기 프로그램이 새 화면을 알게). ctx 가 지난 화면이면 그리지 않는다. */
  function show(ctx, nodes, opts) {
    if (ctx && !ctx.alive()) return false;
    fill(VIEW, nodes);
    if (!(opts && opts.keepFocus)) {
      const h1 = VIEW.querySelector("h1");
      if (h1) {
        h1.setAttribute("tabindex", "-1");
        h1.focus({ preventScroll: true });
      }
      window.scrollTo(0, 0);
    }
    return true;
  }

  const go = (hash, replace) => router.go(hash, { replace: !!replace });

  function backLink(href, label) {
    return h("a", { class: "back-link", href }, h("span", { "aria-hidden": "true" }, "‹ "), label);
  }

  function errorBox(e, retry) {
    return h("div", { class: "banner danger", role: "alert", testid: "screen-error" },
      h("p", null, say(e)),
      retry ? h("button", { type: "button", class: "btn ghost small-btn", onclick: retry }, "다시 시도") : null);
  }

  /** 정보 시트(이의 신청 안내·서구청 문의 안내) — 닫기만 있는 작은 창. */
  function infoSheet(title, rows, notes) {
    const id = "sheet-" + Math.random().toString(36).slice(2, 8);
    const prev = document.activeElement;
    const close = h("button", { type: "button", class: "btn primary wide", testid: "sheet-close" }, "닫기");
    const dlg = h("dialog", { class: "dialog sheet", "aria-labelledby": `${id}-t`, testid: "info-sheet" },
      h("h2", { id: `${id}-t`, class: "dialog-title" }, title),
      h("dl", { class: "facts" }, rows.filter(Boolean).map(([k, v]) => h("div", { class: "fact" }, h("dt", null, k), h("dd", null, v)))),
      (notes || []).map((n) => h("p", { class: "help" }, n)),
      h("div", { class: "dialog-actions" }, close));
    function done() {
      try { if (dlg.open) dlg.close(); } catch (_) { /* 이미 닫힘 */ }
      dlg.remove();
      if (prev && typeof prev.focus === "function" && document.contains(prev)) prev.focus();
    }
    close.addEventListener("click", done);
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); done(); });
    document.body.append(dlg);
    if (typeof dlg.showModal === "function") dlg.showModal();
    else dlg.setAttribute("open", "");
    close.focus();
  }

  function appealSheet(at, reason) {
    infoSheet("이의 신청 안내", [
      ["결정한 곳", DESK],
      at ? ["결정 날짜", fullDate(at)] : null,
      ["알린 사유", reason || "—"],
    ], ["이의 신청 방법과 기한은 결정한 기관에 안내받을 수 있습니다(시연 문구).",
      "실제 기관 연락처와 법정 기한은 시연에 넣지 않았습니다."]);
  }

  function contactSheet() {
    const check = S.status && S.status.checkNumber;
    infoSheet("서구청 문의 안내", [
      ["문의할 곳", DESK],
      check ? ["지갑 확인 번호", check] : null,
    ], ["신고한 적이 없는데 증명이 멈췄다면 서구청에 바로 알려 주세요. 문의할 때 지갑 확인 번호를 불러 주세요.",
      "실제 기관 연락처는 시연에 넣지 않았습니다."]);
  }

  // ── 서버에서 읽기 ─────────────────────────────────────

  async function loadProgram() {
    S.program = await api.get("/api/citizen/program");
    return S.program;
  }

  /** 구청 창구 세션의 내 신청·폐기 사유. 세션이 없거나 끝났으면 null. */
  async function officeMe() {
    try {
      return await api.get("/api/citizen/office/me");
    } catch (e) {
      if (isAuthError(e)) return null;
      throw e;
    }
  }

  const chainOf = (p) => ({ chainId: p.chain.chain_id, registry: p.chain.registry });
  const requiredNames = () => (S.program ? S.program.claims.filter((c) => c.need === "required").map((c) => c.claim) : []);
  const isLocal = () => !!(S.program && S.program.chain && S.program.chain.network === "local");

  /** 이전 시연 환경의 증명인가(3.2.1). 체인 번호·등록부 주소가 다르면 그렇다. 로컬 EVM 은 초기화해도 번호·주소가 같게 나오므로
   *  (매번 같은 계정이 새 EVM 에 배포) 증명을 받을 때의 world_id 와 지금 world_id 도 비교한다. */
  function isWorldReset(cred) {
    const p = S.program;
    if (!p || !cred) return false;
    const c = cred.chain || W.util.chainFromStatus(cred.statusUri);
    if (c && (Number(c.chainId) !== Number(p.chain.chain_id)
      || String(c.registry).toLowerCase() !== String(p.chain.registry).toLowerCase())) return true;
    const w = credWorlds()[cred.id];
    return isLocal() && !!w && w !== p.world_id;
  }

  /**
   * 지금 이 기기의 상태(3.2.1)를 고른다. 서버를 몇 번 부른다(지갑 조회, 필요하면 구청 창구·증명 상태).
   * → {status, program, creds, cred, view, me, req, have, state, overlay, enrolled, credStatus, revocation, j, error}
   */
  async function snapshot() {
    const snap = { status: null, program: null, creds: [], cred: null, view: null, me: undefined, req: null, have: null,
      state: "NO_WALLET", overlay: null, enrolled: false, credStatus: null, revocation: null, j: journey(), error: null };
    snap.status = S.status = await W.status();
    if (!snap.status.exists) return snap;
    if (snap.status.reason) {
      snap.state = "UNUSABLE";
      return snap;
    }
    snap.program = await loadProgram();
    snap.creds = await W.credentials.list();
    snap.cred = snap.creds.find((c) => !c.archivedAt) || null;
    try {
      snap.view = await api.get(url("/api/citizen/wallet", snap.status.address));
    } catch (e) {
      snap.error = e;
    }
    let j = snap.j;
    // 시연 환경이 새로 시작됐으면(로컬 EVM) 그 전에 낸 신청 번호는 서버에 없다
    if (j.requestId && j.worldId && isLocal() && j.worldId !== snap.program.world_id) j = snap.j = setJourney({ requestId: null });

    if (snap.cred && isWorldReset(snap.cred)) {
      snap.state = "HAS_CREDENTIAL";
      snap.overlay = "WORLD_RESET";
      return snap;
    }
    if (j.requestId) {
      snap.me = await officeMe();
      snap.have = snap.creds.find((c) => c.requestId === j.requestId) || null;
      if (snap.me) {
        snap.req = snap.me.requests.find((r) => r.request_id === j.requestId) || null;
        if (!snap.req) j = snap.j = setJourney({ requestId: null });   // 다른 주민으로 바꿨거나 초기화로 사라진 신청
      }
    }
    const req = snap.req;
    const reissue = j.kind === "reissue";
    if (req && req.status === "pending") snap.state = reissue ? "RECOVERING" : "REQUEST_PENDING";
    else if (j.requestId && snap.me === null && !snap.have) snap.state = reissue ? "RECOVERING" : "REQUEST_PENDING";   // 세션이 끝나 확인 못 함
    else if (req && req.status === "approved" && req.credential_ready && !snap.have) snap.state = "CREDENTIAL_READY";
    else if (!snap.cred) snap.state = "READY";
    else {
      const g = snap.view && snap.view.grant;
      snap.enrolled = !!(g && Number(g.status_idx) === Number(snap.cred.statusIdx));
      snap.state = snap.enrolled ? "ENROLLED" : "HAS_CREDENTIAL";
    }
    // 저장은 했는데 수령 확인(ack)이 안 간 경우 — 다시 받으며 확인을 보낸다(서버 사본이 지워지게)
    snap.needAck = !!(req && req.status === "approved" && req.credential_ready && snap.have);

    if (snap.state === "HAS_CREDENTIAL" || snap.state === "ENROLLED") await overlayFor(snap);
    else if (snap.program.program.ended) snap.overlay = "PROGRAM_ENDED";
    return snap;
  }

  async function overlayFor(snap) {
    const br = snap.view ? snap.view.blocked_reason : null;
    if (br === "ProgramEnded" || snap.program.program.ended) {
      snap.overlay = "PROGRAM_ENDED";
      return;
    }
    if (br === "MovedAway") {
      snap.overlay = "MOVED_AWAY";
      return;
    }
    if (snap.enrolled) {
      snap.overlay = { CredentialRevoked: "REVOKED", UntrustedIssuerKey: "KEY_UNTRUSTED", IssuerInactive: "ISSUER_SUSPENDED" }[br] || null;
    } else {
      // 아직 지원 신청 전(또는 새 증명으로 다시 연결하기 전) — 내 증명의 체인 상태를 직접 본다
      try {
        snap.credStatus = await api.get(url("/api/citizen/credential-status",
          { kid: snap.cred.keyId || snap.cred.issuerKid, idx: snap.cred.statusIdx }));
      } catch (_) {
        snap.credStatus = null;
      }
      const cs = snap.credStatus;
      if (cs) snap.overlay = cs.revoked ? "REVOKED" : !cs.issuer_active ? "ISSUER_SUSPENDED" : !cs.key_trusted ? "KEY_UNTRUSTED" : null;
    }
    if (snap.overlay === "REVOKED") {
      // 날짜·사유는 구청 창구 세션이 있을 때만 보인다(대상자에게 알린 사유만 — 내부 메모는 없다)
      if (snap.me === undefined) {
        try { snap.me = await officeMe(); } catch (_) { snap.me = null; }
      }
      const idx = Number(snap.enrolled ? snap.view.grant.status_idx : snap.cred.statusIdx);
      snap.revocation = snap.me ? (snap.me.revocations.find((r) => Number(r.status_idx) === idx) || null) : null;
    }
  }

  // ── 구청 창구: 신청 · 자동 저장 ──────────────────────────

  /** 발급(재발급) 신청 — 보유자 공개키와 그 키로 서명한 키 소유 증명을 보낸다(6.1). 개인키는 보내지 않는다. */
  async function submitRequest(body) {
    const ch = await api.post("/api/citizen/office/challenge", { purpose: "request" });
    const proof = await W.signProofJwt(ch);
    const jwk = await W.holderPublicJwk();
    const res = await api.post("/api/citizen/office/credential-requests", {
      kind: body.kind, holder_jwk: jwk, proof_jwt: proof, reason: body.reason || null, report_lost: !!body.report_lost,
    });
    S.pickup = { busy: false, error: null, tried: null };
    return setJourney({ requestId: res.request.request_id, kind: body.kind, reason: body.reason || null,
      reportLost: !!body.report_lost, worldId: S.program ? S.program.world_id : null });
  }

  /**
   * 승인된 증명 받기 → 내 키에 묶였는지 확인하고 암호화 저장 → 수령 확인(ack, 서버 사본 삭제).
   * 받기에도 보유자 키 소유 증명이 필요하다(같은 주민을 고른 다른 사람이 받아 가지 못하게). 받은 증명의 cnf.jwk 가
   * 내 키가 아니면 지갑이 저장하지 않는다(NOT_MY_CREDENTIAL) — 그때는 수령 확인도 보내지 않는다.
   */
  async function pickupCredential(requestId) {
    if (S.pickup.busy) return null;
    S.pickup = { busy: true, error: null, tried: requestId };
    try {
      if (!S.program) await loadProgram();
      const ch = await api.post("/api/citizen/office/challenge", { purpose: "pickup", request_id: requestId });
      const proof = await W.signProofJwt(ch, { requestId });
      const res = await api.post(url("/api/citizen/office/credential-requests", requestId, "pickup"), { proof_jwt: proof });
      const saved = await W.credentials.add(res.credential, { requestId, chain: chainOf(S.program) });
      rememberCredWorld(saved.id, S.program.world_id);
      // 재발급이면 예전 증명은 보관 처리한다(지우지 않는다) — 지금 쓰는 증명이 하나만 남게
      for (const c of await W.credentials.list()) {
        if (!c.archivedAt && c.id !== saved.id) await W.credentials.archive(c.id);
      }
      try {
        await api.post(url("/api/citizen/office/credential-requests", requestId, "ack"), { ack_token: res.ack_token });
      } catch (_) { /* 다음에 열 때 다시 받으며 수령 확인을 보낸다(서버 사본은 24시간 뒤 지워진다) */ }
      return saved;
    } catch (e) {
      S.pickup.error = e;
      throw e;
    } finally {
      S.pickup.busy = false;
    }
  }

  /** 서구청 처리 상태를 3초마다 본다(화면이 보일 때만). 처리되면 onDecided(req) 를 한 번 부른다. */
  function watchRequest(onDecided) {
    const p = poll(async () => {
      const j = journey();
      if (!j.requestId) return;
      const me = await officeMe();
      if (!me) return;
      const req = me.requests.find((r) => r.request_id === j.requestId);
      if (!req || req.status === "pending") return;
      p.stop();
      await onDecided(req);
    }, PICKUP_POLL_MS, { immediate: false });
    return keepPoller(p);
  }

  // ── iM뱅크 창구: 지원 신청 ──────────────────────────────

  async function logSent(ch, names, result) {
    try {
      await W.log.add({ to: "iM뱅크", aud: ch.aud, names, labels: names.map(claimLabel), result,
        at: Math.floor(Date.now() / 1000) });
    } catch (_) { /* 기록 실패가 신청 결과를 가리지 않게 */ }
  }

  /**
   * 요청 번호(끝에 내 주소) → 제시물(KB-JWT) + 주소 주인 서명 → 지원 신청(6.3). 시간 초과·서명 문제면 새 번호로 한 번 더.
   * → {res} (200 응답 — ok:false 업무 거절 포함) 또는 {error}
   */
  async function runApplication() {
    const st = await W.status();
    const cred = await W.credentials.current();
    if (!cred) return { error: { code: "NO_CREDENTIAL", message: "이 폰에 증명이 없습니다. 서구청 자격 확인부터 다시 해 주세요." } };
    if (!S.program) await loadProgram();
    for (let attempt = 0; attempt < 2; attempt++) {
      let ch = null;
      let names = [];
      try {
        ch = await api.post("/api/citizen/applications/challenge", { program_id: S.program.program.id, wallet_address: st.address });
        names = Array.isArray(ch.required) && ch.required.length ? ch.required : requiredNames();
        const presentation = await W.present(cred.sdJwt, names, ch);
        const signature = await W.signAddressProof(ch);
        let res;
        try {
          res = await api.post("/api/citizen/applications",
            { nonce: ch.nonce, wallet_address: st.address, address_signature: signature, presentation });
        } catch (e) {
          if (e && e.status) await logSent(ch, names, "rejected");   // 서버가 받은 뒤 거절 — 보낸 것은 보낸 것이다
          throw e;
        }
        // 같은 지갑으로 다시 연결(서명키 교체 뒤, 옮긴 돈 0원)은 "옮김"이 아니라 "다시 연결"로 적는다
        const logged = res.result === "rebound" && !(Number(res.moved) > 0) ? "rejoined" : res.result;
        await logSent(ch, names, logged || (res.ok ? "ok" : "rejected"));
        if (!res.ok && res.error && RETRY_CODES.has(res.error.code) && attempt === 0) continue;
        return { res };
      } catch (e) {
        if (attempt === 0 && e && RETRY_CODES.has(e.code)) continue;
        return { error: e };
      }
    }
    return { error: { code: "BAD_KB" } };
  }

  // ── 공용 조각 ─────────────────────────────────────────

  function journeyLabels(mode) {
    if (mode === "recover") return ["서구청 확인", "보낼 정보 확인", "남은 지원금 이 폰으로 옮기기"];
    if (mode === "key_rotated") return ["서구청 증명 다시 받기", "보낼 정보 확인", "지원금 다시 연결"];
    return ["서구청 자격 확인", "iM뱅크에 보낼 정보 확인·동의", "지원금 받기"];
  }

  /** 여정 진행 표시 ①②③ — current 는 지금 단계(4 면 모두 끝남). aria-current="step" 이 지금 단계다. */
  function journeySteps(current, mode) {
    return h("ol", { class: "journey", "aria-label": "진행 단계" }, journeyLabels(mode).map((label, i) => {
      const n = i + 1;
      const state = n < current ? "done" : n === current ? "current" : "todo";
      return h("li", { class: `journey-step ${state}`, testid: `journey-step-${n}`, "aria-current": n === current ? "step" : null },
        h("span", { class: "journey-num", "aria-hidden": "true" }, state === "done" ? "✓" : String(n)),
        h("span", { class: "journey-label" }, label,
          h("span", { class: "sr-only" }, state === "done" ? " — 끝남" : state === "current" ? " — 지금 단계" : " — 대기")));
    }));
  }

  function modeOf(snap) {
    const j = snap ? snap.j : journey();
    if (j.mode === "recover" || j.mode === "key_rotated") return j.mode;
    return "new";
  }

  /** 공개 시연 서버의 대기 안내 — 누가 승인하는지(발표자가 서구청 역할)와 자동 종료(서버 PENDING_TTL, 분). 비공개 모드면 없다. */
  function publicPendingNote() {
    const p = S.program;
    if (!p || !p.public_demo) return null;
    return h("p", { class: "help", testid: "public-pending-note" },
      `공개 시연 서버에서는 서구청 담당자 역할을 발표자(서버 운영자)가 맡아 콘솔에서 승인합니다 — 발표 중이면 질의응답이 끝난 뒤 처리합니다. `
      + `처리되지 않은 신청은 ${num(p.pending_ttl_minutes)}분 뒤 자동으로 닫힙니다.`);
  }

  function identityLine(me) {
    if (!me) return null;
    return h("p", { class: "identity" },
      h("span", { class: "chip warn" }, "모의 본인확인"), " ",
      `시연 주민 ${me.resident.display_name}으로 진행합니다 — 실제 본인확인은 하지 않았습니다.`);
  }

  function programLine(p) {
    const pr = p.program;
    return `${pr.name} · 사업 기간(${dateYear(pr.starts_at)}~${dateYear(pr.valid_until)}) 동안 아동 1명당 ${won(pr.amount_per_child)} · `
      + `${pr.gungu} 급식카드 가맹점에서 · 1회 ${won(pr.max_per_payment)}까지`;
  }

  // ── 첫 화면 #/welcome ──────────────────────────────────

  async function screenWelcome(params, ctx) {
    screen("시작");
    const st = S.status = await W.open();
    if (st.exists) return go("#/home", true);
    const blocked = st.reason === "insecure" ? "INSECURE_CONTEXT" : st.reason === "no_storage" ? "NO_STORAGE"
      : st.reason === "no_library" ? "NO_LIBRARY" : null;
    show(ctx, [
      h("a", { class: "card find-card", href: "#/find", testid: "find-start" },
        h("span", { class: "find-card-title" }, "받을 수 있는 지원 찾기(지갑 없이)"),
        h("span", { class: "help" }, "사는 곳과 가구 상황을 적으면 대구의 지원 사업을 찾아 드립니다.")),
      h("section", { class: "hero stack" },
        h("h1", null, "아동급식 지원금, 이 폰으로 받고 씁니다"),
        h("p", { class: "lead" }, "서류 대신 필요한 사실만 보여 주고 지원을 받습니다."),
        blocked ? h("p", { class: "banner danger", role: "alert", testid: "wallet-unavailable" }, say({ code: blocked })) : null,
        h("button", { type: "button", class: "btn primary big wide", testid: "start", disabled: !!blocked,
          onclick: () => { setJourney({ mode: "new", requestId: null }); go("#/setup"); } }, "시작하기"),
        h("button", { type: "button", class: "btn ghost big wide recover-btn", testid: "recover-start",
          onclick: () => { setJourney({ mode: "recover", requestId: null }); go("#/recover"); } },
        "폰을 바꿨거나 지갑이 지워졌어요")),
      h("ul", { class: "points" },
        h("li", null, "서구청이 자격을 확인하면 이 폰에 증명이 저장됩니다."),
        h("li", null, "iM뱅크에는 꼭 필요한 4가지만 보냅니다. 이름·소득은 보내지 않습니다."),
        h("li", null, "서구 급식카드 가맹점에서 결제 번호로 씁니다.")),
    ]);
  }

  // ── 지갑 만들기 #/setup ───────────────────────────────

  function afterSetup() {
    return journey().mode === "recover" ? "#/recover" : "#/verify-id";
  }

  function walletReady(st, persisted) {
    const next = () => go(afterSetup());
    const recover = journey().mode === "recover";
    const card = h("section", { class: "card ok-card stack", testid: "wallet-ready", role: "status" },
      h("h2", null, "지갑을 만들었습니다."),
      st && st.checkNumber ? h("p", { class: "help" }, `지갑 확인 번호 ${st.checkNumber} — 서구청에 전화로 문의할 때 불러 주세요.`) : null,
      persisted === false ? h("p", { class: "banner warn" },
        "브라우저가 저장 공간을 정리하면 지갑이 지워질 수 있습니다. 지워져도 재발급으로 잔액을 되찾을 수 있습니다.") : null,
      h("button", { type: "button", class: "btn primary big wide", testid: "setup-next",
        onclick: (e) => { e.stopPropagation(); next(); } }, recover ? "다음: 다시 받기 신청" : "다음: 본인 확인"));
    // 카드 어디를 눌러도 다음으로(버튼이 키보드 경로다)
    card.addEventListener("click", next);
    return card;
  }

  function setupDetails() {
    return h("details", { class: "more" }, h("summary", null, "자세히"),
      h("p", null, "지갑은 이 폰의 브라우저 안에서 만들고 보관합니다. 열쇠는 서버로 보내지 않습니다. 브라우저 데이터를 지우면 지갑도 "
        + "지워집니다. 지워져도 서구청에서 다시 확인받으면 남은 지원금을 되찾을 수 있습니다."),
      h("p", { class: "help" }, "다만 웹 앱이라 지갑 프로그램을 서버가 내려줍니다. 서버 프로그램이 바뀌면 열쇠를 쓸 수 있으므로, "
        + "앱 배포와 코드 서명은 실서비스 과제입니다."));
  }

  async function screenSetup(params, ctx) {
    screen("지갑 만들기");
    const st = S.status = await W.open();
    const head = [backLink("#/welcome", "처음으로"), h("h1", null, "지갑 만들기"),
      h("p", { class: "lead" }, "이 폰에 지원금 지갑을 만듭니다.")];
    if (st.exists) return show(ctx, [head, walletReady(st, st.persisted), setupDetails()]);
    const blocked = st.reason === "insecure" ? "INSECURE_CONTEXT" : st.reason === "no_storage" ? "NO_STORAGE"
      : st.reason === "no_library" ? "NO_LIBRARY" : null;
    if (blocked) return show(ctx, [head, h("p", { class: "banner danger", role: "alert", testid: "wallet-unavailable" }, say({ code: blocked }))]);

    const out = h("div", { class: "stack", "aria-live": "polite" });
    const btn = h("button", { type: "button", class: "btn primary big wide", testid: "wallet-create" }, "지갑 만들기");
    btn.addEventListener("click", () => busy(btn, async () => {
      fill(out, h("p", { class: "muted", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), " 지갑을 만드는 중…"));
      try {
        const made = await W.create();
        S.status = await W.status();
        btn.hidden = true;
        fill(out, walletReady(S.status, made.persisted));
        out.querySelector("[data-testid=setup-next]").focus();
      } catch (e) {
        if (e && e.code === "WALLET_EXISTS") return go("#/home");
        fill(out, h("p", { class: "banner danger", role: "alert" }, say(e)));
      }
    }));
    show(ctx, [head,
      h("ul", { class: "points" },
        h("li", null, "지갑 열쇠는 이 폰 안에서 만들고, 서버로 보내지 않습니다."),
        h("li", null, "복구 문구를 적어 둘 필요가 없습니다. 폰을 바꾸면 서구청 확인으로 다시 받습니다.")),
      btn, out, setupDetails()]);
  }

  // ── 본인 확인(모의) #/verify-id ────────────────────────

  function afterVerify(next) {
    if (next === "home") return "#/home";
    if (next === "recover" || (!next && journey().mode === "recover")) return "#/recover";
    if (next === "credential") return "#/credential";
    return "#/apply/eligibility";
  }

  async function screenVerify(params, ctx) {
    screen("본인 확인");
    const next = ctx.query.next;
    const [list, me] = await Promise.all([api.get("/api/citizen/residents"), officeMe().catch(() => null)]);
    const out = h("div", { "aria-live": "polite" });
    const pool = !!list.pool;   // 공개 시연 서버: 고른 주민의 빈 가구(번호)를 서버가 배정한다
    const startSession = async (residentId, name) => {
      const res = await api.post("/api/citizen/office/session", { resident_id: residentId });
      const to = afterVerify(next);
      // ① 신청·재발급 화면은 본문(identityLine)에 같은 문장이 있다 — 그때는 토스트로 한 번 더 띄우지 않는다
      if (to !== "#/apply/eligibility" && to !== "#/recover") {
        toast(res.notice || `시연 주민 ${name || res.resident.display_name}으로 진행합니다 — 실제 본인확인은 하지 않았습니다.`);
      } else if (pool && res.resident) {
        toast(`시연 주민 번호 ${res.resident.resident_id} — 다른 폰에서 이어 할 때 이 번호를 넣으세요.`);
      }
      go(to);
    };
    const cards = list.items.map((r) => {
      const current = me && (me.resident.persona || me.resident.resident_id) === r.resident_id;
      const btn = h("button", { type: "button", class: "resident" + (current ? " current" : ""), testid: `resident-${r.resident_id}`,
        "aria-describedby": `hint-${r.resident_id}` },
      h("span", { class: "resident-name" }, r.display_name),
      h("span", { class: "resident-meta", id: `hint-${r.resident_id}` }, `대구 ${r.district} · ${r.hint}`),
      current ? h("span", { class: "chip info" }, "지금 진행 중") : null);
      btn.addEventListener("click", () => busy(btn, async () => {
        try {
          await startSession(r.resident_id, pool ? null : r.display_name);
        } catch (e) {
          fill(out, h("p", { class: "banner danger", role: "alert" }, say(e)));
        }
      }));
      return h("li", null, btn);
    });
    let resume = null;
    // 새 폰으로 옮기는 중(재발급)인가 — 공개 시연 서버에서 카드를 고르면 빈 가구(새 번호)가 배정돼 예전 지원금과 이어지지 않는다
    const recovering = pool && (next === "recover" || (!next && journey().mode === "recover"));
    if (pool) {
      // 다른 폰(다른 브라우저)에서 같은 가구로 이어 하기 — 분실·기기 변경 재발급 시연
      const code = h("input", { id: "resident-code", type: "text", testid: "resident-code", maxlength: 20, autocomplete: "off",
        placeholder: "예: R-101-007", "aria-describedby": "resident-code-help" });
      const go2 = h("button", { type: "button", class: "btn ghost", testid: "resident-code-go" }, "이 번호로 이어 하기");
      go2.addEventListener("click", () => busy(go2, async () => {
        const v = code.value.trim().toUpperCase();
        if (!/^R-\d{3}-\d{3}$/.test(v)) {
          fill(out, h("p", { class: "banner danger", role: "alert" }, "시연 주민 번호는 R-101-007 모양입니다."));
          return;
        }
        try {
          await startSession(v, null);
        } catch (e) {
          fill(out, h("p", { class: "banner danger", role: "alert" }, say(e)));
        }
      }));
      // 새 폰으로 옮기는 중(재발급)이면 처음부터 펼쳐 카드 목록 위에 둔다 — 분실 시연의 막다른 길(새 가구 배정 → 옮길 지원금 없음)을 막는다
      resume = h("details", { class: "card stack tight", testid: "resident-resume", open: recovering },
        // 분실 시연에서도 이름 '다른 폰에서 이어 하기'는 그대로 둔다 — 서구청 콘솔 안내(admin.js reissue-no-previous)와 발표 메모가 이 이름을 가리킨다
        h("summary", null, recovering ? "다른 폰에서 이어 하기 — 처음 폰의 번호로 (분실·기기 변경)" : "다른 폰에서 이어 하기"),
        h("div", { class: "field" }, h("label", { for: "resident-code" }, "시연 주민 번호"), code,
          h("p", { class: "help", id: "resident-code-help" }, "처음 폰의 본인 확인 화면이나 안내에 나온 번호(R-101-007 모양)를 넣으세요."
            + (recovering ? " 아래 카드를 고르면 새 가구가 배정돼 옮길 지원금이 없습니다." : ""))),
        go2);
    }
    const pickHelp = [
      h("p", { class: "help" }, "시연에 쓸 데모 주민을 고르세요. 고른 주민의 가구 정보로 서구청이 자격을 확인합니다."),
      pool ? h("p", { class: "help", testid: "resident-pool-note" },
        "공개 시연 서버라 여러 사람이 함께 씁니다. 같은 주민을 골라도 사람마다 번호가 다른 가구를 배정하므로 서로 막히지 않습니다(주민마다 500가구, 매일 새벽 초기화).") : null,
    ];
    const residentList = h("ul", { class: "residents" }, cards);
    // 재발급 중(공개 시연)에는 카드 목록을 접어 둔다 — 비공개 모드와 평소 경로는 그대로다
    const picker = recovering
      ? [h("details", { class: "card stack tight", testid: "resident-new" },
        h("summary", null, "새 가구로 시작 (분실 시연이 아닐 때)"), pickHelp, residentList)]
      : [pickHelp, residentList];
    show(ctx, [
      backLink(S.status && S.status.exists ? "#/home" : "#/welcome", S.status && S.status.exists ? "홈" : "처음으로"),
      h("h1", null, "본인 확인 (모의)"),
      h("p", { class: "banner warn demo-band", testid: "demo-identity-notice" }, list.notice),
      me ? h("div", { class: "card stack tight" },
        h("p", null, `지금 시연 주민 ${me.resident.display_name}으로 진행 중입니다.`),
        pool ? h("p", { class: "help", testid: "resident-number" }, `시연 주민 번호 ${me.resident.resident_id} — 다른 폰에서 이어 할 때 넣으세요.`) : null,
        h("button", { type: "button", class: "btn primary wide", testid: "verify-continue", onclick: () => go(afterVerify(next)) }, "이대로 계속")) : null,
      recovering ? [resume, picker] : [picker, resume],
      out,
    ]);
  }

  // ── ① 서구청 자격 확인 #/apply/eligibility ─────────────

  async function screenEligibility(params, ctx) {
    screen("서구청 자격 확인");
    const snap = await snapshot();
    if (!ctx.alive()) return;
    if (snap.state === "NO_WALLET") return go("#/setup", true);
    const j = snap.j;
    const mode = modeOf(snap);
    if (mode === "recover" && !j.requestId && !snap.cred) return go("#/recover", true);
    const me = snap.me !== undefined ? snap.me : await officeMe().catch(() => null);
    if (!ctx.alive()) return;

    const isKey = mode === "key_rotated";
    const head = [backLink("#/home", "홈"), h("h1", null, isKey ? "증명 다시 받기" : mode === "recover" ? "서구청 확인" : "① 서구청 자격 확인"),
      journeySteps(1, mode)];
    const statusBox = h("div", { class: "stack", testid: "request-status", role: "status", "aria-live": "polite" });
    const body = h("div", { class: "stack" });

    const toConsent = () => go("#/apply/consent");
    const doneView = (auto) => {
      fill(statusBox, h("div", { class: "banner ok" }, h("strong", null, "서구청 확인이 끝났습니다."),
        h("p", null, mode === "recover" ? "새 증명을 이 폰에 저장했습니다. 다음 단계에서 남은 지원금을 이 폰으로 옮깁니다."
          : "자격 증명을 이 폰에 저장했습니다. 다음 단계에서 iM뱅크에 보낼 정보를 확인합니다.")));
      fill(body, h("button", { type: "button", class: "btn primary big wide", testid: "apply-start", onclick: toConsent },
        mode === "recover" ? "② 보낼 정보 확인하고 옮기기" : "② 보낼 정보 확인하기"));
      if (auto) keepTimer(setTimeout(() => { if (ctx.alive()) toConsent(); }, 1500));
    };
    const failView = (e) => {
      const notMine = e && (e.code === "NOT_MY_CREDENTIAL" || e.code === "NOT_REQUEST_HOLDER");
      fill(statusBox, h("div", { class: "banner danger", role: "alert" },
        h("p", null, notMine ? say(e) : "증명을 저장하지 못했습니다. [증명 다시 받기]를 눌러 주세요."),
        !notMine && e ? h("p", { class: "help" }, say(e)) : null));
      const retry = h("button", { type: "button", class: "btn primary big wide", testid: "pickup-credential" }, "증명 다시 받기");
      retry.addEventListener("click", () => busy(retry, () => doPickup()));
      fill(body, retry);
    };
    async function doPickup() {
      const id = journey().requestId;
      fill(statusBox, h("p", { class: "muted" }, h("span", { class: "spinner", "aria-hidden": "true" }),
        " 서구청이 승인했습니다. 증명을 이 폰에 저장하고 있습니다…"));
      fill(body);
      try {
        await pickupCredential(id);
        if (ctx.alive()) doneView(true);
      } catch (e) {
        if (!ctx.alive()) return;
        if (isAuthError(e)) return needVerify(e);
        failView(e);
      }
    }
    const rejectedView = (req) => {
      fill(statusBox, h("div", { class: "banner danger" },
        h("p", null, `서구청이 신청을 반려했습니다: ${req.public_reason || "사유를 확인해 주세요."}`)));
      fill(body,
        h("button", { type: "button", class: "btn ghost wide", testid: "appeal-info",
          onclick: () => appealSheet(req.decided_at, req.public_reason) }, "이의 신청 안내"),
        h("button", { type: "button", class: "btn link", testid: "request-again",
          onclick: () => { setJourney({ requestId: null }); router.refresh(); } }, "다시 신청하기"));
    };
    const pendingView = () => {
      const lost = j.kind === "reissue" && j.reportLost;
      fill(statusBox,
        j.kind === "reissue" ? h("div", { class: "banner info" },
          h("p", null, lost ? "분실 신고를 접수했습니다. 서구청이 본인임을 확인하면 예전 폰의 증명을 멈추고 새 증명을 보냅니다. "
            + "확인 전화를 받을 수 있게 해 주세요(시연)." : j.reason === "key_rotated"
            ? "증명 다시 받기를 신청했습니다. 서구청이 확인하면 새 증명을 이 폰에 저장합니다."
            : "다시 받기 신청을 접수했습니다. 서구청이 본인임을 확인하면 새 증명을 보냅니다. 확인 전화를 받을 수 있게 해 주세요(시연).")) : null,
        h("p", { class: "waiting" }, h("span", { class: "spinner", "aria-hidden": "true" }), " 서구청이 확인하고 있습니다."),
        h("p", { class: "help" }, "승인되면 앱이 스스로 증명을 받아 저장하고 다음 단계로 넘어갑니다. 이 화면을 닫아도 됩니다."),
        publicPendingNote());
      fill(body);
      watchRequest(async (req) => {
        if (!ctx.alive()) return;
        if (req.status === "approved") return doPickup();
        if (req.status === "rejected") return rejectedView(req);
        router.refresh();
      });
    };
    const needVerify = (e) => {
      fill(statusBox, h("p", { class: "banner warn" }, e ? say(e) : "먼저 본인 확인(모의)을 해 주세요."));
      fill(body, h("a", { class: "btn primary big wide", href: "#/verify-id?next=eligibility", testid: "verify-start" }, "본인 확인(모의)하기"));
    };
    const beforeView = () => {
      if (!me) return needVerify(null);
      fill(statusBox);
      const btn = h("button", { type: "button", class: "btn primary big wide", testid: "request-credential" },
        isKey ? "서구청에 증명 다시 받기 신청" : "서구청에 자격 확인 신청");
      const err = h("div", { "aria-live": "assertive" });
      btn.addEventListener("click", () => busy(btn, async () => {
        fill(err);
        try {
          await submitRequest(isKey ? { kind: "reissue", reason: "key_rotated", report_lost: false } : { kind: "new" });
          router.refresh();
        } catch (e) {
          if (isAuthError(e)) return needVerify(e);
          fill(err, h("p", { class: "banner danger", role: "alert" }, say(e)));
        }
      }));
      fill(body, btn, err);
    };

    show(ctx, [
      head,
      h("p", { class: "lead" }, isKey ? "서구청 서명이 바뀌어 증명을 새로 받아야 합니다. 같은 지갑으로 다시 받습니다."
        : mode === "recover" ? "서구청이 본인임을 확인하면 새 증명이 이 폰에 저장됩니다. 그다음 남은 지원금을 이 폰으로 옮깁니다."
          : "서구청이 가구 정보로 아동급식 지원 대상인지 확인합니다. 확인되면 자격 증명이 이 폰에 저장되고 다음 단계로 넘어갑니다."),
      identityLine(me),
      statusBox, body,
    ]);

    const req = snap.req;
    if (snap.state === "CREDENTIAL_READY") {
      if (S.pickup.error && S.pickup.tried === j.requestId) failView(S.pickup.error);
      else doPickup();
    } else if (snap.state === "REQUEST_PENDING" || snap.state === "RECOVERING") {
      if (snap.me === null) needVerify({ code: "SESSION_EXPIRED" });
      else pendingView();
    } else if (req && req.status === "rejected") {
      rejectedView(req);
    } else if (snap.cred && !(isKey && snap.overlay === "KEY_UNTRUSTED")) {
      if (snap.overlay || snap.state === "ENROLLED") {
        fill(statusBox, h("p", { class: snap.overlay ? "banner warn" : "banner ok" },
          snap.overlay ? "홈의 안내를 확인해 주세요." : "이미 지원금을 받았습니다."));
        fill(body, h("a", { class: "btn primary wide", href: "#/home" }, "홈으로"));
      } else doneView(false);
    } else {
      beforeView();
    }
  }

  // ── ② 보낼 정보 확인·동의 #/apply/consent ───────────────

  async function screenConsent(params, ctx) {
    screen("보낼 정보 확인");
    const snap = await snapshot();
    if (!ctx.alive()) return;
    if (snap.state === "NO_WALLET") return go("#/setup", true);
    if (!snap.cred || snap.state === "CREDENTIAL_READY" || snap.state === "REQUEST_PENDING" || snap.state === "RECOVERING") {
      return go("#/apply/eligibility", true);
    }
    if (snap.overlay) return go("#/home", true);   // 폐기·정지·종료 등은 홈의 상태 띠가 안내한다
    if (snap.state === "ENROLLED") return go("#/home", true);   // 이미 받았다(③ 결과에서 뒤로 가기) — 홈이 잔액을 보인다
    const mode = modeOf(snap);
    const p = snap.program;
    const required = p.claims.filter((c) => c.need === "required");
    const names = new Set(required.map((c) => c.claim));
    let inCred = CLAIM_ORDER;
    try {
      inCred = Object.keys(window.DaeguSdJwt.listClaims(snap.cred.sdJwt));
    } catch (_) { /* 목록을 못 읽으면 10가지 기본 목록 */ }
    const notSent = CLAIM_ORDER.filter((k) => inCred.includes(k) && !names.has(k));

    const consent = h("input", { type: "checkbox", id: "consent", testid: "apply-consent" });
    const submit = h("button", { type: "button", class: "btn primary big wide", testid: "apply-submit", disabled: true },
      mode === "recover" ? "동의하고 옮기기" : "동의하고 신청");
    consent.addEventListener("change", () => { submit.disabled = !consent.checked; });
    submit.addEventListener("click", () => {
      // 더블탭 보호: 두 번째 탭은 go() 의 같은 주소 분기로 결과 화면을 즉시 다시 그려 ③ 결과(프라이버시 문장)를 건너뛰게 한다
      if (!consent.checked || S.applyIntent || S.applying) return;
      submit.disabled = true;
      S.applyIntent = true;
      go("#/apply/result");
    });

    show(ctx, [
      backLink("#/home", "홈"),
      h("h1", null, mode === "recover" ? "② 보낼 정보 확인" : "② iM뱅크에 보낼 정보 확인·동의"),
      journeySteps(2, mode),
      // 이 지갑에 지급 기록이 있는데 지금 증명과 묶이지 않았다(서명키 교체 뒤 새 증명) — 새로 받는 게 아니라 다시 연결한다
      snap.view && snap.view.grant && !snap.enrolled ? h("p", { class: "banner info" }, "이미 받은 지원금이 있습니다. 새 증명으로 다시 연결합니다.") : null,
      h("section", { class: "card stack tight", "aria-labelledby": "c-prog" },
        h("h2", { id: "c-prog" }, "1. 지원 내용"),
        h("p", null, programLine(p)),
        h("p", { class: "help" }, `운영: ${p.program.operator}`)),
      h("section", { class: "card stack tight", "aria-labelledby": "c-send" },
        h("h2", { id: "c-send" }, `2. iM뱅크에 보낼 정보 ${required.length}가지`),
        h("ul", { class: "send-list" }, required.map((c) => h("li", null,
          h("span", { class: "send-name" }, c.label), h("span", { class: "help" }, c.why)))),
        h("div", { class: "not-sent" },
          h("h3", null, `보내지 않는 정보 ${notSent.length}가지`, h("span", { class: "help" }, " (이 폰에만 남습니다)")),
          h("p", { testid: "not-sent-list" }, notSent.map(claimLabel).join(", ")))),
      h("section", { class: "card stack tight", "aria-labelledby": "c-agree" },
        h("h2", { id: "c-agree" }, "3. 동의"),
        h("label", { class: "check", for: "consent" }, consent,
          h("span", null, `위 ${required.length}가지를 iM뱅크에 보내는 데 동의합니다.`)),
        submit),
    ]);
  }

  // ── ③ 지원금 받기 #/apply/result ───────────────────────

  function stepsDetails(v) {
    const steps = (v && v.steps) || [];
    if (!steps.length) return null;
    return h("details", { class: "more" }, h("summary", null, "자세히"),
      h("p", { class: "help" }, "iM뱅크가 이렇게 확인했습니다."),
      h("ol", { class: "checks" }, steps.map((s) => {
        const [word, cls] = STEP_STATE[s.state] || STEP_STATE.pending;
        return h("li", null, h("span", null, STEP_WORDS[s.key] || s.label), " ", h("span", { class: `chip ${cls}` }, word));
      })),
      h("p", { class: "help" }, "iM뱅크에는 이름·소득을 보내지 않았습니다. 다만 시연 서버 한 대가 구청과 은행 역할을 함께 하므로, "
        + "서버 운영자 수준에서는 둘을 이을 수 있습니다."));
  }

  function resultCard(out, mode) {
    const res = out.res;
    let cls = "ok";
    let title;
    const lines = [];
    if (out.error) {
      cls = "fail";
      title = say(out.error);
    } else if (res.result === "granted") {
      title = `지원금 ${won(res.amount)}이 들어왔습니다.`;
      lines.push("iM뱅크에는 이름·소득을 보내지 않았습니다.");
      if (res.balance !== undefined) lines.push(`쓸 수 있는 지원금 ${won(res.balance)}`);
    } else if (res.result === "rebound") {
      // 같은 지갑으로 다시 연결(서명키 교체 뒤)이면 옮긴 금액(moved)은 0 이다 — 그때는 지금 잔액을 말한다
      title = mode === "key_rotated" || !(Number(res.moved) > 0)
        ? `새 증명으로 다시 연결했습니다. 남은 지원금 ${won(res.balance)}을 다시 쓸 수 있습니다.`
        : `남은 지원금 ${won(res.moved)}을 이 폰으로 옮겼습니다.`;
      lines.push("새로 지급된 돈은 없습니다.");
    } else if (res.result === "already_granted") {
      cls = "info";
      title = say({ code: "already_granted" });
      lines.push(`남은 금액 ${won(res.balance)}`);
    } else {
      cls = "fail";
      title = say(res.error, { prev: res.previous_status_idx, balance: res.balance });
    }
    const ok = !out.error && res.ok;
    return h("section", { class: `result-card ${cls} stack tight`, testid: "apply-result", role: "status",
      "data-result": out.error ? "error" : res.result },
    h("p", { class: "result-title" }, title),
    lines.map((l) => h("p", null, l)),
    !out.error ? stepsDetails(res.verification) : null,
    h("div", { class: "row actions" },
      ok ? h("a", { class: "btn primary", href: "#/pay", testid: "result-pay" }, "결제하기") : null,
      h("a", { class: "btn ghost", href: "#/home", testid: "result-home" }, "홈으로"),
      !ok && out.error && RETRY_CODES.has(out.error.code) ? h("a", { class: "btn ghost", href: "#/apply/consent" }, "다시 신청") : null));
  }

  async function screenResult(params, ctx) {
    screen("지원금 받기");
    const st = S.status = await W.status();
    if (!st.exists) return go("#/welcome", true);
    const mode = modeOf(null);
    const head = [backLink("#/home", "홈"), h("h1", null, mode === "recover" ? "③ 남은 지원금 이 폰으로 옮기기" : "③ 지원금 받기")];
    const progress = () => h("p", { class: "waiting", role: "status", testid: "apply-progress" }, h("span", { class: "spinner", "aria-hidden": "true" }),
      " iM뱅크가 증명이 진짜인지, 폐기되지 않았는지 확인하고 있습니다.");
    if (S.applyIntent) {
      S.applyIntent = false;
      S.applying = true;
      show(ctx, [head, journeySteps(3, mode), progress()]);
      try {
        const out = await runApplication();
        S.lastApply = Object.assign({ mode }, out);
      } finally {
        S.applying = false;
      }
      if (!ctx.alive()) {
        // 보내는 동안 이 화면이 다시 그려졌다(더블탭·hashchange) — 결과를 지금 화면에 다시 그린다
        if (router.current() === "#/apply/result") router.refresh();
        return;
      }
    } else if (S.applying) {
      // 앞선 화면이 신청을 보내는 중 — 결과가 오면 그 화면이 다시 그린다. 홈으로 보내 ③ 결과를 건너뛰지 않는다
      show(ctx, [head, journeySteps(3, mode), progress()]);
      return;
    }
    if (!S.lastApply) return go("#/home", true);
    const done = !S.lastApply.error && S.lastApply.res && S.lastApply.res.ok;
    show(ctx, [head, journeySteps(done ? 4 : 3, S.lastApply.mode), resultCard(S.lastApply, S.lastApply.mode)]);
  }

  // ── 홈 #/home ─────────────────────────────────────────

  function bandFor(snap) {
    const o = snap.overlay;
    const view = snap.view || {};
    let text = "";
    let tone = "danger";
    const actions = [];
    if (o === "REVOKED") {
      const r = snap.revocation;
      if (r && r.category === "technical") {
        text = "분실 신고로 이 폰의 증명을 멈췄습니다. 새 폰에서 다시 받으면 남은 지원금이 옮겨집니다. 신고한 적이 없다면 서구청에 바로 알려 주세요.";
        actions.push(h("button", { type: "button", class: "btn ghost", testid: "contact-info", onclick: contactSheet }, "서구청 문의 안내"));
      } else if (r) {
        text = `${date(r.at)} 서구청이 증명을 폐기해 지원금 사용이 멈췄습니다. 사유: ${r.public_reason || "—"}`;
        actions.push(h("button", { type: "button", class: "btn ghost", testid: "appeal-info",
          onclick: () => appealSheet(r.at, r.public_reason) }, "이의 신청 안내"));
      } else {
        text = "서구청이 이 증명을 폐기해 지원금을 쓸 수 없습니다.";
        actions.push(h("a", { class: "btn ghost", href: "#/verify-id?next=home", testid: "reason-view" }, "사유 보기"));
      }
    } else if (o === "MOVED_AWAY") {
      text = "이 지갑의 지원금은 재발급된 새 지갑으로 옮겨졌습니다.";
      actions.push(h("button", { type: "button", class: "btn ghost", testid: "wallet-wipe", onclick: wipeWallet }, "이 기기 지갑 지우기"));
    } else if (o === "KEY_UNTRUSTED") {
      tone = "warn";
      text = "서구청 서명이 바뀌어 증명을 새로 받아야 합니다. 새 증명을 받으면 남은 지원금을 다시 쓸 수 있습니다.";
      const btn = h("button", { type: "button", class: "btn primary", testid: "reissue-key" }, "증명 다시 받기");
      btn.addEventListener("click", () => busy(btn, () => startKeyReissue()));
      actions.push(btn);
    } else if (o === "ISSUER_SUSPENDED") {
      tone = "warn";
      text = "지금은 지원금을 쓸 수 없습니다. 대구시가 발급기관을 확인하고 있습니다.";
    } else if (o === "PROGRAM_ENDED") {
      tone = "info";
      const burned = (view.history || []).filter((x) => x.kind === "burn").reduce((s, x) => s + Math.abs(x.amount), 0);
      const left = Number(view.ledger_balance || 0);
      text = burned > 0 ? `지원 기간이 끝났습니다. 남은 금액 ${won(burned)}은 반납되었습니다.`
        : left > 0 ? `지원 기간이 끝났습니다. 남은 금액 ${won(left)}은 반납 처리 중입니다.` : "지원 기간이 끝났습니다.";
    } else if (o === "WORLD_RESET") {
      tone = "warn";
      text = "시연 환경이 새로 시작되어 이 증명은 더 이상 쓸 수 없습니다. 처음부터 다시 신청해 주세요.";
      const btn = h("button", { type: "button", class: "btn primary", testid: "restart" }, "처음부터 다시 신청");
      btn.addEventListener("click", () => busy(btn, () => restartAll()));
      actions.push(btn);
    }
    return h("section", { class: `banner ${tone} band stack tight`, role: "status", testid: "blocked-reason", "data-reason": o },
      h("p", { class: "band-text" }, text),
      actions.length ? h("div", { class: "row" }, actions) : null);
  }

  // 이 상태들에서는 체인의 "쓸 수 있는 잔액"이 그대로 보여도 결제가 거절된다 — 잔액 카드는 "멈춘 지원금"으로 보인다
  const FROZEN = new Set(["REVOKED", "KEY_UNTRUSTED", "ISSUER_SUSPENDED"]);

  // 막힌 상태에서 잔액 카드에 둘 한 줄 — 사용 기한·한도와 [쓸 수 있는 곳]은 쓸 수 있는 것처럼 보여 숨긴다
  const OVERLAY_LINE = {
    REVOKED: "서구청이 증명을 폐기해 지금은 쓸 수 없습니다.",
    KEY_UNTRUSTED: "증명을 새로 받으면 다시 쓸 수 있습니다.",
    ISSUER_SUSPENDED: "대구시가 발급기관을 확인하는 동안 쓸 수 없습니다.",
    MOVED_AWAY: "지원금이 새 지갑으로 옮겨졌습니다.",
    PROGRAM_ENDED: "지원 기간이 끝나 남은 금액은 반납됩니다.",
    WORLD_RESET: "이 증명은 더 이상 쓸 수 없습니다.",
  };

  function balanceCard(snap) {
    const view = snap.view;
    const p = snap.program.program;
    const frozen = FROZEN.has(snap.overlay);
    const canPay = snap.state === "ENROLLED" && !snap.overlay;
    const blockedLine = snap.overlay ? OVERLAY_LINE[snap.overlay] || "지금은 쓸 수 없습니다." : null;
    return h("section", { class: "balance-card" + (frozen ? " frozen" : ""), "aria-labelledby": "bal-label" },
      h("p", { class: "balance-label", id: "bal-label" }, frozen ? "멈춘 지원금 — 지금은 쓸 수 없습니다" : "쓸 수 있는 지원금"),
      h("p", { class: "balance-amount num", testid: "balance" }, won(frozen ? view.ledger_balance : view.balance)),
      blockedLine ? h("p", { class: "balance-meta", testid: "balance-blocked" }, blockedLine)
        : h("p", { class: "balance-meta" }, `사용 기한 ${dateYear(p.valid_until)}(사업 종료일) · 1회 ${won(p.max_per_payment)}까지`),
      blockedLine ? null : h("div", { class: "balance-actions" },
        canPay ? h("a", { class: "btn light", href: "#/pay", testid: "pay-start" }, "결제하기") : null,
        h("a", { class: "btn outline-light", href: "#/places", testid: "places-link" }, "쓸 수 있는 곳")));
  }

  /** 홈의 여정 카드 — 진행 표시 ①②③ + 지금 상태 한 줄 + "다음에 할 일" 버튼 하나. */
  function journeyCard(snap, ctx) {
    const mode = modeOf(snap);
    const step = { READY: 1, REQUEST_PENDING: 1, RECOVERING: 1, CREDENTIAL_READY: 1, HAS_CREDENTIAL: 2 }[snap.state] || 1;
    const title = mode === "recover" ? "남은 지원금 이 폰으로 옮기기" : mode === "key_rotated" ? "증명 다시 받기" : "아동급식 지원 받기";
    let line = "";
    let action = null;
    let note = null;
    const req = snap.req;
    if (snap.state === "READY") {
      if (mode === "recover") {
        // 다시 받기 신청이 반려됐거나 아직 내지 않았다 — 다시 받기 화면으로
        line = "새 지갑을 만들었습니다. 서구청에 다시 받기를 신청하면 남은 지원금을 이 폰으로 옮길 수 있습니다.";
        action = h("a", { class: "btn primary big wide next-action", href: "#/recover", testid: "journey-recover" }, "다시 받기 신청");
      } else {
        line = "서구청 자격 확인부터 시작합니다. 서류 대신 필요한 사실만 보여 주고 지원을 받습니다.";
      }
      const btn = h("button", { type: "button", class: "btn primary big wide next-action", testid: "journey-start" }, "아동급식 지원 받기");
      btn.addEventListener("click", () => busy(btn, async () => {
        setJourney({ mode: "new", requestId: null, kind: null, reason: null, reportLost: false });
        const me = await officeMe().catch(() => null);
        go(me ? "#/apply/eligibility" : "#/verify-id");
      }));
      if (!action) action = btn;
    } else if (snap.state === "REQUEST_PENDING" || snap.state === "RECOVERING") {
      line = snap.me === null ? "본인 확인 시간이 지났습니다. 다시 확인하면 진행 상황을 볼 수 있습니다."
        : snap.state === "RECOVERING" && snap.j.reportLost ? "분실 신고를 접수했습니다. 서구청이 본인임을 확인하고 있습니다."
          : "서구청이 확인하고 있습니다.";
      if (snap.me) note = publicPendingNote();
      action = h("a", { class: "btn primary big wide next-action", href: "#/apply/eligibility", testid: "journey-progress" }, "진행 상황 보기");
    } else if (snap.state === "CREDENTIAL_READY") {
      line = S.pickup.error ? "증명을 저장하지 못했습니다. [증명 다시 받기]를 눌러 주세요." : "서구청이 승인했습니다. 증명을 이 폰에 저장하고 있습니다…";
      const btn = h("button", { type: "button", class: "btn primary big wide next-action", testid: "pickup-credential",
        disabled: !S.pickup.error }, "증명 다시 받기");
      btn.addEventListener("click", () => busy(btn, async () => {
        try { await pickupCredential(snap.j.requestId); } catch (_) { /* 다시 그리기가 이유를 보인다 */ }
        if (ctx.alive()) homeLoop(ctx, false);
      }));
      action = btn;
    } else if (snap.state === "HAS_CREDENTIAL") {
      line = mode === "recover" ? "서구청 확인이 끝났습니다. 남은 지원금을 이 폰으로 옮길 수 있습니다."
        : snap.view && snap.view.grant ? "새 증명을 받았습니다. 지원금에 다시 연결해 주세요."
          : "서구청 확인이 끝났습니다. iM뱅크에 보낼 정보를 확인해 주세요.";
      if (!snap.overlay) {
        action = h("a", { class: "btn primary big wide next-action", href: "#/apply/consent", testid: "apply-start" },
          mode === "recover" ? "남은 지원금 이 폰으로 옮기기" : "② 보낼 정보 확인하기");
      }
    }
    if (snap.overlay) {
      line = "";
      action = null;
      note = null;
    }
    const rejected = req && req.status === "rejected" && snap.state === "READY";
    return h("section", { class: "card journey-card stack" },
      h("h2", null, title),
      journeySteps(step, mode),
      rejected ? h("div", { class: "banner danger stack tight", testid: "request-rejected" },
        h("p", null, `서구청이 신청을 반려했습니다: ${req.public_reason || ""}`),
        h("div", { class: "row" }, h("button", { type: "button", class: "btn ghost", testid: "appeal-info",
          onclick: () => appealSheet(req.decided_at, req.public_reason) }, "이의 신청 안내"))) : null,
      line ? h("p", { class: "journey-line", role: "status" }, line) : null,
      note,
      action);
  }

  function historyLabel(x) {
    if (x.kind === "grant") return "지원금 지급";
    if (x.kind === "rebind_in") return "예전 지갑에서 옮겨 온 지원금";
    if (x.kind === "rebind_out") return "새 지갑으로 옮긴 지원금";
    if (x.kind === "burn") return "사업 종료로 반납";
    if (x.kind === "pay") return x.merchant_name || "가맹점 결제";
    return x.kind;
  }

  function recentList(view) {
    const rows = (view.history || []).slice(0, 3);
    return h("section", { class: "stack tight", "aria-labelledby": "recent-t" },
      h("div", { class: "spread" }, h("h2", { id: "recent-t" }, "최근 내역"), h("a", { href: "#/history" }, "전체 보기")),
      rows.length ? h("ul", { class: "list money" }, rows.map((x) => h("li", { class: "money-row" },
        h("span", { class: "grow" }, h("span", { class: "money-name" }, historyLabel(x)),
          h("span", { class: "help" }, dateTime(x.at), x.approval_no ? ` · 승인 ${x.approval_no}` : "")),
        h("span", { class: `money-amount num ${x.amount >= 0 ? "plus" : ""}` }, signed(x.amount)))))
        : h("p", { class: "help" }, "아직 내역이 없습니다."));
  }

  function homeKey(snap) {
    const v = snap.view || {};
    return JSON.stringify([snap.state, snap.overlay, v.balance, v.ledger_balance, (v.history || []).length,
      snap.req && snap.req.status, snap.revocation && snap.revocation.at, S.pickup.error && S.pickup.error.code,
      snap.error && snap.error.code]);
  }

  async function renderHome(ctx, focus) {
    const snap = await snapshot();
    if (!ctx.alive()) return null;
    if (snap.state === "NO_WALLET") {
      go("#/welcome", true);
      return null;
    }
    if (snap.state === "UNUSABLE") {
      show(ctx, [h("h1", null, "홈"), h("p", { class: "banner danger", role: "alert" },
        say({ code: snap.status.reason === "insecure" ? "INSECURE_CONTEXT" : snap.status.reason === "no_storage" ? "NO_STORAGE" : "NO_LIBRARY" }))]);
      return snap;
    }
    const enrolledView = !!(snap.view && (snap.view.grant || Number(snap.view.ledger_balance) > 0 || (snap.view.history || []).length));
    // 여정 카드는 아직 받는 중일 때만. 지원금이 있는 지갑에 덧씌운 상태(폐기·이동 등)는 띠와 잔액 카드가 말한다.
    const showJourney = snap.state !== "ENROLLED" && snap.overlay !== "WORLD_RESET" && snap.overlay !== "MOVED_AWAY"
      && !(snap.overlay && enrolledView);
    const nodes = [
      h("h1", { class: "home-title" }, "아동급식 지원"),
      snap.error ? errorBox(snap.error, () => homeLoop(ctx, false)) : null,
      snap.overlay ? bandFor(snap) : null,
      enrolledView ? balanceCard(snap) : null,
      showJourney ? journeyCard(snap, ctx) : null,
      snap.view && enrolledView ? recentList(snap.view) : null,
      snap.state === "READY" ? h("a", { class: "btn link", href: "#/find", testid: "find-link" }, "받을 수 있는 지원 찾기") : null,
      snap.cred ? h("a", { class: "row-link", href: "#/credential", testid: "credential-link" },
        h("span", null, "내 증명"), h("span", { class: "help" }, "아동급식 지원 자격 증명 · 지갑 확인 번호")) : null,
    ];
    const wrap = h("div", { class: "stack loose home", testid: "home", "data-state": snap.state, "data-overlay": snap.overlay || "" }, nodes);
    show(ctx, wrap, { keepFocus: !focus });
    S.homeKey = homeKey(snap);
    return snap;
  }

  async function screenHome(params, ctx) {
    screen("홈", "home");
    await homeLoop(ctx, true);
  }

  /**
   * 홈을 그리고 상태에 맞는 감시를 건다. 상태가 바뀌면 다시 부른다(초점은 처음 한 번만 옮긴다).
   * - 서구청 확인 중이면 3초마다 처리 상태를 보고, 승인되면 증명을 스스로 받아 저장한다.
   * - 승인됐는데 저장이 안 된 증명(또는 수령 확인이 안 간 증명)은 한 번 스스로 받는다 — 실패하면 [증명 다시 받기].
   * - 잔액·막힘 사유(폐기·정지·종료)는 다른 기관의 조치로 바뀌므로 화면이 보일 때 가끔 다시 읽는다.
   */
  async function homeLoop(ctx, focus) {
    leave();
    const snap = await renderHome(ctx, focus);
    if (!snap || !ctx.alive()) return;
    const rid = snap.j.requestId;
    const failedBefore = S.pickup.error && S.pickup.tried === rid;
    if ((snap.state === "CREDENTIAL_READY" || snap.needAck) && rid && !failedBefore) {
      try { await pickupCredential(rid); } catch (_) { /* 다시 그리기가 이유를 보인다 */ }
      if (ctx.alive()) homeLoop(ctx, false);
      return;
    }
    if ((snap.state === "REQUEST_PENDING" || snap.state === "RECOVERING") && snap.me) {
      watchRequest(async (req) => {
        if (!ctx.alive()) return;
        if (req.status === "approved") {
          try { await pickupCredential(rid); } catch (_) { /* 다시 그리기가 이유를 보인다 */ }
        }
        if (ctx.alive()) homeLoop(ctx, false);
      });
    }
    keepPoller(poll(async () => {
      if (!ctx.alive()) return;
      const before = S.homeKey;
      const again = await snapshot();
      if (ctx.alive() && homeKey(again) !== before) homeLoop(ctx, false);
    }, HOME_POLL_MS, { immediate: false }));
  }

  /** 서명키 교체 뒤 [증명 다시 받기] — 같은 지갑으로 재발급(reason key_rotated, 담당자 본인 확인 체크 없음 — 6.4). */
  async function startKeyReissue() {
    setJourney({ mode: "key_rotated", requestId: null, kind: null, reason: null, reportLost: false });
    const me = await officeMe().catch(() => null);
    if (!me) return go("#/verify-id?next=eligibility");
    try {
      await submitRequest({ kind: "reissue", reason: "key_rotated", report_lost: false });
    } catch (e) {
      if (isAuthError(e)) return go("#/verify-id?next=eligibility");
      toast(say(e), { fail: true });
      return undefined;
    }
    return go("#/apply/eligibility");
  }

  /** 시연 초기화 뒤 [처음부터 다시 신청] — 이 기기 지갑을 지우고 새 지갑을 만든 뒤 READY 로. */
  async function restartAll() {
    const ok = await confirmDialog({
      title: "처음부터 다시 신청할까요?",
      body: "이 기기의 지갑을 지우고 새 지갑을 만듭니다. 시연 환경이 새로 시작되어 예전 증명은 더 이상 쓸 수 없습니다.",
      okLabel: "처음부터 다시",
    });
    if (!ok) return;
    await W.reset();
    clearLocal();
    try {
      await W.create();
    } catch (e) {
      toast(say(e), { fail: true });
      go("#/welcome");
      return;
    }
    setJourney({ mode: "new" });
    S.status = await W.status();
    go("#/home");
    router.refresh();
  }

  /** [이 기기 지갑 지우기] — 두 번 확인한다. 지운 뒤에는 첫 화면으로. */
  async function wipeWallet() {
    const first = await confirmDialog({
      title: "이 기기 지갑을 지울까요?",
      body: [h("p", null, "지갑 열쇠와 증명, 보낸 정보 기록이 이 폰에서 지워집니다. 되돌릴 수 없습니다."),
        h("p", { class: "help" }, "남은 지원금이 있다면 서구청에서 다시 확인받아 재발급을 받으면 새 지갑으로 옮길 수 있습니다.")],
      okLabel: "다음", danger: true,
    });
    if (!first) return;
    const second = await confirmDialog({
      title: "정말 지울까요?",
      body: "지운 지갑은 되살릴 수 없습니다.",
      checks: [{ name: "sure", label: "지갑과 증명, 보낸 정보 기록을 이 폰에서 지웁니다.", required: true, testid: "wipe-confirm-check" }],
      okLabel: "지갑 지우기", danger: true,
    });
    if (!second) return;
    await W.reset();
    clearLocal();
    try { await api.del("/api/citizen/office/session"); } catch (_) { /* 세션이 없으면 그만 */ }
    S.status = await W.status();
    toast("이 기기 지갑을 지웠습니다.");
    go("#/welcome");
  }

  // ── 지원 찾기 #/find ─────────────────────────────────

  function engineChip(m) {
    return h("span", { class: `chip ${m.engine === "claude" ? "info" : "warn"}`, testid: "find-engine" }, m.engine === "claude" ? "AI" : "규칙 기반");
  }

  function startApplyFromFind() {
    setJourney({ mode: "new", requestId: null, kind: null, reason: null, reportLost: false });
    if (!S.status || !S.status.exists) return go("#/setup");
    return officeMe().catch(() => null).then((me) => go(me ? "#/apply/eligibility" : "#/verify-id"));
  }

  function findResults(m) {
    const meal = (x) => /급식/.test(x.service.servNm || "");
    const clean = (s) => String(s || "").replace(/^\[샘플\]\s*/, "");
    return h("section", { class: "stack", testid: "find-result", "aria-live": "polite" },
      h("div", { class: "spread" },
        h("h2", null, m.matches.length ? `받을 수 있는 지원 ${m.matches.length}가지를 찾았습니다.` : "찾은 지원이 없습니다."),
        engineChip(m)),
      h("p", { class: "help" }, m.summary),
      m.data_source && m.data_source.sample ? h("p", { class: "help" }, h("span", { class: "chip warn" }, "샘플 데이터"),
        " 시연용 예시 목록입니다. 실제 복지 사업과 다를 수 있습니다.") : null,
      h("ul", { class: "matches" }, m.matches.map((x) => h("li", { class: "card stack tight match", testid: `find-match-${x.serv_id}` },
        h("div", { class: "spread" }, h("h3", null, clean(x.service.servNm)),
          h("span", { class: `chip ${x.confidence === "높음" ? "ok" : x.confidence === "보통" ? "info" : "warn"}` }, x.confidence)),
        h("p", null, x.reason),
        x.disclosure_labels && x.disclosure_labels.length ? h("div", { class: "facts-needed" },
          h("span", { class: "help" }, "신청할 때 보여줄 사실"),
          h("div", { class: "row" }, x.disclosure_labels.map((l) => h("span", { class: "chip" }, l)))) : null,
        meal(x) ? h("button", { type: "button", class: "btn primary wide", testid: "find-apply", onclick: startApplyFromFind }, "이 앱으로 신청하기")
          : h("p", { class: "help" }, "복지로에서 신청할 수 있습니다. 이 앱에서는 아직 신청할 수 없습니다.")))),
      m.follow_up_questions && m.follow_up_questions.length
        ? h("p", { class: "help" }, "더 확인할 것: ", m.follow_up_questions.join(" / ")) : null);
  }

  async function screenFind(params, ctx) {
    screen("지원 찾기", "-");
    if (!S.status) S.status = await W.open();
    const f = S.find.form;
    const out = h("div", { "aria-live": "polite" }, S.find.result ? findResults(S.find.result) : null);
    const gungu = h("select", { id: "f-gungu" }, GUNGU.map((g) => h("option", { value: g }, `대구 ${g}`)));
    gungu.value = f.gungu;
    gungu.addEventListener("change", () => { f.gungu = gungu.value; });
    const ages = h("input", { id: "f-ages", type: "text", inputmode: "numeric", value: f.ages, placeholder: "예: 9, 12", autocomplete: "off" });
    ages.addEventListener("input", () => { f.ages = ages.value; });
    const tags = HOUSEHOLD_TAGS.map((t) => {
      const b = h("button", { type: "button", class: "tag-toggle", "aria-pressed": f.tags.has(t) ? "true" : "false" }, t);
      b.addEventListener("click", () => {
        if (f.tags.has(t)) f.tags.delete(t);
        else f.tags.add(t);
        b.setAttribute("aria-pressed", f.tags.has(t) ? "true" : "false");
      });
      return b;
    });
    const story = h("textarea", { id: "f-story", rows: 4, maxlength: 1000 });
    story.value = f.story;
    story.addEventListener("input", () => { f.story = story.value; });
    const submit = h("button", { type: "submit", class: "btn primary big wide", testid: "find-submit" }, "받을 수 있는 지원 찾기");
    const form = h("form", { class: "stack", novalidate: true },
      h("div", { class: "field" }, h("label", { for: "f-gungu" }, "사는 곳"), gungu),
      h("div", { class: "field" }, h("label", { for: "f-ages" }, "아이 나이"), ages,
        h("p", { class: "help" }, "여러 명이면 쉼표로 나눠 적어 주세요(0~25세, 10명까지).")),
      h("fieldset", { class: "field" }, h("legend", null, "가구 상황"), h("div", { class: "tags" }, tags)),
      h("div", { class: "field" }, h("label", { for: "f-story" }, "상황을 편하게 적어 주세요"), story),
      submit);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      busy(submit, async () => {
        fill(out, h("p", { class: "muted", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), " 찾는 중…"));
        try {
          // 서버 상한(app/matching.py Situation — 0~25세 · 10명)과 같게 거른다 — 넘기면 422 라 결과 대신 일반 오류만 보인다
          const childAges = String(f.ages || "").split(/[,\s]+/).map((x) => parseInt(x, 10)).filter((n) => Number.isFinite(n) && n >= 0 && n <= 25).slice(0, 10);
          S.find.result = await api.post("/api/citizen/match", { gungu: f.gungu, child_ages: childAges, tags: Array.from(f.tags), story: f.story });
          if (!ctx.alive()) return;
          fill(out, findResults(S.find.result));
          // 결과는 첫 화면 아래에 그려진다 — 결과 제목을 화면 위쪽으로 올리고 포커스를 옮긴다(움직임 줄이기 설정이면 바로 이동)
          const title = out.querySelector("h2");
          title.setAttribute("tabindex", "-1");
          const still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
          title.scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" });
          title.focus({ preventScroll: true });
        } catch (err) {
          fill(out, h("p", { class: "banner danger", role: "alert" }, say(err)));
        }
      });
    });
    show(ctx, [
      backLink(S.status && S.status.exists ? "#/home" : "#/welcome", S.status && S.status.exists ? "홈" : "처음으로"),
      h("h1", null, "받을 수 있는 지원 찾기"),
      h("p", { class: "lead" }, "지갑 없이도 찾을 수 있습니다. 적은 내용은 찾는 데만 쓰고 저장하지 않습니다."),
      form, out,
    ]);
  }

  // ── 쓸 수 있는 곳 #/places ─────────────────────────────

  async function screenPlaces(params, ctx) {
    screen("쓸 수 있는 곳", "places");
    if (!S.status) S.status = await W.open();
    const P = S.places;
    const listBox = h("div", { "aria-live": "polite" });
    const search = h("input", { id: "pl-q", type: "search", testid: "places-search", value: P.q, placeholder: "가게 이름이나 길 이름", autocomplete: "off" });
    const types = PLACE_TYPES.map(([v, label]) => {
      const b = h("button", { type: "button", class: "tag-toggle", "aria-pressed": P.type === v ? "true" : "false", testid: `places-type-${v || "all"}` }, label);
      b.addEventListener("click", () => {
        P.type = v;
        P.limit = 30;
        for (const o of types) o.setAttribute("aria-pressed", o === b ? "true" : "false");
        load();
      });
      return b;
    });
    let seq = 0;
    async function load() {
      const mine = ++seq;
      try {
        const res = await api.get(url("/api/citizen/merchants", { q: P.q.trim(), type: P.type || undefined, limit: P.limit }));
        if (mine !== seq || !ctx.alive()) return;
        fill(listBox,
          h("p", { class: "help", testid: "places-count" }, res.count ? `${num(res.count)}곳` : "찾는 가게가 없습니다. 이름이나 길 이름을 바꿔 보세요."),
          h("ul", { class: "list places" }, res.items.map((m) => h("li", { class: "place", testid: `place-${m.shop_id}` },
            h("div", { class: "spread" }, h("span", { class: "place-name" }, m.name),
              m.available ? null : h("span", { class: "chip fail" }, "지금 결제 불가")),
            h("span", { class: "help" }, `${m.type} · 대구 서구 ${m.road_address || ""}`)))),
          res.count > res.items.length ? h("button", { type: "button", class: "btn ghost wide", testid: "places-more",
            onclick: () => { P.limit = Math.min(100, P.limit + 30); load(); } }, "더 보기") : null,
          h("p", { class: "help source" }, res.source || ""));
      } catch (e) {
        if (mine === seq) fill(listBox, errorBox(e, load));
      }
    }
    let t = null;
    search.addEventListener("input", () => {
      P.q = search.value;
      P.limit = 30;
      clearTimeout(t);
      t = keepTimer(setTimeout(load, 250));
    });
    show(ctx, [
      h("h1", null, "쓸 수 있는 곳"),
      h("p", { class: "help" }, S.program ? `${S.program.program.gungu} 급식카드 가맹점 ${num(S.program.program.merchant_count)}곳에서 쓸 수 있습니다.`
        : "서구 급식카드 가맹점에서 쓸 수 있습니다."),
      h("div", { class: "field" }, h("label", { for: "pl-q" }, "이름·길 이름으로 찾기"), search),
      h("div", { class: "tags", role: "group", "aria-label": "업종" }, types),
      listBox,
    ]);
    if (!S.program) loadProgram().catch(() => null);
    load();
  }

  // ── 결제 #/pay ──────────────────────────────────────

  function payCountdown(lk, el, onEnd) {
    const t0 = lk.receivedAt || performance.now();
    function tick() {
      const now = Number(lk.chain_now) + Math.floor((performance.now() - t0) / 1000);
      const left = Number(lk.expires_at) - now;
      if (left <= 0) {
        el.textContent = "결제 시간이 지났습니다. 가게에 다시 요청해 주세요.";
        onEnd();
        return false;
      }
      el.textContent = `남은 시간 ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
      return true;
    }
    if (tick()) {
      const iv = keepTimer(setInterval(() => { if (!tick()) clearInterval(iv); }, 1000));
    }
  }

  async function screenPay(params, ctx) {
    screen("결제", "pay");
    const st = S.status = await W.status();
    if (!st.exists) {
      return show(ctx, [h("h1", null, "결제"), h("p", { class: "banner info" }, "지갑을 먼저 만들어 주세요."),
        h("a", { class: "btn primary wide", href: "#/welcome" }, "처음으로")]);
    }
    if (!S.program) await loadProgram();
    // 증명이 없으면 결제 번호를 넣어도 '잔액 0원' 거절뿐이다 — 폐기·정지된 증명은 있으므로 그 경로(서버가 사유를 알림)는 그대로
    const cred = await W.credentials.current().catch(() => null);
    if (!ctx.alive()) return;
    if (!cred) {
      // 새 폰으로 옮기는 중(분실·기기 변경)이면 '지원 받기'로 보내지 않는다 — 데모 주민을 다시 고르면 새 가구가 돼 옮길 지원금이 없어진다
      const recovering = journey().mode === "recover";
      return show(ctx, [h("h1", null, "결제"),
        h("p", { class: "banner info", testid: "pay-no-credential" }, recovering
          ? "남은 지원금을 이 폰으로 옮기는 중입니다. 서구청이 본인임을 확인하면 옮기고 결제할 수 있습니다."
          : "아직 지원금을 받지 않았습니다. 홈에서 [아동급식 지원 받기]를 먼저 해 주세요."),
        h("a", { class: "btn primary wide", href: recovering ? "#/apply/eligibility" : "#/home" }, recovering ? "진행 상황 보기" : "홈으로")]);
    }
    if (!S.pay || S.pay.phase === "done") S.pay = { phase: "input", code: "", lookup: null, result: null };
    renderPay(ctx);
  }

  function renderPay(ctx) {
    const P = S.pay;
    const head = [h("h1", null, "결제")];
    if (P.phase === "confirm" && P.lookup) return show(ctx, [head, payConfirm(ctx)]);
    if (P.phase === "done") return show(ctx, [head, payResult(ctx)]);
    return show(ctx, [head, payInput(ctx)]);
  }

  function payInput(ctx) {
    const P = S.pay;
    const input = h("input", { id: "pay-code", type: "text", inputmode: "numeric", autocomplete: "one-time-code", pattern: "[0-9 ]*",
      maxlength: 7, testid: "pay-code-input", class: "code-input num", "aria-describedby": "pay-code-help", value: P.code });
    const lookupBtn = h("button", { type: "submit", class: "btn primary big wide", testid: "pay-lookup", disabled: true }, "확인");
    const err = h("div", { "aria-live": "assertive" }, P.error ? h("p", { class: "banner danger", role: "alert", testid: "pay-error" }, P.error) : null);
    P.error = null;
    const digits = () => input.value.replace(/\D/g, "");
    input.addEventListener("input", () => {
      const d = digits().slice(0, 6);
      input.value = d.length > 3 ? `${d.slice(0, 3)} ${d.slice(3)}` : d;
      P.code = input.value;
      lookupBtn.disabled = d.length !== 6;
    });
    lookupBtn.disabled = digits().length !== 6;
    const form = h("form", { class: "stack", novalidate: true },
      h("div", { class: "field" }, h("label", { for: "pay-code" }, "가게 단말에 뜬 결제 번호 6자리를 입력하세요"), input,
        h("p", { class: "help", id: "pay-code-help" }, "번호는 3분 동안 쓸 수 있습니다.")),
      lookupBtn, err);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const code = digits();
      if (code.length !== 6) return;
      busy(lookupBtn, async () => {
        fill(err);
        try {
          const [lk, view] = await Promise.all([
            api.get(url("/api/citizen/pay", code, { address: S.status.address })),
            api.get(url("/api/citizen/wallet", S.status.address)).catch(() => null),
          ]);
          if (!ctx.alive()) return;
          Object.assign(P, { phase: "confirm", lookup: lk, error: null, code: input.value, blocked: view ? view.blocked_reason : null });
          renderPay(ctx);
        } catch (ex) {
          const text = ex && ex.code === "TOO_MANY_ATTEMPTS" ? "번호를 여러 번 잘못 입력했습니다. 1분 뒤 다시 해 주세요." : say(ex);
          fill(err, h("p", { class: "banner danger", role: "alert", testid: "pay-error" }, text));
        }
      });
    });
    return h("div", { class: "stack loose" },
      form,
      h("p", { class: "help" }, `1회 ${won(S.program.program.max_per_payment)}까지 결제할 수 있습니다. 결제마다 가게 이름과 금액을 확인한 뒤 직접 승인합니다.`));
  }

  async function signAndApprove(lk) {
    const signature = await W.signPayment(lk.typed_data, { lookup: lk, program: S.program });
    return api.post(url("/api/citizen/pay", lk.code, "approve"), { address: S.status.address, nonce: lk.typed_data.message.nonce, signature });
  }

  function payConfirm(ctx) {
    const P = S.pay;
    const lk = P.lookup;
    const after = Number(lk.balance) - Number(lk.amount);
    const timer = h("p", { class: "help", role: "timer", "aria-live": "off", testid: "pay-timer" });
    const status = h("div", { "aria-live": "assertive" });
    // 막힌 지갑(폐기·이동 등)이면 [결제 승인]을 주 단추로 두지 않는다 — 누르면 서버가 사유를 다시 알려 준다
    const approve = h("button", { type: "button", class: P.blocked ? "btn ghost big" : "btn primary big", testid: "pay-confirm" }, "결제 승인");
    const cancel = h("button", { type: "button", class: "btn ghost big", testid: "pay-cancel" }, "취소");
    const lock = (on) => { approve.disabled = on; cancel.disabled = on; };
    approve.addEventListener("click", () => busy(approve, async () => {
      lock(true);
      fill(status, h("p", { class: "muted" }, h("span", { class: "spinner", "aria-hidden": "true" }), " 결제하는 중…"));
      let out;
      try {
        let res;
        try {
          res = await signAndApprove(lk);
        } catch (e) {
          // 서명 직전 다른 결제가 먼저 됨 — 같은 가게·같은 금액이면 다시 조회해 한 번 더 서명한다(2.1)
          if (!(e && e.code === "STALE_NONCE")) throw e;
          const again = await api.get(url("/api/citizen/pay", lk.code, { address: S.status.address }));
          if (again.merchant.shop_id !== lk.merchant.shop_id || Number(again.amount) !== Number(lk.amount)) throw e;
          P.lookup = again;
          res = await signAndApprove(again);
        }
        // 대구시가 발급기관을 정지하면 체인은 서명키 불신(UntrustedIssuerKey)으로 거절한다 — 그때 "증명을 새로 받으라"는
        // 문구는 틀리므로 지갑 상태(blocked_reason)를 다시 읽어 발급기관 정지 문구로 바꾼다(2.1 상태 띠와 같은 말)
        if (res && !res.ok && res.error && res.error.code === "UntrustedIssuerKey") {
          const view = await api.get(url("/api/citizen/wallet", S.status.address)).catch(() => null);
          if (view && view.blocked_reason === "IssuerInactive") res.error = { code: "IssuerInactive", message: res.error.message };
        }
        out = { res };
      } catch (e) {
        out = { error: e };
      }
      if (!ctx.alive()) return;
      Object.assign(P, { phase: "done", result: out });
      renderPay(ctx);
    }));
    cancel.addEventListener("click", () => busy(cancel, async () => {
      lock(true);
      let out;
      try {
        const signature = await W.signDecline(P.lookup);
        await api.post(url("/api/citizen/pay", P.lookup.code, "decline"), { address: S.status.address, signature });
        out = { declined: true };
      } catch (e) {
        out = { error: e, declineFailed: true };
      }
      if (!ctx.alive()) return;
      Object.assign(P, { phase: "done", result: out });
      renderPay(ctx);
    }));
    const card = h("section", { class: "card confirm-card stack", "aria-labelledby": "pay-q" },
      h("p", { class: "help" }, `${lk.merchant.type || "가맹점"} · 대구 ${lk.merchant.gungu || ""}`),
      h("h2", { id: "pay-q", class: "pay-question", testid: "pay-question" }, `${lk.merchant.name}에 ${won(lk.amount)}을 결제할까요?`),
      P.blocked ? h("p", { class: "banner warn", testid: "pay-blocked" }, P.blocked === "MovedAway"
        ? "이 지갑의 지원금은 재발급된 새 지갑으로 옮겨졌습니다." : say({ code: P.blocked }))
        : after >= 0 ? h("p", null, `결제 후 남는 금액 ${won(after)}`)
          : h("p", { class: "banner warn" }, `지금 쓸 수 있는 금액은 ${won(lk.balance)}입니다. 결제가 되지 않을 수 있습니다.`),
      timer,
      h("div", { class: "pay-actions" }, cancel, approve),
      status);
    payCountdown(lk, timer, () => { approve.disabled = true; });
    return h("div", { class: "stack" }, card,
      h("button", { type: "button", class: "btn link", testid: "pay-other-code",
        onclick: () => { Object.assign(S.pay, { phase: "input", lookup: null, error: null }); renderPay(ctx); } }, "다른 번호 입력"));
  }

  // 다시 시도해서 될 수 있는 실패(일시적인 사유)만 [다시 시도]를 보인다 — 폐기·지갑 이동·서명 교체처럼 되돌릴 수 없는
  // 실패에 재시도를 권하지 않는다
  const PAY_TRANSIENT = new Set(["IssuerInactive", "ISSUER_INACTIVE", "STALE_NONCE", "BAD_SIGNATURE", "BadSignature",
    "NETWORK", "INTERNAL", "TX_FAILED", "TX_TIMEOUT", "REVERTED", "TOO_MANY_ATTEMPTS", "BAD_RESPONSE"]);
  // 홈에서 사유를 보거나 증명을 다시 받아야 하는 실패 — [홈으로]가 주 단추다
  const PAY_GO_HOME = new Set(["REVOKED", "CredentialRevoked", "MovedAway", "UNTRUSTED_ISSUER", "UntrustedIssuerKey",
    "ProgramEnded", "PROGRAM_ENDED"]);
  const transient = (code) => PAY_TRANSIENT.has(code) || /^HTTP_5/.test(code || "");

  function payResult(ctx) {
    const P = S.pay;
    const out = P.result || {};
    const res = out.res;
    let cls = "fail";
    const lines = [];
    let title;
    let retry = false;
    let code = null;
    if (out.declined) {
      cls = "info";
      title = "결제를 취소했습니다.";
      lines.push("가게 단말에도 취소로 보입니다.");
    } else if (res && res.ok) {
      cls = "ok";
      title = `결제했습니다 · 승인번호 ${res.approval_no}`;
      lines.push(`${res.merchant_name} ${won(res.amount)} · 남은 금액 ${won(res.balance)}`);
    } else if (res) {
      code = (res.error || {}).code;
      title = say(res.error, { balance: res.balance });
      retry = !!res.request_open && transient(code);
    } else {
      const e = out.error || {};
      code = e.code;
      title = e.code === "WALLET_REFUSED" ? e.message : say(e);
      retry = transient(e.code);
    }
    const home = !out.declined && !(res && res.ok) && (PAY_GO_HOME.has(code) || PAY_GO_HOME.has(P.blocked));
    const again = () => {
      Object.assign(P, { phase: "input", lookup: null, result: null, error: null, code: "" });
      renderPay(ctx);
    };
    const retryBtn = h("button", { type: "button", class: "btn primary", testid: "pay-retry" }, "다시 시도");
    retryBtn.addEventListener("click", () => busy(retryBtn, async () => {
      try {
        const [lk, view] = await Promise.all([
          api.get(url("/api/citizen/pay", P.lookup.code, { address: S.status.address })),
          api.get(url("/api/citizen/wallet", S.status.address)).catch(() => null),
        ]);
        Object.assign(P, { phase: "confirm", lookup: lk, result: null, blocked: view ? view.blocked_reason : null });
      } catch (e) {
        Object.assign(P, { phase: "input", lookup: null, result: null, error: say(e) });
      }
      if (ctx.alive()) renderPay(ctx);
    }));
    return h("section", { class: `result-card ${cls} stack tight`, testid: "pay-result", role: "status",
      "data-result": out.declined ? "declined" : res && res.ok ? "approved" : "failed" },
    h("p", { class: "result-title" }, title),
    lines.map((l) => h("p", null, l)),
    h("div", { class: "row actions" },
      retry && P.lookup ? retryBtn : null,
      h("button", { type: "button", class: (retry && P.lookup) || home ? "btn ghost" : "btn primary", testid: "pay-new", onclick: again }, "새 결제"),
      h("a", { class: home ? "btn primary" : "btn ghost", href: "#/home", testid: "pay-home" }, "홈으로")));
  }

  // ── 이용 내역 #/history ───────────────────────────────

  async function screenHistory(params, ctx) {
    screen("이용 내역", "history");
    const st = S.status = await W.status();
    if (!st.exists) return go("#/welcome", true);
    if (!S.program) await loadProgram();
    const [view, logs] = await Promise.all([
      api.get(url("/api/citizen/wallet", st.address)).catch((e) => ({ error: e })),
      W.log.list().catch(() => []),
    ]);
    let tab = ctx.query.tab === "log" ? "log" : ctx.query.tab === "money" ? "money" : (pref("citizen.historyTab") || "money");
    const tabs = [["money", "돈"], ["log", "보낸 정보 기록"]];
    const panel = h("div", { id: "hist-panel", role: "tabpanel", tabindex: "0" });
    const buttons = tabs.map(([key, label]) => {
      const b = h("button", { type: "button", role: "tab", id: `tab-${key}`, "aria-controls": "hist-panel", testid: `history-tab-${key}` }, label);
      b.addEventListener("click", () => { tab = key; pref("citizen.historyTab", key); paint(); });
      b.addEventListener("keydown", (e) => {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
        const other = buttons.find((x) => x !== b);
        other.focus();
        other.click();
      });
      return b;
    });
    const explorer = S.program && S.program.chain.explorer;
    function moneyPanel() {
      if (view.error) return errorBox(view.error, () => router.refresh());
      const rows = view.history || [];
      if (!rows.length) return h("p", { class: "help empty" }, "아직 내역이 없습니다.");
      return h("ul", { class: "list money" }, rows.map((x) => h("li", { class: "money-row", testid: "history-item", "data-kind": x.kind },
        h("details", { class: "row-details" },
          h("summary", null,
            h("span", { class: "grow" }, h("span", { class: "money-name" }, historyLabel(x)),
              h("span", { class: "help" }, date(x.at), x.approval_no ? ` · 승인 ${x.approval_no}` : "")),
            h("span", { class: `money-amount num ${x.amount >= 0 ? "plus" : ""}` }, signed(x.amount))),
          h("dl", { class: "facts" },
            h("div", { class: "fact" }, h("dt", null, "시각"), h("dd", null, `${fullDate(x.at)} ${UI.clock(x.at)}`)),
            x.approval_no ? h("div", { class: "fact" }, h("dt", null, "승인번호"), h("dd", { class: "mono" }, x.approval_no)) : null,
            x.explorer && explorer ? h("div", { class: "fact" }, h("dt", null, "기록"),
              h("dd", null, h("a", { href: x.explorer, target: "_blank", rel: "noopener noreferrer" }, "기록 보기"))) : null)))));
    }
    function logPanel() {
      if (!logs.length) return h("p", { class: "help empty" }, "아직 보낸 정보가 없습니다.");
      return h("ul", { class: "list" }, logs.map((x) => h("li", { testid: "log-item" },
        h("details", { class: "row-details" },
          h("summary", null, h("span", { class: "grow" },
            h("span", { class: "money-name" }, `${date(x.at)} ${x.to || "기관"}에 ${(x.labels || x.names || []).length}가지`),
            h("span", { class: "help" }, `${UI.clock(x.at)} · ${x.result === "granted" ? "지급" : x.result === "rebound" ? "옮김"
              : x.result === "rejoined" ? "다시 연결" : x.result === "already_granted" ? "이미 받음" : x.result === "held" ? "보류" : "거절"}`))),
          h("ul", { class: "chips" }, (x.labels || x.names || []).map((l) => h("li", { class: "chip" }, l)))))));
    }
    function paint() {
      for (const b of buttons) {
        const on = b.id === `tab-${tab}`;
        b.setAttribute("aria-selected", on ? "true" : "false");
        b.tabIndex = on ? 0 : -1;
      }
      panel.setAttribute("aria-labelledby", `tab-${tab}`);
      fill(panel, tab === "log" ? [logPanel(), h("p", { class: "help" }, "보낸 항목 이름만 이 폰에 남깁니다. 값은 남기지 않습니다.")] : moneyPanel());
    }
    paint();
    show(ctx, [h("h1", null, "이용 내역"), h("div", { class: "tabs", role: "tablist", "aria-label": "내역 종류" }, buttons), panel]);
  }

  // ── 내 증명 #/credential ───────────────────────────────

  async function screenCredential(params, ctx) {
    screen("내 증명", "-");
    const st = S.status = await W.status();
    if (!st.exists) return go("#/welcome", true);
    if (!S.program) await loadProgram();
    const cred = await W.credentials.current();
    const head = [backLink("#/home", "홈"), h("h1", null, "내 증명")];
    if (!cred) {
      return show(ctx, [head, h("p", { class: "banner info" }, "아직 받은 증명이 없습니다. 홈에서 [아동급식 지원 받기]로 시작해 주세요."),
        checkNumberLine(st)]);
    }
    let cs = null;
    try {
      cs = await api.get(url("/api/citizen/credential-status", { kid: cred.keyId || cred.issuerKid, idx: cred.statusIdx }));
    } catch (_) { cs = null; }
    const nowSec = Number(S.program.chain_now || Math.floor(Date.now() / 1000));
    const reset = isWorldReset(cred);
    const [label, tone] = reset ? ["시연 초기화", "warn"]
      : cs && cs.revoked ? ["폐기됨", "fail"]
        : cs && !cs.key_trusted ? ["서명키 교체", "warn"]
          : cred.expiresAt && cred.expiresAt < nowSec ? ["만료", "warn"]
            : cs && !cs.issuer_active ? ["발급기관 정지", "warn"] : ["유효", "ok"];
    let claims = {};
    try { claims = window.DaeguSdJwt.listClaims(cred.sdJwt); } catch (_) { claims = {}; }
    const names = CLAIM_ORDER.filter((k) => k in claims).concat(Object.keys(claims).filter((k) => !CLAIM_ORDER.includes(k)));
    const logs = await W.log.list().catch(() => []);
    show(ctx, [
      head,
      h("section", { class: "cred-card stack tight", testid: "credential-card" },
        h("div", { class: "spread" }, h("span", { class: "cred-issuer" }, cred.issuerName || S.program.program.issuer),
          h("span", { class: `chip ${tone}`, testid: "credential-status", "data-status": label }, label)),
        h("h2", { class: "cred-title" }, "아동급식 지원 자격 증명"),
        h("dl", { class: "facts on-dark" },
          h("div", { class: "fact" }, h("dt", null, "증명 유효기간"), h("dd", null, cred.expiresAt ? `${fullDate(cred.expiresAt)}까지` : "—")),
          h("div", { class: "fact" }, h("dt", null, "지원금 사용 기한"), h("dd", null, `${fullDate(S.program.program.valid_until)}까지(사업 종료일)`)),
          h("div", { class: "fact" }, h("dt", null, "증명 번호"), h("dd", { class: "mono" }, `#${cred.statusIdx}`)))),
      h("details", { class: "more card", testid: "credential-claims" },
        h("summary", null, `담긴 정보 ${names.length}가지 펼쳐 보기`),
        h("p", { class: "help" }, "이 정보는 이 폰에서만 펼쳐 봅니다. 지원 신청 때는 꼭 필요한 4가지만 보냅니다."),
        h("dl", { class: "facts" }, names.map((k) => h("div", { class: "fact" }, h("dt", null, claimLabel(k)), h("dd", null, claimValue(k, claims[k])))))),
      checkNumberLine(st),
      h("section", { class: "stack tight", "aria-labelledby": "cred-log" },
        h("div", { class: "spread" }, h("h2", { id: "cred-log" }, "보낸 정보 기록"), h("a", { href: "#/history?tab=log" }, "전체 보기")),
        logs.length ? h("ul", { class: "list" }, logs.slice(0, 3).map((x) => h("li", null,
          `${date(x.at)} ${x.to || "기관"}에 ${(x.labels || []).length}가지 — ${(x.labels || []).join(", ")}`)))
          : h("p", { class: "help" }, "아직 보낸 정보가 없습니다.")),
      h("details", { class: "more" }, h("summary", null, "자세히"),
        h("p", null, "이 증명은 서구청이 서명해 이 폰에 저장한 것입니다. 증명 열쇠(보유자 키)는 이 브라우저에서 꺼낼 수 없게 만들었고, "
          + "증명 원본은 암호화해 보관합니다."),
        h("p", { class: "help" }, "결제 열쇠는 암호화해 두지만 브라우저가 해킹되면 지킬 수 없습니다. 보안 칩 보관은 앱으로 갈 때의 과제입니다.")),
    ]);
  }

  function checkNumberLine(st) {
    if (!st || !st.checkNumber) return null;
    return h("p", { class: "card sunk check-number", testid: "wallet-check-number" },
      h("span", null, "지갑 확인 번호 "), h("strong", { class: "mono" }, st.checkNumber),
      h("span", { class: "help" }, " — 서구청에 전화로 문의할 때 불러 주세요."));
  }

  // ── 설정·도움 #/settings ───────────────────────────────

  async function screenSettings(params, ctx) {
    screen("설정", "-");
    const st = S.status = await W.status();
    const me = await officeMe().catch(() => null);
    const logout = h("button", { type: "button", class: "btn ghost", testid: "office-logout" }, "구청 창구 로그아웃");
    logout.addEventListener("click", () => busy(logout, async () => {
      try { await api.del("/api/citizen/office/session"); } catch (_) { /* 이미 끝난 세션 */ }
      toast("구청 창구에서 로그아웃했습니다.");
      router.refresh();
    }));
    show(ctx, [
      backLink(st.exists ? "#/home" : "#/welcome", st.exists ? "홈" : "처음으로"),
      h("h1", null, "설정·도움"),
      st.exists ? h("section", { class: "card stack tight", "aria-labelledby": "set-w" },
        h("h2", { id: "set-w" }, "이 폰의 지갑"),
        h("dl", { class: "facts" },
          h("div", { class: "fact" }, h("dt", null, "지갑 번호"), h("dd", { class: "mono" }, UI.short(st.address, 6, 4))),
          h("div", { class: "fact" }, h("dt", null, "지갑 확인 번호"), h("dd", { class: "mono" }, st.checkNumber || "—")),
          h("div", { class: "fact" }, h("dt", null, "저장 상태"), h("dd", null, st.persisted === true ? "보존됨" : "보존 요청 안 됨"))),
        h("p", { class: "help" }, st.persisted === true ? "브라우저가 지갑을 지우지 않도록 보존 요청이 받아들여졌습니다."
          : "브라우저가 저장 공간을 정리하면 지갑이 지워질 수 있습니다. 지워져도 재발급으로 잔액을 되찾을 수 있습니다."),
        h("button", { type: "button", class: "btn danger", testid: "wallet-wipe", onclick: wipeWallet }, "이 기기 지갑 지우기"))
        : h("p", { class: "banner info" }, "이 기기에는 지갑이 없습니다."),
      h("section", { class: "card stack tight", "aria-labelledby": "set-o" },
        h("h2", { id: "set-o" }, "구청 창구"),
        me ? h("p", null, `시연 주민 ${me.resident.display_name}으로 확인돼 있습니다(모의 본인확인).`) : h("p", { class: "help" }, "본인 확인(모의)을 하지 않았습니다."),
        // 공개 시연 서버의 가구 번호(R-101-007 모양)만 — 다른 폰에서 이어 할 때 넣는 번호를 설정에서도 찾을 수 있게
        me && /^R-\d{3}-\d{3}$/.test(me.resident.resident_id)
          ? h("p", { class: "help", testid: "settings-resident-number" }, `시연 주민 번호 ${me.resident.resident_id} — 다른 폰에서 이어 할 때 넣으세요.`) : null,
        me ? logout : null),
      h("section", { class: "stack tight help-text", "aria-labelledby": "set-h" },
        h("h2", { id: "set-h" }, "도움말"),
        h("p", null, "지갑 열쇠는 이 폰의 브라우저 안에서 만들고 보관하며, 서버로 보내지 않습니다. 다만 웹 앱이라 지갑 프로그램을 서버가 "
          + "내려줍니다 — 서버 프로그램이 바뀌면 열쇠를 쓸 수 있으므로, 앱 배포와 코드 서명은 실서비스 과제입니다."),
        h("p", null, "본인확인은 시연용 모의 절차입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증을 씁니다."),
        h("p", null, "폰을 잃어버려도 서구청이 본인임을 확인해 재발급하면 남은 지원금이 새 폰으로 옮겨집니다. 같은 사업 기간 안이면 "
          + "새로 지급되는 돈은 없습니다."),
        h("p", null, "가게는 아동급식 지원금 결제라는 것은 압니다. 이름·자격 상세·거절 사유는 가게 단말에 넘어가지 않습니다."),
        h("p", null, h("a", { href: "#/recover", testid: "settings-recover" }, "폰을 바꿨거나 지갑이 지워졌어요"))),
    ]);
  }

  // ── 폰 분실·초기화 #/recover ───────────────────────────

  async function screenRecover(params, ctx) {
    screen("다시 받기");
    let j = journey();
    if (j.requestId && j.kind === "reissue") return go("#/apply/eligibility", true);
    const st = S.status = await W.open();
    if (st.exists && !S.program) await loadProgram().catch(() => null);
    const cred = st.exists && !st.reason ? await W.credentials.current().catch(() => null) : null;
    if (!ctx.alive()) return;
    if (cred && !isWorldReset(cred)) {
      // 이 폰의 지갑에 이미 증명이 있다 — 다시 받기는 새 폰(또는 지워진 브라우저)에서 한다
      return show(ctx, [backLink("#/home", "홈"), h("h1", null, "폰을 바꿨거나 지갑이 지워졌어요"),
        h("p", { class: "banner info" }, "이 폰의 지갑에는 이미 증명이 있습니다. 다시 받기는 새 폰이나 지갑이 지워진 브라우저에서 신청합니다."),
        h("p", { class: "help" }, "이 폰의 증명이 멈췄다면 홈의 안내를 따라 주세요."),
        h("a", { class: "btn primary wide", href: "#/home" }, "홈으로")]);
    }
    if (j.mode !== "recover") j = setJourney({ mode: "recover", requestId: null, kind: null, reason: null, reportLost: false });
    const me = st.exists ? await officeMe().catch(() => null) : null;
    if (!ctx.alive()) return;

    const step = !st.exists ? 1 : !me ? 2 : 3;
    const steps = h("ol", { class: "recover-steps" }, [
      ["새 지갑 만들기", st.exists],
      ["본인 확인(모의)", !!me],
      ["분실 신고·다시 받기 신청", false],
    ].map(([label, done], i) => h("li", { class: done ? "done" : i + 1 === step ? "current" : "todo",
      "aria-current": i + 1 === step ? "step" : null },
    h("span", { class: "journey-num", "aria-hidden": "true" }, done ? "✓" : String(i + 1)), h("span", null, label))));

    const body = h("div", { class: "stack" });
    const err = h("div", { "aria-live": "assertive" });
    if (!st.exists) {
      const blocked = st.reason === "insecure" ? "INSECURE_CONTEXT" : st.reason === "no_storage" ? "NO_STORAGE"
        : st.reason === "no_library" ? "NO_LIBRARY" : null;
      if (blocked) fill(body, h("p", { class: "banner danger", role: "alert" }, say({ code: blocked })));
      else {
        const btn = h("button", { type: "button", class: "btn primary big wide", testid: "wallet-create" }, "새 지갑 만들기");
        btn.addEventListener("click", () => busy(btn, async () => {
          try {
            const made = await W.create();
            if (made.persisted === false) toast("브라우저가 저장 공간을 정리하면 지갑이 지워질 수 있습니다.");
            router.refresh();
          } catch (e) {
            fill(err, h("p", { class: "banner danger", role: "alert" }, say(e)));
          }
        }));
        fill(body, btn);
      }
    } else if (!me) {
      fill(body, h("p", { class: "help" }, "새 지갑을 만들었습니다. 이제 본인 확인(모의)을 해 주세요."),
        h("a", { class: "btn primary big wide", href: "#/verify-id?next=recover", testid: "verify-start" }, "본인 확인(모의)하기"));
    } else {
      const select = h("select", { id: "re-reason", testid: "reissue-reason" }, REISSUE_REASONS.map(([v, l]) => h("option", { value: v }, l)));
      select.value = j.reason || "phone_lost";
      const submit = h("button", { type: "button", class: "btn primary big wide", testid: "reissue-submit" });
      const sync = () => { submit.textContent = select.value === "phone_lost" ? "분실 신고하고 다시 받기" : "다시 받기 신청"; };
      select.addEventListener("change", sync);
      sync();
      submit.addEventListener("click", () => busy(submit, async () => {
        fill(err);
        const reason = select.value;
        try {
          await submitRequest({ kind: "reissue", reason, report_lost: reason === "phone_lost" });
          setJourney({ mode: "recover" });
          go("#/apply/eligibility");
        } catch (e) {
          if (isAuthError(e)) { router.refresh(); return; }
          fill(err, h("p", { class: "banner danger", role: "alert" }, say(e)));
        }
      }));
      fill(body, identityLine(me),
        h("div", { class: "field" }, h("label", { for: "re-reason" }, "무슨 일이 있었나요?"), select),
        h("p", { class: "help" }, "신청한다고 예전 폰의 증명이 바로 멈추지는 않습니다. 서구청이 전화로 본인임을 확인한 뒤 멈추고 새 증명을 보냅니다."),
        submit);
    }
    show(ctx, [
      backLink(st.exists ? "#/home" : "#/welcome", st.exists ? "홈" : "처음으로"),
      h("h1", null, "폰을 바꿨거나 지갑이 지워졌어요"),
      h("p", { class: "lead" }, "새 지갑을 만들고 서구청에서 다시 확인받으면, 남은 지원금을 이 폰으로 옮깁니다. 새로 지급되는 돈은 없습니다."),
      steps, body, err,
      h("details", { class: "more" }, h("summary", null, "자세히"),
        h("p", null, "진행: ① 서구청 확인 → ② 보낼 정보 확인 → ③ 남은 지원금 이 폰으로 옮기기."),
        h("p", { class: "help" }, "재발급 전까지는 지원금을 쓸 수 없습니다. 예전 폰을 누가 쓰고 있을까 걱정되면, 서구청 확인 전화 때 바로 멈춰 달라고 말해 주세요.")),
    ]);
  }

  // ── 라우터 · 시작 ─────────────────────────────────────

  function screenError(e) {
    leave();
    fill(VIEW, h("h1", null, "문제가 생겼습니다"), errorBox(e, () => router.refresh()));
  }

  const router = UI.router({
    "#/welcome": screenWelcome,
    "#/setup": screenSetup,
    "#/home": screenHome,
    "#/find": screenFind,
    "#/verify-id": screenVerify,
    "#/apply/eligibility": screenEligibility,
    "#/apply/consent": screenConsent,
    "#/apply/result": screenResult,
    "#/places": screenPlaces,
    "#/pay": screenPay,
    "#/history": screenHistory,
    "#/credential": screenCredential,
    "#/settings": screenSettings,
    "#/recover": screenRecover,
  }, { fallback: "#/home", onError: screenError });

  async function boot() {
    try {
      const res = await fetch("/static/app/messages.ko.json", { cache: "no-cache", credentials: "same-origin" });
      if (res.ok) S.msgs = await res.json();
    } catch (_) { /* 문구 사전을 못 읽으면 서버 문구를 쓴다 */ }
    S.status = await W.open();
    try { await loadProgram(); } catch (_) { /* 화면이 필요할 때 다시 부른다 */ }
    router.start();
  }

  boot();
})();

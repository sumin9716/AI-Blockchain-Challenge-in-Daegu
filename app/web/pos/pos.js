/* 대구 증명지갑 — 가맹점 단말(/pos).
 *
 * 가게 직원이 하는 일만 둔다(설계 2.6 P1–P5, 3.4):
 *   #/login         가게 검색 → 선택 → 단말 PIN                       POST /api/pos/session
 *   #/sale          금액 입력(키패드·빠른 금액) → [결제 요청]           POST /api/pos/payment-requests
 *   #/waiting/{id}  6자리 결제 번호 · 남은 시간 · 승인 대기 → 결과       1초마다 GET /api/pos/payment-requests/{id}
 *   #/today         오늘 매출 · 정산 대기 · 정산 내역                  GET /api/pos/me · /sales · /settlements
 * - 단말에는 손님 정보(주소·잔액·자격 상태)가 오지 않는다. 고객 쪽 실패는 서버가 고른 공개 사유 한 줄만 보이고,
 *   결제 요청은 닫히지 않는다(5.4 공개 사유 표). 가게 쪽 사유(정지·한도·사업 종료)만 구체적으로 보인다.
 * - 정지된 가맹점은 띠(정지일·사건 번호·사유·소명 안내)를 보이고 [결제 요청]을 끈다(SHOP_SUSPENDED).
 * - 남은 시간은 체인 시계로 센다(결제 기한 deadline 이 체인 시각이다 — 4.5). GET /api/pos/me 와 대기 중 결제 요청 응답의
 *   chain_now 를 받은 시각으로 맞춘다. 1회 한도·사업 종료 여부·개발용 PIN 여부도 GET /api/pos/me 에서 읽는다(5.4).
 * DOM 은 DaeguUI.h() 로만 만든다(textContent — CSP·XSS). 화면 설정(마지막으로 연 가게 번호)만 localStorage 에 둔다.
 */
(function () {
  "use strict";

  const U = window.DaeguUI;
  const { h, fill, api, url, busy, won, num } = U;
  const $ = (sel, root) => (root || document).querySelector(sel);
  const DASH = "—";
  const WAIT_POLL_MS = 1000;     // 승인 대기 — 1초마다 상태 확인(설계 2.6 P3)
  const SCREEN_POLL_MS = 10000;  // 결제·오늘 화면 — 정지 여부·매출을 새로 읽는다
  const DEFAULT_LIMIT = 9000;    // 사업 정보를 못 읽었을 때의 1회 한도
  const MAX_DIGITS = 7;
  const QUICK = [5000, 8000, 9000];
  const SESSION_GONE = "로그인 시간이 지났거나 시연 환경이 초기화됐습니다. 다시 로그인해 주세요.";

  // 화면 문구(서버 message 보다 먼저 쓴다 — 설계 5.4·5.7). 단말에는 가게 쪽 사유만 구체적으로 적는다.
  const MESSAGES = {
    BAD_PIN: "단말 PIN 이 맞지 않습니다.",
    UNKNOWN_SHOP: "허용 목록에 없는 가게입니다. 가게를 다시 찾아 골라 주세요.",
    SHOP_SUSPENDED: "이용이 정지된 가맹점입니다. 위 안내를 확인해 주세요.",
    PROGRAM_ENDED: "지원 사업 기간이 끝났습니다.",
    PAYMENT_CLOSED: "이미 끝난 결제 요청입니다.",
    NOT_FOUND: "결제 요청을 찾을 수 없습니다.",
    SESSION_EXPIRED: SESSION_GONE,
    AUTH_REQUIRED: SESSION_GONE,
    BAD_ORIGIN: "이 주소에서는 쓸 수 없습니다. 안내받은 주소로 다시 열어 주세요.",
    BAD_HOST: "이 주소에서는 쓸 수 없습니다. 안내받은 주소로 다시 열어 주세요.",
    NETWORK: "서버에 닿지 못했습니다. 서버가 켜져 있는지 확인하고 다시 해 주세요.",
  };
  const msg = (e, fallback) => U.messageFor(e, MESSAGES, null, fallback);

  // 결제 요청 상태 → 결과 카드(5.4). 문구는 서버의 공개 사유(reason)를 먼저 쓰고, 없으면 아래 기본 문구.
  const RESULT = {
    expired: { kind: "warn", reason: "시간이 지나 결제 요청을 닫았습니다." },
    declined: { kind: "warn", reason: "고객이 결제를 취소했습니다." },
    cancelled: { kind: "warn", reason: "단말에서 결제 요청을 취소했습니다." },
    failed: { kind: "danger", reason: "이 단말은 지금 결제를 받을 수 없습니다. iM뱅크에 문의해 주세요." },
    unknown: { kind: "warn", reason: "결제 요청을 찾을 수 없습니다. 시간이 오래 지났거나 시연 환경이 초기화됐습니다." },
  };

  // ── 상태 ─────────────────────────────────────────────────

  const S = {
    me: null,          // GET /api/pos/me — 가게 · 정지 안내 · 오늘 매출 · 정산 대기 · 1회 한도 · 사업 종료 여부
    explorer: null,    // 테스트넷이면 처리 기록 링크의 바탕 주소
    clock: null,       // {chainNow, at} — 체인 시각을 받은 순간(performance.now(), ms)
    devPin: false,     // 기본 PIN 사용 중(로그인 응답·GET /api/pos/me 의 dev_pin)
    amount: "",        // 입력 중인 금액(숫자 문자열)
    pending: null,     // 이 단말에서 마지막으로 만든, 아직 끝나지 않은 결제 요청
    notice: null,      // 로그인 화면 위 안내 한 줄
    locks: {},         // shop_id → 로그인 잠금이 풀리는 시각(ms)
    stops: [],         // 화면을 떠날 때 멈출 폴링·타이머·키 처리
  };

  const main = () => document.getElementById("main");
  const shop = () => (S.me && S.me.shop) || {};

  // 진행 중인 결제 요청은 이 탭의 sessionStorage 에도 둔다 — 태블릿을 새로고침해도 번호·결과를 다시 볼 수 있게
  // (요청은 3분 동안 열려 있어, 잃어버리면 가게가 새 요청을 또 만든다). 저장이 막힌 브라우저에서도 화면은 그대로 돈다.
  const PENDING_KEY = "pos.pending";
  function setPending(v) {
    S.pending = v || null;
    try {
      if (S.pending) sessionStorage.setItem(PENDING_KEY, JSON.stringify({ ...S.pending, shop_id: shop().shop_id || null }));
      else sessionStorage.removeItem(PENDING_KEY);
    } catch (_) { /* 저장 안 됨 — 메모리 값만 쓴다 */ }
  }
  function restorePending() {
    if (S.pending) return;
    try {
      const v = JSON.parse(sessionStorage.getItem(PENDING_KEY) || "null");
      if (v && v.request_id && v.shop_id && v.shop_id === shop().shop_id) {
        S.pending = { request_id: String(v.request_id), code: String(v.code || ""), amount: Number(v.amount) || 0 };
      }
    } catch (_) { /* 읽을 수 없으면 없는 것으로 */ }
  }

  function stopAll() {
    for (const s of S.stops.splice(0)) {
      try { s(); } catch (_) { /* 이미 멈춤 */ }
    }
  }
  function every(fn, ms) {
    const t = setInterval(fn, ms);
    S.stops.push(() => clearInterval(t));
  }
  function pollWhileHere(fn, ms) {
    const p = U.poll(fn, ms, { immediate: false, onError: () => { /* 다음 차례에 다시 */ } });
    S.stops.push(() => p.stop());
  }

  /** 체인 시계의 지금(초). 체인 시각을 아직 못 받았으면 기기 시계. */
  function chainNow() {
    if (!S.clock) return Date.now() / 1000;
    return S.clock.chainNow + (performance.now() - S.clock.at) / 1000;
  }
  /** 응답의 chain_now 를 받은 순간과 함께 기억한다(api() 응답의 열거되지 않는 receivedAt). */
  function syncClock(r) {
    if (r && typeof r.chain_now === "number") S.clock = { chainNow: r.chain_now, at: r.receivedAt || performance.now() };
  }
  const limit = () => (S.me && Number(S.me.max_per_payment)) || DEFAULT_LIMIT;
  const ended = () => !!(S.me && S.me.program_ended);

  async function loadMe() {
    S.me = await api.get("/api/pos/me");
    S.devPin = !!S.me.dev_pin;
    S.explorer = S.me.explorer || null;
    syncClock(S.me);
    return S.me;
  }

  /** "2026-10-06" → "10월 6일" */
  function dayText(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
    return m ? `${Number(m[2])}월 ${Number(m[3])}일` : DASH;
  }

  function txNode(hash) {
    if (!hash) return h("span", { class: "muted" }, DASH);
    const text = `${hash.slice(0, 6)}…${hash.slice(-4)}`;
    return S.explorer
      ? h("a", { href: `${S.explorer}/tx/${hash}`, target: "_blank", rel: "noopener noreferrer", class: "mono", title: hash }, text)
      : h("span", { class: "mono", title: hash }, text);
  }

  // ── 위 띠 ────────────────────────────────────────────────

  let chromeKey = null;
  function renderChrome(path) {
    const bar = document.getElementById("topbar");
    const key = S.me ? JSON.stringify([path, shop().name, shop().source, (S.me.today || {}).count, S.devPin]) : "out";
    if (key === chromeKey && bar.childElementCount) return;   // 같은 내용이면 그대로 둔다(위 띠의 키보드 초점이 날아가지 않게)
    chromeKey = key;
    bar.classList.toggle("signed-in", !!S.me);
    const brand = h("span", { class: "brand" },
      h("span", { class: "brand-mark", "aria-hidden": "true" }),
      h("span", { class: "brand-text" }, h("strong", null, "대구 증명지갑"), h("span", { class: "brand-sub" }, "가맹점 단말")));
    if (!S.me) { fill(bar, brand); return; }
    const s = shop();
    const today = S.me.today || {};
    const link = (href, testid, label, extra) => h("a", { href, testid, "aria-current": path === href ? "page" : null }, label, extra || null);
    const logout = h("button", { type: "button", class: "btn on-dark", testid: "pos-logout" }, "로그아웃");
    logout.addEventListener("click", () => busy(logout, doLogout));
    fill(bar,
      brand,
      h("span", { class: "shop-name", testid: "pos-shop-name" },
        h("strong", null, s.name || DASH), " 단말",
        s.source && s.source !== "공공데이터" ? h("span", { class: "chip on-dark-chip" }, s.source) : null),
      h("nav", { class: "topnav", "aria-label": "단말 메뉴" },
        link("#/sale", "nav-sale", "결제"),
        link("#/today", "nav-today", "오늘 매출·정산",
          h("span", { class: "nav-count num", testid: "nav-today-count" }, `${num(today.count)}건`))),
      S.devPin ? h("span", { class: "dev-warn", role: "note", title: "공개 시연 전에 서버 설정의 POS_PIN 을 바꾸세요." }, "개발용 PIN") : null,
      logout);
  }

  function suspensionBanner(sus) {
    if (!sus) return null;
    const head = [sus.since ? `${U.date(sus.since)}부터` : null, sus.case_no ? `사건 번호 ${sus.case_no}` : null]
      .filter(Boolean).join(" · ");
    return h("div", { class: "banner danger suspended", role: "status", testid: "suspended-banner" },
      h("strong", null, "이용 정지 중", head ? ` · ${head}` : ""),
      h("p", null, `사유: ${sus.public_reason || "결제 기록 확인 중"}`),
      h("p", null, `소명 자료 제출: ${sus.contact || "iM뱅크 가맹점 지원(시연)"}`),
      sus.appeal_received_at ? h("p", { class: "strong", testid: "appeal-received" }, `소명 접수됨 · ${U.date(sus.appeal_received_at)}`) : null,
      h("p", { class: "small" }, "정지가 풀릴 때까지 결제 요청을 만들 수 없습니다."));
  }

  function endedBanner() {
    return ended()
      ? h("div", { class: "banner warn", role: "status", testid: "ended-banner" },
        h("strong", null, "지원 사업 기간이 끝났습니다"), h("p", null, "이 지원금으로는 더 결제를 받을 수 없습니다."))
      : null;
  }

  // ── 로그인 (P1) ──────────────────────────────────────────

  async function viewLogin(params, ctx) {
    if (S.me) { R.go("#/sale", { replace: true }); return; }
    stopAll();
    renderChrome(ctx.path);
    document.title = "단말 로그인 · 대구 증명지갑";
    let picked = null;   // {shop_id, name, type, road_address, source}
    let searchSeq = 0;

    const search = h("input", { id: "pos-shop-search", type: "search", testid: "pos-shop-search", autocomplete: "off", maxlength: 50,
      placeholder: "가게 이름 · 도로명 주소 · 가맹점 번호", "aria-describedby": "shop-count" });
    const count = h("p", { class: "help", id: "shop-count", role: "status", "aria-live": "polite" }, "가게 목록을 불러오는 중…");
    const list = h("ul", { class: "shop-list", "aria-label": "가게 검색 결과" });
    const pickedName = h("p", { class: "picked-name", testid: "pos-picked" }, "가게를 먼저 고르세요");
    const pin = h("input", { id: "pos-pin", type: "password", testid: "pos-pin", inputmode: "numeric", autocomplete: "off", maxlength: 40,
      disabled: true, "aria-describedby": "pin-help" });
    const error = h("p", { class: "login-error", testid: "login-error", role: "alert", hidden: true });
    const submit = h("button", { type: "submit", class: "btn primary big wide", testid: "pos-login", disabled: true }, "단말 열기");
    // PIN 안내: 기본값(0000) 인지는 가게 목록 응답(dev_pin)이 알려 준다 — 공개 시연 서버는 PIN 이 달라 '0000' 힌트가 거짓이 된다
    const PIN_HELP_ASK = "시연용 공용 PIN 입니다 — 발표자(서버 운영자)에게 받으세요.";
    const PIN_HELP_DEV = "시연용 공용 PIN 입니다. 서버를 켠 사람이 바꾸지 않았다면 0000 입니다.";
    const pinHelp = h("p", { class: "help", id: "pin-help", testid: "pin-help" }, PIN_HELP_ASK);
    const form = h("form", { class: "login-grid", novalidate: true },
      h("section", { class: "card login-shops", "aria-labelledby": "shops-title" },
        h("h2", { id: "shops-title" }, "1. 가게 고르기"),
        h("div", { class: "field" }, h("label", { for: "pos-shop-search" }, "가게 찾기"), search),
        count, list),
      h("section", { class: "card login-pin", "aria-labelledby": "pin-title" },
        h("h2", { id: "pin-title" }, "2. 단말 PIN"),
        pickedName,
        h("div", { class: "field" }, h("label", { for: "pos-pin" }, "단말 PIN"), pin, pinHelp),
        error, submit));

    function showError(text) {
      error.textContent = text || "";
      error.hidden = !text;
    }
    function sync() {
      const locked = picked && (S.locks[picked.shop_id] || 0) > Date.now();
      pin.disabled = !picked;
      submit.disabled = !picked || locked;
    }
    let lockTimer = null;
    function showLock() {
      clearInterval(lockTimer);
      const tick = () => {
        const left = picked ? Math.ceil(((S.locks[picked.shop_id] || 0) - Date.now()) / 1000) : 0;
        if (left <= 0 || !ctx.alive()) {
          clearInterval(lockTimer);
          if (error.dataset.lock) { showError(""); delete error.dataset.lock; }
          sync();
          return;
        }
        error.dataset.lock = "1";
        showError(`여러 번 틀려 잠시 로그인할 수 없습니다. ${left}초 뒤 다시 해 주세요.`);
        sync();
      };
      tick();
      lockTimer = setInterval(tick, 1000);
      S.stops.push(() => clearInterval(lockTimer));
    }

    function pick(item, focusPin) {
      picked = item;
      for (const b of list.querySelectorAll("button.shop")) b.setAttribute("aria-pressed", String(b.dataset.shop === item.shop_id));
      fill(pickedName, h("span", null, h("strong", null, item.name), " 단말"),
        h("span", { class: "picked-sub" }, [item.type, item.road_address].filter(Boolean).join(" · ")));
      pickedName.classList.add("on");
      showError("");
      sync();
      showLock();
      if (focusPin) {
        pin.focus();
        if (pin.scrollIntoView) pin.scrollIntoView({ block: "center" });
      }
    }

    function shopButton(item) {
      const b = h("button", { type: "button", class: "shop", testid: `pos-shop-${item.shop_id}`, "data-shop": item.shop_id,
        "aria-pressed": String(!!picked && picked.shop_id === item.shop_id) },
        h("span", { class: "shop-line" }, h("strong", null, item.name),
          item.source && item.source !== "공공데이터" ? h("span", { class: "chip" }, item.source) : null),
        h("span", { class: "shop-sub" }, [item.type, item.road_address].filter(Boolean).join(" · ")));
      b.addEventListener("click", () => pick(item, true));
      return h("li", null, b);
    }

    async function runSearch() {
      const mine = ++searchSeq;
      const q = search.value.trim();
      let res;
      try {
        res = await api.get(url("/api/pos/shops", { q, limit: 20 }));
      } catch (e) {
        if (mine === searchSeq && ctx.alive()) count.textContent = msg(e);
        return;
      }
      if (mine !== searchSeq || !ctx.alive()) return;
      if (typeof res.dev_pin === "boolean") pinHelp.textContent = res.dev_pin ? PIN_HELP_DEV : PIN_HELP_ASK;
      const items = res.items || [];
      fill(list, items.map(shopButton));
      if (!items.length) count.textContent = q ? `"${q}"에 맞는 가게가 없습니다.` : "고를 수 있는 가게가 없습니다.";
      else if (res.count > items.length) count.textContent = `${num(res.count)}곳 중 ${items.length}곳 — 이름을 더 적으면 좁혀집니다.`;
      else count.textContent = `${num(res.count)}곳`;
    }
    let debounce = null;
    search.addEventListener("input", () => {
      clearTimeout(debounce);
      debounce = setTimeout(runSearch, 250);
    });
    search.addEventListener("keydown", (e) => {   // 검색 칸의 Enter 는 로그인이 아니라 검색이다
      if (e.key === "Enter") { e.preventDefault(); clearTimeout(debounce); runSearch(); }
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!picked) { showError("가게를 먼저 골라 주세요."); search.focus(); return; }
      if (!pin.value) { showError("단말 PIN 을 입력해 주세요."); pin.focus(); return; }
      let failure = null;
      await busy(submit, async () => {
        try {
          const out = await api.post("/api/pos/session", { shop_id: picked.shop_id, pin: pin.value });
          S.devPin = !!out.dev_pin;
          U.pref("pos-shop", picked.shop_id);
          await loadMe();
          S.notice = null;
          S.amount = "";
          setPending(null);
          pin.value = "";
          R.go("#/sale");
        } catch (err) {
          failure = err;
        }
      });
      if (!failure || !ctx.alive()) return;
      pin.value = "";
      if (failure.code === "LOGIN_LOCKED") {
        S.locks[picked.shop_id] = Date.now() + Math.max(1, failure.retryAfter || 60) * 1000;
        showLock();
      } else {
        showError(msg(failure));
        sync();
      }
      pin.focus();
    });

    fill(main(), h("div", { class: "login" },
      h("div", { class: "login-head" },
        h("p", { class: "eyebrow" }, "대구 증명지갑 · 가맹점 단말"),
        h("h1", null, "단말 로그인"),
        h("p", { class: "lead" }, "가게를 찾아 고르고 단말 PIN 을 입력하세요. 아동급식 지원금 결제를 받을 수 있는 가게만 나옵니다.")),
      S.notice ? h("p", { class: "banner warn", role: "status", testid: "login-notice" }, S.notice) : null,
      form,
      h("p", { class: "login-foot small" }, h("a", { href: "/" }, "← 처음 화면"))));
    sync();
    if (!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches)) search.focus();
    await runSearch();
    // 지난번에 연 가게를 미리 골라 둔다(화면 설정 — 가맹점 번호는 공개 정보다)
    const last = U.pref("pos-shop");
    if (last && !picked && ctx.alive()) {
      try {
        const r = await api.get(url("/api/pos/shops", { q: String(last), limit: 1 }));
        const item = (r.items || []).find((x) => x.shop_id === String(last));
        if (item && !picked && ctx.alive()) pick(item, false);
      } catch (_) { /* 목록에서 고르면 된다 */ }
    }
  }

  async function doLogout() {
    try { await api.del("/api/pos/session"); } catch (_) { /* 이미 끝난 세션 */ }
    stopAll();
    setPending(null);
    S.me = null;
    S.amount = "";
    S.notice = "로그아웃했습니다.";
    R.go("#/login");
  }

  function requireLogin() {
    if (S.me) return true;
    R.go("#/login", { replace: true });
    return false;
  }

  // ── 결제 요청 (P2) ───────────────────────────────────────

  async function viewSale(params, ctx) {
    if (!requireLogin()) return;
    stopAll();
    renderChrome(ctx.path);
    document.title = `결제 · ${shop().name || "가맹점"} 단말`;
    const coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;

    const banners = h("div", { class: "stack" });
    // 터치 단말은 화면 키패드를 쓴다 — 칸을 눌러도 폰 자판이 키패드를 가리지 않게 inputmode="none"
    const input = h("input", { id: "amount-input", type: "text", testid: "amount-input", class: "amount-input num",
      inputmode: coarse ? "none" : "numeric", autocomplete: "off", enterkeyhint: "go", maxlength: 12, placeholder: "0",
      "aria-describedby": "limit-note" });
    const note = h("p", { class: "limit-note", id: "limit-note", testid: "limit-note" });
    const submit = h("button", { type: "submit", class: "btn primary big wide request-pay", testid: "request-pay" }, "결제 요청");
    const error = h("p", { class: "sale-error", testid: "sale-error", role: "alert", hidden: true });
    const quick = h("div", { class: "quick", role: "group", "aria-label": "빠른 금액" });
    const pad = h("div", { class: "keypad", role: "group", "aria-label": "숫자 키패드" });
    const pending = h("div", { class: "pending-line" });

    function blocked() { return !!(S.me && S.me.suspension) || ended(); }
    function value() { return Number(S.amount || 0); }
    function show() {
      input.value = S.amount ? num(S.amount) : "";
      const v = value();
      const over = v > limit();
      const off = blocked();
      input.disabled = off;
      input.setAttribute("aria-invalid", String(over));
      note.classList.toggle("over", over);
      fill(note, over ? h("strong", null, "한도를 넘었습니다. ") : null,
        `1회 ${num(limit())}원까지 — 넘으면 나눠서 결제 요청해 주세요`);
      submit.disabled = off || over || v <= 0;
      for (const b of pad.querySelectorAll("button")) b.disabled = off;
      for (const b of quick.querySelectorAll("button")) {
        b.disabled = off;
        b.setAttribute("aria-pressed", String(Number(b.dataset.amount) === v));
      }
    }
    function setAmount(digits) {
      S.amount = String(digits || "").replace(/\D/g, "").replace(/^0+/, "").slice(0, MAX_DIGITS);
      showError("");
      show();
    }
    function press(key) {
      if (blocked()) return;
      if (key === "back") setAmount(S.amount.slice(0, -1));
      else if (key === "clear") setAmount("");
      else setAmount(S.amount + key);
    }
    function showError(text) {
      error.textContent = text || "";
      error.hidden = !text;
    }

    input.addEventListener("input", () => setAmount(input.value));
    for (const v of QUICK) {
      const b = h("button", { type: "button", class: "btn ghost quick-btn", testid: `quick-${v}`, "data-amount": String(v) }, won(v));
      b.addEventListener("click", () => setAmount(String(v)));
      quick.append(b);
    }
    const keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "00", "0", "back"];
    for (const k of keys) {
      const label = k === "back" ? "⌫" : k;
      const b = h("button", { type: "button", class: "key" + (k === "back" ? " key-back" : ""), testid: `amount-key-${k}`,
        "aria-label": k === "back" ? "한 자리 지우기" : null }, label);
      b.addEventListener("click", () => press(k));
      pad.append(b);
    }
    const clear = h("button", { type: "button", class: "key key-clear", testid: "amount-clear", "aria-label": "금액 모두 지우기" }, "지우기");
    clear.addEventListener("click", () => press("clear"));
    pad.append(clear);

    // 실물 자판: 숫자·지우기·Enter 를 칸 밖에서도 받는다(계산대 키보드)
    function onKey(e) {
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (document.querySelector("dialog[open]")) return;
      if (/^\d$/.test(e.key)) { e.preventDefault(); press(e.key); }
      else if (e.key === "Backspace") { e.preventDefault(); press("back"); }
      else if (e.key === "Escape") { press("clear"); }
      else if (e.key === "Enter" && !submit.disabled && (!t || t.tagName !== "BUTTON")) { e.preventDefault(); form.requestSubmit(); }
    }
    document.addEventListener("keydown", onKey);
    S.stops.push(() => document.removeEventListener("keydown", onKey));

    const form = h("form", { class: "sale-grid", novalidate: true },
      h("section", { class: "card amount-card", "aria-labelledby": "amount-label" },
        h("label", { id: "amount-label", for: "amount-input", class: "amount-label" }, "받을 금액"),
        h("div", { class: "amount-box" }, input, h("span", { class: "won-unit", "aria-hidden": "true" }, "원")),
        note, quick, submit, error),
      pad);

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const v = value();
      if (submit.disabled || v <= 0) return;
      let out = null;
      let failure = null;
      await busy(submit, async () => {
        try {
          out = await api.post("/api/pos/payment-requests", { amount: v });
        } catch (err) {
          failure = err;
        }
      });
      if (!ctx.alive()) return;
      if (out) {
        setPending({ request_id: out.request_id, code: out.code, amount: out.amount });
        S.amount = "";
        R.go(`#/waiting/${encodeURIComponent(out.request_id)}`);
        return;
      }
      if (failure.code === "SHOP_SUSPENDED" || failure.code === "PROGRAM_ENDED") await refresh();
      showError(failure.code === "AMOUNT_OVER_LIMIT" ? `1회 ${num(limit())}원까지 결제할 수 있습니다. 나눠서 결제 요청해 주세요.` : msg(failure));
      show();
    });

    function drawBanners() {
      fill(banners, suspensionBanner(S.me && S.me.suspension), endedBanner());
      sale.classList.toggle("has-banner", banners.childElementCount > 0);
      fill(pending, S.pending
        ? [h("span", null, "진행 중인 결제 요청 ", h("strong", { class: "mono" }, U.groupDigits(S.pending.code)), ` · ${won(S.pending.amount)}`),
          h("a", { href: `#/waiting/${encodeURIComponent(S.pending.request_id)}`, testid: "pending-link" }, "번호 다시 보기")]
        : null);
      pending.hidden = !S.pending;
    }
    async function checkPending() {
      if (!S.pending) return;
      const id = S.pending.request_id;
      try {
        const r = await api.get(url("/api/pos/payment-requests", id));
        if (r.status !== "waiting" && S.pending && S.pending.request_id === id) setPending(null);
      } catch (e) {
        if (e.status === 404 && S.pending && S.pending.request_id === id) setPending(null);
      }
    }
    async function refresh() {
      await Promise.all([loadMe(), checkPending()]);
      if (!ctx.alive()) return;
      renderChrome(ctx.path);
      drawBanners();
      show();
    }

    const sale = h("div", { class: "sale" }, h("h1", { class: "sr-only" }, "결제 요청"), banners, pending, form);
    fill(main(), sale);
    drawBanners();
    show();
    if (!coarse && !blocked()) input.focus();
    pollWhileHere(refresh, SCREEN_POLL_MS);
    if (S.pending) refresh().catch(() => {});
  }

  // ── 승인 대기 · 결과 (P3 · P4) ───────────────────────────

  async function viewWaiting({ id }, ctx) {
    if (!requireLogin()) return;
    stopAll();
    renderChrome(ctx.path);
    document.title = `결제 번호 · ${shop().name || "가맹점"} 단말`;
    const box = h("section", { class: "waiting", "aria-labelledby": "wait-title" });
    fill(main(), box);

    let shown = null;      // 지금 그린 상태("waiting" 또는 결과)
    let parts = null;      // 대기 화면에서 바꿔 끼우는 칸들
    let expiresAt = null;
    let finished = false;

    function finish() {
      finished = true;
      stopAll();
      if (S.pending && S.pending.request_id === id) setPending(null);
      loadMe().then(() => { if (ctx.alive()) renderChrome(ctx.path); }).catch(() => {});
    }

    function drawWaiting(r) {
      const code = String(r.code || (S.pending && S.pending.request_id === id ? S.pending.code : "") || "");
      const timer = h("dd", { class: "num", testid: "pay-timer" }, DASH);
      const attempt = h("p", { class: "attempt-note", testid: "pay-attempt-note", role: "alert", hidden: true });
      const cancel = h("button", { type: "button", class: "btn ghost big", testid: "pay-cancel" }, "결제 요청 취소");
      cancel.addEventListener("click", () => busy(cancel, doCancel));
      fill(box, h("div", { class: "card wait-card" },
        h("h1", { class: "eyebrow", id: "wait-title" }, "결제 번호"),
        h("p", { class: "code-wrap" },
          h("span", { class: "pay-code", testid: "pay-code", "aria-hidden": "true" }, U.groupDigits(code)),
          h("span", { class: "sr-only" }, `결제 번호 ${code.split("").join(" ")}`)),
        h("p", { class: "wait-instruction" }, "손님 휴대폰의 대구 증명지갑 › 결제하기에 이 번호를 입력해 주세요"),
        h("dl", { class: "wait-facts" },
          h("div", null, h("dt", null, "금액"), h("dd", { class: "num", testid: "pay-amount" }, won(r.amount))),
          h("div", null, h("dt", null, "남은 시간"), timer)),
        h("p", { class: "pay-status", testid: "pay-status", "data-status": "waiting", role: "status", "aria-live": "polite" },
          h("span", { class: "spinner", "aria-hidden": "true" }), " 손님 승인을 기다리고 있습니다"),
        attempt,
        h("div", { class: "wait-actions" }, cancel)));
      parts = { timer, attempt };
    }

    function updateWaiting(r) {
      expiresAt = Number(r.expires_at) || expiresAt;
      const la = r.last_attempt;
      parts.attempt.hidden = !la;
      if (la) fill(parts.attempt, la.reason || "고객 쪽에서 결제가 되지 않았습니다 — 고객 화면을 확인해 주세요.",
        la.at ? h("span", { class: "attempt-time" }, ` (${U.time(la.at)})`) : null);
      tick();
    }

    function tick() {
      if (!parts || expiresAt === null) return;
      const left = Math.max(0, Math.ceil(expiresAt - chainNow()));
      parts.timer.textContent = left > 0 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "0:00 — 닫는 중";
      parts.timer.classList.toggle("low", left <= 30);
    }

    function drawResult(r) {
      const approved = r.status === "approved";
      const d = RESULT[r.status] || RESULT.failed;
      const again = h("button", { type: "button", class: "btn primary big", testid: "new-sale" }, "새 결제");
      again.addEventListener("click", () => { S.amount = ""; R.go("#/sale"); });
      const card = approved
        ? h("div", { class: "card result-card ok", testid: "pay-status", "data-status": "approved", role: "status", "aria-live": "polite" },
          h("p", { class: "eyebrow", id: "wait-title" }, "결제 결과"),
          h("h1", { class: "result-title" }, `결제 승인 ${won(r.amount)}`),
          h("p", { class: "approval" }, "승인번호 ", h("strong", { class: "mono", testid: "approval-no" }, r.approval_no || DASH),
            r.at ? h("span", { class: "muted" }, ` · ${U.time(r.at)}`) : null))
        : h("div", { class: `card result-card ${d.kind}`, testid: "pay-status", "data-status": r.status || "unknown", role: "status", "aria-live": "polite" },
          h("p", { class: "eyebrow", id: "wait-title" }, "결제되지 않았습니다"),
          h("h1", { class: "result-title reason" }, r.reason || d.reason),
          r.amount ? h("p", { class: "muted" }, `요청 금액 ${won(r.amount)}`) : null);
      card.append(h("div", { class: "wait-actions" }, again, approved ? h("a", { class: "btn ghost big", href: "#/today" }, "오늘 매출 보기") : null));
      fill(box, card);
      again.focus();
    }

    function render(r) {
      if (r.status === "waiting") {
        if (shown !== "waiting") drawWaiting(r);
        shown = "waiting";
        updateWaiting(r);
        return;
      }
      if (shown === r.status) return;
      shown = r.status;
      parts = null;
      drawResult(r);
      finish();
    }

    async function load() {
      if (finished) return;
      let r;
      try {
        r = await api.get(url("/api/pos/payment-requests", id));
      } catch (e) {
        if (!ctx.alive() || finished) return;
        if (e.status === 404) { render({ status: "unknown" }); return; }
        throw e;
      }
      syncClock(r);   // 대기 중이면 chain_now 가 온다 — 남은 시간을 체인 시계로 맞춘다
      if (ctx.alive() && !finished) render(r);
    }

    async function doCancel() {
      try {
        const out = await api.post(url("/api/pos/payment-requests", id, "cancel"));
        if (ctx.alive() && !finished) render({ status: out.status || "cancelled", amount: (S.pending && S.pending.amount) || null });
      } catch (e) {
        if (e.code === "PAYMENT_CLOSED") { await load(); return; }   // 그사이 승인·만료됐다
        U.toast(msg(e), { fail: true });
      }
    }

    try {
      await load();
    } catch (e) {
      if (!ctx.alive()) return;
      fill(box, h("div", { class: "card wait-card" },
        h("p", { class: "banner danger", role: "alert" }, msg(e)),
        h("div", { class: "wait-actions" }, h("a", { class: "btn ghost big", href: "#/sale" }, "결제 화면으로"))));
      return;
    }
    if (finished || !ctx.alive()) return;
    every(tick, 500);
    pollWhileHere(load, WAIT_POLL_MS);
  }

  // ── 오늘 매출 · 정산 (P5) ────────────────────────────────

  async function viewToday(params, ctx) {
    if (!requireLogin()) return;
    stopAll();
    renderChrome(ctx.path);
    document.title = `오늘 매출·정산 · ${shop().name || "가맹점"} 단말`;
    const body = h("div", { class: "stack loose" }, h("p", { class: "muted loading", role: "status" },
      h("span", { class: "spinner", "aria-hidden": "true" }), " 불러오는 중…"));
    const refreshBtn = h("button", { type: "button", class: "btn ghost", testid: "today-refresh" }, "새로고침");
    refreshBtn.addEventListener("click", () => busy(refreshBtn, () => load(true)));
    fill(main(), h("div", { class: "today" },
      h("div", { class: "spread wrap" }, h("h1", { id: "today-title" }, "오늘 매출·정산"), refreshBtn),
      body));

    async function load(loud) {
      let me;
      let sales;
      let settle;
      try {
        [me, sales, settle] = await Promise.all([loadMe(), api.get("/api/pos/sales"), api.get("/api/pos/settlements")]);
      } catch (e) {
        if (loud && ctx.alive()) U.toast(msg(e), { fail: true });
        throw e;
      }
      if (!ctx.alive()) return;
      renderChrome(ctx.path);
      draw(me, sales, settle);
    }

    function draw(me, sales, settle) {
      const today = me.today || {};
      const last = me.last_settlement;
      const saleRows = (sales.items || []).map((x) => h("tr", { testid: "sale-row" },
        h("td", { "data-label": "시각", class: "tnum" }, U.time(x.at)),
        h("td", { "data-label": "승인번호", class: "mono" }, x.approval_no || DASH),
        h("td", { "data-label": "금액", class: "num" }, won(x.amount))));
      const settleRows = (settle.items || []).map((x) => h("tr", { testid: "settlement-row" },
        h("td", { "data-label": "정산일", class: "tnum" }, U.dateTime(x.at)),
        h("td", { "data-label": "금액", class: "num" }, won(x.amount)),
        h("td", { "data-label": "모의 이체 번호" }, x.krw_ref ? h("span", { class: "mono" }, x.krw_ref)
          : h("span", { class: "muted" }, "이체 번호 기록 없음(재시작 전)")),
        h("td", { "data-label": "처리 기록" }, txNode(x.tx))));
      fill(body,
        suspensionBanner(me.suspension),
        h("div", { class: "figures" },
          h("div", { class: "card figure" },
            h("p", { class: "figure-label" }, `오늘 승인 · ${dayText(today.date || sales.date)}`),
            h("p", { class: "figure-value num", testid: "today-total" }, `${num(today.count)}건 · ${won(today.total)}`)),
          h("div", { class: "card figure" },
            h("p", { class: "figure-label" }, "정산 대기"),
            h("p", { class: "figure-value num", testid: "receivable" }, won(me.receivable)),
            h("p", { class: "help" }, "iM뱅크가 정산하면 0원이 되고 아래 정산 내역에 한 줄이 생깁니다.")),
          h("div", { class: "card figure" },
            h("p", { class: "figure-label" }, "정산 받은 합계"),
            h("p", { class: "figure-value num", testid: "settled-total" }, won(me.settled_total)),
            h("p", { class: "help" }, last ? `마지막 정산 ${U.date(last.at)} · ${won(last.amount)}` : "아직 정산된 내역이 없습니다."))),
        h("section", { class: "card", "aria-labelledby": "sales-title" },
          h("h2", { id: "sales-title" }, "오늘 승인 목록"),
          saleRows.length
            ? h("div", { class: "table-wrap" }, h("table", { class: "table stack-sm" },
              h("thead", null, h("tr", null, h("th", { scope: "col" }, "시각"), h("th", { scope: "col" }, "승인번호"), h("th", { scope: "col", class: "num" }, "금액"))),
              h("tbody", null, saleRows)))
            : h("p", { class: "muted" }, "오늘 승인된 결제가 없습니다.")),
        h("section", { class: "card", "aria-labelledby": "settle-title" },
          h("h2", { id: "settle-title" }, "정산 내역"),
          h("p", { class: "help" }, "통장 입금과 맞춰 볼 때 쓰세요. 이체 번호는 시연용 모의 번호입니다."),
          settleRows.length
            ? h("div", { class: "table-wrap" }, h("table", { class: "table stack-sm" },
              h("thead", null, h("tr", null, h("th", { scope: "col" }, "정산일"), h("th", { scope: "col", class: "num" }, "금액"),
                h("th", { scope: "col" }, "모의 이체 번호"), h("th", { scope: "col" }, "처리 기록"))),
              h("tbody", null, settleRows)))
            : h("p", { class: "muted" }, "아직 정산된 내역이 없습니다.")));
    }

    try {
      await load(false);
    } catch (e) {
      if (!ctx.alive()) return;
      fill(body, h("p", { class: "banner danger", role: "alert" }, msg(e)));
    }
    pollWhileHere(() => load(false), SCREEN_POLL_MS);
  }

  // ── 시작 ─────────────────────────────────────────────────

  // 세션이 끝났으면(만료·로그아웃·/demo 의 "처음부터 다시") 로그인 화면으로. 로그인 자체의 401(BAD_PIN)은 건드리지 않는다.
  U.onApiError((e) => {
    if (e.status !== 401 || !S.me || (e.code !== "SESSION_EXPIRED" && e.code !== "AUTH_REQUIRED")) return;
    stopAll();
    setPending(null);
    S.me = null;
    S.notice = SESSION_GONE;
    setTimeout(() => R.go("#/login"), 0);
  });

  const R = U.router({
    "#/login": viewLogin,
    "#/sale": viewSale,
    "#/waiting/:id": viewWaiting,
    "#/today": viewToday,
  }, {
    fallback: "#/sale",
    onError: (e) => { if (e && e.status !== 401) U.toast(msg(e), { fail: true }); },
    onChange: () => {
      const m = main();
      if (m && !m.contains(document.activeElement)) {
        const head = m.querySelector("h1:not(.sr-only)");
        if (head && !window.matchMedia("(pointer: coarse)").matches) { head.setAttribute("tabindex", "-1"); head.focus({ preventScroll: true }); }
      }
    },
  });

  async function boot() {
    try {
      await loadMe();
      restorePending();   // 새로고침 전에 만든 결제 요청 — 결제 화면이 아직 대기 중인지 확인해 [번호 다시 보기]를 보인다
    } catch (e) {
      S.me = null;
      if (e.status === 401) {
        if (e.code === "SESSION_EXPIRED") S.notice = SESSION_GONE;
      } else {
        const retry = h("button", { type: "button", class: "btn primary" }, "다시 시도");
        retry.addEventListener("click", () => window.location.reload());
        fill(main(), h("div", { class: "card boot-error stack" }, h("p", { class: "banner danger", role: "alert" }, msg(e)), retry));
        return;
      }
    }
    R.start();
  }

  boot();
})();

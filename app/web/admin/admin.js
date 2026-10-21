/* 대구 증명지갑 — 관리자 콘솔(/admin).
 *
 * 역할 네 개가 자기 일만 본다(설계 2.2–2.5, 3.3): 서구청 발급 담당(issuer) · iM뱅크 집행 담당(operator) ·
 * 대구시 사업 담당(city) · 감사(auditor, 읽기 전용).
 * - 메뉴는 로그인 응답의 menus 에 있는 것만 그린다. 권한은 서버가 검사하고(5.6), 화면은 401·403·429 를 알기 쉽게 보인다.
 * - 첫 화면은 역할별 "처리할 일"(GET /api/admin/me 의 todo — 항목 키는 data-testid="todo-<키>" 계약, 5.5).
 * - 상태를 바꾸는 버튼은 모두 확인창(DaeguUI.confirmDialog)을 거친다. 사유가 필요한 조치는 사유 칸이 비면 확인 버튼이 꺼지고,
 *   불리한 결정(반려·폐기·정지)은 "대상자에게 보일 사유"와 "내부 메모"를 따로 받는다.
 * - 결과 줄은 업무 결과와 처리 기록(해시·블록, 테스트넷이면 링크)만 보인다. 구성 설명·카운터는 /demo 의 몫이다(3.1).
 * - 감사 역할 화면에는 상태를 바꾸는 버튼이 하나도 없다(서버도 막는다 — test_auditor_cannot_change_anything).
 * DOM 은 DaeguUI.h() 로만 만든다(textContent — CSP·XSS). 화면 설정(마지막 역할)만 localStorage 에 둔다.
 */
(function () {
  "use strict";

  const U = window.DaeguUI;
  const { h, fill, api, url, busy, won, num } = U;
  const $ = (sel, root) => (root || document).querySelector(sel);
  const DASH = "—";
  const POLL_MS = 5000;
  const WIDE = "(min-width: 1280px)";   // 이 폭부터 목록과 상세를 나란히 둔다(style.css 의 .split 과 같은 값)
  const SESSION_GONE = "로그인 시간이 지났거나 시연 환경이 초기화됐습니다. 다시 로그인해 주세요.";

  // ── 역할 · 메뉴 · 처리할 일 ─────────────────────────────────

  const ROLES = {
    issuer: { short: "서구청", org: "대구광역시 서구청", title: "발급 담당", work: "발급 신청 승인·반려 · 증명 폐기 · 서명키" },
    operator: { short: "iM뱅크", org: "iM뱅크", title: "지원금 집행 담당", work: "지원 신청 결과 · 부정 의심 검토 · 정산 · 사업 종료" },
    city: { short: "대구시", org: "대구광역시", title: "사업 담당", work: "예산 현황 · 발급기관 신뢰 목록" },
    auditor: { short: "감사", org: "감사", title: "읽기 전용", work: "확인할 예외 · 지급 건 추적 · 관리 조치 기록 · 장부 대조" },
  };
  const ROLE_ORDER = ["issuer", "operator", "city", "auditor"];
  const PREFIX_ROLE = { issuer: "issuer", operator: "operator", city: "city", audit: "auditor" };

  // 메뉴 키 → [이름, 화면 머리 한 줄]. 경로는 키의 점을 / 로 바꾼 것(issuer.requests → #/issuer/requests).
  const MENU = {
    "issuer.requests": ["발급 신청", "시민 앱에서 들어온 자격 확인 신청을 검토해 발급하거나 반려합니다."],
    "issuer.ledger": ["발급 대장", "발급한 증명을 찾고, 자격을 잃었거나 기기를 잃은 가구의 증명을 폐기합니다."],
    "issuer.keys": ["서명키", "증명에 서명하는 서구청 키를 바꾸거나 과거 키를 폐기합니다."],
    "operator.today": ["처리할 일", "결정하거나 처리해야 할 일입니다."],
    "operator.applications": ["지원 신청 결과", "들어온 지원 신청과 확인 결과, 거절 사유를 봅니다."],
    "operator.grants": ["지급 내역", "지원금이 들어간 주소와 지금 잔액, 근거 증명의 상태입니다."],
    "operator.review": ["부정 의심 검토", "결제 기록을 분석해 걸러 낸 가맹점을 한 곳씩 확인하고 결정합니다."],
    "operator.merchants": ["가맹점", "결제를 받을 수 있는 가맹점과 상태·정산 대기액입니다."],
    "operator.settlement": ["정산", "정산 대기액이 있는 가맹점을 골라 한 번에 정산합니다."],
    "operator.program": ["사업 종료", "사업 종료일이 지나면 쓰지 않은 지원금을 소각(반납)합니다."],
    "city.today": ["처리할 일", "대구시가 확인할 일입니다."],
    "city.budget": ["예산 현황", "지급·결제·정산 숫자로 사업 상태를 판단합니다."],
    "city.issuers": ["발급기관 신뢰 목록", "증명을 발급하는 기관을 신뢰 목록에서 정지하거나 재개합니다."],
    "audit.exceptions": ["확인할 일", "체인 기록과 기관 기록이 맞지 않는 지급·재연결을 찾습니다."],
    "audit.grants": ["지급 건 추적", "지급·재연결 한 건마다 근거 증명과 지원 신청 기록을 따라갑니다."],
    "audit.actions": ["관리 조치 기록", "누가 언제 무엇을 했는지 봅니다."],
    "audit.ledger": ["장부 대조", "지급·결제·정산·소각 합계를 컨트랙트 값과 맞춰 봅니다."],
  };
  const hashOf = (key) => "#/" + key.replace(".", "/");

  // 처리할 일 항목 → 바로가기 · 단위 · 설명. flag 는 0/1 표시(예산 소진 90% 이상).
  const TODO = {
    "issuer.requests": { href: "#/issuer/requests?only=new", unit: "건", hint: "서구청 확인을 기다리는 발급 신청" },
    "issuer.lost": { href: "#/issuer/requests?only=lost", unit: "건", hint: "본인 확인 뒤 예전 증명을 멈춰야 하는 재발급 신청" },
    "operator.review": { href: "#/operator/review?only=recommended", unit: "곳", hint: "분석이 정지 권고로 걸렀지만 아직 결정하지 않은 가맹점" },
    "operator.appeals": { href: "#/operator/review?only=waiting", unit: "건", hint: "이용을 정지하고 소명을 기다리는 사건" },
    "operator.applications": { href: "#/operator/applications?result=held", unit: "건", hint: "이전 증명이 정리되지 않아 보류된 지원 신청" },
    "operator.settlement": { href: "#/operator/settlement", unit: "곳", hint: "30일 넘게 정산되지 않은 대기액이 있는 가맹점" },
    "city.issuers": { href: "#/city/issuers", unit: "곳", hint: "신뢰 목록에서 정지된 발급기관" },
    "city.budget": { href: "#/city/budget", flag: ["90% 이상", "90% 미만"], hint: "지급 합계가 예산의 90%를 넘으면 표시합니다" },
    "city.aged": { href: "#/city/budget", unit: "곳", hint: "30일 넘게 정산되지 않은 대기액이 있는 가맹점" },
    "audit.exceptions": { href: "#/audit/exceptions", unit: "건", hint: "체인 기록과 기관 기록이 맞지 않는 지급·재연결" },
  };
  // 메뉴 옆 숫자로 보일 처리할 일(키가 메뉴와 같으면 그대로). 소명 접수 대기(operator.appeals)는 가맹점이 소명을 내기를
  // 기다리는 상태라 지금 iM뱅크가 할 일이 아니다 — [부정 의심 검토] 숫자에 더하지 않고 처리할 일 칸에만 둔다
  const TODO_MENU = { "issuer.lost": "issuer.requests", "city.aged": "city.budget" };
  const MENU_SKIP = new Set(["operator.appeals"]);
  // 처리할 일이 모두 0 일 때 첫 화면에 둘 바로가기
  const IDLE_LINKS = {
    issuer: [["#/issuer/ledger", "발급 대장 보기"], ["#/issuer/requests", "처리한 신청 보기"]],
    operator: [["#/operator/review", "부정 의심 검토"], ["#/operator/applications", "지원 신청 결과 보기"]],
    city: [["#/city/budget", "예산 현황 보기"], ["#/city/issuers", "발급기관 신뢰 목록 보기"]],
    auditor: [["#/audit/grants", "지급 건 추적"], ["#/audit/ledger", "장부 대조"]],
  };

  // 화면 문구(서버 message 보다 먼저 쓴다 — 설계 2.2–2.4 의 실패 경우 문구)
  const MESSAGES = {
    NOT_ELIGIBLE: "판정 결과가 '대상 아님'이라 발급할 수 없습니다.",
    REQUEST_CLOSED: "이미 처리된 신청입니다.",
    HOLDER_KEY_IN_USE: "이 지갑 키는 다른 가구의 유효 증명에 쓰이고 있어 발급할 수 없습니다.",
    IssuerInactive: "대구시가 서구청을 신뢰 목록에서 정지해 처리할 수 없습니다.",
    AlreadyRevoked: "이미 폐기된 증명입니다.",
    NOTE_REQUIRED: "사유를 5자 이상 적어 주세요.",
    CHECK_REQUIRED: "확인한 항목을 하나 이상 골라 주세요.",
    REVIEW_RECORDS_FIRST: "결제 기록을 먼저 확인해 주세요.",
    REAL_MERCHANT_PROTECTED: "실존 가맹점은 테스트넷에서 정지할 수 없습니다(공개 기록에 의심 표시가 남습니다).",
    SETTLE_HELD: "정지된 가맹점은 정산을 보류합니다. 검토를 마치고 정지를 해제한 뒤 정산하세요.",
    AMOUNT_CHANGED: "그사이 결제가 더 들어와 금액이 바뀌었습니다. 새 금액을 확인해 주세요.",
    NothingToSettle: "정산할 금액이 없습니다.",
    ProgramNotEnded: "사업 기간이 아직 끝나지 않아 소각할 수 없습니다.",
    BAD_LOGIN: "역할 또는 비밀번호가 맞지 않습니다.",
    NETWORK: "서버에 닿지 못했습니다. 서버가 켜져 있는지 확인하고 다시 해 주세요.",
  };
  const msg = (e, fallback) => U.messageFor(e, MESSAGES, null, fallback);

  // ── 표시 형식 ─────────────────────────────────────────────

  const when = (t) => (t ? U.dateTime(t) : DASH);
  const day = (t) => (t ? U.dateYear(t) : DASH);   // 다른 해의 날짜(사업 종료일 등)는 연도를 붙인다
  const pct = (r, d = 1) => `${(Number(r || 0) * 100).toFixed(d)}%`;
  const hex = (x, a = 6, b = 4) => (x ? U.short(String(x), a, b) : DASH);
  const chip = (text, kind) => h("span", { class: "chip" + (kind ? " " + kind : "") }, text);

  /** 지갑 확인 번호: 보유자 키 지문 16진 앞 8자리를 4자리씩("3F9A 1C2E") — 시민 앱 "내 증명"과 같은 규칙(6.1). */
  function checkNo(thumb) {
    const t = String(thumb || "").replace(/^0x/i, "").slice(0, 8).toUpperCase();
    return t.length === 8 ? `${t.slice(0, 4)} ${t.slice(4)}` : DASH;
  }

  /** "round:1798602510" → "12월 30일 종료 회차" (가명 번호의 기간은 사업 회차 — 결정 기록 D4) */
  function periodText(p) {
    const m = /^round:(\d+)$/.exec(String(p || ""));
    return m ? `${U.date(Number(m[1]))} 종료 회차` : p || DASH;
  }

  function sourceChip(src) {
    if (src === "app") return chip("시민 앱", "info");
    if (src === "demo") return chip("통합 시연 화면", "warn");
    if (src === "unrecorded") return chip("기관 기록 없음", "fail");
    return chip(src || DASH);
  }

  /** 처리 기록: "처리 기록 0xab12…(블록 320)". 테스트넷이면 탐색기 링크. tx 는 {hash, block, explorer} 또는 해시 문자열. */
  function txNode(tx) {
    if (!tx) return null;
    const hash = typeof tx === "string" ? tx : tx.hash;
    if (!hash) return null;
    const block = typeof tx === "object" && tx.block !== undefined && tx.block !== null ? `(블록 ${tx.block})` : "";
    const text = `처리 기록 ${hash.slice(0, 6)}…${block}`;
    const link = typeof tx === "object" ? tx.explorer : null;
    return link
      ? h("a", { href: link, target: "_blank", rel: "noopener noreferrer", class: "tx", title: hash }, text)
      : h("span", { class: "tx mono", title: hash }, text);
  }

  function bool(ok, yes, no) {
    if (ok === null || ok === undefined) return h("span", { class: "muted" }, DASH);
    return ok ? h("span", { class: "mark ok" }, "✓ ", yes || "맞음") : h("span", { class: "mark fail" }, "✕ ", no || "다름");
  }

  // ── 상태 ─────────────────────────────────────────────────

  const S = {
    me: null,            // GET /api/admin/me
    result: null,        // 결과 줄 {path, parts[], tx, fail}
    notice: null,        // 로그인 화면 위 안내(세션 만료 등)
    poll: null,
    onTick: null,        // 지금 화면의 새로 고침(폴링마다)
    sel: {},             // 화면 키 → 고른 행
    idCheck: {},         // 신청 번호 → {checked, method, detail} (다시 그려도 남게)
    viewed: new Set(),   // 이 로그인에서 결제 기록 탭을 연 가맹점 — 정지 버튼의 전제(D19)
    checked: {},         // 가맹점 → Set(확인한 항목)
    tab: {},             // 가맹점 → 열린 탭
    lastSettle: null,    // 마지막 일괄 정산 결과(같은 화면에서만)
    program: null,       // 사업 정보 캐시(local 여부)
    locks: {},           // 역할 → 로그인 잠금이 풀리는 시각(ms)
  };
  let R = null;
  const main = () => document.getElementById("main");

  function firstHash() {
    return S.me && S.me.menus && S.me.menus.length ? hashOf(S.me.menus[0]) : "#/login";
  }

  function announce(text) {
    const live = document.getElementById("live");
    if (!live) return;
    live.textContent = "";
    setTimeout(() => { live.textContent = text; }, 30);
  }

  // ── 공통 틀 ───────────────────────────────────────────────

  function renderChrome(path) {
    const top = document.getElementById("topbar");
    const nav = document.getElementById("sidenav");
    document.body.classList.toggle("signed-in", !!S.me);
    document.body.classList.remove("nav-open");
    if (!S.me) {
      top.hidden = true;
      nav.hidden = true;
      fill(top);
      fill(nav);
      return;
    }
    const me = S.me;
    const toggle = h("button", { type: "button", class: "btn ghost nav-toggle", "aria-controls": "sidenav", "aria-expanded": "false" }, "메뉴");
    toggle.addEventListener("click", () => {
      const open = !document.body.classList.contains("nav-open");
      document.body.classList.toggle("nav-open", open);
      toggle.setAttribute("aria-expanded", String(open));
    });
    const logout = h("button", { type: "button", class: "btn ghost on-dark", testid: "logout" }, "로그아웃");
    logout.addEventListener("click", () => busy(logout, doLogout));
    fill(top,
      toggle,
      h("a", { class: "brand", href: firstHash() }, h("span", { class: "brand-mark", "aria-hidden": "true" }), h("span", { class: "brand-text" }, "대구 증명지갑 ", h("span", { class: "brand-sub" }, "관리자 콘솔"))),
      h("span", { class: "role-badge", testid: "role-badge" }, me.role_label),
      h("span", { class: "staff", testid: "staff-name" }, h("span", { class: "sr-only" }, "담당자 "), me.staff_name),
      me.dev_password ? h("span", { class: "dev-warn", role: "note", title: "공개 시연 전에 .env 의 ADMIN_PASSWORD_* 를 바꾸세요." }, "개발용 비밀번호 사용 중") : null,
      h("span", { class: "grow" }),
      logout);
    top.hidden = false;

    const counts = menuCounts();
    fill(nav, h("ul", { class: "nav-list" }, me.menus.filter((k) => MENU[k]).map((k) => {
      const href = hashOf(k);
      const n = counts[k] || 0;
      const a = h("a", { href, testid: `nav-${k}`, "aria-current": path === href ? "page" : null },
        h("span", { class: "nav-label" }, MENU[k][0]),
        h("span", { class: "nav-count", dataset: { menu: k }, hidden: !n, "aria-label": `처리할 일 ${n}` }, String(n)));
      a.addEventListener("click", () => document.body.classList.remove("nav-open"));
      return h("li", null, a);
    })),
    h("p", { class: "nav-foot small" }, "역할을 바꾸려면 로그아웃한 뒤 다시 로그인합니다."));
    nav.hidden = false;
  }

  function menuCounts() {
    const out = {};
    for (const t of (S.me && S.me.todo) || []) {
      if (MENU_SKIP.has(t.key)) continue;
      const k = TODO_MENU[t.key] || t.key;
      out[k] = (out[k] || 0) + (Number(t.count) || 0);
    }
    return out;
  }

  /** 폴링으로 받은 todo 를 메뉴 숫자와 처리할 일 칸에 반영한다(화면을 다시 그리지 않는다). */
  function updateTodoCounts() {
    const counts = menuCounts();
    document.querySelectorAll(".nav-count[data-menu]").forEach((el) => {
      const n = counts[el.dataset.menu] || 0;
      el.textContent = String(n);
      el.hidden = !n;
      el.setAttribute("aria-label", `처리할 일 ${n}`);
    });
    for (const t of S.me.todo || []) {
      document.querySelectorAll(`[data-todo-count="${t.key}"]`).forEach((el) => { el.textContent = todoValue(t); });
    }
    document.querySelectorAll("[data-todo-total]").forEach((el) => { el.textContent = todoTotal(S.me.todo); });
  }

  function todoValue(t) {
    const d = TODO[t.key] || {};
    if (d.flag) return t.count ? d.flag[0] : d.flag[1];
    return `${num(t.count)}${d.unit || "건"}`;
  }
  const todoTotal = (todo) => `${num((todo || []).reduce((s, t) => s + (Number(t.count) || 0), 0))}건`;

  /** 화면 머리 + 결과 줄 + 본문 칸. 결과 줄은 같은 화면 안에서만 남는다(다른 메뉴로 옮기면 지운다). */
  function screen(ctx, key, actions) {
    if (S.result && S.result.path !== ctx.path) S.result = null;
    if (S.lastSettle && S.lastSettle.path !== ctx.path) S.lastSettle = null;
    const [title, lead] = MENU[key] || [key, ""];
    document.title = `${title} · 관리자 콘솔 · 대구 증명지갑`;
    const body = h("div", { class: "screen-body stack loose" });
    fill(main(),
      h("header", { class: "screen-head" },
        h("div", { class: "grow" }, h("h1", { id: "screen-title" }, title), lead ? h("p", { class: "lead" }, lead) : null),
        actions && actions.length ? h("div", { class: "row head-actions" }, actions) : null),
      resultLine(),
      body);
    return body;
  }

  function resultLine() {
    const r = S.result;
    if (!r) return null;
    const parts = (r.parts || []).filter(Boolean);
    const nodes = [];
    parts.forEach((p, i) => {
      if (i) nodes.push(h("span", { class: "sep", "aria-hidden": "true" }, " · "));
      nodes.push(h("span", null, p));
    });
    const tx = txNode(r.tx);
    if (tx) nodes.push(h("span", { class: "sep", "aria-hidden": "true" }, " · "), tx);
    return h("div", { class: "result-line " + (r.fail ? "fail" : "ok"), testid: "result-line", role: r.fail ? "alert" : "status" }, nodes);
  }

  function setResult(ctx, parts, tx) {
    S.result = { path: ctx.path, parts, tx: tx || null, fail: false };
    announce(parts.filter(Boolean).join(" · "));
  }

  function setFailure(ctx, e) {
    S.result = { path: ctx.path, parts: [msg(e)], tx: null, fail: true };
  }

  function refreshButton() {
    const b = h("button", { type: "button", class: "btn ghost", testid: "refresh" }, "새로 고침");
    b.addEventListener("click", () => busy(b, () => R.refresh()));
    return b;
  }

  const loading = (text) => h("p", { class: "loading muted" }, h("span", { class: "spinner", "aria-hidden": "true" }), " ", text || "불러오는 중…");

  function errorBox(e) {
    const again = h("button", { type: "button", class: "btn ghost" }, "다시 시도");
    again.addEventListener("click", () => R.refresh());
    return h("div", { class: "banner danger", role: "alert" }, h("strong", null, "불러오지 못했습니다"), h("p", null, msg(e)), h("p", { class: "mt8" }, again));
  }

  function empty(text) {
    return h("p", { class: "empty muted" }, text);
  }

  /** 표 하나. cols = [{label, cls}], rows = <tr>[] */
  function table(cols, rows, opts) {
    const o = opts || {};
    return h("div", { class: "table-wrap" + (o.scroll ? " scroll" : "") },
      h("table", { class: "table" + (o.dense ? " dense" : "") },
        o.caption ? h("caption", { class: "sr-only" }, o.caption) : null,
        h("thead", null, h("tr", null, cols.map((c) => h("th", { scope: "col", class: c.cls || null }, c.label)))),
        h("tbody", null, rows)));
  }

  /** 고를 수 있는 행: 누르거나 Enter·Space 로 상세를 연다. */
  function selRow(testid, selected, onSelect, cells, label) {
    const tr = h("tr", { testid, class: "selectable", tabindex: "0", "aria-selected": String(!!selected), "aria-label": label || null }, cells);
    tr.addEventListener("click", (e) => {
      if (e.target.closest("a, button, input, select, label")) return;
      onSelect();
    });
    tr.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && e.target === tr) {
        e.preventDefault();
        onSelect();
      }
    });
    return tr;
  }

  function markSelected(container, testid) {
    container.querySelectorAll("[aria-selected]").forEach((el) => {
      el.setAttribute("aria-selected", String(el.getAttribute("data-testid") === testid));
    });
  }

  function split(list, detail) {
    return h("div", { class: "split" },
      h("section", { class: "split-list stack", "aria-label": "목록" }, list),
      h("aside", { class: "split-detail", "aria-label": "자세히", id: "detail" }, detail));
  }

  /** 고른 상세가 보이게 한다. 좁은 화면(목록 아래 상세)에서는 늘 내려가고, 넓은 화면에서는 상세 머리가 화면 밖일 때만 옮긴다.
   *  조치 단추 줄은 화면 아래에 붙어 있어(style.css .actions) 상세가 길어도 바로 누를 수 있다. */
  function revealDetail(el) {
    if (!el) return;
    const top = el.getBoundingClientRect().top;
    const bar = (document.getElementById("topbar") || {}).offsetHeight || 0;
    if (window.matchMedia(WIDE).matches && top >= bar && top < window.innerHeight * 0.6) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: Math.max(0, window.scrollY + top - bar - 12), behavior: reduce ? "auto" : "smooth" });
  }

  /** 거르기 단추 묶음: [{label, href, current}] */
  function seg(items, label) {
    return h("nav", { class: "seg", "aria-label": label || "거르기" },
      items.map((it) => h("a", { href: it.href, class: "seg-item", "aria-current": it.current ? "true" : null, testid: it.testid || null }, it.label)));
  }

  function dl(pairs) {
    return h("dl", { class: "kv" }, pairs.filter(Boolean).map(([k, v]) => h("div", { class: "kv-row" }, h("dt", null, k), h("dd", null, v === null || v === undefined || v === "" ? DASH : v))));
  }

  function section(title, ...children) {
    return h("section", { class: "detail-section" }, h("h3", null, title), children);
  }

  /** 처리할 일 칸. big=true 면 카드(operator·city 첫 화면), 아니면 한 줄 띠. */
  const idleTodo = (todo) => {
    const items = (todo || []).filter((t) => TODO[t.key]);
    return items.length > 0 && items.every((t) => !(Number(t.count) > 0));
  };

  function todoPanel(todo, big) {
    const items = (todo || []).filter((t) => TODO[t.key]);
    const head = h("h2", { class: "todo-title" }, "처리할 일 ", h("span", { dataset: { todoTotal: "1" } }, todoTotal(items)));
    if (big) {
      const idle = idleTodo(items);
      const links = (IDLE_LINKS[S.me && S.me.role] || []).map(([href, label], i) =>
        h("a", { href, class: i ? "btn ghost" : "btn primary", testid: `idle-link-${i}` }, label));
      return h("section", { class: "todo-cards-wrap", "aria-labelledby": "todo-h" },
        h("h2", { class: "sr-only", id: "todo-h" }, "처리할 일"),
        idle ? h("div", { class: "todo-idle stack tight", testid: "todo-idle" },
          h("p", { class: "strong" }, "지금 처리할 일이 없습니다."),
          links.length ? h("div", { class: "row" }, links) : null) : null,
        h("div", { class: "todo-cards" }, items.map((t) => {
          const d = TODO[t.key];
          const hot = Number(t.count) > 0;
          return h("a", { href: d.href, class: "todo-card" + (hot ? " hot" : ""), testid: `todo-${t.key}` },
            h("span", { class: "todo-count", dataset: { todoCount: t.key } }, todoValue(t)),
            h("span", { class: "todo-label" }, t.label),
            h("span", { class: "todo-hint" }, d.hint),
            h("span", { class: "todo-go", "aria-hidden": "true" }, "열기 →"));
        })));
    }
    return h("section", { class: "todo-strip" },
      head,
      h("ul", { class: "todo-chips" }, items.map((t) => {
        const d = TODO[t.key];
        return h("li", null, h("a", { href: d.href, class: "todo-chip" + (Number(t.count) > 0 ? " hot" : ""), testid: `todo-${t.key}`, title: d.hint },
          h("span", null, t.label), h("strong", { dataset: { todoCount: t.key } }, todoValue(t))));
      })));
  }

  // ── 조치 공통 ─────────────────────────────────────────────

  /**
   * 확인창 → 서버 호출 → 결과 줄 → 화면 다시 그리기. 모든 상태 변경이 이 길을 지난다.
   * ask: confirmDialog 옵션(또는 그것을 돌려주는 async 함수 — 입력을 다시 묻는 경우), run(answer) → 응답, describe(out, answer) → {parts, tx}
   */
  async function act(ctx, button, ask, run, describe) {
    const answer = typeof ask === "function" ? await ask() : await U.confirmDialog(ask);
    if (!answer) return;
    let ok = false;
    await busy(button, async () => {
      try {
        const out = await run(answer);
        const d = describe(out, answer) || {};
        setResult(ctx, d.parts || ["처리했습니다"], d.tx);
        ok = true;
      } catch (e) {
        if (e && e.status === 401) return;   // 로그인 화면으로 옮겼다
        setFailure(ctx, e);
      }
    });
    if (!ctx.alive()) return;
    if (ok) {
      // 처리할 일 숫자(메뉴 옆 숫자·첫 화면 칸)를 다음 폴링까지 기다리지 않고 바로 맞춘다
      try { S.me = await api.get("/api/admin/me"); } catch (_) { /* 401 은 onApiError 가 처리한다 */ }
      if (!S.me || !ctx.alive()) return;
    }
    await R.refresh();
    if (ok) window.scrollTo(0, 0);
    const line = $("[data-testid='result-line']");
    if (line && !ok) line.scrollIntoView({ block: "nearest" });
  }

  /** 확인창 본문의 예시 단추: 누르면 대상자 사유 칸을 채운다(확인창이 칸을 다시 검사하도록 input 이벤트를 보낸다). */
  function presets(list, testid) {
    return h("div", { class: "presets" }, h("span", { class: "small muted" }, "예시: "), list.map((text) => {
      const b = h("button", { type: "button", class: "btn ghost small preset" }, text);
      b.addEventListener("click", () => {
        const input = b.closest("dialog") && b.closest("dialog").querySelector(`[data-testid="${testid || "public-reason-input"}"]`);
        if (!input) return;
        input.value = text;
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.focus();
      });
      return b;
    }));
  }

  const PUBLIC_HELP = "대상자 화면에 그대로 보입니다.";
  const MEMO_HELP = "기관 안에서만 봅니다. 대상자에게 보이지 않습니다.";

  /** 공개 시연 서버(여러 방문자가 한 세계를 씀)에서 모두에게 영향을 주는 조치의 확인창 덧붙임 — 아니면 null.
   *  what: 무엇이 멈추는지, undo(status): 언제 저절로 돌아가는지. 서버도 confirm_public 이 없으면 422 로 거절한다. */
  function publicGuard(what, undo) {
    if (!S.me || !S.me.public_demo) return null;
    const st = S.me.public_demo_status || {};
    const back = undo ? undo(st) : "";
    return {
      body: [h("p", { class: "banner warn", testid: "public-warning" }, `공개 시연 서버입니다 — ${what}`),
        back ? h("p", { class: "muted small" }, back) : null],
      checks: [{ name: "public", label: "모든 방문자의 시연에 영향을 주는 것을 압니다", required: true, testid: "confirm-public" }],
    };
  }
  const resetLater = (st) => (st.end_reset_minutes
    ? `${num(st.end_reset_minutes)}분 뒤 시연 세계가 자동으로 처음 상태로 돌아갑니다(대구시 담당자는 바로 초기화할 수 있습니다).`
    : "대구시 담당자가 [시연 초기화]를 누르거나 다음 자동 초기화 때까지 이 상태가 이어집니다.");
  const restoreLater = (what) => (st) => (st.restore_minutes ? `${num(st.restore_minutes)}분 뒤 자동으로 ${what}.` : "");

  async function programInfo(force) {
    if (!S.program || force) S.program = await api.get("/api/admin/operator/program");
    return S.program;
  }

  // ── 로그인 ───────────────────────────────────────────────

  async function viewLogin(params, ctx) {
    if (S.me) { R.go(firstHash(), { replace: true }); return; }
    stopPoll();
    renderChrome(ctx.path);
    document.title = "기관 담당자 로그인 · 대구 증명지갑";
    let role = ROLE_ORDER.includes(U.pref("admin-role")) ? U.pref("admin-role") : "issuer";
    const cards = ROLE_ORDER.map((r) => {
      const d = ROLES[r];
      const b = h("button", { type: "button", class: "role-card", testid: `login-role-${r}`, "aria-pressed": String(r === role) },
        h("span", { class: "role-org" }, d.org),
        h("strong", { class: "role-title" }, d.title),
        h("span", { class: "role-work" }, d.work));
      b.addEventListener("click", () => pick(r));
      return b;
    });
    const staff = h("input", { id: "login-staff", type: "text", testid: "login-staff", autocomplete: "name", maxlength: 20, required: true, placeholder: "예: 서구청 김담당" });
    const password = h("input", { id: "login-password", type: "password", testid: "login-password", autocomplete: "current-password", maxlength: 200, required: true });
    const error = h("p", { class: "login-error", testid: "login-error", role: "alert", hidden: true });
    const submit = h("button", { type: "submit", class: "btn primary big wide", testid: "login-submit" }, "로그인");
    const form = h("form", { class: "login-form stack loose", novalidate: true },
      h("fieldset", { class: "roles" }, h("legend", null, "역할"), h("div", { class: "role-grid" }, cards)),
      h("div", { class: "field" }, h("label", { for: "login-staff" }, "담당자 이름"), staff,
        h("p", { class: "help" }, "2–20자. 처리 기록에 이 이름이 그대로 남습니다.")),
      h("div", { class: "field" }, h("label", { for: "login-password" }, "비밀번호"), password),
      error, submit);

    function pick(r) {
      role = r;
      cards.forEach((c, i) => c.setAttribute("aria-pressed", String(ROLE_ORDER[i] === r)));
      U.pref("admin-role", r);
      showLock();
    }
    function showError(text) {
      error.textContent = text || "";
      error.hidden = !text;
    }
    let lockTimer = null;
    function showLock() {
      clearInterval(lockTimer);
      const until = S.locks[role] || 0;
      const left = Math.ceil((until - Date.now()) / 1000);
      if (left <= 0) { submit.disabled = false; if (error.dataset.lock) { showError(""); delete error.dataset.lock; } return; }
      submit.disabled = true;
      error.dataset.lock = "1";
      const tick = () => {
        const s = Math.ceil(((S.locks[role] || 0) - Date.now()) / 1000);
        if (s <= 0 || !ctx.alive()) { clearInterval(lockTimer); submit.disabled = false; showError(""); delete error.dataset.lock; return; }
        showError(`여러 번 틀려 잠시 로그인할 수 없습니다. ${s}초 뒤 다시 해 주세요.`);
      };
      tick();
      lockTimer = setInterval(tick, 1000);
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = staff.value.trim().replace(/\s+/g, " ");
      if (name.length < 2 || name.length > 20) { showError("담당자 이름을 2–20자로 적어 주세요."); staff.setAttribute("aria-invalid", "true"); staff.focus(); return; }
      staff.removeAttribute("aria-invalid");
      if (!password.value) { showError("비밀번호를 입력해 주세요."); password.focus(); return; }
      let failure = null;
      await busy(submit, async () => {
        try {
          await api.post("/api/admin/session", { role, password: password.value, staff_name: name });
          S.me = await api.get("/api/admin/me");
          S.notice = null;
          S.result = null;
          S.viewed = new Set();
          S.checked = {};
          S.program = null;
          password.value = "";
          startPoll();
          R.go(firstHash());
        } catch (err) {
          failure = err;
        }
      });
      if (!failure || !ctx.alive()) return;
      // 잠금 표시는 busy() 가 단추를 되살린 뒤에 건다
      password.value = "";
      if (failure.code === "LOGIN_LOCKED") {
        S.locks[role] = Date.now() + Math.max(1, failure.retryAfter || 60) * 1000;
        showLock();
      } else {
        showError(msg(failure));
      }
      password.focus();
    });

    fill(main(), h("div", { class: "login" },
      h("div", { class: "login-head" },
        h("p", { class: "eyebrow" }, "대구 증명지갑 · 관리자 콘솔"),
        h("h1", null, "기관 담당자 로그인"),
        h("p", { class: "lead" }, "역할을 고르고 담당자 이름과 비밀번호를 입력하세요. 역할마다 자기 업무 메뉴만 보입니다.")),
      S.notice ? h("p", { class: "banner warn", role: "status", testid: "login-notice" }, S.notice) : null,
      form,
      h("p", { class: "login-foot small" }, h("a", { href: "/" }, "← 처음 화면"))));
    showLock();
    (S.notice ? staff : cards[ROLE_ORDER.indexOf(role)]).focus();
  }

  async function doLogout() {
    try { await api.del("/api/admin/session"); } catch (_) { /* 이미 끝난 세션 */ }
    S.me = null;
    S.result = null;
    S.notice = "로그아웃했습니다.";
    stopPoll();
    R.go("#/login");
  }

  // ── 폴링 · 권한 ───────────────────────────────────────────

  function startPoll() {
    stopPoll();
    S.poll = U.poll(async () => {
      if (!S.me) return;
      const me = await api.get("/api/admin/me");
      if (!S.me) return;
      S.me = me;
      updateTodoCounts();
      if (S.onTick) await S.onTick();
    }, POLL_MS, { immediate: false, onError: () => { /* 401 은 onApiError 가 로그인 화면으로 보낸다 */ } });
  }

  function stopPoll() {
    if (S.poll) S.poll.stop();
    S.poll = null;
  }

  /** 역할 화면 감싸기: 로그인 확인 → 틀 그리기 → 내 메뉴인지 확인 → 화면. */
  function need(fn) {
    return async (params, ctx) => {
      S.onTick = null;
      if (!S.me) { R.go("#/login", { replace: true }); return; }
      renderChrome(ctx.path);
      const key = ctx.path.slice(2).replace("/", ".");
      if (!S.me.menus.includes(key)) { viewForbidden(key, ctx); return; }
      await fn(params, ctx, key);
    };
  }

  function viewForbidden(key) {
    const role = PREFIX_ROLE[key.split(".")[0]];
    const needLabel = role ? ROLES[role].short : "다른 역할의";
    document.title = "권한 없음 · 관리자 콘솔";
    fill(main(), h("div", { class: "stack loose narrow" },
      h("h1", null, "이 화면을 열 권한이 없습니다"),
      h("p", { class: "banner warn", role: "alert", testid: "forbidden" },
        `이 기능은 ${needLabel} 권한이 필요합니다. 지금 로그인한 역할은 ${S.me.role_label} 입니다.`),
      h("p", null, "역할을 바꾸려면 로그아웃한 뒤 다시 로그인합니다."),
      h("p", null, h("a", { class: "btn", href: firstHash() }, "내 첫 화면으로"))));
  }

  // ════════════════════════════════════════════════════════
  // 서구청 (issuer)
  // ════════════════════════════════════════════════════════

  const REASON_LABEL = { phone_lost: "폰 분실", phone_changed: "기기 변경", browser_reset: "브라우저 초기화", expired: "유효기간 만료", key_rotated: "키 교체" };
  const REQ_STATUS = { pending: ["확인 대기", "info"], approved: ["발급함", "ok"], delivered: ["발급함 · 받아 감", "ok"], rejected: ["반려", "fail"] };
  const CATEGORY_LABEL = { eligibility: "자격 사유", technical: "기술적 사유" };

  function kindLabel(r) {
    if (r.kind === "new") return "신규";
    if (r.report_lost) return "재발급 · 분실 신고";
    return "재발급 · " + (REASON_LABEL[r.reason] || "기타");
  }

  function assessText(a) {
    if (!a) return DASH;
    if (a.eligible) return `대상 · 아동 ${a.children}명`;
    return "대상 아님" + (a.reasons && a.reasons.length ? ` — ${a.reasons.join(", ")}` : "");
  }

  async function viewIssuerRequests(params, ctx, key) {
    const status = ctx.query.status === "done" ? "done" : "pending";
    const only = status === "pending" && (ctx.query.only === "lost" || ctx.query.only === "new") ? ctx.query.only : null;
    const body = screen(ctx, key, [refreshButton()]);
    const listBox = h("div", { class: "stack" });
    const detailBox = h("div", { class: "detail-card" }, empty("목록에서 신청을 고르면 여기에 가구 정보와 판정이 보입니다."));
    const filters = h("div");
    body.append(todoPanel(S.me.todo), filters, split(listBox, detailBox));

    let sig = null;
    function signature(data) { return JSON.stringify(data.items.map((r) => [r.request_id, r.status])) + JSON.stringify(data.counts); }

    function renderList(data) {
      let items = data.items;
      if (only === "lost") items = items.filter((r) => r.report_lost);
      if (only === "new") items = items.filter((r) => !r.report_lost);
      const c = data.counts || {};
      fill(filters, h("div", { class: "row filters" },
        seg([
          { label: `확인 대기 ${num(c.pending)}`, href: "#/issuer/requests", current: status === "pending" && !only },
          { label: "발급 신청만", href: "#/issuer/requests?only=new", current: only === "new" },
          { label: "분실 신고만", href: "#/issuer/requests?only=lost", current: only === "lost" },
          { label: `처리함 ${num((c.approved || 0) + (c.rejected || 0))}`, href: "#/issuer/requests?status=done", current: status === "done" },
        ], "신청 거르기")));
      const selected = S.sel[key];
      const rows = items.map((r) => selRow(`row-${r.request_id}`, r.request_id === selected, () => select(r.request_id), [
        h("td", { class: "nowrap" }, when(r.created_at), h("div", { class: "small muted mono" }, r.request_id)),
        h("td", null, h("div", { class: "strong" }, r.resident.name), chip("모의 본인확인", "warn")),
        h("td", { class: "nowrap" }, kindLabel(r)),
        h("td", null, chip(assessText(r.assessment), r.assessment.eligible ? "ok wrap" : "fail wrap")),
        h("td", null, h("div", { class: "row tight" },
          r.flags.revocation_history ? chip("폐기 이력 있음", "warn") : null,
          r.flags.holder_key_in_use ? chip("지갑 키가 다른 가구에 사용 중", "fail") : null,
          status === "done" ? chip(...(REQ_STATUS[r.status] || [r.status])) : null,
          !r.flags.revocation_history && !r.flags.holder_key_in_use && status !== "done" ? h("span", { class: "muted" }, DASH) : null)),
      ], `${r.resident.name} ${kindLabel(r)} 신청`));
      fill(listBox, rows.length
        ? table([{ label: "신청 시각" }, { label: "신청인" }, { label: "종류" }, { label: "모의 판정" }, { label: status === "done" ? "처리" : "주의" }], rows, { caption: "발급 신청" })
        : empty(status === "done" ? "처리한 신청이 없습니다." : "확인을 기다리는 신청이 없습니다. 시민 앱에서 신청하면 여기에 바로 보입니다."));
    }

    function select(id) {
      S.sel[key] = id;
      markSelected(listBox, `row-${id}`);
      loadDetail(id);
      revealDetail(detailBox);
    }

    async function loadDetail(id) {
      fill(detailBox, loading());
      let d;
      try {
        d = await api.get(url("/api/admin/issuer/requests", id));
      } catch (e) {
        if (e.status === 401 || !ctx.alive()) return;
        fill(detailBox, e.status === 404 ? empty("신청을 찾을 수 없습니다. 서버를 다시 켜면 신청 기록이 사라집니다.") : errorBox(e));
        return;
      }
      if (!ctx.alive() || S.sel[key] !== id) return;
      fill(detailBox, requestDetail(d, ctx));
    }

    let data;
    try {
      data = await api.get(url("/api/admin/issuer/requests", { status }));
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(listBox, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    sig = signature(data);
    renderList(data);
    if (S.sel[key]) loadDetail(S.sel[key]);

    // 시민이 새로 신청하면 목록에 바로 보이게 한다(상세는 건드리지 않는다)
    S.onTick = async () => {
      const fresh = await api.get(url("/api/admin/issuer/requests", { status }));
      if (!ctx.alive()) return;
      const s = signature(fresh);
      if (s !== sig) { sig = s; renderList(fresh); }
    };
  }

  function requestDetail(d, ctx) {
    const r = d.request;
    const a = r.assessment || {};
    const pending = r.status === "pending";
    const re = d.reissue;
    const linked = d.linked_previous;
    const needId = !!(re && re.keys_differ) && !r.identity_check;
    // 이 가구에 이전 증명이 없는 재발급 — 공개 시연 서버에서 카드를 다시 골라 새 가구 번호를 받은 신청(옮길 지원금 없음, 멈출 증명 없음)
    const noPrevious = !!(re && re.has_previous === false);
    // 이전 증명이 없으면 멈출 것이 없다 — 분실 신고 단추와 그 본인 확인 칸을 아예 띄우지 않는다(효과 없는 확인을 시키지 않게)
    const canStop = pending && r.kind === "reissue" && r.report_lost && !r.previous_stopped && !noPrevious;
    const idState = S.idCheck[r.request_id] || (S.idCheck[r.request_id] = { checked: false, method: "전화", detail: "" });

    // 본인 확인(지갑 키가 바뀌는 재발급 · 분실 신고 접수에 필요 — D5)
    let idBlock = null;
    let idBox = null;
    let idMethod = null;
    let idDetail = null;
    if (r.identity_check) {
      const c = r.identity_check;
      idBlock = h("p", { class: "banner ok" }, `본인 확인을 마쳤습니다 · ${c.method}${c.detail ? " · " + c.detail : ""} · ${c.staff || ""} ${c.at ? U.clock(c.at) : ""}`);
    } else if (pending && (needId || canStop)) {
      idBox = h("input", { type: "checkbox", id: "id-checked", testid: "identity-checked", checked: idState.checked });
      idMethod = h("select", { id: "id-method", testid: "identity-method" },
        ["전화", "방문", "기타"].map((m) => h("option", { value: m, selected: m === idState.method ? true : null }, m)));
      idMethod.value = idState.method;
      idDetail = h("input", { id: "id-detail", type: "text", maxlength: 200, value: idState.detail, placeholder: "예: 등록 연락처로 통화" });
      idBlock = h("fieldset", { class: "identity" },
        h("legend", null, "본인 확인"),
        h("p", { class: "small" }, "모의 본인확인만으로는 남의 증명을 멈추거나 지원금을 옮기지 않습니다. 전화나 방문으로 본인임을 확인한 뒤 체크하세요."),
        h("label", { class: "check", for: "id-checked" }, idBox, h("span", null, "전화·방문으로 본인임을 확인했습니다")),
        h("div", { class: "row id-row" },
          h("div", { class: "field" }, h("label", { for: "id-method" }, "확인 방법"), idMethod),
          h("div", { class: "field grow" }, h("label", { for: "id-detail" }, "확인 내용", h("span", { class: "muted small" }, " (기타면 필수)")), idDetail)));
    }
    const identityOk = () => {
      if (!idBox) return true;
      if (!idBox.checked) return false;
      return idMethod.value !== "기타" || idDetail.value.trim().length >= 2;
    };
    const identityPayload = () => (idBox && idBox.checked
      ? { method: idMethod.value, detail: idDetail.value.trim() }
      : null);

    // 조치 단추
    const approve = h("button", { type: "button", class: "btn primary", testid: "action-approve" }, "발급 승인");
    const override = a.after_revoke && !a.eligible ? h("button", { type: "button", class: "btn", testid: "action-approve-override" }, "판정과 다르게 승인…") : null;
    const reject = h("button", { type: "button", class: "btn danger", testid: "action-reject" }, "반려…");
    const stop = canStop ? h("button", { type: "button", class: "btn danger", testid: "action-stop-previous" }, "분실 신고 접수 — 예전 증명 바로 멈추기") : null;
    const why = h("p", { class: "small muted why", "aria-live": "polite" });
    // 꺼진 이유가 본인 확인이면 그 칸으로 데려가는 단추(본인 확인 칸은 판정 바로 아래에 있다)
    const goId = idBox ? h("button", { type: "button", class: "btn link small", testid: "goto-identity", hidden: true }, "본인 확인 칸으로 가기") : null;
    if (goId) {
      goId.addEventListener("click", () => {
        idBlock.scrollIntoView({ block: "center" });
        idBox.focus({ preventScroll: true });
      });
    }

    function sync() {
      const reasons = [];
      if (!a.eligible) reasons.push(a.after_revoke ? "판정이 '대상 아님 — 폐기 사유'입니다. 소명 자료를 확인했으면 [판정과 다르게 승인]을 쓰세요." : MESSAGES.NOT_ELIGIBLE);
      if (r.flags && r.flags.holder_key_in_use) reasons.push(MESSAGES.HOLDER_KEY_IN_USE);
      const idOk = identityOk();
      if (needId && !idOk) reasons.push("재발급은 본인 확인을 마친 뒤 승인할 수 있습니다 — 위의 [본인 확인]을 체크하면 켜집니다.");
      approve.disabled = !a.eligible || !!(r.flags && r.flags.holder_key_in_use) || (needId && !idOk);
      if (override) override.disabled = !!(r.flags && r.flags.holder_key_in_use) || (needId && !idOk);
      if (stop) {
        stop.disabled = !idOk;
        if (!idOk && !needId) reasons.push("분실 신고 접수는 본인 확인을 마친 뒤 할 수 있습니다 — 위의 [본인 확인]을 체크하면 켜집니다.");
      }
      why.textContent = reasons.join(" ");
      why.hidden = !reasons.length;
      if (goId) goId.hidden = idOk;
      if (idBox) Object.assign(idState, { checked: idBox.checked, method: idMethod.value, detail: idDetail.value });
    }
    if (idBox) [idBox, idMethod, idDetail].forEach((el) => { el.addEventListener("input", sync); el.addEventListener("change", sync); });

    const who = `${r.resident.name} · ${kindLabel(r)}`;
    approve.addEventListener("click", () => act(ctx, approve, {
      title: "발급을 승인할까요?",
      body: [
        h("p", null, `${who} · ${assessText(a)}`),
        linked && !linked.revoked ? h("p", null, `지원금에 연결된 이전 증명 #${linked.status_idx} 을 함께 폐기합니다.`) : null,
        re && re.move_amount > 0 ? h("p", { class: "strong" }, `남은 지원금 ${won(re.move_amount)}이 새 지갑으로 옮겨집니다.`) : null,
        h("p", { class: "muted small" }, "승인하면 시민 앱이 증명을 스스로 받아 저장합니다."),
      ],
      okLabel: "발급 승인",
    }, () => api.post(url("/api/admin/issuer/requests", r.request_id, "approve"), { identity_check: identityPayload(), override_note: null }),
    (out) => issueResult(out)));

    if (override) {
      override.addEventListener("click", () => act(ctx, override, {
        title: "판정과 다르게 승인할까요?",
        body: [
          h("p", null, `${who} · ${assessText(a)}`),
          h("p", null, "이 가구는 자격 사유로 증명이 폐기돼 모의 판정이 '대상 아님'입니다. 소명 자료를 확인한 경우에만 승인하세요."),
          h("p", { class: "muted small" }, "이 승인은 관리 조치 기록에 '판정과 다르게 승인'으로 따로 남습니다."),
        ],
        fields: [{ name: "override_note", label: "승인 사유(확인한 소명 자료)", required: true, minLength: 5, multiline: true, testid: "reason-input", help: MEMO_HELP }],
        okLabel: "판정과 다르게 승인",
      }, (ans) => api.post(url("/api/admin/issuer/requests", r.request_id, "approve"), { identity_check: identityPayload(), override_note: ans.values.override_note }),
      (out) => { const x = issueResult(out); x.parts[0] = "판정과 다르게 승인했습니다"; return x; }));
    }

    reject.addEventListener("click", () => act(ctx, reject, {
      title: "신청을 반려할까요?",
      body: [h("p", null, `${who} · ${assessText(a)}`),
        presets(["서구 주민이 아닙니다 — 사는 곳의 구청에 신청해 주세요.", "가구 소득이 지원 기준을 넘었습니다.", "서류 확인이 필요합니다 — 서구청을 방문해 주세요."])],
      fields: [
        { name: "public_reason", label: "대상자에게 보일 사유", required: true, minLength: 5, multiline: true, rows: 2, maxLength: 200, testid: "public-reason-input", help: PUBLIC_HELP },
        { name: "internal_note", label: "내부 메모(선택)", multiline: true, rows: 2, testid: "reason-input", help: MEMO_HELP },
      ],
      okLabel: "반려", danger: true,
    }, (ans) => api.post(url("/api/admin/issuer/requests", r.request_id, "reject"), { public_reason: ans.values.public_reason, internal_note: ans.values.internal_note || null }),
    (out, ans) => ({ parts: ["반려했습니다", `대상자에게 알린 사유: ${ans.values.public_reason}`] })));

    if (stop) {
      stop.addEventListener("click", () => {
        const idp = identityPayload();
        act(ctx, stop, {
          title: "예전 증명을 지금 멈출까요?",
          body: [
            h("p", { class: "strong" }, "예전 폰의 증명을 지금 멈춥니다. 되돌릴 수 없습니다. 본인 확인을 마쳤습니까?"),
            idp ? h("p", { class: "small" }, `본인 확인: ${idp.method}${idp.detail ? " · " + idp.detail : ""}`) : null,
            h("p", { class: "muted small" }, "멈춘 뒤 이 신청을 반려해도 예전 증명은 멈춘 채로 남고, 원래 주인은 시민 앱에서 날짜와 사유를 봅니다."),
          ],
          fields: [
            { name: "public_reason", label: "대상자에게 보일 사유", required: true, minLength: 5, multiline: true, rows: 2, maxLength: 200, testid: "public-reason-input", value: "분실 신고로 예전 폰의 증명을 멈췄습니다.", help: PUBLIC_HELP },
            { name: "internal_note", label: "내부 메모(선택)", multiline: true, rows: 2, testid: "reason-input", help: MEMO_HELP },
          ],
          okLabel: "예전 증명 멈추기", danger: true,
        }, (ans) => api.post(url("/api/admin/issuer/requests", r.request_id, "stop-previous"),
          { identity_check: idp, public_reason: ans.values.public_reason, internal_note: ans.values.internal_note || null }),
        (out) => ({ parts: [`예전 증명 #${out.status_idx} 을 멈췄습니다`], tx: out.tx }));
      });
    }

    // 상세 본문
    const statusChip = chip(...(REQ_STATUS[r.status] || [r.status]));
    const history = d.history || [];
    const historyTable = history.length
      ? table([{ label: "증명 번호" }, { label: "발급일" }, { label: "폐기" }, { label: "대상자에게 알린 사유" }, { label: "처리 담당자" }],
        history.map((x) => h("tr", null,
          h("td", { class: "mono" }, `#${x.status_idx}`),
          h("td", null, day(x.issued_at), x.source === "demo" ? h("div", null, sourceChip("demo")) : null),
          h("td", null, x.revoked || x.revoked_at ? [chip("폐기", "fail"), h("div", { class: "small" }, day(x.revoked_at), x.revoke_category ? " · " + CATEGORY_LABEL[x.revoke_category] : "")] : chip("유효", "ok")),
          h("td", { class: "small" }, x.public_reason || DASH),
          h("td", { class: "small" }, x.revoked_by ? `폐기 ${x.revoked_by}` : x.approved_by ? `승인 ${x.approved_by}` : DASH))), { dense: true, caption: "이 가구의 증명 이력" })
      : empty("이 가구에 발급한 증명이 없습니다(서버를 켠 뒤 기준).");

    let linkedNode = h("p", { class: "muted" }, "지원금에 연결된 이전 증명이 없습니다.");
    if (linked) {
      linkedNode = h("p", { class: "banner " + (linked.revoked ? "" : "warn") },
        `지원금에 연결된 이전 증명 #${linked.status_idx} — `,
        linked.revoked ? "폐기됨" : (pending ? "미폐기, 승인하면 함께 폐기합니다" : "미폐기"),
        linked.balance !== undefined ? ` · 남은 지원금 ${won(linked.balance)}` : "");
    }

    let reissueNode = null;
    if (re && noPrevious) {
      reissueNode = h("div", { class: "stack tight" },
        h("p", { class: "banner warn", testid: "reissue-no-previous" }, pending
          ? "이 가구에 이전 증명이 없어 옮길 지원금도, 멈출 예전 증명도 없습니다 — 공개 시연 서버에서 카드를 다시 골라 새 가구 번호를 받은 신청일 수 있습니다. "
            + "시민에게 처음 폰의 번호로 '다른 폰에서 이어 하기'를 안내하세요(승인하면 새 가구로 새로 발급됩니다)."
          : "이 가구에는 이전 증명이 없었습니다 — 옮긴 지원금이 없습니다."));
    } else if (re) {
      const prev = re.previous_holder_thumbprint;
      reissueNode = h("div", { class: "stack tight" },
        re.keys_differ
          ? h("p", { class: "banner warn" }, prev
            ? `이전 증명의 지갑 키와 새 지갑 키가 다릅니다(${checkNo(prev)} → ${checkNo(re.new_holder_thumbprint)}) — 실서비스는 본인확인이 필수입니다.`
            : `이전 지갑 키를 알 수 없습니다(서버를 다시 켜기 전 발급) — 다른 키로 보고 본인 확인을 받습니다. 새 지갑 키 ${checkNo(re.new_holder_thumbprint)}`)
          : h("p", { class: "banner" }, pending ? "지갑 키가 그대로입니다(서명키 교체 재발급) — 본인 확인 없이 승인할 수 있습니다."
            : "지갑 키가 그대로였습니다(서명키 교체 재발급)."),
        re.move_amount > 0 && pending ? h("p", { class: "strong" }, `승인하면 남은 지원금 ${won(re.move_amount)}이 새 지갑으로 옮겨집니다.`) : null);
    }

    let decided = null;
    if (!pending) {
      if (r.status === "rejected") {
        decided = h("div", { class: "banner danger" }, h("strong", null, `반려 · ${when(r.decided_at)} · ${r.decided_by || ""}`),
          h("p", null, `대상자에게 알린 사유: ${r.public_reason || DASH}`),
          r.internal_note ? h("p", { class: "small" }, `내부 메모: ${r.internal_note}`) : null);
      } else {
        decided = h("div", { class: "banner ok" }, h("strong", null, `발급함 · 증명 #${r.status_idx} · ${when(r.decided_at)} · ${r.decided_by || ""}`),
          r.override_note ? h("p", { class: "small" }, `판정과 다르게 승인한 사유: ${r.override_note}`) : null,
          r.status === "delivered" ? h("p", { class: "small" }, "시민 앱이 증명을 받아 갔습니다.") : null);
      }
    }

    const stopped = r.previous_stopped
      ? h("p", { class: "banner" }, `예전 증명 #${r.previous_stopped.status_idx} 을 멈췄습니다 · ${when(r.previous_stopped.at)} · `, txNode(r.previous_stopped.tx))
      : null;

    const out = h("div", { class: "stack", testid: "request-detail" },
      h("header", { class: "detail-head" },
        h("div", { class: "spread" }, h("h2", null, r.resident.name), statusChip),
        h("p", { class: "muted small" }, `${kindLabel(r)} · 신청 번호 ${r.request_id} · ${when(r.created_at)}`)),
      r.flags && r.flags.holder_key_in_use && pending ? h("p", { class: "banner danger", role: "note" }, "이 지갑 키는 다른 가구의 유효 증명에 쓰이고 있어 발급할 수 없습니다.") : null,
      decided,
      section("가구 정보", dl([
        ["사는 곳", r.resident.district],
        ["가구", r.resident.household],
        ["소득", r.resident.income_band],
        ["본인 확인", h("span", null, chip("모의 본인확인", "warn"), " 시연용 — 실제 본인확인은 하지 않았습니다")],
        ["지갑 확인 번호", h("span", null, h("span", { class: "mono strong" }, checkNo(r.holder_thumbprint)), h("span", { class: "small muted" }, " 시민이 전화로 문의할 때 시민 앱 '내 증명'의 번호와 대조합니다"))],
      ])),
      section("모의 판정",
        h("p", { class: "assess " + (a.eligible ? "ok" : "fail") }, `모의 판정: ${assessText(a)}`),
        h("p", { class: "small muted" }, "실서비스: 사회보장정보시스템 판정 결과")),
      // 재발급 판단(지갑 키 비교)과 본인 확인은 판정 바로 아래 — 긴 이력 뒤 첫 화면 밖에 두지 않는다
      reissueNode ? section("재발급", reissueNode) : null,
      idBlock,
      section("이 가구의 증명 이력", historyTable),
      section("지원금에 연결된 증명", linkedNode),
      stopped,
      pending ? h("div", { class: "actions" }, h("div", { class: "row" }, approve, override, reject, stop), why, goId) : null);
    if (pending) sync();
    return out;
  }

  function issueResult(out) {
    const parts = ["발급했습니다", `증명 #${out.status_idx}`];
    const rp = out.revoked_previous;
    let tx = null;
    if (rp) {
      parts.push(rp.already_revoked ? `이전 증명 #${rp.status_idx}은 이미 멈춰 있습니다` : `이전 증명 #${rp.status_idx} 폐기`);
      tx = rp.tx || null;
    }
    for (const x of out.revoked_also || []) {   // 대장에 남아 있던 같은 가구의 다른 증명도 함께 멈췄다
      parts.push(`증명 #${x.status_idx}도 함께 폐기`);
      if (!tx) tx = x.tx || null;
    }
    return { parts, tx };
  }

  // ── 발급 대장 ──────────────────────────────────────────────

  const REVOKE_OPTIONS = [
    ["eligibility", "소득 기준 초과"], ["eligibility", "전출"], ["eligibility", "기타 자격 상실"],
    ["technical", "분실 신고"], ["technical", "기기 변경"], ["technical", "기타"],
  ];

  async function viewIssuerLedger(params, ctx, key) {
    const status = ["valid", "revoked"].includes(ctx.query.status) ? ctx.query.status : "";
    const q = (ctx.query.q || "").trim();
    const unlisted = h("button", { type: "button", class: "btn ghost", testid: "action-revoke-unlisted" }, "번호로 폐기…");
    unlisted.addEventListener("click", () => act(ctx, unlisted, () => askUnlisted(), (ans) => api.post(url("/api/admin/issuer/ledger", ans.idx, "revoke"), {
      category: "technical", public_reason: ans.values.public_reason, internal_note: ans.values.internal_note || null, unlisted: true,
    }), (out) => revokeResult(out)));
    const body = screen(ctx, key, [unlisted, refreshButton()]);

    const search = h("input", { type: "search", id: "ledger-q", value: q, placeholder: "증명 번호 또는 주민 번호(R-101)", maxlength: 40 });
    const form = h("form", { class: "searchbar", role: "search" },
      h("label", { for: "ledger-q", class: "sr-only" }, "증명 번호·주민 번호로 찾기"), search,
      h("button", { type: "submit", class: "btn" }, "찾기"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      R.go(url("#/issuer/ledger", { status, q: search.value.trim() }));
    });
    const listBox = h("div", { class: "stack" }, loading());
    const filterBox = h("div", { class: "row filters" });
    body.append(h("div", { class: "toolbar" }, filterBox, form), listBox);

    let data;
    try {
      data = await api.get(url("/api/admin/issuer/ledger", { status, q }));
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(listBox, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const c = data.counts || {};
    fill(filterBox, seg([
      { label: `전체 ${num((c.valid || 0) + (c.revoked || 0))}`, href: url("#/issuer/ledger", { q }), current: !status },
      { label: `유효 ${num(c.valid)}`, href: url("#/issuer/ledger", { status: "valid", q }), current: status === "valid" },
      { label: `폐기 ${num(c.revoked)}`, href: url("#/issuer/ledger", { status: "revoked", q }), current: status === "revoked" },
    ], "상태 거르기"));

    const rows = data.items.map((x) => {
      const btn = x.status === "valid" ? h("button", { type: "button", class: "btn danger small", testid: "action-revoke" }, "폐기…") : null;
      if (btn) {
        btn.addEventListener("click", () => act(ctx, btn, () => askRevoke(x), (ans) => api.post(url("/api/admin/issuer/ledger", x.status_idx, "revoke"), {
          category: ans.category, public_reason: ans.values.public_reason, internal_note: ans.memo, unlisted: false,
        }), (out) => revokeResult(out)));
      }
      return h("tr", { testid: `row-${x.status_idx}` },
        h("td", { class: "mono" }, `#${x.status_idx}`),
        h("td", { class: "nowrap" }, day(x.issued_at)),
        h("td", null, h("div", null, x.name_masked), h("div", { class: "small muted" }, x.resident_id || "통합 시연 가구")),
        h("td", { class: "small opt" }, periodText(x.period)),
        h("td", null,
          x.status === "valid" ? chip("유효", "ok") : chip("폐기", "fail"),
          x.status === "revoked" ? h("div", { class: "small" }, [day(x.revoked_at), x.revoke_category ? CATEGORY_LABEL[x.revoke_category] : null].filter(Boolean).join(" · ")) : null,
          x.public_reason ? h("div", { class: "small muted" }, x.public_reason) : null),
        h("td", { class: "mono small opt" }, hex(x.key_thumbprint)),
        h("td", null, sourceChip(x.source)),
        h("td", { class: "actions-cell" }, btn));
    });
    fill(listBox, rows.length
      ? table([{ label: "증명 번호" }, { label: "발급일" }, { label: "가구" }, { label: "사업 회차", cls: "opt" }, { label: "상태" }, { label: "서명키", cls: "opt" }, { label: "출처" }, { label: "조치", cls: "sr-head" }], rows, { caption: "발급 대장" })
      : empty(q ? "찾는 증명이 없습니다. 서버를 다시 켜기 전에 발급한 증명은 [번호로 폐기]에서 번호로 폐기할 수 있습니다." : "발급한 증명이 없습니다."));
  }

  // 폐기 세부 사유 → 대상자에게 보일 사유 예시(분류를 고르면 빈 칸에 채운다)
  const REVOKE_EXAMPLES = {
    "소득 기준 초과": "가구 소득이 지원 기준을 넘었습니다.",
    "전출": "서구 밖으로 이사해 지원 대상이 아닙니다.",
    "기타 자격 상실": "지원 자격이 바뀌었습니다. 자세한 내용은 서구청에 문의해 주세요.",
    "분실 신고": "분실 신고로 예전 폰의 증명을 멈췄습니다.",
    "기기 변경": "기기를 바꿔 예전 폰의 증명을 멈췄습니다.",
  };

  /** 폐기 확인창 — 폐기 분류는 다른 필수 칸처럼 고르기 전에는 확인 단추가 꺼진다(값은 eligibility/technical, 글자는 세부 사유). */
  async function askRevoke(x) {
    const extra = h("p", { id: "revoke-effect", class: "strong", hidden: true });
    let filled = null;   // 분류로 채운 예시 — 담당자가 고쳐 쓴 사유는 덮어쓰지 않는다
    const group = (cat, label) => ({ group: label, options: REVOKE_OPTIONS.filter((o) => o[0] === cat) });
    const ans = await U.confirmDialog({
      title: `증명 #${x.status_idx} 을 폐기할까요?`,
      body: [
        h("p", null, `${x.name_masked} · ${x.resident_id || "통합 시연 가구"} · 발급 ${day(x.issued_at)}`),
        h("p", null, "폐기 기록은 되돌릴 수 없습니다. 이 증명으로는 지원금을 쓸 수 없습니다. 같은 가구가 서구청 승인을 받아 증명을 다시 받으면 남은 지원금이 새 증명에 다시 연결됩니다."),
        presets([REVOKE_EXAMPLES["소득 기준 초과"], REVOKE_EXAMPLES["전출"], REVOKE_EXAMPLES["분실 신고"]]),
      ],
      fields: [
        { name: "category", label: "폐기 분류", required: true, testid: "revoke-category", placeholder: "분류를 고르세요",
          options: [group("eligibility", "자격 사유"), group("technical", "기술적 사유")], after: extra,
          onChange: (value, label) => {
            extra.textContent = value === "eligibility"
              ? "이 가구의 모의 판정이 '대상 아님'으로 바뀌어, 다시 신청해도 판정을 뒤집지 않으면 발급되지 않습니다."
              : "";
            extra.hidden = !extra.textContent;
            const dialog = extra.closest("dialog");
            const input = dialog && dialog.querySelector('[data-testid="public-reason-input"]');
            const example = REVOKE_EXAMPLES[label];
            if (input && example && (!input.value.trim() || input.value === filled)) {
              input.value = example;
              filled = example;
              input.dispatchEvent(new Event("input", { bubbles: true }));
            }
          } },
        { name: "public_reason", label: "대상자에게 보일 사유", required: true, minLength: 5, multiline: true, rows: 2, maxLength: 200, testid: "public-reason-input", help: PUBLIC_HELP },
        { name: "internal_note", label: "내부 메모(선택)", multiline: true, rows: 2, testid: "reason-input", help: MEMO_HELP },
      ],
      okLabel: "폐기", danger: true,
    });
    if (!ans) return null;
    const memo = [`분류: ${ans.labels.category}`, ans.values.internal_note].filter(Boolean).join(" · ");
    return Object.assign(ans, { category: ans.values.category, memo });
  }

  /** 대장에 없는 번호(서버를 다시 켜기 전 발급)를 기술적 사유로 폐기 — 확인창이 한 번 더 묻는다. */
  async function askUnlisted(prev) {
    const p = prev || {};
    const ans = await U.confirmDialog({
      title: "증명 번호로 폐기",
      body: [
        p.error ? h("p", { class: "banner danger", role: "alert" }, p.error) : null,
        h("p", null, "발급 대장에 없는 증명(서버를 다시 켜기 전에 발급한 증명)을 번호로 폐기합니다. 기술적 사유로만 폐기할 수 있습니다."),
      ],
      fields: [
        { name: "idx", label: "증명 번호", required: true, testid: "revoke-idx-input", value: p.values && p.values.idx, placeholder: "예: 1234567", maxLength: 80 },
        { name: "public_reason", label: "대상자에게 보일 사유", required: true, minLength: 5, multiline: true, rows: 2, maxLength: 200, testid: "public-reason-input", value: p.values && p.values.public_reason, help: PUBLIC_HELP },
        { name: "internal_note", label: "내부 메모(선택)", multiline: true, rows: 2, testid: "reason-input", value: p.values && p.values.internal_note, help: MEMO_HELP },
      ],
      okLabel: "다음",
    });
    if (!ans) return null;
    const idx = ans.values.idx.replace(/^#/, "").trim();
    if (!/^\d{1,78}$/.test(idx)) return askUnlisted({ error: "증명 번호는 숫자로 적어 주세요.", values: ans.values });
    const again = await U.confirmDialog({
      title: `증명 #${idx} 을 폐기할까요?`,
      body: [h("p", { class: "strong" }, "폐기 기록은 되돌릴 수 없습니다. 이 증명으로는 지원금을 쓸 수 없습니다."),
        h("p", null, `대상자에게 보일 사유: ${ans.values.public_reason}`)],
      okLabel: "폐기", danger: true,
    });
    if (!again) return null;
    return Object.assign(ans, { idx });
  }

  function revokeResult(out) {
    const parts = ["폐기했습니다", "이 증명의 지원금 사용이 멈췄습니다"];
    if (out.assessment_changed) parts.push("모의 판정을 '대상 아님'으로 바꿨습니다");
    return { parts, tx: out.tx };
  }

  // ── 서명키 ───────────────────────────────────────────────

  async function viewIssuerKeys(params, ctx, key) {
    // 영향받는 증명 수를 확인창에 보여야 해서, 목록을 받기 전에는 단추를 끈다
    const rotate = h("button", { type: "button", class: "btn", testid: "action-rotate", disabled: true }, "정기 교체…");
    const leak = h("button", { type: "button", class: "btn danger", testid: "action-rotate-compromised", disabled: true }, "유출 대응 교체…");
    const body = screen(ctx, key, [rotate, leak, refreshButton()]);
    const box = h("div", { class: "stack" }, loading());
    body.append(box);
    let data;
    try {
      data = await api.get("/api/admin/issuer/keys");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const current = data.items.find((k) => k.current) || {};
    rotate.disabled = false;
    leak.disabled = false;

    rotate.addEventListener("click", () => act(ctx, rotate, {
      title: "서명키를 정기 교체할까요?",
      body: [h("p", null, "새 서명키를 만들어 신뢰 목록에 올리고, 이제부터 새 키로 발급합니다."),
        h("p", { class: "strong" }, "이전 키로 발급한 증명은 계속 쓸 수 있습니다.")],
      fields: [{ name: "note", label: "사유", required: true, minLength: 2, testid: "reason-input", value: "정기 교체" }],
      okLabel: "정기 교체",
    }, (ans) => api.post("/api/admin/issuer/keys/rotate", { compromised: false, note: ans.values.note }),
    (out) => ({ parts: ["서명키를 바꿨습니다", `새 키 ${hex(out.new)}`, "이전 키로 발급한 증명은 계속 쓸 수 있습니다"], tx: out.tx })));

    let leakGuard = null;
    leak.addEventListener("click", () => act(ctx, leak, (leakGuard = publicGuard("지금 접속한 모든 방문자의 증명과 지원금 사용이 멈춥니다.", resetLater), {
      title: "유출 대응으로 서명키를 바꿀까요?",
      body: [h("p", null, "새 서명키를 만들고, 지금 키를 신뢰 목록에서 바로 뺍니다."),
        h("p", { class: "strong" }, `이전 키로 발급한 증명 ${num(current.valid_credentials || 0)}건과 그 지원금 사용이 바로 멈춥니다. 해당 가구는 재발급을 받아야 합니다.`),
        h("p", { class: "muted small" }, "되돌릴 수 없습니다."), ...(leakGuard ? leakGuard.body : [])],
      fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", help: MEMO_HELP }],
      checks: leakGuard ? leakGuard.checks : undefined,
      okLabel: "유출 대응 교체", danger: true,
    }), (ans) => api.post("/api/admin/issuer/keys/rotate", { compromised: true, note: ans.values.note, confirm_public: !!leakGuard }),
    (out) => ({ parts: ["서명키를 바꿨습니다", `새 키 ${hex(out.new)}`, `이전 키로 발급한 증명 ${num(out.affected_credentials)}건 사용 멈춤`], tx: out.tx })));

    const rows = data.items.map((k) => {
      const retire = !k.current && k.trusted_onchain ? h("button", { type: "button", class: "btn danger small", testid: "action-retire" }, "과거 키 폐기…") : null;
      if (retire) {
        let guard = null;
        retire.addEventListener("click", () => act(ctx, retire, (guard = publicGuard("이 키로 발급받은 모든 방문자의 증명과 지원금 사용이 멈춥니다.", resetLater), {
          title: "과거 서명키를 폐기할까요?",
          body: [h("p", { class: "mono" }, k.thumbprint),
            h("p", { class: "strong" }, `이 키로 발급한 유효 증명 ${num(k.valid_credentials)}건과 그 지원금 사용이 바로 멈춥니다. 해당 가구는 재발급을 받아야 합니다.`),
            h("p", { class: "muted small" }, "되돌릴 수 없습니다."), ...(guard ? guard.body : [])],
          fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", help: MEMO_HELP }],
          checks: guard ? guard.checks : undefined,
          okLabel: "과거 키 폐기", danger: true,
        }), (ans) => api.post(url("/api/admin/issuer/keys", k.thumbprint, "retire"), { note: ans.values.note, confirm_public: !!guard }),
        (out) => ({ parts: ["과거 서명키를 폐기했습니다", `${hex(out.retired)}`, `이 키로 발급한 증명 ${num(out.affected_credentials)}건 사용 멈춤`], tx: out.tx })));
      }
      return h("tr", { testid: `row-${k.thumbprint}` },
        h("td", { class: "mono", title: k.thumbprint }, hex(k.thumbprint, 10, 6)),
        h("td", null, k.current ? chip("사용 중", "info") : h("span", { class: "muted" }, "이전 키")),
        h("td", null, k.trusted_onchain ? chip("신뢰", "ok") : chip("폐기됨", "fail")),
        // 신뢰 목록에서 빠진 키의 "유효" 증명은 이미 쓸 수 없다 — 할 일(재발급)로 적는다
        h("td", { class: "num" }, !k.trusted_onchain && Number(k.valid_credentials) > 0
          ? h("a", { href: "#/issuer/requests", title: "발급 신청의 서명키 교체 재발급으로 처리합니다" }, `재발급 필요 ${num(k.valid_credentials)}건`)
          : `${num(k.valid_credentials)}건`),
        h("td", { class: "actions-cell" }, retire));
    });
    fill(box,
      h("div", { class: "card key-card" },
        h("p", { class: "small muted" }, "지금 서명키"),
        h("p", { class: "mono key-current", title: current.thumbprint || "" }, hex(current.thumbprint, 10, 6)),
        h("p", null, `이 키로 발급한 유효 증명 ${num(current.valid_credentials || 0)}건`)),
      table([{ label: "지문" }, { label: "쓰임" }, { label: "신뢰 목록" }, { label: "유효 증명", cls: "num" }, { label: "조치", cls: "sr-head" }], rows, { caption: "서명키 목록" }),
      h("ul", { class: "notes small muted" },
        h("li", null, "정기 교체: 이전 키로 발급한 증명은 계속 쓸 수 있습니다."),
        h("li", null, "유출 대응 교체·과거 키 폐기: 그 키로 발급한 증명과 지원금 사용이 바로 멈추고, 해당 가구는 재발급을 받아야 합니다.")));
  }

  // ════════════════════════════════════════════════════════
  // iM뱅크 (operator)
  // ════════════════════════════════════════════════════════

  async function viewToday(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    try {
      S.me = await api.get("/api/admin/me");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) body.append(errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    renderChrome(ctx.path);
    body.append(todoPanel(S.me.todo, true));
    if (S.me.role === "city" && S.me.public_demo) body.append(demoResetCard(ctx));
    if (S.me.role === "operator") {
      // 마지막 분석 한 줄(다시 분석하지 않는다)
      try {
        const q = await api.get("/api/admin/operator/fraud/queue");
        if (!ctx.alive()) return;
        body.append(q.scanned_at
          ? h("p", { class: "muted small" },
            `마지막 결제 분석 ${when(q.scanned_at)} · 정지 권고 ${num((q.counts || {})["정지 권고"])} · 확인 필요 ${num((q.counts || {})["확인 필요"])}`)
          : h("div", { class: "row" }, h("p", { class: "muted small grow" }, "아직 결제 분석을 하지 않았습니다."),
            // 처리할 일이 없을 때는 위 안내 칸의 [부정 의심 검토]가 같은 단추다 — 두 번 두지 않는다
            idleTodo(S.me.todo) ? null : h("a", { href: "#/operator/review", class: "btn primary", testid: "start-review" }, "부정 의심 검토에서 시작")));
      } catch (_) { /* 한 줄 안내라 실패해도 첫 화면은 그대로 */ }
    }
  }

  /** 공개 시연 서버(PUBLIC_DEMO)에서만: 대구시 담당자의 [시연 초기화] — 모든 방문자의 세션·신청·지급을 지우고 처음 상태로. */
  function demoResetCard(ctx) {
    const btn = h("button", { type: "button", class: "btn danger", testid: "action-demo-reset" }, "시연 초기화");
    btn.addEventListener("click", () => act(ctx, btn, {
      title: "시연 세계를 처음 상태로 돌릴까요?",
      body: [h("p", { class: "strong" }, "공개 시연 서버의 모든 기록(시민 신청·발급·지급·결제·관리 조치)이 지워지고 체인도 새로 시작합니다."),
        h("p", null, "다른 방문자의 로그인은 끊기고, 시민 앱의 지갑은 [처음부터 다시]로 새로 만들어야 합니다. 이 로그인은 이어집니다.")],
      checks: [{ name: "confirm", label: "모든 방문자의 시연이 처음으로 돌아가는 것을 압니다", required: true, testid: "confirm-public" }],
      okLabel: "초기화", danger: true,
    }, () => api.post("/api/admin/city/demo-reset", { confirm: true }),
    () => ({ parts: ["시연 세계를 처음 상태로 돌렸습니다", "새 시연 환경이 시작됐습니다"] })));
    return h("section", { class: "card stack tight", testid: "demo-reset" },
      h("h2", null, "공개 시연 초기화"),
      h("p", { class: "muted small" }, "여러 방문자가 함께 쓰는 공개 시연 서버입니다. 매일 새벽에도 자동으로 처음 상태로 돌아갑니다."),
      h("div", { class: "row" }, btn));
  }

  // ── 지원 신청 결과 ──────────────────────────────────────────

  const APP_RESULT = {
    granted: ["지급", "ok"], rebound: ["재연결", "info"], already_granted: ["이미 받음", ""], rejected: ["거절", "fail"], held: ["보류", "warn"],
  };
  const STEP_LABELS = [
    "발급기관이 신뢰 목록에 있는가", "발급기관 서명이 맞고 유효기간 안인가", "공개한 항목이 서명된 원본에 들어 있는가",
    "제시한 사람이 증명의 주인인가", "발급기관이 폐기하지 않았는가", "지원 요건을 충족하는가",
  ];

  async function viewApplications(params, ctx, key) {
    const result = Object.keys(APP_RESULT).includes(ctx.query.result) ? ctx.query.result : "";
    const body = screen(ctx, key, [refreshButton()]);
    const filterBox = h("div", { class: "row filters" });
    const listBox = h("div", { class: "stack" }, loading());
    const detailBox = h("div", { class: "detail-card" }, empty("목록에서 신청을 고르면 6단계 확인 결과와 받은 값이 보입니다."));
    body.append(filterBox, split(listBox, detailBox));
    let data;
    try {
      data = await api.get(url("/api/admin/operator/applications", { result }));
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(listBox, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const c = data.counts || {};
    const total = Object.values(c).reduce((s, n) => s + (Number(n) || 0), 0);
    fill(filterBox, seg([{ label: `전체 ${num(total)}`, href: "#/operator/applications", current: !result }]
      .concat(Object.entries(APP_RESULT).map(([k, [label]]) => ({ label: `${label} ${num(c[k])}`, href: url("#/operator/applications", { result: k }), current: result === k }))), "결과 거르기"));

    const byId = {};
    const rows = data.items.map((a) => {
      byId[a.app_id] = a;
      const failIdx = (a.steps || []).indexOf("fail");
      return selRow(`row-${a.app_id}`, S.sel[key] === a.app_id, () => select(a.app_id), [
        h("td", { class: "nowrap" }, when(a.at)),
        h("td", { class: "mono" }, hex(a.address)),
        h("td", null, chip(...(APP_RESULT[a.result] || [a.result]))),
        h("td", { class: "num" }, a.result === "granted" ? won(a.amount) : a.result === "rebound" ? (a.moved ? `옮김 ${won(a.moved)}` : "같은 지갑 재연결") : DASH),
        h("td", { class: "small" }, failIdx >= 0 ? STEP_LABELS[failIdx] : a.error ? a.error.message : DASH),
      ]);
    });
    fill(listBox, rows.length
      ? table([{ label: "시각" }, { label: "가명 주소" }, { label: "결과" }, { label: "금액", cls: "num" }, { label: "실패 단계·사유" }], rows, { caption: "지원 신청 결과" })
      : empty("들어온 지원 신청이 없습니다."), h("p", { class: "small muted" }, data.note || ""));

    function select(id) {
      S.sel[key] = id;
      markSelected(listBox, `row-${id}`);
      fill(detailBox, applicationDetail(byId[id]));
      revealDetail(detailBox);
    }
    if (S.sel[key] && byId[S.sel[key]]) fill(detailBox, applicationDetail(byId[S.sel[key]]));
  }

  function applicationDetail(a) {
    if (!a) return empty("신청을 찾을 수 없습니다.");
    const steps = a.steps || [];
    return h("div", { class: "stack" },
      h("header", { class: "detail-head" },
        h("div", { class: "spread" }, h("h2", null, `지원 신청 ${a.app_id}`), chip(...(APP_RESULT[a.result] || [a.result]))),
        h("p", { class: "muted small" }, `${when(a.at)} · 가명 주소 `, h("span", { class: "mono" }, a.address))),
      a.error ? h("p", { class: "banner " + (a.result === "held" ? "warn" : "danger") }, a.error.message) : null,
      section("6단계 확인",
        h("ol", { class: "steps" }, STEP_LABELS.map((label, i) => {
          const st = steps[i] || "pending";
          return h("li", { class: "step " + st },
            h("span", { class: "step-mark", "aria-hidden": "true" }, st === "ok" ? "✓" : st === "fail" ? "✕" : "–"),
            h("span", null, label),
            h("span", { class: "sr-only" }, st === "ok" ? " 통과" : st === "fail" ? " 실패" : " 확인 안 함"));
        }))),
      section("받은 값(필요 항목만)",
        a.received && a.received.length
          ? dl(a.received.map((x) => [x.label, typeof x.value === "boolean" ? (x.value ? "예" : "아니오") : String(x.value)]))
          : empty("받은 값이 없습니다."),
        a.over_disclosed && a.over_disclosed.length
          ? h("p", { class: "banner warn" }, `필요 이상 받은 항목: ${a.over_disclosed.join(", ")} — 요건 확인에 쓰지 않으며 값은 저장하지 않았습니다.`)
          : h("p", { class: "small muted" }, "필요 이상 받은 항목이 없습니다.")),
      section("지급",
        dl([
          ["결과", (APP_RESULT[a.result] || [a.result])[0]],
          ["금액", a.result === "granted" ? won(a.amount) : a.result === "rebound"
            ? (a.moved ? `새로 지급 없음 · 옮긴 금액 ${won(a.moved)}` : "새로 지급 없음 · 같은 지갑에 새 증명으로 다시 연결(서명키 교체)") : DASH],
          ["아동 수", a.children === null || a.children === undefined ? DASH : `${a.children}명`],
          ["처리 기록", txNode(a.tx) || DASH],
        ])));
  }

  // ── 지급 내역 ──────────────────────────────────────────────

  async function viewGrants(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack" }, loading());
    body.append(box);
    let data;
    try {
      data = await api.get("/api/admin/operator/grants");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const t = data.totals || {};
    const rows = data.items.map((g) => h("tr", { testid: `row-${g.tx}` },
      h("td", { class: "mono" }, hex(g.address)),
      h("td", { class: "num" }, g.granted ? won(g.granted) : DASH, g.moved_in ? h("div", { class: "small muted" }, `옮겨 받음 ${won(g.moved_in)}`) : null),
      h("td", { class: "num strong" }, won(g.balance)),
      h("td", null,
        g.credential === "valid" ? chip("유효", "ok") : g.credential === "revoked" ? chip("폐기", "fail") : g.credential === "moved" ? chip("새 지갑으로 옮겨짐") : chip(DASH),
        g.status_idx !== null && g.status_idx !== undefined ? h("div", { class: "small mono" }, `#${g.status_idx}`) : null,
        g.key_trusted === false ? h("div", null, chip("서명키 불신", "fail")) : null),
      h("td", { class: "nowrap" }, when(g.at)),
      h("td", null, sourceChip(g.source))));
    fill(box,
      h("div", { class: "figures compact" },
        statFigure("지급 합계", won(t.granted)),
        statFigure("유통 잔액", won(t.outstanding)),
        statFigure("수급 주소", `${num(data.items.length)}곳`)),
      rows.length
        ? table([{ label: "가명 주소" }, { label: "받은 금액", cls: "num" }, { label: "지금 잔액", cls: "num" }, { label: "근거 증명" }, { label: "지급 시각" }, { label: "출처" }], rows, { caption: "지급 내역" })
        : empty("아직 지급한 지원금이 없습니다."));
  }

  function statFigure(label, value, testid) {
    return h("div", { class: "stat", testid: testid || null }, h("span", { class: "stat-label" }, label), h("span", { class: "stat-value" }, value));
  }

  // ── 부정 의심 검토 ──────────────────────────────────────────

  const CASE_LABEL = {
    open: ["열림", "info"], dismissed: ["종결(이상 없음)", ""], suspended_waiting: ["정지 · 소명 대기", "fail"],
    appeal_received: ["소명 접수", "warn"], restored: ["해제", "ok"], upheld: ["정지 유지", "fail"],
  };
  const CHECKS = [
    ["payments", "결제 목록"], ["hours", "시간대"], ["limit_share", "한도 결제 비율"], ["repeat_gap", "재결제 간격"],
  ];
  const DECISION_LABEL = { suspend: "이용 정지", restore: "정지 해제", dismiss: "이상 없음", appeal_received: "소명 접수", uphold: "정지 유지" };
  const caseChip = (c) => (c ? chip(...(CASE_LABEL[c.status] || [c.status])) : null);

  function reasonValue(r) {
    const v = Number(r.value);
    if (r.feature && /_share$/.test(r.feature)) return pct(v, 0);
    if (Number.isFinite(v)) return Number.isInteger(v) ? `${num(v)}건` : `${dec1(v)}건`;
    return String(r.value);
  }
  /** 비율·평균 같은 소수는 첫째 자리까지(10.35 → "10.4") */
  function dec1(v) {
    const n = Number(v);
    return Number.isFinite(n) ? n.toLocaleString("ko-KR", { maximumFractionDigits: 1 }) : DASH;
  }
  function medianValue(r) {
    if (r.category_median === null || r.category_median === undefined) return DASH;
    return reasonValue({ feature: r.feature, value: r.category_median });
  }
  function gapText(s) {
    if (s === null || s === undefined) return DASH;
    const n = Math.round(Number(s));
    if (n < 60) return `${n}초`;
    if (n < 3600) return `${Math.floor(n / 60)}분 ${n % 60 ? (n % 60) + "초" : ""}`.trim();
    return `${Math.floor(n / 3600)}시간 ${Math.round((n % 3600) / 60)}분`;
  }

  async function viewReview(params, ctx, key) {
    if (ctx.query.shop) S.sel[key] = ctx.query.shop;
    const only = ["recommended", "check", "waiting"].includes(ctx.query.only) ? ctx.query.only : "";
    const scan = h("button", { type: "button", class: "btn primary", testid: "action-scan" }, "지난 30일 결제 분석");
    const body = screen(ctx, key, [scan]);
    const intro = h("div", { class: "stack tight" });
    const filterBox = h("div", { class: "row filters" });
    const listBox = h("div", { class: "stack" }, loading());
    const detailBox = h("div", { class: "detail-card" }, empty("대기열에서 가맹점을 고르면 이유·결제 기록·결정 이력이 보입니다."));
    body.append(intro, filterBox, split(listBox, detailBox));

    // 단추는 그리자마자 동작해야 한다 — 테스트넷 안내에 쓰는 사업 정보는 누를 때 가져온다
    scan.addEventListener("click", () => act(ctx, scan, async () => {
      const prog = await programInfo().catch(() => null);
      const local = !prog || prog.local !== false;
      return U.confirmDialog({
        title: "지난 30일 결제를 분석할까요?",
        body: [
          h("p", null, "모의 가맹점 120곳의 한 달치 모의 거래와 실제 결제를 함께 분석합니다(시연)."),
          h("p", null, "정지 권고는 업종 안의 규칙 점수가 정하고, 이상치 순위는 참고입니다. 분석은 가맹점을 정지하지 않습니다 — 정지는 담당자가 결제 기록을 보고 정합니다."),
          local ? null : h("p", { class: "banner warn" }, "테스트넷에서는 모의 가맹점 등록에 POL(가스)이 듭니다 — 이미 등록된 가맹점은 건너뜁니다."),
        ],
        okLabel: "분석",
      });
    }, () => {
      // 첫 분석은 모의 가맹점을 체인에 등록하느라 수십 초 걸린다 — 멈춘 것처럼 보이지 않게 진행 줄을 먼저 보인다(끝나면 화면을 다시 그린다)
      fill(intro, loading("분석 중… 처음 한 번은 모의 가맹점 등록 때문에 수십 초 걸릴 수 있습니다."));
      return api.post("/api/admin/operator/fraud/scan", {});
    },
    (out) => ({ parts: ["분석했습니다", `정지 권고 ${num((out.counts || {})["정지 권고"])}곳`, `확인 필요 ${num((out.counts || {})["확인 필요"])}곳`,
      out.registered ? `모의 가맹점 ${num(out.registered)}곳 등록` : null] })));

    let q;
    let prog = null;
    try {
      [q, prog] = await Promise.all([api.get("/api/admin/operator/fraud/queue"), programInfo().catch(() => null)]);
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(listBox, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const local = !prog || prog.local !== false;

    if (q.scanned_at) {
      fill(intro,
        h("p", { class: "method" }, h("span", { class: "strong" }, "방법 "), "규칙 점수 + 이상치 순위", h("span", { class: "muted" }, ` (${q.evaluation_note || "합성 데이터로만 평가 — 실제 성능 아님"})`)),
        h("p", { class: "small muted" }, `분석 시각 ${when(q.scanned_at)}`));
    } else {
      fill(intro, h("p", { class: "banner info" }, "모의 가맹점 120곳의 한 달치 모의 거래와 실제 결제를 함께 분석합니다(시연). [지난 30일 결제 분석]을 눌러 시작하세요."));
    }

    const queue = q.queue || [];
    const counts = q.counts || {};
    const waiting = queue.filter((x) => x.case && x.case.status === "suspended_waiting").length;
    fill(filterBox, seg([
      { label: `전체 ${num(queue.length)}`, href: "#/operator/review", current: !only },
      { label: `정지 권고 ${num(counts["정지 권고"])}`, href: "#/operator/review?only=recommended", current: only === "recommended" },
      { label: `확인 필요 ${num(counts["확인 필요"])}`, href: "#/operator/review?only=check", current: only === "check" },
      { label: `소명 대기 ${num(waiting)}`, href: "#/operator/review?only=waiting", current: only === "waiting" },
    ], "검토 대기열 거르기"));

    const shown = queue.filter((x) => (only === "recommended" ? x.level === "정지 권고"
      : only === "check" ? x.level === "확인 필요"
        : only === "waiting" ? x.case && x.case.status === "suspended_waiting" : true));
    const byShop = {};
    queue.forEach((x) => { byShop[x.shop_id] = x; });
    const items = shown.map((x, i) => {
      const first = (x.reasons || [])[0];
      const li = h("li", { testid: `row-${x.shop_id}`, class: "queue-item selectable", tabindex: "0", "aria-selected": String(S.sel[key] === x.shop_id) },
        h("div", { class: "spread" },
          h("span", { class: "strong" }, `${i + 1}. ${x.name}`),
          h("span", { class: "row tight" }, chip(x.level, x.level === "정지 권고" ? "fail" : "warn"), caseChip(x.case))),
        h("p", { class: "small muted" }, `${x.type || ""}${x.case ? " · 사건 " + x.case.case_no : ""}`),
        first ? h("p", { class: "small" }, `${first.rule} ${reasonValue(first)} (같은 업종 중앙값 ${medianValue(first)})`) : null);
      li.addEventListener("click", () => select(x.shop_id));
      li.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === li) { e.preventDefault(); select(x.shop_id); } });
      return li;
    });
    fill(listBox, items.length
      ? h("ul", { class: "queue", "aria-label": "검토 대기열" }, items)
      : empty(q.scanned_at ? "이 조건에 맞는 가맹점이 없습니다." : "아직 분석한 결과가 없습니다."));

    function select(shopId) {
      S.sel[key] = shopId;
      markSelected(listBox, `row-${shopId}`);
      loadDetail(shopId);
      revealDetail(detailBox);
    }

    async function loadDetail(shopId) {
      fill(detailBox, loading());
      let info;
      let dec;
      try {
        [info, dec] = await Promise.all([
          api.get(url("/api/admin/operator/merchants", { q: shopId, limit: 500 })),
          api.get(url("/api/admin/operator/merchants", shopId, "decisions")),
        ]);
      } catch (e) {
        if (e.status === 401 || !ctx.alive()) return;
        fill(detailBox, errorBox(e));
        return;
      }
      if (!ctx.alive() || S.sel[key] !== shopId) return;
      const shop = (info.items || []).find((m) => m.shop_id === shopId) || null;
      fill(detailBox, reviewDetail(ctx, shopId, byShop[shopId] || null, shop, dec, local));
    }
    if (S.sel[key]) loadDetail(S.sel[key]);
  }

  function reviewDetail(ctx, shopId, item, shop, dec, local) {
    const name = (shop && shop.name) || (item && item.name) || shopId;
    const suspended = shop ? !shop.active_onchain : !!(item && item.case && ["suspended_waiting", "appeal_received", "upheld"].includes(item.case.status));
    const caseNow = (dec && dec.case) || (item && item.case) || null;
    const checked = S.checked[shopId] || (S.checked[shopId] = new Set());
    const tabNow = S.tab[shopId] || "reasons";

    // 탭
    const tabs = [["reasons", "이유", null], ["payments", "결제 기록", "tab-payments"], ["decisions", `결정 이력 ${num((dec && dec.items || []).length)}`, "tab-decisions"]];
    const panels = {};
    const tabBtns = tabs.map(([k, label, testid]) => {
      const b = h("button", { type: "button", role: "tab", id: `tab-${k}`, class: "tab", testid: testid || `tab-${k}`, "aria-controls": `panel-${k}`, "aria-selected": String(k === tabNow), tabindex: k === tabNow ? "0" : "-1" }, label);
      b.addEventListener("click", () => openTab(k));
      b.addEventListener("keydown", (e) => {
        const i = tabs.findIndex((t) => t[0] === k);
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          const n = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length][0];
          openTab(n);
          document.getElementById(`tab-${n}`).focus();
        }
      });
      return b;
    });
    tabs.forEach(([k]) => { panels[k] = h("div", { role: "tabpanel", id: `panel-${k}`, "aria-labelledby": `tab-${k}`, class: "tabpanel", hidden: k !== tabNow }); });

    // 이유
    fill(panels.reasons, item && item.reasons && item.reasons.length
      ? table([{ label: "걸린 규칙" }, { label: "이 가맹점", cls: "num" }, { label: "같은 업종 중앙값", cls: "num" }],
        item.reasons.map((r) => h("tr", null, h("td", null, r.rule), h("td", { class: "num strong" }, reasonValue(r)), h("td", { class: "num" }, medianValue(r)))), { dense: true, caption: "걸린 규칙" })
      : empty(item ? "걸린 규칙이 없습니다." : "마지막 분석 결과에 없는 가맹점입니다. 결제 기록에서 직접 확인하세요."));

    // 결정 이력
    const decItems = (dec && dec.items) || [];
    fill(panels.decisions, decItems.length
      ? h("ol", { class: "timeline" }, decItems.map((d) => h("li", null,
        h("div", { class: "spread" }, h("span", { class: "strong" }, DECISION_LABEL[d.action] || d.action), h("span", { class: "small muted" }, when(d.at))),
        h("p", { class: "small" }, `${d.staff} · 사건 ${d.case_no}${d.level_seen ? " · 분석 등급 " + d.level_seen : ""}`),
        d.public_reason ? h("p", { class: "small" }, `가맹점에 보인 사유: ${d.public_reason}`) : null,
        d.note ? h("p", { class: "small" }, `내부 메모: ${d.note}`) : null,
        d.checked && d.checked.length ? h("p", { class: "small muted" }, `확인한 항목: ${d.checked.map((c) => (CHECKS.find((x) => x[0] === c) || [c, c])[1]).join(" · ")}${d.viewed_payments_at ? ` · 결제 기록 열람 ${U.clock(d.viewed_payments_at)}` : ""}`) : null,
        d.reasons && d.reasons.length ? h("p", { class: "small muted" }, `그때 걸린 규칙: ${d.reasons.join(", ")}`) : null,
        d.tx ? h("p", { class: "small" }, txNode(d.tx)) : null)))
      : empty("아직 결정한 적이 없습니다."));

    // 조치 단추
    const suspend = !suspended ? h("button", { type: "button", class: "btn danger", testid: "action-suspend" }, "이용 정지…") : null;
    const dismiss = !suspended ? h("button", { type: "button", class: "btn", testid: "action-dismiss" }, "이상 없음…") : null;
    const appeal = suspended && caseNow && caseNow.status === "suspended_waiting" ? h("button", { type: "button", class: "btn", testid: "action-appeal-received" }, "소명 접수…") : null;
    const uphold = suspended ? h("button", { type: "button", class: "btn danger", testid: "action-uphold" }, "정지 유지…") : null;
    const restore = suspended ? h("button", { type: "button", class: "btn primary", testid: "action-restore" }, "정지 해제…") : null;
    const why = h("p", { class: "small muted why", "aria-live": "polite" });
    const checkedLabels = () => CHECKS.filter(([k]) => checked.has(k)).map(([, l]) => l);

    function syncSuspend() {
      if (!suspend) return;
      const viewed = S.viewed.has(shopId);
      suspend.disabled = !viewed || checked.size === 0;
      why.textContent = !viewed ? "이용 정지는 [결제 기록] 탭을 열어 본 뒤에 켜집니다."
        : checked.size === 0 ? "결제 기록에서 확인한 항목을 하나 이상 체크하세요." : `확인한 항목: ${checkedLabels().join(" · ")}`;
    }

    function openTab(k) {
      S.tab[shopId] = k;
      tabBtns.forEach((b, i) => {
        const on = tabs[i][0] === k;
        b.setAttribute("aria-selected", String(on));
        b.setAttribute("tabindex", on ? "0" : "-1");
      });
      tabs.forEach(([t]) => { panels[t].hidden = t !== k; });
      if (k === "payments") loadPayments();
    }

    let paymentsLoaded = false;
    async function loadPayments() {
      if (paymentsLoaded) return;
      paymentsLoaded = true;
      fill(panels.payments, loading("결제 기록을 불러오는 중…"));
      let p;
      try {
        p = await api.get(url("/api/admin/operator/merchants", shopId, "payments", { days: 30 }));
      } catch (e) {
        paymentsLoaded = false;
        if (e.status !== 401 && ctx.alive()) fill(panels.payments, errorBox(e));
        return;
      }
      if (!ctx.alive()) return;
      S.viewed.add(shopId);   // 서버도 이 조회를 (이 로그인, 가맹점)마다 기록한다 — 정지의 전제
      fill(panels.payments, paymentsPanel(p, checked, syncSuspend));
      syncSuspend();
    }

    if (suspend) {
      // 공개 시연: 방문자가 결제하는 가게(모의 가맹점이 아닌 곳)는 확인 체크를 받는다. 정지는 모두 정해 둔 시간 뒤 자동 해제된다.
      const simulated = !!shop && shop.source === "모의";
      let guard = null;
      suspend.addEventListener("click", () => act(ctx, suspend, (guard = simulated ? null
        : publicGuard("이 가게에서 결제하는 모든 방문자의 결제가 멈춥니다.", restoreLater("해제합니다")), {
        title: `${name} 이용을 정지할까요?`,
        body: [
          h("p", null, `확인한 항목: ${checkedLabels().join(" · ")}${item ? " · 분석 등급 " + item.level : ""}`),
          h("p", null, "정지하면 이 가맹점은 결제를 받을 수 없고 정산이 보류됩니다. 가맹점 단말에 정지일·사건 번호·사유·소명 안내가 보입니다."),
          shop && shop.source === "공공데이터" ? h("p", { class: "banner warn" }, local
            ? "실존 가맹점입니다 — 시연이라도 의심 표시를 남기지 않는 것이 원칙입니다."
            : MESSAGES.REAL_MERCHANT_PROTECTED) : null,
          presets(["결제 기록 확인 중입니다."]),
          ...(guard ? guard.body : []),
          simulated && S.me.public_demo && (S.me.public_demo_status || {}).restore_minutes
            ? h("p", { class: "muted small" }, `공개 시연 서버라 ${num(S.me.public_demo_status.restore_minutes)}분 뒤 자동으로 해제됩니다.`) : null,
        ],
        fields: [
          { name: "public_reason", label: "가맹점에 보일 사유", required: true, minLength: 5, multiline: true, rows: 2, maxLength: 200, testid: "public-reason-input", help: "가맹점 단말의 정지 띠에 그대로 보입니다." },
          { name: "note", label: "내부 메모", required: true, minLength: 5, multiline: true, rows: 3, testid: "reason-input", help: "iM뱅크 안에서만 봅니다. 결정 기록에 남습니다." },
        ],
        checks: guard ? guard.checks : undefined,
        okLabel: "이용 정지", danger: true,
      }), (ans) => api.post(url("/api/admin/operator/merchants", shopId, "suspend"), {
        public_reason: ans.values.public_reason, note: ans.values.note, checked: CHECKS.map(([k]) => k).filter((k) => checked.has(k)),
        level_seen: item ? item.level : null, confirm_public: !!guard,
      }), (out) => ({ parts: ["이용을 정지했습니다", out.case ? `사건 번호 ${out.case.case_no}` : null], tx: out.tx })));
    }
    if (dismiss) {
      dismiss.addEventListener("click", () => act(ctx, dismiss, {
        title: `${name} — 이상 없음으로 종결할까요?`,
        body: [h("p", null, "검토 사건을 이상 없음으로 닫습니다. 가맹점은 그대로 결제를 받습니다.")],
        fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", placeholder: "예: 다자녀 가구 밀집 — 정상" }],
        okLabel: "이상 없음",
      }, (ans) => api.post(url("/api/admin/operator/merchants", shopId, "dismiss"), { note: ans.values.note }),
      (out) => ({ parts: ["이상 없음으로 종결했습니다", out.case ? `사건 번호 ${out.case.case_no}` : null] })));
    }
    if (appeal) {
      appeal.addEventListener("click", () => act(ctx, appeal, {
        title: `${name} — 소명을 접수할까요?`,
        body: [h("p", null, "가맹점이 낸 소명 자료를 접수했다고 기록합니다. 정지는 그대로이고, 검토 뒤 해제하거나 유지합니다.")],
        fields: [{ name: "note", label: "접수 내용", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", placeholder: "예: 소명서 접수(시연)" }],
        okLabel: "소명 접수",
      }, (ans) => api.post(url("/api/admin/operator/merchants", shopId, "appeal-received"), { note: ans.values.note }),
      (out) => ({ parts: ["소명을 접수했습니다", out.case ? `사건 번호 ${out.case.case_no || (caseNow && caseNow.case_no) || ""}` : null] })));
    }
    if (uphold) {
      uphold.addEventListener("click", () => act(ctx, uphold, {
        title: `${name} — 정지를 유지할까요?`,
        body: [h("p", null, "소명 자료로 설명되지 않아 이용 정지를 유지합니다.")],
        fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input" }],
        okLabel: "정지 유지", danger: true,
      }, (ans) => api.post(url("/api/admin/operator/merchants", shopId, "uphold"), { note: ans.values.note }),
      (out) => ({ parts: ["정지를 유지했습니다", out.case ? `사건 번호 ${out.case.case_no}` : null] })));
    }
    if (restore) {
      restore.addEventListener("click", () => act(ctx, restore, {
        title: `${name} — 정지를 해제할까요?`,
        body: [h("p", null, "가맹점이 다시 결제를 받고 정산할 수 있습니다. 정지 근거(결정 기록)는 그대로 남습니다.")],
        fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", placeholder: "예: 소명 자료 확인" }],
        okLabel: "정지 해제",
      }, (ans) => api.post(url("/api/admin/operator/merchants", shopId, "restore"), { note: ans.values.note }),
      (out) => ({ parts: ["정지를 해제했습니다", out.case ? `사건 번호 ${out.case.case_no}` : null], tx: out.tx })));
    }

    const out = h("div", { class: "stack", testid: "review-detail" },
      h("header", { class: "detail-head" },
        h("div", { class: "spread" }, h("h2", null, name), h("span", { class: "row tight" },
          item ? chip(item.level, item.level === "정지 권고" ? "fail" : "warn") : null,
          suspended ? chip("이용 정지 중", "fail") : chip("정상 영업", "ok"), caseChip(caseNow))),
        h("p", { class: "muted small" }, [shopId, shop && shop.type, shop && shop.source, caseNow ? `사건 ${caseNow.case_no}` : null, shop ? `정산 대기 ${won(shop.receivable)}` : null].filter(Boolean).join(" · "))),
      h("div", { class: "tabs", role: "tablist", "aria-label": "검토 상세" }, tabBtns),
      panels.reasons, panels.payments, panels.decisions,
      h("div", { class: "actions" }, h("div", { class: "row" }, suspend, dismiss, appeal, uphold, restore), why));
    syncSuspend();
    if (tabNow === "payments") loadPayments();
    return out;
  }

  function paymentsPanel(p, checked, onChange) {
    const s = p.summary || {};
    const m = p.category_median || {};
    function box(k, label) {
      const id = `chk-${k}`;
      const input = h("input", { type: "checkbox", id, testid: `checked-${k}`, checked: checked.has(k) });
      input.addEventListener("change", () => { if (input.checked) checked.add(k); else checked.delete(k); onChange(); });
      return h("label", { class: "check small confirm-check", for: id }, input, h("span", null, label));
    }
    const hours = s.hours || [];
    const max = Math.max(1, ...hours);
    const busiest = hours.indexOf(Math.max(...hours, 0));
    const bars = h("div", { class: "hours", role: "img", "aria-label": hours.length ? `시간대별 결제 건수. 가장 많은 때 ${busiest}시 ${hours[busiest] || 0}건` : "결제 없음" },
      hours.map((n, i) => {
        const bar = h("span", { class: "bar" + (i < 6 || i >= 22 ? " night" : ""), title: `${i}시 ${n}건` });
        bar.style.height = `${Math.round((n / max) * 100)}%`;
        return bar;
      }));
    const items = p.items || [];
    return h("div", { class: "stack" },
      h("p", { class: "small muted" }, `지난 30일 · 결제 ${num(items.length)}건 · 결제자 ${num(s.payers)}명. 같은 업종 중앙값과 나란히 봅니다.`),
      table([{ label: "항목" }, { label: "이 가맹점", cls: "num" }, { label: "같은 업종 중앙값", cls: "num" }], [
        h("tr", null, h("td", null, "1회 한도 금액 결제 비율"), h("td", { class: "num strong" }, pct(s.limit_share, 0)), h("td", { class: "num" }, m.limit_share === null || m.limit_share === undefined ? DASH : pct(m.limit_share, 0))),
        h("tr", null, h("td", null, "한도 결제 직후 재결제 간격(중앙값)"), h("td", { class: "num strong" }, gapText(s.repeat_gap_median_s)), h("td", { class: "num" }, gapText(m.repeat_gap_median_s))),
        h("tr", null, h("td", null, "결제자 1명당 결제 건수"), h("td", { class: "num strong" }, s.payments_per_payer === undefined ? DASH : dec1(s.payments_per_payer)), h("td", { class: "num" }, m.payments_per_payer === null || m.payments_per_payer === undefined ? DASH : dec1(m.payments_per_payer))),
      ], { dense: true, caption: "결제 요약" }),
      h("div", { class: "row tight" }, box("limit_share", "한도 결제 비율을 확인했습니다"), box("repeat_gap", "재결제 간격을 확인했습니다")),
      h("div", { class: "hours-wrap" }, h("h4", null, "시간대"), bars, h("div", { class: "hours-axis small muted", "aria-hidden": "true" }, h("span", null, "0시"), h("span", null, "6시"), h("span", null, "12시"), h("span", null, "18시"), h("span", null, "24시"))),
      box("hours", "시간대를 확인했습니다"),
      h("h4", null, "결제 목록"),
      items.length
        ? table([{ label: "시각" }, { label: "금액", cls: "num" }, { label: "결제자" }, { label: "가구 아동 수", cls: "num" }, { label: "출처" }],
          items.slice(0, 200).map((x) => h("tr", null,
            h("td", { class: "nowrap" }, when(x.at)), h("td", { class: "num" }, won(x.amount)), h("td", { class: "mono" }, x.payer || DASH),
            h("td", { class: "num" }, x.payer_children ? `${x.payer_children}명` : DASH), h("td", null, x.source || DASH))), { dense: true, scroll: true, caption: "결제 목록" })
        : empty("지난 30일 결제가 없습니다."),
      items.length > 200 ? h("p", { class: "small muted" }, `최근 200건만 보입니다(전체 ${num(items.length)}건).`) : null,
      box("payments", "결제 목록을 확인했습니다"),
      h("p", { class: "small muted" }, "다자녀 가구는 한 자리에서 한도 금액을 여러 번 결제할 수 있습니다 — 아동 수를 함께 보세요."));
  }

  // ── 가맹점 ───────────────────────────────────────────────

  async function viewMerchants(params, ctx, key) {
    const q = (ctx.query.q || "").trim();
    const status = ["active", "suspended"].includes(ctx.query.status) ? ctx.query.status : "";
    const source = ["공공데이터", "모의", "실데이터"].includes(ctx.query.source) ? ctx.query.source : "";
    const limit = Math.min(500, Math.max(50, Number(ctx.query.limit) || 50));
    const body = screen(ctx, key, [refreshButton()]);
    const search = h("input", { type: "search", id: "m-q", value: q, placeholder: "가맹점 이름·주소·번호", maxlength: 50 });
    const statusSel = h("select", { id: "m-status" }, [["", "상태 전체"], ["active", "정상"], ["suspended", "정지"]].map(([v, l]) => h("option", { value: v, selected: v === status ? true : null }, l)));
    const sourceSel = h("select", { id: "m-source" }, [["", "출처 전체"], ["공공데이터", "공공데이터"], ["모의", "모의"], ["실데이터", "실데이터"]].map(([v, l]) => h("option", { value: v, selected: v === source ? true : null }, l)));
    statusSel.value = status;
    sourceSel.value = source;
    const form = h("form", { class: "searchbar", role: "search" },
      h("label", { for: "m-q", class: "sr-only" }, "가맹점 찾기"), search,
      h("label", { for: "m-status", class: "sr-only" }, "상태"), statusSel,
      h("label", { for: "m-source", class: "sr-only" }, "출처"), sourceSel,
      h("button", { type: "submit", class: "btn" }, "찾기"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      R.go(url("#/operator/merchants", { q: search.value.trim(), status: statusSel.value, source: sourceSel.value }));
    });
    const box = h("div", { class: "stack" }, loading());
    body.append(form, box);
    let data;
    try {
      data = await api.get(url("/api/admin/operator/merchants", { q, status, limit: source ? 500 : limit }));
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    let items = data.items || [];
    if (source) items = items.filter((m) => m.source === source);
    const rows = items.map((m) => h("tr", { testid: `row-${m.shop_id}` },
      h("td", null, h("div", { class: "strong" }, m.name), h("div", { class: "small muted mono" }, m.shop_id)),
      h("td", null, m.type || DASH),
      h("td", { class: "small" }, m.road_address || DASH),
      h("td", { class: "opt" }, chip(m.source || DASH)),
      h("td", null, m.active_onchain ? chip("정상", "ok") : chip("정지", "fail"), m.case ? h("div", null, caseChip(m.case)) : null),
      h("td", { class: "num" }, won(m.receivable)),
      h("td", { class: "actions-cell" }, m.case || !m.active_onchain ? h("a", { href: url("#/operator/review", { shop: m.shop_id }), class: "btn ghost small" }, "검토 열기") : null)));
    const more = !source && data.count > items.length
      ? h("p", null, h("a", { class: "btn ghost", href: url("#/operator/merchants", { q, status, limit: Math.min(500, limit + 100) }) }, `더 보기 (${num(items.length)} / ${num(data.count)}곳)`))
      : null;
    fill(box,
      h("p", { class: "small muted" }, `${num(source ? items.length : data.count)}곳`),
      rows.length
        ? table([{ label: "가맹점" }, { label: "업종" }, { label: "주소" }, { label: "출처", cls: "opt" }, { label: "상태" }, { label: "정산 대기", cls: "num" }, { label: "조치", cls: "sr-head" }], rows, { caption: "가맹점" })
        : empty("찾는 가맹점이 없습니다."),
      more);
  }

  // ── 정산 ─────────────────────────────────────────────────

  async function viewSettlement(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack loose" }, loading());
    body.append(box);
    let data;
    try {
      data = await api.get("/api/admin/operator/settlements");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const pending = data.pending || [];
    const selected = new Set();
    const byShop = {};
    pending.forEach((r) => { byShop[r.shop_id] = r; });
    const pickable = pending.filter((r) => !r.held && r.shop_id);

    const settle = h("button", { type: "button", class: "btn primary", testid: "action-settle-batch", disabled: true }, "선택 가맹점 일괄 정산");
    const summary = h("p", { class: "strong", "aria-live": "polite" });
    const all = h("input", { type: "checkbox", id: "settle-all", disabled: !pickable.length });
    const boxes = [];
    function sync() {
      const total = [...selected].reduce((s, id) => s + byShop[id].receivable, 0);
      summary.textContent = selected.size ? `${num(selected.size)}곳 · ${won(total)} 선택` : "정산할 가맹점을 고르세요.";
      settle.disabled = !selected.size;
      all.checked = !!pickable.length && selected.size === pickable.length;
      all.indeterminate = selected.size > 0 && selected.size < pickable.length;
    }
    all.addEventListener("change", () => {
      selected.clear();
      if (all.checked) pickable.forEach((r) => selected.add(r.shop_id));
      boxes.forEach(([id, b]) => { b.checked = selected.has(id); });
      sync();
    });
    const rows = pending.map((r) => {
      const id = `settle-${r.shop_id}`;
      const b = h("input", { type: "checkbox", id, testid: `settle-select-${r.shop_id}`, disabled: r.held || !r.shop_id });
      b.addEventListener("change", () => { if (b.checked) selected.add(r.shop_id); else selected.delete(r.shop_id); sync(); });
      boxes.push([r.shop_id, b]);
      return h("tr", { testid: `row-${r.shop_id}`, class: r.held ? "held" : null },
        h("td", null, b, h("label", { for: id, class: "sr-only" }, `${r.name} 선택`)),
        h("td", null, h("div", { class: "strong" }, r.name), h("div", { class: "small muted mono" }, r.shop_id || DASH)),
        h("td", { class: "num strong" }, won(r.receivable)),
        h("td", { class: "num" }, `${num(r.payments)}건`),
        h("td", { class: "nowrap" }, day(r.oldest_unsettled_at)),
        h("td", null, r.held ? [chip("보류", "warn"), h("div", { class: "small muted" }, "이용 정지 중 — 해제 뒤 정산")] : chip("정산 가능", "ok")));
    });

    settle.addEventListener("click", () => {
      const ids = pending.filter((r) => selected.has(r.shop_id)).map((r) => r.shop_id);
      const total = ids.reduce((s, id) => s + byShop[id].receivable, 0);
      act(ctx, settle, {
        title: "선택한 가맹점을 정산할까요?",
        body: [h("p", { class: "strong" }, `${num(ids.length)}곳 ${won(total)}을 원화로 이체했다고 기록합니다(모의 이체 번호).`),
          h("p", null, "체인에 가맹점마다 정산 기록이 남고 대기액이 0이 됩니다. 그사이 결제가 더 들어온 가맹점은 그 행만 실패합니다."),
          h("ul", { class: "small" }, ids.map((id) => h("li", null, `${byShop[id].name} · ${won(byShop[id].receivable)}`)))],
        okLabel: "정산",
      }, () => api.post("/api/admin/operator/settlements", { items: ids.map((id) => ({ shop_id: id, expected_amount: byShop[id].receivable })) }),
      (out) => {
        const names = {};
        ids.forEach((id) => { names[id] = byShop[id].name; });
        S.lastSettle = { path: ctx.path, out, names };
        const t = out.totals || {};
        const okN = (out.results || []).filter((x) => x.ok).length;
        return { parts: [`${num(okN)}곳 ${won(t.settled)}을 정산했습니다`, `묶음 ${out.batch_id}`, t.failed ? `${num(t.failed)}곳 실패` : null] };
      });
    });

    let lastBlock = null;
    if (S.lastSettle && S.lastSettle.path === ctx.path) {
      const { out, names } = S.lastSettle;
      lastBlock = h("section", { class: "stack tight" }, h("h2", null, `이번 정산 결과 · ${out.batch_id}`),
        table([{ label: "가맹점" }, { label: "결과" }, { label: "금액", cls: "num" }, { label: "모의 이체 번호" }, { label: "처리 기록·사유" }],
          (out.results || []).map((x) => h("tr", { testid: "settle-result-row", class: x.ok ? null : "failed" },
            h("td", null, names[x.shop_id] || x.shop_id),
            h("td", null, x.ok ? chip("성공", "ok") : chip("실패", "fail")),
            h("td", { class: "num" }, x.ok ? won(x.amount) : DASH),
            h("td", { class: "mono small" }, x.krw_ref || DASH),
            h("td", { class: "small" }, x.ok ? txNode(x.tx) : msg(x.error || {})))), { dense: true, caption: "이번 정산 결과" }));
    }

    const history = data.history || [];
    const t = data.totals || {};
    fill(box,
      lastBlock,
      h("section", { class: "stack tight" },
        h("div", { class: "spread wrap" }, h("h2", null, `정산 대기 ${won(t.pending)}`), h("div", { class: "row" }, summary, settle)),
        pending.length
          ? table([{ label: h("span", null, all, h("label", { for: "settle-all", class: "sr-only" }, "정산 가능한 가맹점 모두 선택")) }, { label: "가맹점" }, { label: "대기액", cls: "num" }, { label: "결제", cls: "num" }, { label: "가장 오래된 미정산 결제" }, { label: "상태" }], rows, { caption: "정산 대기" })
          : empty("정산 대기액이 있는 가맹점이 없습니다.")),
      h("section", { class: "stack tight" },
        h("h2", null, `정산 내역 ${won(t.settled)}`),
        history.length
          ? table([{ label: "정산일" }, { label: "가맹점" }, { label: "금액", cls: "num" }, { label: "모의 이체 번호" }, { label: "담당자" }, { label: "처리 기록" }],
            history.map((x) => h("tr", { testid: `row-${x.tx}` },
              h("td", { class: "nowrap" }, when(x.at)), h("td", null, x.name || x.shop_id), h("td", { class: "num" }, won(x.amount)),
              h("td", { class: "mono small" }, x.krw_ref || DASH), h("td", { class: "small" }, x.staff || DASH), h("td", { class: "small" }, txNode(x.tx)))), { caption: "정산 내역" })
          : empty("아직 정산한 내역이 없습니다.")));
    sync();
  }

  // ── 사업 종료 ─────────────────────────────────────────────

  async function viewProgram(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack loose" }, loading());
    body.append(box);
    let p;
    try {
      p = await programInfo(true);
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const advance = p.local ? h("button", { type: "button", class: "btn danger", testid: "action-advance", disabled: p.ended }, "시연: 체인 시각을 종료일 뒤로") : null;
    const burn = h("button", { type: "button", class: "btn primary", testid: "action-burn", disabled: !p.ended || !p.outstanding }, "미사용 잔액 소각");
    const pub = p.public_demo && p.public_demo.enabled ? p.public_demo : null;   // 공개 시연 서버(여러 방문자가 한 세계를 씀)
    if (advance) {
      advance.addEventListener("click", () => act(ctx, advance, {
        title: "체인 시각을 사업 종료일 뒤로 옮길까요?",
        body: pub
          ? [h("p", { class: "strong" }, "공개 시연 서버입니다. 지금 접속한 모든 방문자의 시민 앱·단말·콘솔이 사업 종료 상태가 됩니다."),
            h("p", null, pub.end_reset_minutes
              ? `${num(pub.end_reset_minutes)}분 뒤 시연 세계가 자동으로 처음 상태로 돌아갑니다(대구시 담당자는 바로 초기화할 수 있습니다).`
              : "대구시 담당자가 [시연 초기화]를 누르거나 다음 자동 초기화 때까지 이 상태가 이어집니다.")]
          : [h("p", { class: "strong" }, "되돌릴 수 없습니다. 이 서버의 모든 화면(/demo 포함)에서 사업이 끝난 상태가 됩니다. 처음부터 하려면 서버를 다시 켜야 합니다."),
            h("p", { class: "muted small" }, "로컬 시연 체인에서만 할 수 있습니다.")],
        checks: pub ? [{ name: "public", label: "모든 방문자의 시연이 사업 종료 상태가 되는 것을 압니다", required: true, testid: "confirm-public" }] : undefined,
        okLabel: "종료일 뒤로 옮기기", danger: true,
      }, () => api.post("/api/admin/operator/program/advance-to-end", pub ? { confirm_public: true } : {}),
      () => ({ parts: ["체인 시각을 사업 종료일 뒤로 옮겼습니다", "사업 기간이 끝났습니다"] })));
    }
    burn.addEventListener("click", () => act(ctx, burn, {
      title: "쓰지 않은 지원금을 소각할까요?",
      body: [h("p", { class: "strong" }, `남은 지원금 ${won(p.outstanding)}(수급 주소 ${num(p.beneficiaries)}곳)을 소각(반납)합니다. 되돌릴 수 없습니다.`)],
      okLabel: "소각", danger: true,
    }, () => api.post("/api/admin/operator/program/burn", {}),
    (out) => ({ parts: [`미사용 잔액 ${won(out.burned)}을 소각(반납)했습니다`, `주소 ${num(out.addresses)}곳`], tx: out.tx })));

    fill(box,
      h("div", { class: "figures" },
        statFigure("사업 종료일", U.fullDate(p.valid_until), "program-end"),
        statFigure(p.ended ? "상태" : "남은 기간", p.ended ? "사업 기간이 끝났습니다" : `${num(p.days_left)}일 남음`, "program-left"),
        statFigure("유통 잔액", won(p.outstanding), "program-outstanding"),
        statFigure("수급 주소", `${num(p.beneficiaries)}곳`, "program-beneficiaries"),
        statFigure("소각 누계", won(p.expired_total), "program-expired")),
      h("section", { class: "card stack" },
        h("h2", null, "종료 처리"),
        p.local
          ? h("p", null, "시연에서는 체인 시각을 종료일 뒤로 옮겨 사업 종료를 보입니다. 되돌릴 수 없으니 시연의 맨 끝에만 하세요.")
          : h("p", { class: "banner info" }, "테스트넷에서는 체인 시각을 옮길 수 없습니다. 종료일이 지난 뒤 [미사용 잔액 소각]을 누르세요."),
        h("div", { class: "row" }, advance, burn),
        !p.ended ? h("p", { class: "small muted" }, MESSAGES.ProgramNotEnded) : !p.outstanding ? h("p", { class: "small muted" }, "소각할 잔액이 없습니다.") : null));
  }

  // ════════════════════════════════════════════════════════
  // 대구시 (city) · 예산(공용)
  // ════════════════════════════════════════════════════════

  function meter(ratio) {
    const bar = h("span", { class: "meter-fill" });
    bar.style.width = `${Math.min(100, Math.max(0, Number(ratio || 0) * 100)).toFixed(2)}%`;
    return h("span", { class: "meter", "aria-hidden": "true" }, bar);
  }

  function figure(id, label, big, lines, note, extra) {
    return h("article", { class: "figure card", testid: `budget-figure-${id}` },
      h("h3", { class: "figure-label" }, label),
      big !== null && big !== undefined ? h("p", { class: "figure-big" }, big) : null,
      extra || null,
      (lines || []).filter(Boolean).map((l) => h("p", { class: "figure-line" }, l)),
      note ? h("p", { class: "figure-note small muted" }, note) : null);
  }

  function budgetFigures(b) {
    const f = {};
    (b.figures || []).forEach((x) => { f[x.id] = x; });
    const cards = [];
    if (f.budget_use) {
      const x = f.budget_use;
      cards.push(figure("budget_use", x.label, pct(x.ratio, 1),
        [h("span", null, h("span", { class: "muted" }, "지급 / 예산 "), `${won(x.granted)} / ${won(x.budget)}`), `남은 예산 ${won(x.remaining)}`], x.note, meter(x.ratio)));
    }
    if (f.by_type) {
      const x = f.by_type;
      const items = x.items || [];
      cards.push(figure("by_type", x.label, items.length ? `${items[0].type} ${pct(items[0].share, 0)}` : null,
        items.length ? [] : ["아직 결제가 없습니다."], null,
        items.length ? h("ul", { class: "shares" }, items.map((it) => h("li", null,
          h("span", { class: "share-name" }, it.type), meter(it.share), h("span", { class: "share-val num" }, `${pct(it.share, 0)} · ${won(it.amount)}`)))) : null));
    }
    if (f.aged_receivable) {
      const x = f.aged_receivable;
      cards.push(figure("aged_receivable", x.label, won(x.amount), [`가맹점 ${num(x.merchants)}곳`]));
    }
    if (f.held_receivable) {
      const x = f.held_receivable;
      cards.push(figure("held_receivable", x.label, won(x.amount), [`가맹점 ${num(x.merchants)}곳`]));
    }
    return h("div", { class: "figures" }, cards);
  }

  function checksTable(checks, drill) {
    return table([{ label: "대조식" }, { label: "이벤트 합계", cls: "num" }, { label: "컨트랙트 값", cls: "num" }, { label: "결과" }, { label: "근거" }].concat(drill ? [{ label: "이벤트 보기" }] : []),
      (checks || []).map((c) => h("tr", { testid: `check-${c.id}` },
        h("td", null, c.label),
        h("td", { class: "num" }, won(c.left)),
        h("td", { class: "num" }, won(c.right)),
        h("td", null, c.ok ? bool(true, "맞음") : h("span", null, bool(false, "다름"), h("div", { class: "small" }, `차이 ${won(Math.abs(c.left - c.right))}`))),
        h("td", { class: "small muted" }, c.source),
        drill ? h("td", null, drill(c)) : null)), { dense: true, caption: "장부 대조식" });
  }

  function integrityLine(integ, forAudit) {
    const checks = integ.checks || [];
    const diff = checks.filter((c) => !c.ok).reduce((s, c) => s + Math.abs(c.left - c.right), 0);
    const text = integ.ok
      ? "장부 정합성 ✓ (지급·결제·정산·소각 이벤트와 컨트랙트 합계가 맞습니다)"
      : `장부 정합성 ✕ — 차이 ${won(diff)}${forAudit ? "" : " · 감사 메뉴에서 확인하세요"}`;
    return h("details", { class: "integrity " + (integ.ok ? "ok" : "fail"), testid: "ledger-integrity", open: forAudit || !integ.ok ? true : null },
      h("summary", null, text),
      forAudit ? null : checksTable(checks));
  }

  async function viewBudget(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack loose" }, loading());
    body.append(box);
    let b;
    try {
      b = await api.get("/api/admin/budget");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const t = b.totals || {};
    fill(box,
      budgetFigures(b),
      integrityLine(b.integrity || { ok: true, checks: [] }, false),
      h("p", { class: "small muted" }, `기준 블록 ${num(b.as_of_block)} · 체인 시각 ${when(b.chain_now)} · 지급 ${won(t.granted)} · 결제 ${won(t.paid)} · 정산 ${won(t.settled)} · 소각 ${won(t.expired)}`));
  }

  async function viewIssuers(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack" }, loading());
    body.append(box);
    let data;
    try {
      data = await api.get("/api/admin/city/issuers");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const rows = (data.items || []).map((it) => {
      const btn = it.active
        ? h("button", { type: "button", class: "btn danger small", testid: "action-issuer-suspend" }, "정지…")
        : h("button", { type: "button", class: "btn primary small", testid: "action-issuer-resume" }, "재개…");
      let guard = null;
      btn.addEventListener("click", () => act(ctx, btn, it.active ? (guard = publicGuard("지금 접속한 모든 방문자의 지원 신청·결제가 멈춥니다.", restoreLater("재개합니다")), {
        title: `${it.name} — 신뢰 목록에서 정지할까요?`,
        body: [h("p", { class: "strong" }, "정지하면 서구청 증명으로 하는 지원 신청·결제가 모두 멈추고, 서구청의 폐기도 막힙니다."),
          h("p", { class: "muted small" }, "재개하면 다시 쓸 수 있습니다."), ...(guard ? guard.body : [])],
        fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", placeholder: "예: 발급 절차 점검" }],
        checks: guard ? guard.checks : undefined,
        okLabel: "정지", danger: true,
      }) : {
        title: `${it.name} — 다시 신뢰 목록에 올릴까요?`,
        body: [h("p", null, "재개하면 서구청 증명으로 하는 지원 신청·결제와 폐기가 다시 됩니다.")],
        fields: [{ name: "note", label: "사유", required: true, minLength: 5, multiline: true, rows: 2, testid: "reason-input", placeholder: "예: 점검 완료" }],
        okLabel: "재개",
      }, (ans) => api.post(url("/api/admin/city/issuers", it.kid, it.active ? "suspend" : "resume"),
        it.active ? { note: ans.values.note, confirm_public: !!guard } : { note: ans.values.note }),
      (out) => ({ parts: [out.active ? "발급기관을 다시 신뢰 목록에 올렸습니다" : "발급기관을 신뢰 목록에서 정지했습니다", it.name], tx: out.tx })));
      return h("tr", { testid: `row-${it.kid}` },
        h("td", null, h("div", { class: "strong" }, it.name),
          // 관리 계정·등록 블록은 판단에 필요한 정보가 아니라 펼쳐 보는 기술 정보로 둔다
          h("details", { class: "small muted" }, h("summary", null, "기술 정보"),
            h("div", { class: "mono" }, `식별자 ${it.kid}`),
            h("div", { class: "mono", title: it.controller }, `관리 계정 ${hex(it.controller)}`),
            it.registered_block === null || it.registered_block === undefined ? null : h("div", null, `등록 블록 ${num(it.registered_block)}`))),
        h("td", null, it.active ? chip("신뢰", "ok") : chip("정지", "fail")),
        h("td", { class: "mono small", title: it.current_key }, hex(it.current_key)),
        h("td", { class: "num" }, it.valid_credentials === null || it.valid_credentials === undefined ? DASH : `${num(it.valid_credentials)}건`),
        h("td", { class: "actions-cell" }, btn));
    });
    fill(box,
      rows.length
        ? table([{ label: "기관" }, { label: "상태" }, { label: "지금 서명키" }, { label: "유효 증명", cls: "num" }, { label: "조치", cls: "sr-head" }], rows, { caption: "발급기관 신뢰 목록" })
        : empty("신뢰 목록에 등록된 발급기관이 없습니다."),
      h("p", { class: "small muted" }, "정지는 그 기관의 증명 전체에 바로 걸립니다. 지원 신청·결제·폐기가 모두 멈추므로 사유를 남기고, 점검이 끝나면 재개합니다."));
  }

  // ════════════════════════════════════════════════════════
  // 감사 (auditor) — 읽기 전용
  // ════════════════════════════════════════════════════════

  const EVENT_LABEL = { Granted: "지급", Rebound: "재연결" };
  const EXC_SHORT = { X1: "대장에 없는 근거 증명", X2: "지원 신청 기록 없음", X3: "폐기 전 재연결", X4: "서명 재검증 실패", X5: "지갑 키 다름" };
  const sinceText = (since) => (since ? `서버 시작(${when(since.at)}${since.block !== undefined ? ` · 블록 ${num(since.block)}` : ""}) 이후 기록` : "");

  async function viewExceptions(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack loose" }, loading());
    body.append(box);
    let d;
    try {
      d = await api.get("/api/admin/audit/exceptions");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const counts = d.counts || {};
    const total = Object.values(counts).reduce((s, n) => s + (Number(n) || 0), 0);
    const items = d.items || [];
    const labels = {};
    items.forEach((x) => { labels[x.kind] = x.label; });
    fill(box,
      h("section", { class: "todo-strip" },
        h("h2", { class: "todo-title" }, "확인할 일 ", h("span", { dataset: { todoTotal: "1" } }, `${num(total)}건`)),
        h("ul", { class: "todo-chips" }, h("li", null, h("a", { href: "#/audit/exceptions", class: "todo-chip" + (total ? " hot" : ""), testid: "todo-audit.exceptions" },
          h("span", null, "확인할 예외"), h("strong", { dataset: { todoCount: "audit.exceptions" } }, `${num(total)}건`)))),
        h("p", { class: "small muted" }, sinceText(d.since))),
      h("div", { class: "exc-kinds" }, Object.keys(EXC_SHORT).map((k) => h("div", { class: "exc-kind" + (counts[k] ? " hot" : ""), testid: `exception-kind-${k}` },
        h("span", { class: "exc-code mono" }, k), h("span", { class: "exc-label" }, labels[k] || EXC_SHORT[k]), h("span", { class: "exc-count num" }, `${num(counts[k])}건`)))),
      d.before_restart ? h("p", { class: "banner" }, `기관 기록 없음(서버 재시작 전) ${num(d.before_restart)}건 — 서버를 켜기 전의 지급이라 예외로 세지 않습니다.`) : null,
      items.length
        ? table([{ label: "예외" }, { label: "블록", cls: "num" }, { label: "종류" }, { label: "가명 주소" }, { label: "금액", cls: "num" }, { label: "근거 증명" }, { label: "추적", cls: "sr-head" }],
          items.map((x) => h("tr", { testid: "exception-row" },
            h("td", null, h("span", { class: "mono strong" }, x.kind), " ", x.label),
            h("td", { class: "num" }, num(x.block)),
            h("td", null, EVENT_LABEL[x.event] || x.event),
            h("td", { class: "mono" }, hex(x.address)),
            h("td", { class: "num" }, won(x.amount)),
            h("td", { class: "mono small" }, x.status_idx !== null && x.status_idx !== undefined ? `#${x.status_idx}` : "해석 불가"),
            h("td", null, h("a", { class: "btn ghost small", href: url("#/audit/grants", { tx: x.tx }) }, "추적")))), { caption: "확인할 예외" })
        : h("p", { class: "banner ok" }, "확인할 예외가 없습니다. 모든 지급·재연결에 발급대장 항목과 지원 신청 기록이 있고 서명 재검증이 맞습니다."));
  }

  async function viewAuditGrants(params, ctx, key) {
    const qy = ctx.query;
    if (qy.tx) S.sel[key] = qy.tx;
    const kind = ["Granted", "Rebound"].includes(qy.kind) ? qy.kind : "";
    const body = screen(ctx, key, [refreshButton()]);
    const kindSel = h("select", { id: "g-kind" }, [["", "종류 전체"], ["Granted", "지급"], ["Rebound", "재연결"]].map(([v, l]) => h("option", { value: v }, l)));
    kindSel.value = kind;
    const addr = h("input", { type: "search", id: "g-addr", value: qy.address || "", placeholder: "가명 주소 0x…", maxlength: 42 });
    const from = h("input", { type: "number", id: "g-from", value: qy.from_block || "", placeholder: "시작 블록", min: 0, inputmode: "numeric" });
    const to = h("input", { type: "number", id: "g-to", value: qy.to_block || "", placeholder: "끝 블록", min: 0, inputmode: "numeric" });
    const form = h("form", { class: "searchbar", role: "search" },
      h("label", { for: "g-kind", class: "sr-only" }, "종류"), kindSel,
      h("label", { for: "g-addr", class: "sr-only" }, "가명 주소"), addr,
      h("label", { for: "g-from", class: "sr-only" }, "시작 블록"), from,
      h("label", { for: "g-to", class: "sr-only" }, "끝 블록"), to,
      h("button", { type: "submit", class: "btn" }, "거르기"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      R.go(url("#/audit/grants", { kind: kindSel.value, address: addr.value.trim(), from_block: from.value, to_block: to.value }));
    });
    const listBox = h("div", { class: "stack" }, loading());
    const detailBox = h("div", { class: "detail-card" }, empty("지급·재연결 한 건을 고르면 근거 증명과 신청 기록을 따라갑니다."));
    body.append(form, split(listBox, detailBox));
    let data;
    try {
      data = await api.get(url("/api/admin/audit/grants", { kind, address: qy.address, from_block: qy.from_block, to_block: qy.to_block }));
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(listBox, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const rows = (data.items || []).map((g) => selRow("grant-trace-row", S.sel[key] === g.tx, () => select(g.tx), [
      h("td", { class: "nowrap" }, h("div", { class: "num" }, `블록 ${num(g.block)}`), h("div", { class: "small muted" }, when(g.at))),
      h("td", null, h("div", null, EVENT_LABEL[g.event] || g.event), sourceChip(g.source)),
      h("td", { class: "mono small" }, g.event === "Rebound" && g.from && g.from !== g.address ? [h("div", null, hex(g.from)), h("div", null, `→ ${hex(g.address)}`)] : hex(g.address)),
      h("td", { class: "num" }, won(g.amount)),
      h("td", null, g.before_restart ? chip("재시작 전", "") : g.exceptions && g.exceptions.length ? h("span", { class: "row tight" }, g.exceptions.map((x) => chip(x, "fail"))) : bool(true, "없음")),
      h("td", null, bool(!!g.privacy_check, "통과", "확인 필요")),
    ], `${EVENT_LABEL[g.event] || g.event} 블록 ${g.block}`));
    rows.forEach((tr, i) => tr.setAttribute("data-tx", data.items[i].tx));
    fill(listBox, rows.length
      ? table([{ label: "블록·시각" }, { label: "종류·출처" }, { label: "가명 주소" }, { label: "금액", cls: "num" }, { label: "예외" }, { label: "공개 기록 형식" }], rows, { caption: "지급·재연결" })
      : empty("조건에 맞는 지급·재연결이 없습니다."),
    h("p", { class: "small muted" }, "공개 기록 형식: 체인에 남은 인자가 주소·해시·숫자·참거짓뿐인지(이름 같은 글자가 없는지) 확인합니다."));

    function select(tx) {
      S.sel[key] = tx;
      listBox.querySelectorAll("tr[data-tx]").forEach((tr) => tr.setAttribute("aria-selected", String(tr.getAttribute("data-tx") === tx)));
      loadDetail(tx);
      revealDetail(detailBox);
    }
    async function loadDetail(tx) {
      fill(detailBox, loading());
      let d;
      try {
        d = await api.get(url("/api/admin/audit/grants", tx));
      } catch (e) {
        if (e.status === 401 || !ctx.alive()) return;
        fill(detailBox, errorBox(e));
        return;
      }
      if (!ctx.alive() || S.sel[key] !== tx) return;
      fill(detailBox, grantDetail(d));
    }
    if (S.sel[key]) loadDetail(S.sel[key]);
  }

  function grantDetail(d) {
    const led = d.ledger;
    const app = d.application;
    const now = d.credential_now;
    return h("div", { class: "stack", testid: "grant-detail" },
      h("header", { class: "detail-head" },
        h("div", { class: "spread" }, h("h2", null, `${EVENT_LABEL[d.event] || d.event} ${won(d.amount)}`), sourceChip(d.source)),
        h("p", { class: "muted small" }, `블록 ${num(d.block)} · ${when(d.at)} · 가명 주소 `, h("span", { class: "mono" }, hex(d.address))),
        d.exceptions && d.exceptions.length ? h("p", { class: "row tight" }, d.exceptions.map((x) => chip(`${x} ${EXC_SHORT[x] || ""}`, "fail"))) : null),
      section("① 근거 증명과 발급대장",
        dl([
          ["근거 증명", d.status_idx !== null && d.status_idx !== undefined ? `#${d.status_idx}` : "호출 내용 해석 불가"],
          ["발급대장", led ? `승인 ${led.approved_by || DASH} · ${when(led.issued_at)}` : h("span", { class: "fail-text" }, d.before_restart ? "기관 기록 없음(서버 재시작 전)" : "발급대장에 없음")],
          led ? ["사업 회차", periodText(led.period)] : null,
          led ? ["출처", sourceChip(led.source || "app")] : null,
        ])),
      section("② 그 증명의 지금 상태",
        now ? dl([["폐기", now.revoked ? h("span", { class: "fail-text" }, "폐기됨") : "유효"], ["서명키", now.key_trusted ? "신뢰" : h("span", { class: "fail-text" }, "신뢰 목록에서 빠짐")]]) : empty("상태를 확인할 수 없습니다(근거 증명 해석 불가).")),
      section("③ iM뱅크 지원 신청 기록과 재검증",
        app ? dl([
          ["신청", `${app.app_id} · ${when(app.at)} · ${(APP_RESULT[app.result] || [app.result])[0]}`],
          ["주소 서명", bool(app.address_signature_ok)],
          ["보유자 서명(KB-JWT)", bool(app.kb_signature_ok)],
          ["번호 끝 주소 = 지급 주소", bool(app.nonce_address_ok)],
          ["발급대장 지갑 키 일치", bool(app.holder_key_matches_ledger)],
        ]) : h("p", { class: d.source === "demo" ? "muted" : "fail-text" }, d.source === "demo" ? "통합 시연 화면(/demo)의 지급이라 지원 신청 기록이 없습니다." : "지원 신청 기록이 없습니다.")),
      section("④ 같은 가명 번호의 주소 이동",
        d.moves && d.moves.length
          ? h("ul", { class: "moves" }, d.moves.map((m) => h("li", { class: "mono small" }, `${hex(m.from)} → ${hex(m.to)} · 블록 ${num(m.block)}`)))
          : empty("주소 이동이 없습니다.")),
      section("⑤ 처리 기록",
        h("p", { class: "mono small wrap-all" }, d.tx),
        d.explorer ? h("p", null, h("a", { href: d.explorer, target: "_blank", rel: "noopener noreferrer" }, "탐색기에서 보기")) : null));
  }

  const ACTION_LABEL = {
    "issuer.approve": "발급 승인", "issuer.approve_after_revoke": "판정과 다르게 승인", "issuer.reject": "반려",
    "issuer.stop_previous": "분실 신고 접수", "issuer.revoke": "폐기", "issuer.rotate_key": "서명키 교체", "issuer.retire_key": "과거 서명키 폐기",
    "operator.scan": "결제 분석", "operator.suspend": "가맹점 정지", "operator.restore": "정지 해제", "operator.uphold": "정지 유지",
    "operator.appeal_received": "소명 접수", "operator.dismiss": "이상 없음", "operator.settle": "정산",
    "operator.advance": "시연: 체인 시각 이동", "operator.burn": "미사용 잔액 소각",
    "city.issuer_suspend": "발급기관 정지", "city.issuer_resume": "발급기관 재개",
  };
  const DEMO_ACTION = {
    reset: "처음부터 다시", issue: "발급", enroll: "지원 신청", pay: "결제", revoke: "폐기", end_program: "사업 종료",
    rotate_key: "서명키 교체", retire_key: "서명키 폐기", simulate: "모의 거래 준비", scan: "결제 분석", suspend: "가맹점 정지", restore: "정지 해제",
  };
  const ACTION_ROLE = { issuer: "서구청", operator: "iM뱅크", city: "대구시", demo: "통합 시연 화면" };
  function actionLabel(a) {
    if (ACTION_LABEL[a]) return ACTION_LABEL[a];
    if (String(a).startsWith("demo.")) return `통합 시연 화면 조치 · ${DEMO_ACTION[a.slice(5)] || a.slice(5)}`;
    return a;
  }

  // 조치 기록의 글 칸은 조치마다 뜻이 다르다 — 대상자에게 알린 사유인지, 기관 안의 내부 메모인지, 처리 내용인지 줄마다 밝힌다
  const NOTE_KIND = {
    "issuer.reject": "알린 사유", "issuer.stop_previous": "알린 사유", "issuer.revoke": "알린 사유",
    "issuer.approve_after_revoke": "내부 메모", "issuer.rotate_key": "내부 메모", "issuer.retire_key": "내부 메모",
    "operator.suspend": "내부 메모", "operator.restore": "내부 메모", "operator.dismiss": "내부 메모",
    "operator.appeal_received": "내부 메모", "operator.uphold": "내부 메모",
    "city.issuer_suspend": "내부 메모", "city.issuer_resume": "내부 메모",
  };
  function noteCell(a) {
    if (!a.note) return DASH;
    const kind = NOTE_KIND[a.action] || "처리 내용";
    return [h("span", { class: "note-kind muted" }, `${kind} `), a.note];
  }

  async function viewActions(params, ctx, key) {
    const role = ["issuer", "operator", "city", "demo"].includes(ctx.query.role) ? ctx.query.role : "";
    const action = ctx.query.action || "";
    const body = screen(ctx, key, [refreshButton()]);
    const roleSel = h("select", { id: "a-role" }, [["", "기관 전체"]].concat(Object.entries(ACTION_ROLE)).map(([v, l]) => h("option", { value: v }, l)));
    roleSel.value = role;
    const actSel = h("select", { id: "a-action" }, [["", "조치 전체"]].concat(Object.entries(ACTION_LABEL)).map(([v, l]) => h("option", { value: v }, l)));
    actSel.value = ACTION_LABEL[action] ? action : "";
    const form = h("form", { class: "searchbar", role: "search" },
      h("label", { for: "a-role", class: "sr-only" }, "기관"), roleSel,
      h("label", { for: "a-action", class: "sr-only" }, "조치"), actSel,
      h("button", { type: "submit", class: "btn" }, "거르기"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      R.go(url("#/audit/actions", { role: roleSel.value, action: actSel.value }));
    });
    const box = h("div", { class: "stack" }, loading());
    body.append(form, box);
    let d;
    try {
      d = await api.get(url("/api/admin/audit/actions", { role, action: ACTION_LABEL[action] ? action : "" }));
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const rows = (d.items || []).map((a) => h("tr", { testid: "action-log-row" },
      h("td", { class: "nowrap" }, when(a.at)),
      h("td", null, ACTION_ROLE[a.role] || a.role),
      h("td", null, a.staff || DASH),
      h("td", { class: "strong" }, actionLabel(a.action)),
      h("td", { class: "small mono" }, a.target || DASH),
      h("td", { class: "small" }, noteCell(a)),
      h("td", { class: "small" }, txNode(a.tx) || DASH)));
    const unrecorded = (d.unrecorded || []).map((u) => h("tr", { testid: "action-log-row", class: "unrecorded" },
      h("td", { class: "nowrap" }, when(u.at)),
      h("td", null, DASH),
      h("td", { class: "fail-text" }, u.label),
      h("td", { class: "strong" }, u.action || u.event),
      h("td", { class: "small" }, `블록 ${num(u.block)}`),
      h("td", null, DASH),
      h("td", { class: "small" }, txNode(u.tx))));
    fill(box,
      h("p", { class: "table-note" }, `${sinceText(d.since)} · 담당자 이름은 로그인 때 직접 적은 값입니다`),
      rows.length || unrecorded.length
        ? table([{ label: "시각" }, { label: "기관" }, { label: "담당자" }, { label: "조치" }, { label: "대상" }, { label: "사유·메모" }, { label: "처리 기록" }], rows.concat(unrecorded), { caption: "관리 조치 기록" })
        : empty("아직 관리 조치가 없습니다."),
      unrecorded.length ? h("p", { class: "small muted" }, "체인에는 조치가 있는데 맞는 담당자 기록이 없는 줄은 서버를 다시 켜기 전의 조치이거나 이 서버 밖에서 한 조치입니다.") : null);
  }

  async function viewAuditLedger(params, ctx, key) {
    const body = screen(ctx, key, [refreshButton()]);
    const box = h("div", { class: "stack loose" }, loading());
    const events = h("section", { class: "stack tight", id: "events", "aria-live": "polite" });
    body.append(box, events);
    let b;
    try {
      b = await api.get("/api/admin/budget");
    } catch (e) {
      if (e.status !== 401 && ctx.alive()) fill(box, errorBox(e));
      return;
    }
    if (!ctx.alive()) return;
    const DRILL = { supply: ["Granted", "Paid", "Expired"], expired: ["Expired"], receivable: ["Paid", "Settled"] };
    const EV = { Granted: "지급", Paid: "결제", Expired: "소각", Settled: "정산" };
    const drill = (c) => h("div", { class: "row tight" }, (DRILL[c.id] || []).map((ev) => {
      const btn = h("button", { type: "button", class: "btn ghost small", testid: `events-${c.id}-${ev}` }, EV[ev] || ev);
      btn.addEventListener("click", () => busy(btn, () => loadEvents(ev)));
      return btn;
    }));
    const integ = b.integrity || { ok: true, checks: [] };
    const c = b.counts || {};
    fill(box,
      budgetFigures(b),
      h("section", { class: "stack tight" },
        h("h2", null, "세 대조식"),
        integrityLine(integ, true),
        checksTable(integ.checks, drill),
        h("p", { class: "small muted" }, `기준 블록 ${num(b.as_of_block)} · 체인 시각 ${when(b.chain_now)} · 지급 ${num(c.grants)}건 · 재연결 ${num(c.rebinds)}건 · 결제 ${num(c.payments)}건 · 정산 ${num(c.settlements)}건 · 소각 ${num(c.burns)}건`)));

    async function loadEvents(ev) {
      fill(events, loading("이벤트를 불러오는 중…"));
      let d;
      try {
        d = await api.get(url("/api/admin/audit/events", { event: ev, to_block: b.as_of_block }));
      } catch (e) {
        if (e.status !== 401 && ctx.alive()) fill(events, errorBox(e));
        return;
      }
      if (!ctx.alive()) return;
      const s = d.summary || {};
      const items = d.items || [];
      fill(events,
        h("h2", null, `${EV[ev] || ev} 이벤트 ${num(items.length)}건`),
        h("p", { class: "small muted" }, `블록 ${num(s.from_block)}–${num(s.to_block)} · 트랜잭션 ${num(s.tx_count)}건 중 공개 기록 형식 통과 ${num(s.privacy_passed)}건`),
        items.length
          ? table([{ label: "블록", cls: "num" }, { label: "시각" }, { label: "이벤트" }, { label: "인자" }, { label: "공개 기록 형식" }, { label: "처리 기록" }],
            items.map((x) => h("tr", { testid: "event-row" },
              h("td", { class: "num" }, num(x.block)),
              h("td", { class: "nowrap" }, when(x.at)),
              h("td", null, `${EV[x.event] || x.event}`, h("div", { class: "small muted mono" }, x.event)),
              h("td", { class: "small mono" }, argsText(x.args)),
              h("td", null, bool(!!x.privacy_check, "주소·숫자만", "확인 필요")),
              h("td", { class: "small" }, txNode({ hash: x.tx, explorer: x.explorer })))), { dense: true, scroll: true, caption: "이벤트 목록" })
          : empty("이 이벤트가 없습니다."));
      events.scrollIntoView({ block: "start", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
  }

  function argsText(args) {
    return Object.entries(args || {}).map(([k, v]) => {
      let s = v;
      if (typeof v === "string" && /^0x[0-9a-fA-F]{12,}$/.test(v)) s = hex(v);
      else if (typeof v === "number" || (typeof v === "string" && /^\d+$/.test(v))) s = num(v);
      else if (typeof v === "boolean") s = v ? "true" : "false";
      return `${k} ${s}`;
    }).join(" · ");
  }

  // ── 시작 ─────────────────────────────────────────────────

  const ROUTES = {
    "#/login": viewLogin,
    "#/issuer/requests": need(viewIssuerRequests),
    "#/issuer/ledger": need(viewIssuerLedger),
    "#/issuer/keys": need(viewIssuerKeys),
    "#/operator/today": need(viewToday),
    "#/operator/applications": need(viewApplications),
    "#/operator/grants": need(viewGrants),
    "#/operator/review": need(viewReview),
    "#/operator/merchants": need(viewMerchants),
    "#/operator/settlement": need(viewSettlement),
    "#/operator/program": need(viewProgram),
    "#/city/today": need(viewToday),
    "#/city/budget": need(viewBudget),
    "#/city/issuers": need(viewIssuers),
    "#/audit/exceptions": need(viewExceptions),
    "#/audit/grants": need(viewAuditGrants),
    "#/audit/actions": need(viewActions),
    "#/audit/ledger": need(viewAuditLedger),
  };

  async function boot() {
    document.body.append(h("div", { id: "live", class: "sr-only", role: "status", "aria-live": "polite" }));
    U.onApiError((e) => {
      if (e.status === 401 && S.me) {
        // 세션 만료 · 시연 환경 초기화(/demo 의 처음부터 다시) — 로그인 화면으로
        S.me = null;
        S.result = null;
        S.notice = SESSION_GONE;
        stopPoll();
        if (R) R.go("#/login");
      }
    });
    try {
      S.me = await api.get("/api/admin/me");
    } catch (e) {
      S.me = null;
      if (e.code === "SESSION_EXPIRED") S.notice = SESSION_GONE;
      else if (e.code !== "AUTH_REQUIRED") S.notice = msg(e);
    }
    R = U.router(ROUTES, {
      fallback: S.me ? firstHash() : "#/login",
      onError: (e) => {
        if (e && e.status === 401) return;
        const m = main();
        if (m) m.append(errorBox(e));
      },
    });
    const cur = window.location.hash;
    if (!cur || cur === "#" || cur === "#/" || !ROUTES[cur.split("?")[0]]) {
      window.history.replaceState(null, "", S.me ? firstHash() : "#/login");
    } else if (!S.me && cur.split("?")[0] !== "#/login") {
      window.history.replaceState(null, "", "#/login");
    }
    if (S.me) startPoll();
    await R.start();
  }

  boot();
})();

/* 대구 증명지갑 — 시민 앱(/app) · 관리자 콘솔(/admin) · 가맹점 단말(/pos)이 함께 쓰는 화면 도우미. 전역 `DaeguUI`.
 *
 * 기존 통합 화면(app/web/demo/app.js)의 h()·fill()·api()·toast() 를 옮겨 다듬고, 확인창·해시 라우터·폴링을 더했다(설계 3.1).
 * 빌드 단계가 없으므로 일반 <script> 로 부른다: <script src="/static/shared/ui.js"></script>
 *
 * CSP(script-src 'self'; style-src 'self') 를 지킨다:
 *   - DOM 은 textContent 로만 채운다. h() 는 innerHTML 을 받지 않는다.
 *   - style="" 속성을 만들지 않는다. h() 의 style 은 객체만 받아 CSSOM(el.style.x = …)으로 넣는다(CSP 허용).
 *
 * api() 의 오류 객체 규칙(세 앱이 같은 모양으로 처리한다):
 *   - 2xx 는 본문(객체)을 돌려준다. 업무상 거절(지원 신청 거절·결제 거절)은 200 + {ok:false, error:{code, message}} 이라
 *     던지지 않고 그대로 돌려준다 — 화면이 6단계 결과나 잔액을 함께 보여야 하기 때문이다(설계 5.1).
 *   - 4xx·5xx 는 ApiError 를 던진다: e.code(서버 error.code), e.message(서버 문구), e.status(HTTP 상태),
 *     e.data(응답 본문 전체), e.retryAfter(로그인 잠금 429 의 남은 초, 없으면 null).
 *   - 서버에 닿지 못하면 e.code = "NETWORK", e.status = 0. JSON 이 아닌 오류 응답은 e.code = "HTTP_<상태>".
 *   - 응답 객체에는 열거되지 않는 속성 receivedAt(performance.now(), ms)이 붙는다. 지갑이 challenge 의
 *     server_time + 경과 시간으로 iat 를 만들 때 쓴다(설계 6.1 — 폰 시계를 쓰지 않는다). JSON.stringify 에는 나오지 않는다.
 */
(function (global) {
  "use strict";

  const doc = global.document;

  // ── DOM ───────────────────────────────────────────────

  /** h("button", {class: "btn primary", onclick: fn, "data-testid": "start"}, "시작하기") */
  function h(tag, attrs, ...children) {
    const el = doc.createElement(tag);
    const later = [];   // value·checked 는 자식(<option>)을 붙인 뒤에 넣는다 — <select> 의 값이 사라지지 않게
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "innerHTML" || k === "outerHTML") throw new Error("h(): innerHTML 은 쓰지 않습니다(CSP · XSS).");
      if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (k === "class") el.className = v;
      else if (k === "testid") el.setAttribute("data-testid", v);
      else if (k === "style") {
        if (typeof v !== "object") throw new Error("h(): style 은 객체로만 넣습니다(style 속성은 CSP 가 막는다).");
        for (const [p, val] of Object.entries(v)) {
          if (p.startsWith("--")) el.style.setProperty(p, val);
          else el.style[p] = val;
        }
      } else if (k === "dataset") Object.assign(el.dataset, v);
      else if ((k === "value" || k === "checked") && k in el) later.push([k, v]);
      else el.setAttribute(k, v === true ? "" : v);
    }
    append(el, children);
    for (const [k, v] of later) el[k] = k === "checked" ? !!v : v;
    return el;
  }

  function append(el, children) {
    for (const c of [children].flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : doc.createTextNode(String(c)));
    }
    return el;
  }

  function fill(el, ...children) {
    el.replaceChildren(...[children].flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false)
      .map((c) => (c instanceof Node ? c : doc.createTextNode(String(c)))));
    return el;
  }

  const $ = (sel, root) => (root || doc).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || doc).querySelectorAll(sel));

  // ── 표시 형식 ─────────────────────────────────────────
  // 날짜는 한국 시간으로 보인다(기기 시간대가 달라도 서버의 "오늘 매출" 날짜와 맞게).

  const TZ = "Asia/Seoul";
  const won = (n) => `${Number(n || 0).toLocaleString("ko-KR")}원`;
  const num = (n) => Number(n || 0).toLocaleString("ko-KR");
  const short = (x, a = 6, b = 4) => (x && x.length > a + b + 2 ? `${x.slice(0, a)}…${x.slice(-b)}` : x);
  const asDate = (t) => new Date(Number(t) * 1000);
  /** 1791283200 → "10월 6일" */
  const date = (t) => asDate(t).toLocaleDateString("ko-KR", { month: "long", day: "numeric", timeZone: TZ });
  /** → "2027년 1월 4일" */
  const fullDate = (t) => asDate(t).toLocaleDateString("ko-KR", { year: "numeric", month: "long", day: "numeric", timeZone: TZ });
  const yearOf = (d) => d.toLocaleDateString("en-US", { year: "numeric", timeZone: TZ });
  /** 올해면 "10월 6일", 다른 해면 "2027년 1월 4일" — 해를 넘기는 기한(사업 종료일 등)을 지난 날짜로 읽지 않게 */
  const dateYear = (t) => (yearOf(asDate(t)) === yearOf(new Date()) ? date(t) : fullDate(t));
  /** → "14:05" */
  const clock = (t) => asDate(t).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TZ });
  /** → "14:05:12" */
  const time = (t) => asDate(t).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZone: TZ });
  /** → "10월 6일 14:05" */
  const dateTime = (t) => `${date(t)} ${clock(t)}`;
  /** → "2026-10-06" (단말 매출 조회의 date 인자) */
  const isoDate = (t) => asDate(t).toLocaleDateString("sv-SE", { timeZone: TZ });
  /** "482913" → "482 913" (결제 번호를 3자리씩 띄워 보인다) */
  const groupDigits = (s, n = 3) => String(s || "").replace(new RegExp(`(\\d{${n}})(?=\\d)`, "g"), "$1 ");

  /** 오류 코드 → 화면 문구. dict 는 코드별 문구(예: 시민 앱 messages.ko.json), vars 는 {prev}·{balance} 같은 자리 표시 값.
   *  dict 에 없으면 서버 message, 그것도 없으면 fallback. */
  function messageFor(err, dict, vars, fallback) {
    const code = err && (err.code || (err.error && err.error.code));
    const serverMessage = err && (err.message || (err.error && err.error.message));
    let text = (dict && code && dict[code]) || serverMessage || fallback || "지금은 처리할 수 없습니다. 잠시 뒤 다시 해 주세요.";
    const v = vars || {};
    text = String(text).replace(/\{(\w+)\}/g, (m, k) => (v[k] === undefined || v[k] === null ? m
      : (k === "balance" || k === "amount" ? num(v[k]) : String(v[k]))));
    return text;
  }

  // ── 서버 호출 ─────────────────────────────────────────

  class ApiError extends Error {
    constructor(code, message, status, data) {
      super(message);
      this.name = "ApiError";
      this.code = code;
      this.status = status;
      this.data = data === undefined ? null : data;
      const e = data && data.error;
      this.retryAfter = e && e.retry_after !== undefined ? Number(e.retry_after) : null;
    }
  }

  const NETWORK_MESSAGE = "지금은 처리할 수 없습니다. 잠시 뒤 다시 해 주세요.";
  const errorListeners = new Set();

  /** 모든 ApiError 를 던지기 전에 알린다(예: 관리자 콘솔이 401 이면 로그인 화면으로). 해제 함수를 돌려준다. */
  function onApiError(fn) {
    errorListeners.add(fn);
    return () => errorListeners.delete(fn);
  }

  function raise(err) {
    for (const fn of errorListeners) {
      try { fn(err); } catch (_) { /* 알림 처리기의 실수가 원래 오류를 가리지 않게 */ }
    }
    throw err;
  }

  /** api("/api/citizen/program") → GET · api(path, body) → POST · api(path, undefined, {method: "DELETE"}).
   *  본문 없는 POST·DELETE 도 {} 를 보낸다(설계 5.1). 쿠키는 같은 출처에만 실린다. */
  async function api(path, body, opts) {
    const o = opts || {};
    const method = (o.method || (body === undefined ? "GET" : "POST")).toUpperCase();
    const init = { method, credentials: "same-origin", cache: "no-store", headers: { accept: "application/json" } };
    if (method !== "GET" && method !== "HEAD") {
      init.headers["content-type"] = "application/json";
      init.body = JSON.stringify(body === undefined ? {} : body);
    }
    if (o.signal) init.signal = o.signal;
    let res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      if (e && e.name === "AbortError") throw e;
      return raise(new ApiError("NETWORK", NETWORK_MESSAGE, 0, null));
    }
    const receivedAt = global.performance ? global.performance.now() : Date.now();
    let data = null;
    try {
      const text = await res.text();
      data = text ? JSON.parse(text) : {};
    } catch (_) {
      data = null;
    }
    if (!res.ok) {
      const e = data && data.error;
      if (e && e.code) return raise(new ApiError(e.code, e.message || NETWORK_MESSAGE, res.status, data));
      const msg = res.status === 404 ? "찾는 정보가 없습니다. 앱을 새로고침해 주세요." : NETWORK_MESSAGE;
      return raise(new ApiError(`HTTP_${res.status}`, msg, res.status, data));
    }
    if (data === null || typeof data !== "object") return raise(new ApiError("BAD_RESPONSE", NETWORK_MESSAGE, res.status, null));
    Object.defineProperty(data, "receivedAt", { value: receivedAt, enumerable: false });
    return data;
  }
  api.get = (path, opts) => api(path, undefined, opts);
  api.post = (path, body, opts) => api(path, body === undefined ? {} : body, opts);
  api.del = (path, opts) => api(path, undefined, Object.assign({}, opts, { method: "DELETE" }));

  /** 경로 조각을 안전하게 붙인다: path`/api/pos/payment-requests/${id}` 대신 url("/api/pos/payment-requests", id) */
  function url(base, ...parts) {
    const q = parts.length && parts[parts.length - 1] && typeof parts[parts.length - 1] === "object" ? parts.pop() : null;
    let out = base + parts.map((p) => "/" + encodeURIComponent(String(p))).join("");
    if (q) {
      const s = new URLSearchParams();
      for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== null && v !== "") s.set(k, String(v));
      const qs = s.toString();
      if (qs) out += "?" + qs;
    }
    return out;
  }

  // ── 알림 ─────────────────────────────────────────────

  function toastEl() {
    let t = doc.getElementById("toast");
    if (!t) {
      t = h("div", { id: "toast", class: "toast", role: "status", "aria-live": "polite", hidden: true });
      doc.body.append(t);
    }
    return t;
  }

  /** toast("저장했습니다") · toast(e.message, {fail: true}) */
  function toast(msg, opts) {
    const o = typeof opts === "boolean" ? { fail: opts } : opts || {};
    const t = toastEl();
    t.textContent = String(msg || "");
    t.className = "toast" + (o.fail ? " fail" : "");
    t.setAttribute("aria-live", o.fail ? "assertive" : "polite");
    t.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { t.hidden = true; }, o.ms || 4200);
  }

  // ── 확인창 ───────────────────────────────────────────
  // 상태를 바꾸는 버튼은 모두 이 확인창을 거친다(설계 3.3). 사유가 필요한 칸이 비면 확인 버튼이 꺼진다.

  /**
   * confirmDialog({
   *   title: "이용을 정지할까요?", body: "…" | Node | [..],
   *   okLabel: "정지", cancelLabel: "취소", danger: true,
   *   fields: [{name: "public_reason", label: "가맹점에 보일 사유", required: true, minLength: 5, multiline: true,
   *             testid: "public-reason-input", help: "…", value: "", maxLength: 200},
   *            {name: "category", label: "폐기 분류", required: true, testid: "revoke-category", placeholder: "분류를 고르세요",
   *             options: [["eligibility", "소득 기준 초과"], {group: "기술적 사유", options: [["technical", "분실 신고"]]}],
   *             onChange: (value, label) => …, after: Node}],   // options 가 있으면 <select>(비어 있으면 확인 버튼이 꺼진다)
   *   checks: [{name: "confirmed", label: "결제 기록을 확인했습니다", required: true, testid: "checked-payments"}],
   * }) → Promise<null(취소) | {values: {이름: 값}, checks: {이름: bool}, labels: {select 이름: 고른 항목 글자}}>
   * 확인 버튼 data-testid="confirm-ok", 취소 버튼 data-testid="confirm-cancel"(설계 3.7).
   */
  function confirmDialog(opts) {
    const o = opts || {};
    const prevFocus = doc.activeElement;
    const id = "dlg-" + Math.random().toString(36).slice(2, 8);
    return new Promise((resolve) => {
      const inputs = [];
      const boxes = [];
      const fieldEls = (o.fields || []).map((f, i) => {
        const fid = `${id}-f${i}`;
        const option = ([v, l]) => h("option", { value: v }, l);
        const input = f.options
          ? h("select", { id: fid, name: f.name, testid: f.testid },
            f.placeholder !== undefined || f.required ? h("option", { value: "" }, f.placeholder || "고르세요") : null,
            f.options.map((o) => (Array.isArray(o) ? option(o) : h("optgroup", { label: o.group }, o.options.map(option)))))
          : f.multiline
            ? h("textarea", { id: fid, name: f.name, rows: f.rows || 3, maxlength: f.maxLength || 500, placeholder: f.placeholder, testid: f.testid })
            : h("input", { id: fid, name: f.name, type: f.type || "text", maxlength: f.maxLength || 200, placeholder: f.placeholder,
              testid: f.testid, autocomplete: "off" });
        if (f.value !== undefined && f.value !== null) input.value = String(f.value);
        input.addEventListener(f.options ? "change" : "input", sync);
        if (f.onChange) {
          const notify = () => f.onChange(input.value, f.options && input.selectedOptions[0] ? input.selectedOptions[0].textContent : null);
          input.addEventListener(f.options ? "change" : "input", notify);
          notify();
        }
        inputs.push({ f, input });
        const help = f.help ? h("p", { class: "help", id: `${fid}-help` }, f.help) : null;
        if (help) input.setAttribute("aria-describedby", help.id);
        if (f.required) input.setAttribute("aria-required", "true");
        return h("div", { class: "field" }, h("label", { for: fid }, f.label, f.required ? h("span", { class: "req" }, " (필수)") : null), input, help,
          f.after || null);
      });
      const checkEls = (o.checks || []).map((c, i) => {
        const cid = `${id}-c${i}`;
        const box = h("input", { id: cid, type: "checkbox", name: c.name, testid: c.testid, checked: !!c.value });
        box.addEventListener("change", sync);
        boxes.push({ c, box });
        return h("label", { class: "check", for: cid }, box, h("span", null, c.label));
      });
      const ok = h("button", { type: "button", class: "btn " + (o.danger ? "danger" : "primary"), testid: o.okTestid || "confirm-ok" },
        o.okLabel || "확인");
      const cancel = h("button", { type: "button", class: "btn ghost", testid: o.cancelTestid || "confirm-cancel" }, o.cancelLabel || "취소");
      const title = h("h2", { id: `${id}-title`, class: "dialog-title" }, o.title || "확인");
      const body = o.body ? h("div", { id: `${id}-body`, class: "dialog-body" }, o.body) : null;
      const dlg = h("dialog", { class: "dialog", "aria-labelledby": title.id, "aria-describedby": body ? body.id : null },
        title, body, fieldEls.length || checkEls.length ? h("div", { class: "stack" }, fieldEls, checkEls) : null,
        h("div", { class: "dialog-actions" }, cancel, ok));

      function valid() {
        for (const { f, input } of inputs) {
          const v = input.value.trim();
          if (f.required && v.length < Math.max(1, f.minLength || 0)) return false;
          if (!f.required && v && f.minLength && v.length < f.minLength) return false;
        }
        for (const { c, box } of boxes) if (c.required && !box.checked) return false;
        return true;
      }
      function sync() { ok.disabled = !valid(); }
      let done = false;
      function close(result) {
        if (done) return;
        done = true;
        try { if (dlg.open && typeof dlg.close === "function") dlg.close(); } catch (_) { /* 이미 닫힘 */ }
        dlg.remove();
        if (prevFocus && typeof prevFocus.focus === "function" && doc.contains(prevFocus)) prevFocus.focus();
        resolve(result);
      }
      ok.addEventListener("click", () => {
        if (!valid()) return;
        const values = {};
        const labels = {};
        for (const { f, input } of inputs) {
          values[f.name] = input.value.trim();
          if (f.options && input.selectedOptions[0]) labels[f.name] = input.selectedOptions[0].textContent;
        }
        const checks = {};
        for (const { c, box } of boxes) checks[c.name] = box.checked;
        close({ values, checks, labels });
      });
      cancel.addEventListener("click", () => close(null));
      dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(null); });   // Esc
      dlg.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && e.target && e.target.tagName === "INPUT" && e.target.type !== "checkbox" && valid()) {
          e.preventDefault();
          ok.click();
        }
      });
      sync();
      doc.body.append(dlg);
      if (typeof dlg.showModal === "function") dlg.showModal();
      else dlg.setAttribute("open", "");
      const first = inputs.length ? inputs[0].input : o.danger ? cancel : ok;
      first.focus();
    });
  }

  // ── 해시 라우터 ───────────────────────────────────────

  /**
   * const r = router({
   *   "#/home": (params, ctx) => …,
   *   "#/waiting/:id": ({id}, ctx) => …,      // ctx = {path, query, alive()}
   * }, {fallback: "#/welcome", onError: (e) => toast(e.message, {fail: true})});
   * r.start();  r.go("#/pay");  r.go("#/home", {replace: true});  r.refresh();
   * ctx.alive() 는 그 뒤에 다른 화면으로 옮겼으면 false — 늦게 끝난 비동기 처리가 새 화면을 덮어쓰지 않게 한다.
   */
  function router(routes, opts) {
    const o = opts || {};
    const table = Object.entries(routes).map(([pattern, fn]) => {
      const keys = [];
      const re = new RegExp("^" + pattern.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/:(\w+)/g, (_, k) => {
        keys.push(k);
        return "([^/?]+)";
      }) + "$");
      return { re, keys, fn };
    });
    let seq = 0;
    let running = false;

    function parse() {
      const raw = global.location.hash || o.fallback || "#/";
      const qi = raw.indexOf("?");
      const path = qi < 0 ? raw : raw.slice(0, qi);
      const query = Object.fromEntries(new URLSearchParams(qi < 0 ? "" : raw.slice(qi + 1)));
      return { path, query };
    }

    async function resolve() {
      const mine = ++seq;
      const { path, query } = parse();
      for (const { re, keys, fn } of table) {
        const m = re.exec(path);
        if (!m) continue;
        const params = {};
        keys.forEach((k, i) => {
          try { params[k] = decodeURIComponent(m[i + 1]); } catch (_) { params[k] = m[i + 1]; }
        });
        const ctx = { path, query, alive: () => mine === seq };
        try {
          await fn(params, ctx);
        } catch (e) {
          if (o.onError) o.onError(e, ctx);
          else toast((e && e.message) || NETWORK_MESSAGE, { fail: true });
        }
        if (o.onChange && mine === seq) o.onChange(path, ctx);
        return;
      }
      if (o.fallback && path !== o.fallback) go(o.fallback, { replace: true });
    }

    function go(hash, gopts) {
      const g = gopts || {};
      if (g.replace) {
        global.history.replaceState(null, "", hash);
        return resolve();
      }
      if (global.location.hash === hash) return resolve();
      global.location.hash = hash;   // hashchange 가 resolve 를 부른다
      return undefined;
    }

    function onHash() { resolve(); }

    return {
      start() {
        if (!running) { global.addEventListener("hashchange", onHash); running = true; }
        return resolve();
      },
      stop() { global.removeEventListener("hashchange", onHash); running = false; },
      go,
      refresh: resolve,
      current: () => parse().path,
    };
  }

  // ── 비동기 버튼 · 폴링 · 화면 설정 ─────────────────────────

  /** busy(button, async () => …) — 처리 중에는 버튼을 끄고 aria-busy 를 켠다. 두 번 눌러도 한 번만 돈다. */
  async function busy(button, fn) {
    if (button && button.getAttribute("aria-busy") === "true") return undefined;
    const was = button ? button.disabled : false;
    if (button) { button.disabled = true; button.setAttribute("aria-busy", "true"); }
    try {
      return await fn();
    } finally {
      if (button) { button.disabled = was; button.removeAttribute("aria-busy"); }
    }
  }

  /** poll(fn, 3000) — 화면이 보일 때만 ms 마다 fn 을 부른다(설계 WP3 의 3초 확인). 앞 호출이 안 끝났으면 건너뛴다.
   *  화면이 다시 보이면 곧바로 한 번 부른다. {stop()} 을 돌려준다. */
  function poll(fn, ms, opts) {
    const o = opts || {};
    let timer = null;
    let inflight = false;
    let stopped = false;
    async function tick() {
      if (stopped || inflight || doc.visibilityState === "hidden") return;
      inflight = true;
      try { await fn(); } catch (e) { if (o.onError) o.onError(e); } finally { inflight = false; }
    }
    function onVis() { if (doc.visibilityState === "visible") tick(); }
    timer = setInterval(tick, ms);
    doc.addEventListener("visibilitychange", onVis);
    if (o.immediate !== false) tick();
    return {
      stop() {
        stopped = true;
        clearInterval(timer);
        doc.removeEventListener("visibilitychange", onVis);
      },
    };
  }

  /** 화면 설정(마지막 탭 등)만 localStorage 에 둔다 — 민감 정보는 넣지 않는다(설계 6.5). 저장소를 못 쓰면 조용히 넘어간다. */
  function pref(key, value) {
    const k = "daegu-ui:" + key;
    try {
      if (value === undefined) {
        const raw = global.localStorage.getItem(k);
        return raw === null ? null : JSON.parse(raw);
      }
      if (value === null) global.localStorage.removeItem(k);
      else global.localStorage.setItem(k, JSON.stringify(value));
    } catch (_) {
      return null;
    }
    return value;
  }

  global.DaeguUI = Object.freeze({
    h, fill, append, $, $$,
    won, num, short, date, fullDate, dateYear, clock, time, dateTime, isoDate, groupDigits, messageFor,
    api, url, ApiError, onApiError,
    toast, confirmDialog, router, busy, poll, pref,
  });
})(globalThis);

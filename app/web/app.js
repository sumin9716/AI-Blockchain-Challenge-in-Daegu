"use strict";

const GUNGU = ["중구", "동구", "서구", "남구", "북구", "수성구", "달서구", "달성군", "군위군"];
const HOUSEHOLD_TAGS = ["저소득", "한부모·조손", "다자녀", "장애인", "맞벌이"];
const STEP_DEFS = [
  ["지원 찾기", "AI가 받을 수 있는 지원을 찾음"],
  ["증명 발급", "서구청 → 시민 지갑"],
  ["선택 공개·지급", "필요한 사실만 보여주기"],
  ["가맹점 결제", "지원 대상임이 드러나지 않게"],
  ["증명 폐기", "가구 상황 변경"],
  ["재검증", "폐기가 즉시 반영됨"],
  ["부정사용 탐지", "AI 권고 → 사람이 정지"],
];

const S = {
  state: null,
  match: null,
  form: { gungu: "서구", ages: "9, 12", tags: new Set(["저소득", "한부모·조손"]), story: "애 아빠가 일하다 다쳐서 수입이 끊겼어요. 아이들이 학교 안 가는 날엔 점심을 거를 때가 많습니다." },
  disclose: new Set(["child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children"]),
  verification: null,
  lastPay: null,
  payShop: null,
  amount: 8000,
  busy: null,
  seenTx: new Set(),
  issuedNote: false,
  revealed: 0,
};

// ── helpers ────────────────────────────────────────────

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
function fill(el, ...children) {
  el.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
}
const won = (n) => `${Number(n).toLocaleString("ko-KR")}원`;
const short = (x, a = 6, b = 4) => (x && x.length > a + b + 2 ? `${x.slice(0, a)}…${x.slice(-b)}` : x);
const time = (t) => new Date(t * 1000).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const LOCKED = new Set(["program_pseudonym", "eligible_children"]); // 중복 수령 방지·지원금 계산용, 항상 공개
const fmtValue = (v) => (v === true ? "예" : v === false ? "아니오" : /^0x[0-9a-f]{64}$/.test(String(v)) ? short(String(v), 8, 6) : String(v));

async function api(path, body) {
  const res = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw (data.error || { message: data.detail ? "입력값을 확인해 주세요." : `요청 실패 (${res.status})` });
  return data;
}

function toast(msg, fail = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast" + (fail ? " fail" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), 4200);
}

async function run(key, fn) {
  if (S.busy) return;
  S.busy = key;
  render();
  try {
    await fn();
  } catch (e) {
    toast(e.message || "문제가 생겼습니다.", true);
  } finally {
    S.busy = null;
    await refresh();
  }
}

function btn(label, key, onclick, cls = "primary", disabled = false) {
  const busy = S.busy === key;
  return h("button", { type: "button", class: cls, onclick, disabled: disabled || !!S.busy },
    busy ? [h("span", { class: "spin" }), " 처리 중"] : label);
}

// ── derived ────────────────────────────────────────────

function cred() {
  const c = S.state?.wallet.credentials;
  return c && c.length ? c[c.length - 1] : null;
}

function stepStatus() {
  const st = S.state;
  const c = cred();
  const lv = S.verification || st?.operator.last_verification;
  const done = [
    !!S.match,
    !!c,
    !!st && (st.operator.enrollments > 0),
    !!st && st.wallet.receipts.length > 0,
    !!c && c.revoked,
    !!lv && lv.ok === false && lv.error?.code === "REVOKED",
    !!st && Object.keys(st.merchants.suspended || {}).length > 0,
  ];
  const current = done.findIndex((d) => !d);
  return { done, current };
}

// ── actions ────────────────────────────────────────────

const act = {
  match: () => run("match", async () => {
    const ages = S.form.ages.split(/[,\s]+/).map((x) => parseInt(x, 10)).filter((x) => x >= 0 && x < 30);
    S.match = await api("/api/match", { gungu: S.form.gungu, child_ages: ages, tags: [...S.form.tags], story: S.form.story });
    const meal = S.match.matches.find((m) => m.service.servNm.includes("급식"));
    if (meal) S.disclose = new Set(meal.required_disclosures.filter((c) => ["child_meal_eligible", "resident_of"].includes(c)));
    if (!S.disclose.size) S.disclose = new Set(["child_meal_eligible", "resident_of"]);
    LOCKED.forEach((c) => S.disclose.add(c));
  }),
  issue: () => run("issue", async () => {
    const r = await api("/api/issuer/issue", {});
    S.issuedNote = true;
    LOCKED.forEach((c) => S.disclose.add(c));
    toast(r.revoked_previous
      ? `재발급했습니다. 이전 증명 #${r.revoked_previous.status_idx}은 자동으로 폐기됐습니다.`
      : "서구청이 증명을 발급했습니다. 체인에는 아무것도 기록되지 않았습니다.");
  }),
  enroll: () => run("enroll", async () => {
    const r = await api("/api/program/enroll", { disclose: [...S.disclose] });
    S.verification = r.verification;
    S.revealed = 0;
    if (r.verification.ok && r.grant?.amount) toast(`지원금 ${won(r.grant.amount)}이 지갑에 들어왔습니다.`);
    else if (r.grant?.skipped || r.grant?.rebound) toast(r.grant.message);
    else if (!r.verification.ok) toast(r.verification.error.message, true);
  }),
  pay: () => run("pay", async () => {
    if (!S.payShop) throw { message: "결제할 가맹점을 골라 주세요." };
    const r = await api("/api/wallet/pay", { shop_id: S.payShop, amount: Number(S.amount) });
    S.lastPay = r;
    toast(r.ok ? `${r.merchant.name} — ${won(r.pos.amount)} 결제 승인` : `결제 거절: ${r.error.message}`, !r.ok);
  }),
  revoke: () => run("revoke", async () => {
    await api("/api/issuer/revoke", {});
    toast("서구청이 증명을 폐기했습니다. 체인에 폐기 비트 하나가 켜졌습니다.");
  }),
  reverify: () => run("reverify", async () => {
    const r = await api("/api/program/reverify", {});
    S.verification = r.verification;
    S.revealed = 0;
    toast(r.verification.ok ? "검증 통과" : r.verification.error.message, !r.verification.ok);
  }),
  scan: () => run("scan", async () => {
    const r = await api("/api/monitor/scan", {});
    const n = r.counts;
    toast(`분석 완료 — 정지 권고 ${n["정지 권고"] || 0} · 확인 필요 ${n["확인 필요"] || 0}. 조치는 담당자가 결정합니다.`);
  }),
  suspend: (shop, name) => run(`suspend-${shop}`, async () => {
    await api("/api/monitor/suspend", { shop_id: shop, note: "담당자가 AI 권고와 결제 기록을 확인함" });
    S.payShop = shop;
    toast(`${name} 이용 정지를 온체인에 반영했습니다. 지갑에서 이 가맹점으로 결제해 보세요.`);
  }),
  restore: (shop, name) => run(`restore-${shop}`, async () => {
    await api("/api/monitor/restore", { shop_id: shop });
    toast(`${name} 정지를 해제했습니다.`);
  }),
  reset: () => run("reset", async () => {
    await api("/api/demo/reset", {});
    Object.assign(S, { match: null, verification: null, lastPay: null, issuedNote: false, revealed: 0 });
    S.seenTx = new Set();
    toast("새 체인에 처음부터 다시 배포했습니다.");
  }),
};

// ── render: steps ──────────────────────────────────────

function renderSteps() {
  const { done, current } = stepStatus();
  const nav = document.getElementById("steps");
  fill(nav, ...STEP_DEFS.map(([title, desc], i) =>
    h("div", { class: `step${done[i] ? " done" : ""}${i === current ? " current" : ""}`, "aria-current": i === current ? "step" : null },
      h("span", { class: "n" }, done[i] ? "✓" : i + 1),
      h("div", {}, h("strong", {}, title), h("span", { class: "d" }, desc)))));
}

// ── render: wallet ─────────────────────────────────────

function renderWallet() {
  const st = S.state;
  const c = cred();
  const wrap = document.getElementById("wallet");
  const parts = [];

  parts.push(h("div", { class: "balance" },
    h("div", { class: "top" }, h("span", { class: "lbl" }, "목적성 지원금 잔액"), h("span", { class: "wallet-addr" }, short(st.wallet.address, 6, 4))),
    h("div", { class: "amt" }, won(st.wallet.balance)),
    h("div", { class: "sub" }, `${st.merchants.gungu} 급식카드 가맹점 ${st.merchants.whitelist_count.toLocaleString()}곳에서만 · 1회 ${won(st.program.max_per_payment)} 한도`)));

  parts.push(c && S.match ? matchSummary() : matchPanel());
  if (c) parts.push(credentialCard(c));
  if (st.operator.enrollments > 0 || st.wallet.receipts.length) parts.push(payPanel());

  fill(wrap, ...parts);
}

function matchPanel() {
  const f = S.form;
  const panel = h("div", { class: "panel" },
    h("h3", {}, "받을 수 있는 지원 찾기", S.match ? engineChip(S.match) : null),
    h("div", { class: "row" },
      h("div", { class: "field" }, h("label", { for: "gungu" }, "사는 곳"),
        h("select", { id: "gungu", onchange: (e) => (f.gungu = e.target.value) },
          GUNGU.map((g) => h("option", { value: g, selected: g === f.gungu }, `대구 ${g}`)))),
      h("div", { class: "field" }, h("label", { for: "ages" }, "아이 나이"),
        h("input", { id: "ages", type: "text", value: f.ages, oninput: (e) => (f.ages = e.target.value) }))),
    h("div", { class: "field" }, h("span", { class: "lbl" }, "가구 상황"),
      h("div", { class: "tags" }, HOUSEHOLD_TAGS.map((t) =>
        h("button", { type: "button", class: "tag-toggle", "aria-pressed": f.tags.has(t) ? "true" : "false",
          onclick: () => { f.tags.has(t) ? f.tags.delete(t) : f.tags.add(t); render(); } }, t)))),
    h("div", { class: "field" }, h("label", { for: "story" }, "상황을 편하게 적어 주세요"),
      h("textarea", { id: "story", oninput: (e) => (f.story = e.target.value) }, f.story)),
    btn("받을 수 있는 지원 찾기", "match", act.match, "primary wide"));
  if (S.match) panel.append(matchResults());
  return panel;
}

function engineChip(m) {
  return h("span", { class: `chip ${m.engine === "claude" ? "ok" : "warn"}` }, m.engine === "claude" ? "Claude Opus 5" : "규칙 기반");
}

function matchResults() {
  const m = S.match;
  return h("div", { class: "panel", style: "background:#fafbfc" },
    h("p", { class: "hint" }, m.summary),
    m.note ? h("p", { class: "hint", style: "color:var(--warn)" }, m.note) : null,
    m.data_source.sample ? h("p", { class: "hint" }, h("span", { class: "chip warn" }, "샘플 데이터"), " 복지로 API 키를 넣으면 실제 대구 복지서비스로 바뀝니다.") : null,
    m.matches.length ? m.matches.map((x) => h("div", { class: "match" },
      h("h4", {}, x.service.servNm, h("span", { class: `chip ${x.confidence === "높음" ? "ok" : x.confidence === "보통" ? "" : "warn"}` }, x.confidence)),
      h("p", {}, x.reason),
      h("div", { class: "needs" }, h("span", { class: "faint", style: "font-size:11px" }, "보여줄 사실:"),
        x.disclosure_labels.map((l) => h("span", { class: "chip" }, l))))) : h("p", { class: "hint" }, "해당하는 서비스를 찾지 못했습니다."),
    m.follow_up_questions?.length ? h("p", { class: "hint" }, "추가로 확인할 것: ", m.follow_up_questions.join(" / ")) : null);
}

function matchSummary() {
  const meal = S.match.matches.find((x) => x.service.servNm.includes("급식"));
  return h("div", { class: "panel" },
    h("h3", {}, "찾은 지원", engineChip(S.match)),
    h("p", { class: "hint" }, `${S.match.matches.length}건 찾음 — ${S.match.matches.map((x) => x.service.servNm.replace("[샘플] ", "")).join(", ")}`),
    meal ? h("div", { class: "needs" }, h("span", { class: "faint", style: "font-size:11px" }, "아동급식 신청에 보여줄 사실:"),
      meal.disclosure_labels.map((l) => h("span", { class: "chip" }, l))) : null);
}

function credentialCard(c) {
  const enrolled = S.state.operator.enrollments > 0;
  return h("div", { class: `cred${c.revoked ? " revoked" : ""}` },
    h("div", { class: "issuer" }, h("span", {}, c.issuer_name), h("span", { class: "mono" }, `#${c.status_idx}`)),
    h("h3", {}, "아동급식 지원 자격 증명"),
    c.revoked ? h("span", { class: "stamp" }, "폐기됨") : null,
    h("div", { class: "claims", role: "group", "aria-label": "공개할 항목 선택" },
      c.claims.map((cl) => {
        const locked = LOCKED.has(cl.claim);
        const on = locked || S.disclose.has(cl.claim);
        const id = `cl-${cl.claim}`;
        return h("label", { class: `claim${on ? " on" : ""}${locked ? " locked" : ""}`, for: id, title: locked ? (cl.claim === "eligible_children" ? "지원금은 아동 1인 기준이라 액수 계산에 필요합니다. 3명 이상은 '3'으로 묶어 가구가 드러나지 않게 합니다." : "같은 가구가 이번 기간에 두 번 받지 않도록 확인하는 번호입니다. 이름이나 주민번호와 연결되지 않습니다.") : null },
          h("input", { type: "checkbox", id, checked: on, disabled: locked, onchange: (e) => { e.target.checked ? S.disclose.add(cl.claim) : S.disclose.delete(cl.claim); render(); } }),
          h("span", { class: "k" }, cl.label),
          h("span", { class: "v" }, fmtValue(cl.value)));
      })),
    h("p", { class: "hint" }, `체크한 ${S.disclose.size}개만 집행기관에 보여집니다. 나머지 ${c.claims.length - S.disclose.size}개는 지갑 밖으로 나가지 않습니다. 가명 번호(중복 수령 방지)와 아동 수(지원금 계산)는 항상 공개되며, 신원과 연결되지 않습니다.`),
    btn(enrolled ? "iM뱅크에 다시 제시하기" : "iM뱅크에 제시하고 지원금 받기", "enroll", act.enroll, "primary wide", c.revoked && !enrolled));
}

function payPanel() {
  const st = S.state;
  const featured = st.merchants.featured;
  if (!S.payShop && featured.length) S.payShop = featured[0].shop_id;
  return h("div", { class: "panel" },
    h("h3", {}, "가맹점에서 결제"),
    h("div", { class: "field" }, h("label", { for: "shop" }, "가맹점"),
      h("select", { id: "shop", onchange: (e) => { S.payShop = e.target.value; render(); } },
        h("optgroup", { label: `${st.merchants.gungu} 급식카드 가맹점 (공공데이터)` },
          featured.filter((m) => !m.demo && !m.simulated).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop },
            `${m.name} · ${m.categories.join("/") || m.type}`))),
        featured.some((m) => m.simulated) ? h("optgroup", { label: "모의 가맹점 (부정사용 탐지 시연)" },
          featured.filter((m) => m.simulated).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop },
            `${m.name}${st.merchants.suspended[m.shop_id] ? " · 정지됨" : ""}`))) : null,
        h("optgroup", { label: "화이트리스트 밖" },
          featured.filter((m) => m.demo).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop }, m.name))))),
    h("div", { class: "row" },
      h("div", { class: "field" }, h("label", { for: "amt" }, "금액(원)"),
        h("input", { id: "amt", type: "number", min: "100", step: "100", value: S.amount, oninput: (e) => (S.amount = e.target.value) })),
      h("div", { class: "field" }, h("span", { class: "lbl" }, " "), btn("결제하기", "pay", act.pay, "primary wide"))),
    h("p", { class: "hint" }, "코인도 가스비도 필요 없습니다. 지갑은 결제 의사에 서명만 하고, 집행기관이 대신 제출합니다."),
    st.wallet.receipts.length ? h("div", {}, st.wallet.receipts.slice(0, 5).map((r) =>
      h("div", { class: "receipt" }, h("span", {}, r.merchant), h("span", { class: "amt" }, `−${won(r.amount)}`)))) : null);
}

// ── render: orgs ───────────────────────────────────────

function renderIssuer() {
  const st = S.state;
  const c = cred();
  const { current } = stepStatus();
  const el = document.getElementById("org-issuer");
  el.classList.toggle("active", current === 1 || current === 4);
  fill(el, 
    h("div", { class: "org-head" },
      h("div", {}, h("h3", {}, st.issuer.name), h("p", { class: "role" }, "발급기관 · 자격 증명 발급과 폐기")),
      h("span", { class: `chip ${st.issuer.trusted ? "chain" : "fail"}` }, st.issuer.trusted ? "온체인 신뢰 목록 등록" : "신뢰 목록에 없음")),
    h("div", { class: "split" },
      h("div", { class: "box" }, h("span", { class: "lbl" }, "체인에 등록된 것"),
        h("div", { class: "kv" }, h("span", {}, "발급 키 지문"), h("span", { class: "v hash" }, short(st.issuer.thumbprint, 8, 6))),
        h("div", { class: "kv" }, h("span", {}, "폐기 상태"), h("span", { class: "v" }, "비트맵"))),
      h("div", { class: "box" }, h("span", { class: "lbl" }, "구청 안에만 있는 것"),
        h("div", { class: "kv" }, h("span", {}, "발급대장"), h("span", { class: "v" }, `${st.issuer.issued_count}건`)),
        h("div", { class: "kv" }, h("span", {}, "주민 정보 원본"), h("span", { class: "v" }, "구청 DB")))),
    S.issuedNote && c && !c.revoked ? h("div", { class: "alert ok" }, "발급 완료 — 체인 기록 0건. 증명 원본은 시민 지갑에만 있습니다.") : null,
    c?.revoked ? h("div", { class: "alert" }, `증명 #${c.status_idx} 폐기됨 — 체인에는 비트 하나만 켜졌고, 누구의 증명인지는 기록되지 않았습니다.`) : null,
    h("div", { class: "org-actions" },
      btn(c ? "증명 다시 발급" : "자격 증명 발급", "issue", act.issue, current === 1 ? "primary" : "ghost"),
      btn("가구 상황 변경 → 증명 폐기", "revoke", act.revoke, "danger", !c || c.revoked || st.operator.enrollments === 0)));
}

function renderOperator() {
  const st = S.state;
  const v = S.verification || st.operator.last_verification;
  const c = cred();
  const { current } = stepStatus();
  const el = document.getElementById("org-operator");
  el.classList.toggle("active", current === 2 || current === 5);

  const steps = v ? v.steps : [];
  const checks = steps.length ? h("ol", { class: "checks" }, steps.map((s, i) => {
    const shown = i < S.revealed ? s.state : "pending";
    return h("li", { class: shown },
      h("span", { class: "mark" }, shown === "ok" ? "✓" : shown === "fail" ? "✕" : i + 1),
      h("span", {}, s.label),
      h("span", { class: `where${s.where === "온체인" ? " on" : ""}` }, s.where));
  })) : h("p", { class: "hint" }, "시민이 증명을 제시하면 여기서 여섯 가지를 차례로 확인합니다.");

  const view = v?.verifier_view;
  fill(el, 
    h("div", { class: "org-head" },
      h("div", {}, h("h3", {}, st.program.operator), h("p", { class: "role" }, `검증자 · ${st.program.name} 목적성 토큰 발행`))),
    h("p", { class: "hint" }, `요건: ${st.program.required.join(" · ")}`),
    checks,
    v && S.revealed >= steps.length ? (v.ok
      ? h("div", { class: "alert ok" }, "검증 통과 — 증명이 유효하다는 사실만 확인하고 지원금을 발행했습니다.")
      : h("div", { class: "alert" }, `검증 실패: ${v.error.message}`)) : null,
    view && S.revealed >= steps.length ? h("div", { class: "split" },
      h("div", { class: "box" }, h("span", { class: "lbl" }, "집행기관이 받은 것"),
        view.received.length ? view.received.map((r) => h("div", { class: "kv" }, h("span", {}, r.label), h("span", { class: "v" }, fmtValue(r.value))))
          : h("span", { class: "faint" }, "—")),
      h("div", { class: "box" }, h("span", { class: "lbl" }, "받지 못한 것"),
        view.hidden_count != null ? h("div", { class: "kv" }, h("span", {}, "숨겨진 항목"), h("span", { class: "v" }, `최대 ${view.hidden_count}개`)) : null,
        h("span", { class: "faint", style: "font-size:12px" }, "이름·소득·아이 정보는 해시로만 존재해 볼 수 없습니다. 가짜 해시가 섞여 항목 수도 정확히 알 수 없습니다."))) : null,
    view?.over_disclosed?.length && S.revealed >= steps.length ? h("div", { class: "alert warn" }, `필요 이상으로 받은 항목: ${view.over_disclosed.join(", ")} — 요건 확인에 쓰지 않으며 저장하지 않습니다.`) : null,
    h("div", { class: "org-actions" },
      btn("같은 증명으로 다시 검증", "reverify", act.reverify, current === 5 ? "primary" : "ghost", !c || st.operator.enrollments === 0)));

  if (v && S.revealed < steps.length) {
    clearTimeout(renderOperator._t);
    renderOperator._t = setTimeout(() => { S.revealed += 1; renderOperator(); }, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 220);
  }
}

function renderPos() {
  const st = S.state;
  const { current } = stepStatus();
  const el = document.getElementById("org-pos");
  el.classList.toggle("active", current === 3);
  const shop = st.merchants.featured.find((m) => m.shop_id === S.payShop) || st.merchants.featured[0];
  const log = (st.merchants.pos[shop.shop_id] || []);
  const last = log[log.length - 1];

  const screen = last
    ? h("div", { class: "pos" },
      h("div", { class: `big ${last.ok ? "ok" : "fail"}` }, last.ok ? `결제 승인  ${won(last.amount)}` : "결제 거절"),
      last.ok ? h("div", { class: "line" }, h("span", {}, "승인번호"), h("span", {}, last.approval_no)) : h("div", { class: "line reason" }, h("span", {}, "사유"), h("span", {}, last.reason)),
      h("div", { class: "line" }, h("span", {}, "시각"), h("span", {}, time(last.at))))
    : h("div", { class: "pos" }, h("div", { class: "idle" }, "결제 대기 중"));

  fill(el, 
    h("div", { class: "org-head" },
      h("div", {}, h("h3", {}, shop.name), h("p", { class: "role" }, `가맹점 단말 · ${shop.type} · 대구 ${shop.gungu}${shop.road_address && !shop.demo ? " " + shop.road_address : ""}`)),
      st.merchants.suspended[shop.shop_id]
        ? h("span", { class: "chip fail" }, "이용 정지 (온체인)")
        : h("span", { class: `chip ${shop.demo ? "fail" : "chain"}` }, shop.demo ? "화이트리스트 밖" : shop.simulated ? "모의 가맹점 (온체인)" : "화이트리스트 (온체인)")),
    screen,
    h("div", { class: "split" },
      h("div", { class: "box" }, h("span", { class: "lbl" }, "가맹점이 받은 정보"),
        h("div", { class: "kv" }, h("span", {}, "금액"), h("span", { class: "v" }, "○")),
        h("div", { class: "kv" }, h("span", {}, "승인번호 · 시각"), h("span", { class: "v" }, "○"))),
      h("div", { class: "box" }, h("span", { class: "lbl" }, "받지 않은 정보"),
        h("div", { class: "kv" }, h("span", {}, "이름 · 연락처"), h("span", { class: "v" }, "✕")),
        h("div", { class: "kv" }, h("span", {}, "급식 지원 대상 여부"), h("span", { class: "v" }, "✕")))));
}

// ── render: monitor ────────────────────────────────────

function renderMonitor() {
  const st = S.state;
  const { current } = stepStatus();
  const el = document.getElementById("org-monitor");
  el.classList.toggle("active", current === 6);
  const mon = st.monitor;
  const rep = mon?.report;
  const LEVEL_CHIP = { "정지 권고": "fail", "확인 필요": "warn", "참고": "", "정상": "ok" };
  const maxA = rep ? Math.max(...rep.flagged.map((r) => r.anomaly), 0.01) : 1;

  const fmtReason = (x) => {
    const count = x.expected !== null && x.expected !== undefined;
    return h("li", { class: x.strong ? "strong" : "" },
      h("span", {}, x.label),
      h("span", { class: "v" }, count ? `${x.value}건 (기대 ${x.expected}건)` : `${Math.round(x.value * 100)}%`));
  };

  const flagCard = (r) => {
    const sus = st.merchants.suspended[r.shop_id];
    return h("div", { class: `flag${r.level === "정지 권고" ? " rec" : ""}${sus ? " sus" : ""}` },
      h("div", { class: "flag-head" },
        h("strong", {}, r.name),
        h("span", { style: "display:flex;gap:6px;align-items:center" },
          sus ? h("span", { class: "chip fail" }, "정지됨 (온체인)") : null,
          h("span", { class: `chip ${LEVEL_CHIP[r.level]}` }, r.level))),
      h("div", { class: "score", title: `이상 점수 ${r.anomaly}` }, h("span", { style: `width:${Math.round((r.anomaly / maxA) * 100)}%` })),
      r.reasons.length ? h("ul", { class: "reasons" }, r.reasons.slice(0, 4).map(fmtReason))
        : h("p", { class: "mon-note" }, "여러 지표가 함께 평소와 다르지만 뚜렷한 이유는 없습니다. 우선순위 낮음."),
      h("div", { class: "org-actions" },
        sus ? btn("소명 확인 → 정지 해제", `restore-${r.shop_id}`, () => act.restore(r.shop_id, r.name), "ghost")
          : r.level !== "참고" ? btn("확인했음 → 온체인 정지", `suspend-${r.shop_id}`, () => act.suspend(r.shop_id, r.name), r.level === "정지 권고" ? "danger" : "ghost") : null));
  };

  fill(el,
    h("div", { class: "org-head" },
      h("div", {}, h("h3", {}, "AI 부정사용 탐지"), h("p", { class: "role" }, "iM뱅크 집행기관 · 가맹점 결제 패턴 분석")),
      h("span", { class: "chip" }, "AI는 권고만 · 정지는 사람이")),
    h("p", { class: "mon-note" },
      "입력은 집행기관이 원래 보는 가명 주소·가맹점·금액·시각뿐입니다. 실존 가맹점에 의심 딱지를 붙이지 않도록, 한 달치 거래는 가상의 ",
      h("strong", {}, "모의 가맹점 120곳"), "으로 만들었습니다. 시연 중 실제 결제도 함께 분석합니다."),
    rep ? h("div", { class: "mon-counts" },
      ["정지 권고", "확인 필요", "참고"].map((k) => h("span", { class: `chip ${LEVEL_CHIP[k]}` }, `${k} ${rep.counts[k] || 0}`)),
      h("span", { class: "chip" }, `정상 ${rep.counts["정상"] || 0}`),
      h("span", { class: "chip" }, `거래 ${rep.payments.toLocaleString()}건 (체인 ${rep.payments_by_source.onchain || 0})`)) : null,
    rep ? h("div", { style: "display:grid;gap:8px" }, rep.flagged.filter((r) => r.level !== "참고").map(flagCard),
      rep.flagged.some((r) => r.level === "참고") ? h("details", { class: "key" },
        h("summary", {}, `참고 등급 ${rep.flagged.filter((r) => r.level === "참고").length}곳 — 이유가 뚜렷하지 않아 검토 대기열에 올리지 않음`),
        h("div", { style: "display:grid;gap:6px;margin-top:6px" }, rep.flagged.filter((r) => r.level === "참고").map(flagCard))) : null) : null,
    rep ? h("details", { class: "key" },
      h("summary", {}, "시뮬레이션에 심어 둔 패턴과 탐지 결과 (정답 확인)"),
      h("table", {}, rep.answer_key.map((a) => h("tr", {},
        h("td", {}, a.name), h("td", {}, a.description),
        h("td", {}, h("span", { class: `chip ${LEVEL_CHIP[a.detected_level] || ""}` }, a.detected_level)))))) : null,
    h("div", { class: "org-actions" },
      btn(rep ? "다시 분석" : "지난 30일 결제 분석", "scan", act.scan, current === 6 && !rep ? "primary" : "ghost")),
    rep ? h("p", { class: "mon-note" }, `모델: ${rep.model}. 합성 데이터 평가 결과는 docs/fraud_eval.json`) : null);
}

// ── render: chain ──────────────────────────────────────

function renderChain() {
  const ch = S.state.chain;
  const wrap = document.getElementById("chain");
  const items = ch.log.map((t) => {
    const fresh = !S.seenTx.has(t.hash);
    S.seenTx.add(t.hash);
    const evs = [...new Set(t.events.map((e) => e.event))];
    return h("div", { class: `tx${fresh ? " new" : ""}` },
      h("div", { class: "t" }, t.label),
      evs.length ? h("div", { class: "ev" }, evs.map((e) => h("span", {}, e))) : null,
      h("div", { class: "m" },
        t.explorer ? h("a", { href: t.explorer, target: "_blank", rel: "noopener" }, short(t.hash, 10, 6)) : h("span", {}, short(t.hash, 10, 6)),
        h("span", {}, `블록 ${t.block}`), h("span", {}, `가스 ${t.gas_used.toLocaleString()}`), h("span", {}, time(t.at))));
  });
  fill(wrap, 
    h("div", { class: "chain-sum" },
      h("div", {}, h("div", { class: "num" }, ch.tx_count), h("div", { class: "lbl" }, "트랜잭션")),
      h("div", { class: "zero" }, h("div", { class: "num" }, "0"), h("div", { class: "lbl" }, "개인정보 기록"))),
    h("div", { class: "box", style: "margin-bottom:12px;background:var(--surface)" },
      h("span", { class: "lbl" }, `${ch.network === "local" ? "로컬 EVM" : ch.network} · chain ${ch.chain_id}`),
      h("div", { class: "kv" }, h("span", {}, "신뢰 목록·폐기 레지스트리"), h("span", { class: "v hash" }, short(ch.registry))),
      h("div", { class: "kv" }, h("span", {}, "목적성 지원금 토큰"), h("span", { class: "v hash" }, short(ch.voucher)))),
    h("div", { class: "txs" }, items));
}

function renderSources() {
  const st = S.state;
  const src = st.merchants.source;
  fill(document.getElementById("sources"), 
    h("span", {}, `가맹점: ${src.name} (${src.provider}, ${src.kind}) — 대구 ${st.merchants.citywide_count.toLocaleString()}곳 중 ${st.merchants.gungu} ${st.merchants.whitelist_count}곳을 화이트리스트로 반영`),
    h("span", {}, `복지서비스: ${S.match ? (S.match.data_source.sample ? "샘플 (복지로 API 키 설정 시 실데이터)" : S.match.data_source.name) : "지원 찾기 후 표시"}`),
    h("span", {}, `금액(${won(st.program.monthly_amount)}/월, 1회 ${won(st.program.max_per_payment)})은 시연용 설정값`));
}

function render() {
  if (!S.state) return;
  const net = document.getElementById("net");
  net.textContent = `${S.state.chain.network === "local" ? "로컬 EVM" : S.state.chain.network} · 블록 ${S.state.chain.block}`;
  renderSteps();
  renderWallet();
  renderIssuer();
  renderOperator();
  renderPos();
  renderMonitor();
  renderChain();
  renderSources();
}

async function refresh() {
  try {
    S.state = await api("/api/state");
    render();
  } catch (e) {
    toast(e.message || "서버에 연결할 수 없습니다.", true);
  }
}

document.getElementById("reset").addEventListener("click", act.reset);
refresh();

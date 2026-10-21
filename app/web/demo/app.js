"use strict";

const GUNGU = ["중구", "동구", "서구", "남구", "북구", "수성구", "달서구", "달성군", "군위군"];
const HOUSEHOLD_TAGS = ["저소득", "한부모·조손", "다자녀", "장애인", "맞벌이"];
const STEP_DEFS = [
  ["지원 찾기", "AI가 지원을 찾아줌"],
  ["증명 발급", "서구청 → 시민 지갑"],
  ["선택 공개·지급", "필요한 사실만 공개"],
  ["가맹점 결제", "가맹점엔 금액만"],
  ["증명 폐기", "가구 상황 변경"],
  ["재검증", "폐기가 즉시 반영됨"],
  ["부정사용 탐지", "AI 권고 → 사람이 정지"],
  ["사업 종료·소각", "미사용 잔액 자동 반납"],
];
// 녹화 모드 자막 — 단계마다 녹화하면서 말할 한 줄. 마지막은 표준 순서를 모두 마친 뒤.
const CAPTIONS = [
  "AI가 보호자의 상황 설명을 읽고 받을 수 있는 지원과, 보여줘야 할 최소한의 사실을 정합니다",
  "발급은 체인에 아무것도 쓰지 않습니다 — 트랜잭션 수가 늘지 않습니다",
  "집행기관은 여섯 가지를 확인하지만, 받는 것은 '대상: 예'와 지원금 계산에 필요한 항목뿐입니다",
  "가맹점 단말에는 금액과 승인번호만 뜹니다 — 화이트리스트 밖 업소는 컨트랙트가 거부합니다",
  "가구 상황이 바뀌면 체인에는 폐기 비트 하나만 켜집니다 — 이름이나 개인정보는 기록되지 않습니다",
  "같은 증명을 다시 내면 다섯 번째 확인에서 즉시 실패하고, 결제도 컨트랙트가 막습니다",
  "AI는 가맹점 결제 패턴으로 정지를 권고할 뿐, 온체인 정지는 담당자가 확인하고 누릅니다",
  "사업 기간이 끝나면 남은 지원금은 자동 소각돼 반납됩니다 — 현금화도 이월도 없습니다",
  "한 바퀴가 끝났습니다 — 자격은 증명됐지만, 누가 지원받았는지는 체인에 남지 않았습니다",
];
// 테스트넷에서는 체인 시각을 옮길 수 없어 8단계 자막이 다르다 (사업 종료일이 실제로 지나야 소각할 수 있다)
const CAPTION_END_TESTNET = "테스트넷에서는 사업 종료일이 지난 뒤 누구나 burnExpired 로 남은 잔액을 소각합니다";
const END_TESTNET_TITLE = "테스트넷에서는 종료일 이후 burnExpired 를 호출합니다";
// 녹화 모드 "다음" 버튼이 따라가는 표준 순서 (로컬 EVM 12단계, 테스트넷 11단계). step: 자막 번호, spot: 결과가 나타나는 카드
const FLOW = [
  { key: "match", label: "지원 찾기", step: 0, spot: "#wallet" },
  { key: "issue", label: "증명 발급", step: 1, spot: "#org-issuer" },
  { key: "enroll", label: "제시·지급", step: 2, spot: "#org-operator" },
  { key: "pay", label: "결제 (8,000원)", step: 3, spot: "#org-pos" },
  { key: "pay-outside", label: "화이트리스트 밖 결제 시도", step: 3, spot: "#org-pos" },
  { key: "revoke", label: "증명 폐기", step: 4, spot: "#org-issuer" },
  { key: "reverify", label: "재검증", step: 5, spot: "#org-operator" },
  { key: "pay-revoked", label: "폐기 후 결제 시도", step: 5, spot: "#org-pos" },
  { key: "scan", label: "30일 결제 분석", step: 6, spot: "#org-monitor" },
  { key: "suspend", label: "1순위 가맹점 온체인 정지", step: 6, spot: "#org-monitor" },
  { key: "pay-suspended", label: "정지 가맹점 결제 시도", step: 6, spot: "#org-pos" },
  { key: "end", label: "사업 종료·소각", step: 7, spot: "#org-operator" },
];
// 버튼을 직접 눌렀을 때 자막·스포트라이트를 고르는 표 (run()의 key 앞부분 기준)
const MANUAL = {
  match: [0, "#wallet"], issue: [1, "#org-issuer"], enroll: [2, "#org-operator"], pay: [3, "#org-pos"],
  revoke: [4, "#org-issuer"], reverify: [5, "#org-operator"], scan: [6, "#org-monitor"], suspend: [6, "#org-monitor"],
  restore: [6, "#org-monitor"], end: [7, "#org-operator"], reset: [0, "#wallet"],
};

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
  lastAction: null,
  fromFlow: false,  // 마지막 동작이 녹화 모드 "다음"으로 실행됐는가
  present: false,   // 녹화 모드
  restoreShop: null,
  flow: 0,          // 녹화 모드 "다음"이 다음에 실행할 flowItems() 인덱스 (길이 + 1 = 마무리 자막)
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
  if (!res.ok) throw (data.error || (res.status === 404 ? { code: "NOT_FOUND", message: `서버에 없는 기능입니다 (${path})` }
    : { message: data.detail ? "입력값을 확인해 주세요." : `요청 실패 (${res.status})` }));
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
  S.lastAction = key;
  S.fromFlow = !!run._viaFlow;
  run._viaFlow = false;
  render();
  let ok = true;
  try {
    await fn();
  } catch (e) {
    ok = false;
    toast(e.message || "문제가 생겼습니다.", true);
  } finally {
    S.busy = null;
    await refresh();
  }
  return ok;
}

function btn(label, key, onclick, cls = "primary", disabled = false, title = null) {
  const busy = S.busy === key;
  return h("button", { type: "button", class: cls, onclick, disabled: disabled || !!S.busy, title },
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
    !!st?.program?.ended,
  ];
  const current = done.findIndex((d) => !d);
  return { done, current };
}
const ended = () => !!S.state?.program?.ended;
// 로컬 EVM 인가 — 사업 종료 시연(체인 시각 이동)은 로컬에서만 된다. 상태를 받기 전에는 로컬로 본다.
const isLocal = () => (S.state?.chain?.network ?? "local") === "local";
// 녹화 모드 표준 순서. 테스트넷에서는 "사업 종료·소각" 항목을 뺀다 (11단계)
const flowItems = () => (isLocal() ? FLOW : FLOW.filter((f) => f.key !== "end"));
const captionFor = (step) => (step === 7 && !isLocal() ? CAPTION_END_TESTNET : CAPTIONS[step]);
const defaultShop = () => {
  const f = S.state?.merchants.featured || [];
  return (f.find((m) => !m.demo && !m.simulated && !m.real) || f[0] || {}).shop_id || null;
};

// ── actions ────────────────────────────────────────────

const act = {
  match: () => run("match", async () => {
    // 서버 상한(app/matching.py Situation — 0~25세 · 10명)과 같게 거른다 — 넘기면 422 라 결과 대신 오류 알림만 보인다(시민 앱 app.js 와 같은 규칙)
    const ages = S.form.ages.split(/[,\s]+/).map((x) => parseInt(x, 10)).filter((x) => Number.isFinite(x) && x >= 0 && x <= 25).slice(0, 10);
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
  end: () => run("end", async () => {
    let r;
    try {
      r = await api("/api/program/end", {});
    } catch (e) {
      if (e.code === "NOT_LOCAL") throw { message: "테스트넷에서는 사업 종료 시각을 앞당길 수 없습니다. 로컬 EVM에서 시연해 주세요." };
      if (e.code === "NOT_FOUND") throw { message: "서버에 사업 종료 기능이 아직 없습니다 (POST /api/program/end)." };
      throw e;
    }
    toast(`사업이 끝나 남은 지원금 ${won(r.burned || 0)}이 자동 소각(반납)됐습니다.`);
  }),
  reset: () => run("reset", async () => {
    await api("/api/demo/reset", {});
    Object.assign(S, { match: null, verification: null, lastPay: null, issuedNote: false, revealed: 0, payShop: null, amount: 8000, flow: 0, fromFlow: false, restoreShop: null });
    S.seenTx = new Set();
    toast(isLocal() ? "새 체인에 처음부터 다시 배포했습니다." : "시연 상태를 초기화했습니다 (테스트넷 컨트랙트는 그대로).");
  }),
};

// ── 녹화 모드: 표준 순서 자동 진행 ─────────────────────

async function waitIdle() {
  for (let i = 0; i < 300 && S.busy; i++) await new Promise((r) => setTimeout(r, 100));
}

async function payAs(shop, amount) {
  S.payShop = shop;
  S.amount = amount;
  render();
  return act.pay();
}

async function flowNext() {
  const flow = flowItems();
  if (S.busy || S.flow > flow.length) return;
  if (S.flow === flow.length) { S.flow += 1; render(); return; }   // "완료" — 마무리 자막
  if (S.restoreShop) { S.payShop = S.restoreShop; S.amount = 8000; S.restoreShop = null; }   // 화이트리스트 밖 시도 뒤 원래 가맹점으로
  const item = flow[S.flow];
  S.flow += 1;
  run._viaFlow = true;
  render();
  let ok = true;   // 서버 오류로 실패한 단계는 진행도를 되돌려 같은 단계를 다시 누를 수 있게 한다
  switch (item.key) {
    case "match": ok = await act.match(); break;
    case "issue": ok = await act.issue(); break;
    case "enroll": ok = await act.enroll(); break;
    case "pay": ok = await payAs(defaultShop(), 8000); break;
    case "pay-outside":   // 단말에 거절 결과를 보여 준 채 두고, 다음 단계로 넘어갈 때 원래 가맹점으로 되돌린다
      S.restoreShop = S.payShop || defaultShop();
      ok = await payAs("DEMO-OUTSIDE", 3000);
      break;
    case "revoke": ok = await act.revoke(); break;
    case "reverify": ok = await act.reverify(); break;
    case "pay-revoked": ok = await payAs(S.payShop || defaultShop(), 8000); break;
    case "scan": ok = await act.scan(); break;
    case "suspend": {
      const rec = (S.state?.monitor?.report?.flagged || []).find((r) => r.level === "정지 권고" && !S.state.merchants.suspended[r.shop_id]);
      if (!rec) { run._viaFlow = false; ok = false; toast("정지 권고 가맹점이 없습니다. 먼저 30일 결제 분석을 실행해 주세요.", true); break; }
      ok = await act.suspend(rec.shop_id, rec.name);   // 정지 후 S.payShop이 그 가맹점으로 바뀐다
      break;
    }
    case "pay-suspended": ok = await payAs(S.payShop || defaultShop(), 8000); break;
    case "end": ok = await act.end(); break;
  }
  if (ok === false) { S.flow = Math.max(0, S.flow - 1); render(); }
}

function setPresent(on) {
  S.present = !!on;
  document.body.classList.toggle("present", S.present);
  try { localStorage.setItem("present", S.present ? "1" : "0"); } catch (e) { /* 사생활 모드 등 */ }
  const b = document.getElementById("present");
  if (b) { b.setAttribute("aria-pressed", S.present ? "true" : "false"); b.textContent = S.present ? "녹화 모드 끄기" : "녹화 모드"; }
  render();
}

function initPresent() {
  let on = false;
  try { on = localStorage.getItem("present") === "1"; } catch (e) { /* 무시 */ }
  const q = new URLSearchParams(location.search).get("present");
  if (q !== null) on = q === "1" || q === "true";
  setPresent(on);
}

document.addEventListener("keydown", (e) => {
  if (!S.present || e.altKey || e.ctrlKey || e.metaKey) return;
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
  const space = e.key === " " || e.key === "Spacebar";
  if (space && t && (t.tagName === "BUTTON" || t.tagName === "A")) return;   // 초점 있는 버튼은 Space 로 눌리므로 겹치지 않게
  if (e.key === "ArrowRight" || space) { e.preventDefault(); flowNext(); }
});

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
  const over = ended();

  parts.push(h("div", { class: "status-line", "aria-hidden": "true" },
    h("span", { class: "mono" }, new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" })),
    h("span", {}, "대구 증명지갑"),
    h("span", { class: "mono" }, "▮▮▮")));
  parts.push(h("div", { class: `balance${over ? " over" : ""}` },
    h("div", { class: "top" }, h("span", { class: "lbl" }, "목적성 지원금 잔액"), h("span", { class: "wallet-addr" }, short(st.wallet.address, 6, 4))),
    h("div", { class: "amt" }, won(st.wallet.balance)),
    over
      ? h("div", { class: "sub ended" }, st.program.expired_total ? `사업 종료 · 잔액 반납됨 (${won(st.program.expired_total)} 소각)` : "사업 종료 · 사용 불가 (소각 대기 — 누구나 burnExpired 호출 가능)")
      : h("div", { class: "sub" }, `${st.merchants.gungu} 급식카드 가맹점 ${st.merchants.whitelist_count.toLocaleString()}곳에서만 · 1회 ${won(st.program.max_per_payment)} 한도`),
    // 종료 뒤 소각 전(테스트넷에서 종료일이 지난 상태): 장부에는 남아 있지만 쓸 수 없는 금액
    Number(st.wallet.ledger_balance || 0) > Number(st.wallet.balance || 0)
      ? h("div", { class: "sub ledger" }, `장부 잔액 ${won(st.wallet.ledger_balance)} · 사업 종료로 사용 불가`) : null));

  parts.push(c && S.match ? matchSummary() : matchPanel());
  if (c) parts.push(credentialCard(c));
  // 지급 이력은 서버 메모리에만 있어 테스트넷에서 서버를 다시 켜면 0이 된다 — 체인에 잔액이 남아 있으면 결제 패널을 보여 준다
  if (st.operator.enrollments > 0 || st.wallet.receipts.length || Number(st.wallet.ledger_balance || st.wallet.balance || 0) > 0) parts.push(payPanel());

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
      h("textarea", { id: "story", maxlength: 1000, oninput: (e) => (f.story = e.target.value) }, f.story)),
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
          featured.filter((m) => !m.demo && !m.simulated && !m.real).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop },
            `${m.name} · ${m.categories.join("/") || m.type}`))),
        featured.some((m) => m.simulated) ? h("optgroup", { label: "모의 가맹점 (부정사용 탐지 시연)" },
          featured.filter((m) => m.simulated).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop },
            `${m.name}${st.merchants.suspended[m.shop_id] ? " · 정지됨" : ""}`))) : null,
        featured.some((m) => m.real) ? h("optgroup", { label: "실데이터 가맹점 (실제 결제 파일)" },
          featured.filter((m) => m.real).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop },
            `${m.name}${st.merchants.suspended[m.shop_id] ? " · 정지됨" : ""}`))) : null,
        h("optgroup", { label: "화이트리스트 밖" },
          featured.filter((m) => m.demo).map((m) => h("option", { value: m.shop_id, selected: m.shop_id === S.payShop }, m.name))))),
    h("div", { class: "row" },
      h("div", { class: "field" }, h("label", { for: "amt" }, "금액(원)"),
        h("input", { id: "amt", type: "number", min: "100", step: "100", value: S.amount, oninput: (e) => (S.amount = e.target.value) })),
      h("div", { class: "field" }, h("span", { class: "lbl" }, " "), btn("결제하기", "pay", act.pay, "primary wide"))),
    h("p", { class: "hint" }, "코인도 가스비도 필요 없습니다. 지갑은 결제 의사에 서명만 하고, 집행기관이 대신 제출합니다."),
    st.wallet.receipts.length ? h("div", { class: "receipts" }, st.wallet.receipts.slice(0, 5).map((r) =>
      h("div", { class: "receipt" },
        h("span", {}, r.merchant, r.approval_no ? h("span", { class: "appr mono" }, `승인 ${r.approval_no}`) : null),
        h("span", { class: "amt" }, `−${won(r.amount)}`)))) : null);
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
    c?.revoked ? h("div", { class: "alert" }, `증명 #${c.status_idx} 폐기됨 — 체인에는 비트 하나만 켜졌고, 이름이나 개인정보는 기록되지 않습니다.`) : null,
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
  el.classList.toggle("active", current === 2 || current === 5 || current === 7);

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
    ended() ? h("div", { class: "alert ok" }, st.program.expired_total
      ? `사업 기간 종료 — 미사용 잔액 ${won(st.program.expired_total)}을 컨트랙트가 소각(반납)했습니다. 이후 지급·결제는 ProgramEnded로 거부됩니다.`
      : "사업 기간 종료 — 지급·결제는 ProgramEnded로 거부됩니다. 남은 잔액은 누구나 burnExpired 로 소각(반납)할 수 있습니다.") : null,
    h("div", { class: "org-actions" },
      btn("같은 증명으로 다시 검증", "reverify", act.reverify, current === 5 ? "primary" : "ghost", !c || st.operator.enrollments === 0),
      btn("사업 기간 종료 → 미사용 잔액 소각", "end", act.end, "danger", st.operator.enrollments === 0 || ended() || !isLocal(),
        isLocal() ? null : END_TESTNET_TITLE)));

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
        : h("span", { class: `chip ${shop.demo ? "fail" : "chain"}` }, shop.demo ? "화이트리스트 밖" : shop.simulated ? "모의 가맹점 (온체인)" : shop.real ? "실데이터 (온체인)" : "화이트리스트 (온체인)")),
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
          r.real ? h("span", { class: "chip" }, "실데이터") : null,
          sus ? h("span", { class: "chip fail" }, "정지됨 (온체인)") : null,
          h("span", { class: `chip ${LEVEL_CHIP[r.level]}` }, r.level))),
      h("div", { class: "score", title: `이상 점수 ${r.anomaly}` }, h("span", { style: `width:${Math.round((r.anomaly / maxA) * 100)}%` })),
      r.reasons.length ? h("ul", { class: "reasons" }, r.reasons.slice(0, 4).map(fmtReason))
        : h("p", { class: "mon-note" }, "여러 지표가 함께 평소와 다르지만 뚜렷한 이유는 없습니다. 우선순위 낮음."),
      h("div", { class: "org-actions" },
        sus ? btn("소명 확인 → 정지 해제", `restore-${r.shop_id}`, () => act.restore(r.shop_id, r.name), "ghost")
          : r.level !== "참고" ? btn("확인했음 → 온체인 정지", `suspend-${r.shop_id}`, () => act.suspend(r.shop_id, r.name), r.level === "정지 권고" ? "danger" : "ghost") : null));
  };

  // 실데이터 모드(REAL_PAYMENTS_CSV): 모의 거래 대신 실제 결제 파일을 분석한다. 심어 둔 정답지가 없다
  const real = !!mon?.real;
  const info = rep?.real || mon?.simulation || {};
  const range = (info.date_range || []).map((d) => String(d).slice(0, 10));
  const realNote = real
    ? `실제 결제 파일 ${info.source_file || ""} — 쓸 수 있는 결제 ${Number(info.rows_out || 0).toLocaleString()}건${range.length === 2 ? ` (${range[0]} ~ ${range[1]})` : ""}. 합성 거래가 아니므로 심어 둔 정답지는 없습니다.`
    : null;

  fill(el,
    h("div", { class: "org-head" },
      h("div", {}, h("h3", {}, "AI 부정사용 탐지"), h("p", { class: "role" }, "iM뱅크 집행기관 · 가맹점 결제 패턴 분석")),
      h("span", { style: "display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end" },
        real ? h("span", { class: "chip warn" }, "실데이터") : null,
        h("span", { class: "chip" }, "AI는 권고만 · 정지는 사람이"))),
    real
      ? h("p", { class: "mon-note" }, "입력은 집행기관이 원래 보는 가명 주소·가맹점·금액·시각뿐입니다. ", realNote)
      : h("p", { class: "mon-note" },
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
    rep?.answer_key ? h("details", { class: "key" },
      h("summary", {}, "시뮬레이션에 심어 둔 패턴과 탐지 결과 (정답 확인)"),
      h("table", {}, rep.answer_key.map((a) => h("tr", {},
        h("td", {}, a.name), h("td", {}, a.description),
        h("td", {}, h("span", { class: `chip ${LEVEL_CHIP[a.detected_level] || ""}` }, a.detected_level)))))) : null,
    h("div", { class: "org-actions" },
      btn(rep ? "다시 분석" : "지난 30일 결제 분석", "scan", act.scan, current === 6 && !rep ? "primary" : "ghost")),
    rep ? h("p", { class: "mon-note" }, `모델: ${rep.model}.${real ? "" : " 합성 데이터 평가 결과는 docs/fraud_eval.json"}`) : null);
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
  const burned = Number(S.state.program.expired_total || 0);
  fill(wrap,
    h("div", { class: `chain-sum${burned > 0 ? " three" : ""}` },
      h("div", {}, h("div", { class: "num" }, ch.tx_count), h("div", { class: "lbl" }, "트랜잭션")),
      h("div", { class: "zero" }, h("div", { class: "num" }, "0"), h("div", { class: "lbl" }, "개인정보 기록")),
      burned > 0 ? h("div", { class: "burn" }, h("div", { class: "num" }, won(burned)), h("div", { class: "lbl" }, "소각(반납)")) : null),
    S.issuedNote && S.lastAction === "issue" ? h("p", { class: "chain-note" }, "방금 발급했지만 체인 기록 없음 — 트랜잭션 수가 그대로입니다.") : null,
    h("div", { class: "box", style: "margin-bottom:12px;background:var(--surface)" },
      h("span", { class: "lbl" }, `${netName(ch)} · chain ${ch.chain_id}`),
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

// 네트워크 표시 이름 — 서버가 준 network_name 을 우선하고, 없으면 프로필 키로 고른다
const NET_NAMES = { local: "로컬 EVM", amoy: "Polygon Amoy 테스트넷", daeguchain: "대구체인" };
const netName = (ch) => ch.network_name || NET_NAMES[ch.network] || ch.network;

// 녹화 모드: 방금 실행한 동작의 결과가 나타난 카드에 스포트라이트, 하단에 그 단계의 자막
const SPOTS = ["#wallet", "#org-issuer", "#org-operator", "#org-pos", "#org-monitor", "#chain"];
function presentFocus() {
  const flow = flowItems();
  if (S.flow > flow.length) return { step: CAPTIONS.length - 1, spot: "#chain", label: "끝" };   // 표준 순서를 모두 마친 뒤
  let step = 0, spot = "#wallet";
  if (S.fromFlow && S.flow > 0) ({ step, spot } = flow[S.flow - 1]);
  else if (S.lastAction) [step, spot] = MANUAL[S.lastAction.split("-")[0]] || [0, "#wallet"];
  return { step, spot, label: `${step + 1}/${STEP_DEFS.length}` };
}
function renderPresent() {
  const focus = presentFocus();
  for (const sel of SPOTS) document.querySelector(sel)?.classList.toggle("spot", S.present && sel === focus.spot);
  if (S.present && !S.busy && renderPresent._last !== focus.spot) {   // 단이 각각 스크롤되므로 결과 카드를 보이는 곳으로
    renderPresent._last = focus.spot;
    document.querySelector(focus.spot)?.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
  const bar = document.getElementById("caption");
  if (!bar) return;
  bar.hidden = !S.present;
  if (!S.present) return;
  const flow = flowItems();
  const item = flow[S.flow];
  const finished = S.flow > flow.length;
  fill(bar,
    h("span", { class: "cap-step mono" }, focus.label),
    h("span", { class: "cap-text" }, captionFor(focus.step)),
    h("span", { class: "cap-prog mono" }, `${Math.min(S.flow, flow.length)} / ${flow.length}`),
    h("button", { type: "button", class: "primary", id: "flow-next", onclick: flowNext, disabled: !!S.busy || finished,
      title: item ? `다음: ${item.label} (→ 또는 Space)` : finished ? "모든 단계를 마쳤습니다" : "마무리 자막 보기" },
      S.busy ? [h("span", { class: "spin" }), " 처리 중"] : item ? `다음 → ${item.label}` : finished ? "끝" : "완료"));
}

function render() {
  if (!S.state) return;
  const net = document.getElementById("net");
  const ch = S.state.chain;
  net.textContent = `${netName(ch)} · 블록 ${ch.block}`;
  net.classList.toggle("chain", ch.network !== "local");
  renderSteps();
  renderWallet();
  renderIssuer();
  renderOperator();
  renderPos();
  renderMonitor();
  renderChain();
  renderSources();
  renderPresent();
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
document.getElementById("present")?.addEventListener("click", () => setPresent(!S.present));
initPresent();
refresh();
setInterval(() => { const t = document.querySelector(".status-line .mono"); if (t) t.textContent = new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" }); }, 30000);

/* 발표 덱 — 이동(←/→, Home/End, #n 해시)과 10번 슬라이드(온체인 기록) 렌더링.
   file:// 에서 그대로 열리도록 fetch 를 쓰지 않는다. 기록은 testnet_evidence.js 가 전역으로 심는다. */
(() => {
  const slides = [...document.querySelectorAll('.slide')];
  const total = slides.length;
  let current = 0;

  // ── 크기 맞춤: 1920×1080 슬라이드를 화면에 맞게 통째로 축소 ──
  function fit() {
    const s = Math.min(innerWidth / 1920, innerHeight / 1080);
    document.documentElement.style.setProperty('--scale', s.toFixed(4));
  }

  function go(n, push = true) {
    n = Math.max(0, Math.min(total - 1, n));
    slides.forEach((el, i) => el.classList.toggle('active', i === n));
    current = n;
    if (push) history.replaceState(null, '', '#' + (n + 1));
    document.title = `${n + 1}/${total} · ${slides[n].dataset.title || '대구 증명지갑'} — 발표 자료`;
  }

  function fromHash() {
    const n = parseInt(location.hash.replace('#', ''), 10);
    go(Number.isFinite(n) ? n - 1 : 0, false);
  }

  addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === 'ArrowRight' || k === 'ArrowDown' || k === ' ' || k === 'PageDown' || k === 'Enter') { go(current + 1); e.preventDefault(); }
    else if (k === 'ArrowLeft' || k === 'ArrowUp' || k === 'PageUp' || k === 'Backspace') { go(current - 1); e.preventDefault(); }
    else if (k === 'Home') { go(0); e.preventDefault(); }
    else if (k === 'End') { go(total - 1); e.preventDefault(); }
  });
  document.querySelectorAll('.nav button').forEach((b) => b.addEventListener('click', () => go(current + (b.dataset.go === 'next' ? 1 : -1))));
  addEventListener('hashchange', fromHash);
  addEventListener('resize', fit);

  // ── 슬라이드 번호·바닥글 ──
  slides.forEach((el, i) => {
    const foot = document.createElement('div');
    foot.className = 'foot';
    foot.innerHTML = `<span>대구 증명지갑 · 2026 AI Blockchain Challenge in Daegu</span><span class="counter">${i + 1} / ${total}</span>`;
    el.appendChild(foot);
  });

  // ── 10번: 온체인 기록 ──
  const MAX_ROWS = 9;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const num = (n) => Number(n || 0).toLocaleString('ko-KR');
  const short = (h) => (h && h.length > 20 ? `${h.slice(0, 10)}…${h.slice(-6)}` : h || '');
  const kstFmt = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
  const kst = (ts) => (ts ? kstFmt.format(new Date(ts * 1000)).replace(/\. /g, '-').replace(/\.$/, '').replace(/-(\d\d:)/, ' $1') : '—');
  const kstDate = (ts) => (ts ? kst(ts).slice(0, 10) : '—');
  const CMD = `<div class="cmd"><div><span class="c"># 1) 테스트넷 배포 — 테스트넷 전용 지갑 · 파우셋 POL · .env 의 OPERATOR_PRIVATE_KEY</span></div><div>.venv/bin/python scripts/deploy_amoy.py</div>` +
    `<div><span class="c"># 2) CHAIN_MODE=rpc 로 서버를 켜고 시연 한 바퀴 (또는 scripts/capture_demo.py)</span></div><div>CHAIN_MODE=rpc .venv/bin/python -m app</div>` +
    `<div><span class="c"># 3) 체인에서 기록을 읽어 이 슬라이드를 다시 만든다</span></div><div>.venv/bin/python scripts/testnet_evidence.py</div></div>`;

  function pickRows(rows) {
    // 9줄 안에 이야기 전체가 들어가게: 종류별 첫 기록을 먼저, 남는 자리는 시간순으로 채운다.
    if (rows.length <= MAX_ROWS) return rows;
    const seen = new Set(); const picked = [];
    rows.forEach((r) => { if (!seen.has(r.kind)) { seen.add(r.kind); picked.push(r); } });
    for (const r of rows) { if (picked.length >= MAX_ROWS) break; if (!picked.includes(r)) picked.push(r); }
    return picked.slice(0, MAX_ROWS).sort((a, b) => a.block - b.block || (a.tx_index || 0) - (b.tx_index || 0));
  }

  function renderEvidence() {
    const body = document.getElementById('ev-body');
    const ev = window.TESTNET_EVIDENCE;
    if (!ev || !ev.summary || !Array.isArray(ev.rows)) {
      body.innerHTML = `<div id="ev-missing"><div class="note warn"><b>testnet_evidence.js 가 없습니다.</b> 아래 세 명령을 차례로 실행하면 이 슬라이드가 테스트넷 기록으로 채워집니다. 배포 전에는 <code class="mono">scripts/testnet_evidence.py --from-results docs/screens/results.json</code> (마지막 캡처의 로컬 EVM 기록) 또는 <code class="mono">--local</code> 로 미리 볼 수 있습니다.</div>${CMD}</div>`;
      return;
    }
    const s = ev.summary;
    const local = !s.network || s.network === 'local';
    const amoy = s.network === 'amoy' || !local;   // 로컬 EVM 이 아니면 실배포 기록(Amoy · 대구체인 등)으로 보여 준다
    const netName = s.network === 'amoy' ? 'Polygon Amoy 테스트넷' : local ? '로컬 EVM (eth-tester)'
      : s.network === 'daeguchain' ? '대구체인' : `${s.network} (RPC)`;
    const verifier = s.network === 'amoy' ? 'Polygonscan' : s.explorer ? '탐색기' : '노드';
    const rows = pickRows(ev.rows);
    const hidden = ev.rows.length - rows.length;
    document.getElementById('ev-title').innerHTML = amoy
      ? `${esc(netName)}에 남은 기록 <small>모든 해시는 ${esc(verifier)}에서 검증할 수 있습니다 — 체인에 개인정보는 0바이트</small>`
      : '한 번의 시연에서 체인에 남은 것 <small>로컬 EVM 기록 — 테스트넷 배포 전. 표의 구조는 배포 후에도 같습니다</small>';

    const head = `<div id="ev-head"><span class="net ${amoy ? '' : 'local'}">${esc(netName)}${s.chain_id ? ` · chain id ${esc(s.chain_id)}` : ''}</span>` +
      `<div class="addrs"><div><b>CredentialRegistry</b>${esc(s.registry || '—')}</div><div><b>PurposeVoucher</b>${esc(s.voucher || '—')}</div></div></div>`;
    const kpis = `<div id="ev-kpis"><div><b>${num(s.tx_count)}건</b><span>트랜잭션</span></div><div><b>${num(s.total_gas)}</b><span>총 가스</span></div>` +
      `<div><b>${esc(kstDate(s.first_timestamp))}</b><span>${s.first_timestamp && s.last_timestamp && kstDate(s.first_timestamp) !== kstDate(s.last_timestamp) ? '→ ' + esc(kstDate(s.last_timestamp)) + ' ' : ''}KST · 블록 ${num(s.from_block)}–${num(s.to_block)}</span></div>` +
      `<div><b>${num(s.privacy_passed)}/${num(s.tx_count)}</b><span>이벤트 인자 형식 검사 · 인자는 주소·해시·정수뿐(개인정보 없음은 주장 안 함)</span></div></div>`;

    const tr = rows.map((r, i) => {
      const evs = Object.entries(r.counts || {}).map(([k, v]) => (v > 1 ? `${k}×${v}` : k)).join(', ') || '—';
      const hash = r.explorer ? `<a href="${esc(r.explorer)}" target="_blank" rel="noopener">${esc(short(r.hash))}</a>` : `<span>${esc(short(r.hash))}</span>`;
      return `<tr><td class="c">${i + 1}</td><td>${esc(r.label)}</td><td class="ev">${esc(evs)}</td><td class="r">${num(r.block)}</td><td class="r">${esc(kst(r.timestamp))}</td><td class="r">${num(r.gas_used)}</td><td class="hash">${hash}</td><td class="c ${r.status === 1 ? 'ok' : 'accent'}">${r.status === 1 ? '성공' : '실패'}</td></tr>`;
    }).join('');
    const table = `<table class="grid" id="ev-table"><tr><th class="c">#</th><th>기록</th><th>이벤트</th><th class="r">블록</th><th class="r">시각 (KST)</th><th class="r">가스</th><th>해시${amoy ? ` (${esc(verifier)})` : ''}</th><th class="c">상태</th></tr>${tr}</table>`;

    const badge = amoy
      ? `<span class="badge">${esc(netName)} · ${esc(verifier)}에서 검증 가능</span>`
      : `<span class="badge local">로컬 EVM 기록 — 테스트넷 배포 전 (<code>scripts/deploy_amoy.py</code> 후 <code>testnet_evidence.py</code> 로 교체)</span>`;
    const more = `<span class="more">${hidden > 0 ? `표에는 ${rows.length}건만 — 전체 ${num(ev.rows.length)}건은 testnet_evidence.md<br>` : ''}${s.source === 'results' ? '출처: capture_demo.py 결과(results.json)' : '출처: 체인에서 직접 읽음(get_logs)'}</span>`;
    body.innerHTML = head + kpis + table + `<div id="ev-foot">${badge}${more}</div>`;
  }

  // ── 11번: 테스트넷 배포 상태 (한 줄로 뒤집는다) ──
  // 'auto' 면 testnet_evidence.js 의 네트워크로 판단한다 — Amoy 기록으로 다시 만들면 저절로 "완료"가 된다.
  // 기록을 다시 만들기 전에 먼저 뒤집어야 하면 아래를 객체로 바꾼다:
  //   const TESTNET_STATUS = { done: true, network: 'Polygon Amoy', registry: '0x…', voucher: '0x…' };
  const TESTNET_STATUS = 'auto';

  function renderTestnetStatus() {
    const ev = window.TESTNET_EVIDENCE;
    const st = TESTNET_STATUS === 'auto'
      ? (ev && ev.summary && ev.summary.network === 'amoy'
        ? { done: true, network: 'Polygon Amoy', registry: ev.summary.registry, voucher: ev.summary.voucher }
        : { done: false })
      : TESTNET_STATUS;
    const scope = document.getElementById('scope-testnet');
    const road = document.getElementById('roadmap-testnet');
    if (!scope || !road) return;
    if (!st.done) {
      scope.innerHTML = '<b>테스트넷 실배포</b> — 스크립트만 준비';
      road.textContent = 'Polygon Amoy 테스트넷 배포';
      return;
    }
    const brief = (h) => (h && h.length > 14 ? `${h.slice(0, 8)}…${h.slice(-4)}` : h || '—');
    const nb = (t) => `<span class="mono" style="font-size:19px;white-space:nowrap">${esc(t)}</span>`;
    const addrs = `${nb(brief(st.registry))} · ${nb(brief(st.voucher))}`;
    scope.innerHTML = `<b>테스트넷 실배포</b> — 완료 (${esc(st.network || 'Amoy')})`;
    road.innerHTML = `${esc(st.network || 'Polygon Amoy')} 테스트넷 배포 — <b>완료</b> (${addrs})`;   // 레지스트리 · 토큰 주소 순, 전체 주소는 10번
    const real = document.querySelector('.scope .col.real ul');   // 배포가 끝났으면 "미구현"이 아니라 "실제" 열에 둔다
    if (real) real.appendChild(scope);
    scope.closest('.slide')?.classList.add('deployed');
  }

  try { renderEvidence(); renderTestnetStatus(); } catch (e) { console.error('evidence render failed', e); }   // 10·11번이 깨져도 덱은 뜬다
  fit();
  fromHash();
})();

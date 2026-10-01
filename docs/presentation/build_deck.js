#!/usr/bin/env node
/*
 * 대구 증명지갑 — 10분 발표자료 생성기 (pptxgenjs)
 *
 *   node docs/presentation/build_deck.js
 *   VIDEO_PATH=docs/presentation/시연영상_초안.mp4 node docs/presentation/build_deck.js
 *
 * 출력: docs/presentation/대구증명지갑_발표_10분.pptx, docs/presentation/발표대본.md
 * PDF 는 LibreOffice 로 따로 만든다 (README.md 참고).
 *
 * 숫자는 docs/proposal/제안요약서_본문.txt · docs/fraud_eval.json · docs/deck/testnet_evidence.js 에서만 가져온다.
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const OUT_DIR = __dirname;
const pptxgen = require(path.join(ROOT, 'tools', 'deck', 'node_modules', 'pptxgenjs'));

const VIDEO_PATH = process.env.VIDEO_PATH
  ? path.resolve(process.cwd(), process.env.VIDEO_PATH)
  : path.join(OUT_DIR, '시연영상_초안.mp4');
const POSTER_PATH = path.join(OUT_DIR, '시연영상_포스터.png');
const PDF_VARIANT = !!process.env.PDF_VARIANT; // PDF 변환용 — 영상 대신 포스터 (OUT_PPTX 로 출력 경로 지정)
const TIMELINE_CANDIDATES = ['timeline.json', '시연영상_타임라인.json', '시연영상_타임라인.md', '시연영상_타임라인.txt'];

const SCREENS = path.join(ROOT, 'docs', 'screens');
const PROPOSAL = path.join(ROOT, 'docs', 'proposal');

// ---------------------------------------------------------------- 팔레트 · 글꼴
const C = {
  bg: 'FFFFFF',
  card: 'EEF1F3',
  ink: '16202B',
  ink2: '243140', // 어두운 슬라이드 위 카드
  accent: 'AE3527',
  blue: '2B4A6F',
  ok: '2C6A4D',
  muted: '59656F',
  line: 'D5DBE0',
  paper: 'F7F8F9',
  white: 'FFFFFF',
  soft: 'F5E9E7', // accent 옅은 배경
  blueSoft: 'E6ECF3',
  okSoft: 'E4EFE9',
};
const KO = 'Malgun Gothic';
const MONO = 'Courier New';
const FOOTER = '대구 증명지갑 · 2026 AI Blockchain Challenge in Daegu';

// ---------------------------------------------------------------- 데이터
function loadEvidence() {
  const src = fs.readFileSync(path.join(ROOT, 'docs', 'deck', 'testnet_evidence.js'), 'utf8');
  const head = 'window.TESTNET_EVIDENCE = ';
  const start = src.indexOf(head) + head.length;
  const end = src.lastIndexOf(';');
  return JSON.parse(src.slice(start, end));
}
const EV = loadEvidence();
const FRAUD = JSON.parse(fs.readFileSync(path.join(ROOT, 'docs', 'fraud_eval.json'), 'utf8'));

function fmt(n) { return n.toLocaleString('en-US'); }
function shortHash(h) { return h.slice(0, 10) + '…' + h.slice(-6); }
function eventLabel(row) {
  const keys = Object.keys(row.counts || {});
  if (!keys.length) return '—';
  return keys.map((k) => (row.counts[k] > 1 ? `${k}×${row.counts[k]}` : k)).join(', ');
}

// 부정사용 탐지 스트레스 표 (fraud_eval.json)
const STRESS = FRAUD.summary.stress_camouflaged
  .filter((r) => [1.0, 0.5, 0.3, 0.1].includes(r.intensity))
  .sort((a, b) => b.intensity - a.intensity)
  .map((r) => ({
    label: `${Math.round(r.intensity * 100)}%`,
    value: parseInt(r.fraud_recommended.split('/')[0], 10),
    total: parseInt(r.fraud_recommended.split('/')[1], 10),
  }));
const NON_FRAUD_EVALS = FRAUD.summary.non_fraud_merchant_evaluations; // 3193
const FALSE_RECS = FRAUD.summary.false_recommendations_total; // 0
const REVIEWS_PER_MONTH = FRAUD.summary.normal_reviews_per_month; // 1.7

// ---------------------------------------------------------------- 타이밍 · 대본
// 합계는 600초여야 한다 (아래에서 검사).
const TIMING = [
  { n: 1, title: '표지', sec: 25 },
  { n: 2, title: '문제', sec: 45 },
  { n: 3, title: '해결: 한 바퀴', sec: 40 },
  { n: 4, title: '구조', sec: 40 },
  { n: 5, title: '검증 6단계 · 컨트랙트가 강제하는 것', sec: 40 },
  { n: 6, title: '시연 영상', sec: 210 },
  { n: 7, title: 'AI ① 복지 매칭', sec: 30 },
  { n: 8, title: 'AI ② 부정사용 탐지', sec: 40 },
  { n: 9, title: '체인에 남은 것', sec: 30 },
  { n: 10, title: '정직한 범위', sec: 30 },
  { n: 11, title: '기대효과와 확장', sec: 30 },
  { n: 12, title: '로드맵', sec: 20 },
  { n: 13, title: '마무리', sec: 20 },
];
const TOTAL_SEC = TIMING.reduce((a, t) => a + t.sec, 0);
if (TOTAL_SEC !== 600) throw new Error(`타이밍 합계가 600초가 아닙니다: ${TOTAL_SEC}`);
const secOf = (n) => TIMING.find((t) => t.n === n).sec;

// 시연 영상 구간 — 녹화 모드 12단계(로컬 EVM) 또는 11단계(테스트넷) + 시작·마무리. 단계별로 말할 것.
// docs/presentation/timeline.json (record_demo.py 가 씀) 이 있으면 각 단계의 시작 시각을 거기서 가져온다.
const STEP_SAY = [
  ['시작 화면', '한 화면에 시민 지갑, 기관 세 곳, 그리고 체인에 실제로 남은 기록이 나란히 있습니다.'],
  ['① 지원 찾기', '보호자가 상황을 적으면 AI가 받을 수 있는 지원과 보여줘야 할 최소한의 사실을 골라 줍니다. 이 녹화는 키 없이 규칙 기반으로 돌린 화면입니다.'],
  ['② 증명 발급', '서구청이 증명을 발급합니다. 오른쪽 트랜잭션 수가 늘지 않습니다. 발급은 체인에 0건입니다.'],
  ['③ 선택 공개·지급', '체크한 4개만 iM뱅크에 보입니다. 여섯 가지를 확인하지만 받는 것은 "대상: 예"와 지원금 계산·중복 방지에 필요한 아동 수·가명 번호뿐입니다.'],
  ['④ 가맹점 결제', '실제 공공데이터 가맹점 단말에 금액과 승인번호만 뜹니다. 이름도, 지원 대상 여부도 전달되지 않습니다.'],
  ['⑤ 화이트리스트 밖 결제 시도', '목록 밖 업소를 고르면 컨트랙트가 MerchantNotAllowed 로 거부합니다.'],
  ['⑥ 증명 폐기', '가구 상황이 바뀌어 서구청이 폐기합니다. 체인에는 폐기 비트 하나만 켜집니다.'],
  ['⑦ 재검증', '같은 증명을 다시 제시하면 다섯 번째 확인, 폐기 여부에서 즉시 실패합니다.'],
  ['⑧ 폐기 후 결제 시도', '결제도 컨트랙트가 CredentialRevoked 로 거부합니다. 오프체인 검증을 건너뛰어도 체인에서 막힙니다.'],
  ['⑨ 30일 결제 분석', 'AI가 모의 가맹점 120곳의 한 달치 결제를 분석해 이유와 함께 정지를 권고합니다. AI는 스스로 정지하지 않습니다.'],
  ['⑩ 1순위 가맹점 온체인 정지', '담당자가 "확인했음"을 누르면 그때 온체인에서 정지됩니다.'],
  ['⑪ 정지 가맹점 결제 시도', '정지된 가맹점으로 결제하면 MerchantNotAllowed 로 거부됩니다.'],
  ['⑫ 사업 종료·소각', '로컬 EVM 의 시각을 종료일 뒤로 옮기고 burnExpired 로 남은 잔액을 반납합니다. 이후 결제는 ProgramEnded 로 거부됩니다.'],
  ['마무리', '한 바퀴가 끝났습니다. 자격은 증명됐지만, 누가 지원받았는지는 체인에 남지 않았습니다.'],
];
const DEFAULT_STEP_T = [0, 4, 22, 36, 55, 70, 82, 96, 110, 120, 140, 155, 168, 185]; // 타임라인 파일이 없을 때의 대략치(초)

function mmss(sec) { const s = Math.round(sec); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }

function loadTimeline() {
  for (const name of TIMELINE_CANDIDATES) {
    const p = path.join(OUT_DIR, name);
    if (!fs.existsSync(p)) continue;
    const text = fs.readFileSync(p, 'utf8').trim();
    if (name.endsWith('.json')) {
      try {
        const j = JSON.parse(text);
        if (j && Array.isArray(j.steps)) return { name, text, duration: j.duration, steps: j.steps };
      } catch (e) { /* 아래 텍스트로 처리 */ }
    }
    return { name, text };
  }
  return null;
}
const TIMELINE = loadTimeline();
const VIDEO_DURATION = (TIMELINE && TIMELINE.duration) || null;
// 테스트넷 녹화는 11단계다(체인 시각을 옮길 수 없어 '사업 종료·소각' 이 없다) — 타임라인에 없는 단계는 큐에서 뺀다
if (TIMELINE && TIMELINE.steps && !TIMELINE.steps.some((s) => /종료/.test(s.label || ''))) {
  const i = STEP_SAY.findIndex(([k]) => /종료/.test(k));
  if (i >= 0) STEP_SAY.splice(i, 1);
}
const N_STEPS = STEP_SAY.length - 2;   // 시작·마무리 제외
const ON_TESTNET = EV.summary.network === 'amoy';
if (ON_TESTNET) STEP_SAY[0][1] += ' 이 녹화는 Polygon Amoy 테스트넷에서 돌린 것이라, 오른쪽 기록의 해시는 Polygonscan 에서 바로 확인됩니다.';

// [시작, 끝, 단계, 말할 것]
const VIDEO_CUES = (() => {
  const starts = (TIMELINE && TIMELINE.steps ? TIMELINE.steps.map((s) => s.t) : DEFAULT_STEP_T).slice(0, STEP_SAY.length);
  const end = VIDEO_DURATION || 200;
  return STEP_SAY.map(([name, say], i) => {
    const a = i === 0 ? 0 : (starts[i] != null ? starts[i] : DEFAULT_STEP_T[i]);
    const b = i + 1 < starts.length ? starts[i + 1] : end;
    const cap = TIMELINE && TIMELINE.steps && TIMELINE.steps[i] ? TIMELINE.steps[i].caption : null;
    return [mmss(a), mmss(b), name, say, cap];
  });
})();

const NARRATION = {
  1: '안녕하세요, 팀 김수민입니다. 공모주제 5번, 블록체인 기반 신뢰 인프라로 "대구 증명지갑"을 제안합니다. 한 줄로 말하면 "덜 보여주고, 더 받는다"입니다. 복지 자격은 증명되지만, 누가 지원받는지는 드러나지 않는 구조입니다.',
  2: '문제는 네 가지입니다. 첫째, 자격 하나를 확인받으려고 소득액과 가족 구성까지 통째로 넘깁니다. 둘째, 자격 증명과 지원금이 한 장의 카드에 붙어 있어 카드를 내미는 순간 지원 대상임이 드러납니다. 셋째, 대구 아동급식카드 가맹점 4,659곳 중 편의점이 1,681곳, 36.1%입니다. 넷째, 카드깡과 한도 쪼개기는 결제 이후 기록에서만 드러나고, 담당자가 가맹점 전체를 일일이 살펴볼 수 없습니다.',
  3: '해결은 한 바퀴입니다. 공모주제의 세 갈래, 신원·데이터 주권·토큰화를 기능 셋으로 나열하지 않고 같은 지갑 안에서 도는 한 사이클로 묶었습니다. 구청이 서명한 증명을 시민이 직접 보유하고, 심사 때는 필요한 항목만 골라 공개하며, 통과한 지원금은 지정 가맹점에서만 쓰이는 목적성 토큰으로 받습니다. 지급·사용 이력과 폐기 상태가 다음 심사의 근거가 되어 루프가 닫힙니다.',
  4: '구조입니다. 원본 데이터와 개인정보는 전부 오프체인, 구청·지갑·집행기관에 있습니다. 체인에는 해시·서명·상태만 넘어갑니다. 발급은 체인에 아무것도 쓰지 않습니다. 지급은 가명 주소와 금액, 가명 번호, 키 지문. 결제는 가맹점과 금액, 영수증 해시. 폐기는 상태 인덱스 하나입니다. 이름·소득·아이 정보는 0바이트입니다. 그래서 블록체인의 불변성과 개인정보보호법의 파기 의무가 충돌하지 않습니다.',
  5: '집행기관이 증명을 받으면 여섯 단계를 차례로 확인하고, 실패한 단계에서 멈춥니다. 온체인은 두 곳, 발급기관 신뢰 목록과 폐기 여부입니다. 나머지 넷은 서명·항목·보유자·요건 확인입니다. 중요한 것은 오프체인 검증을 건너뛰어도 컨트랙트가 같은 것을 다시 확인한다는 점입니다. 폐기된 증명은 CredentialRevoked, 유출된 키는 UntrustedIssuerKey, 같은 가구의 두 번째 지급은 AlreadyGranted, 목록 밖 가맹점은 MerchantNotAllowed, 사업 종료 후엔 ProgramEnded 로 거부되고, 남은 잔액은 burnExpired 로 반납됩니다.',
  6: `(영상 재생) 영상은 내레이션 없는 초안이므로 아래 구간 안내에 맞춰 직접 말합니다. 재생 전 한 문장: "지금부터 ${ON_TESTNET ? 'Polygon Amoy 테스트넷에서 실제로 돌린 ' : ''}한 번의 시연, ${N_STEPS === 11 ? '열한' : '열두'} 단계를 보시겠습니다. 볼 것은 네 가지 — 발급은 체인에 0건, 집행기관이 받는 4항목, 단말에는 금액·승인번호만, 그리고 폐기·정지${N_STEPS === 12 ? '·종료' : ''}를 컨트랙트가 거부하는 장면입니다."`,
  7: 'AI의 첫 번째 역할은 복지 매칭입니다. 보호자가 상황을 자연어로 적으면 Claude 가 구조화 출력으로 받을 수 있는 서비스와 이유, 그리고 서비스마다 공개해야 할 최소한의 사실을 정합니다. 후보 목록 밖의 결과는 버리고, 요구할 수 있는 항목은 고정 목록으로 제한합니다. 키가 없으면 규칙 기반으로 계속 진행하고 화면에 그 사실을 표시합니다.',
  8: '두 번째는 부정사용 탐지입니다. 원칙 네 가지. 개인정보를 더 모으지 않고, 대상은 수급자가 아니라 가맹점이며, AI는 권고만 하고 정지는 담당자가 누릅니다. 실존 가맹점에 의심 딱지를 붙이지 않도록 시연은 가상 가맹점 120곳으로 합니다. 합성 데이터 30개월 평가에서 부정 가맹점을 손님 많은 곳으로 위장하고 부정 거래를 줄이면, 100%에서 120곳 전부, 50%에서 103곳, 30%에서 89곳, 10%에서 28곳을 정지 권고했고 오탐은 3,193건 중 0이었습니다. 직접 심은 패턴이라 실제 성능은 아닙니다.',
  9: `한 번의 시연에서 체인에 남은 것입니다. Polygon Amoy 테스트넷 기록으로, 트랜잭션 ${EV.summary.tx_count}건, 개인정보 검사 ${EV.summary.privacy_passed}건 모두 통과. 이벤트 인자가 주소·해시·정수·불리언뿐인지 행마다 자동으로 검사합니다. 표에 "발급" 행이 없다는 점을 봐 주십시오. 모든 해시는 Polygonscan 에서 직접 확인하실 수 있습니다.`,
  10: '무엇이 실제이고 무엇이 모의인지 정직하게 적었습니다. 컨트랙트, SD-JWT, 가맹점 실데이터, 가스비 대납 결제, 사업 종료 소각, AI 모델은 실제로 동작하고, 컨트랙트는 Polygon Amoy 테스트넷에 실제로 배포돼 있습니다. 구청의 발급 판단, 지갑 키 보관, 복지서비스 목록, 금액은 시연용입니다. 마이데이터 연동은 허가 영역이라 범위에서 뺐습니다.',
  11: '기대효과입니다. 집행기관에 공개되는 항목은 10개 중 4개, 발급 때 체인 기록은 0건, 정상 가맹점 오탐은 3,193건 중 0, 담당자가 검토할 정상 가맹점은 월 1.7곳입니다. 증명 종류와 가맹점 목록만 바꾸면 다른 사업과 지자체로 복제되고, 같은 증명으로 서민금융 심사 서류를 대체하며, 대구체인 D마일과 연동하면 수급자가 시민 전체 속에 가려집니다.',
  12: '본선 로드맵입니다. DIP 대구로 거래 데이터로 정상 결제 분포를 검증하고, 화이트리스트를 머클 루트로 바꿔 등록 가스를 줄이고, 주소 교체와 일괄 정산으로 공개 체인 연결성을 완화하고, Polygon Amoy 에 올린 것을 대구체인으로 옮기고, 복지로 실데이터를 적용하고, 봉사 증명을 더합니다.',
  13: '자격은 증명되지만, 누가 지원받는지는 드러나지 않습니다. 덜 보여주고, 더 받는다. Python 만 있으면 명령 세 줄로 직접 실행해 보실 수 있습니다. 감사합니다.',
};

function videoNotes() {
  const dur = VIDEO_DURATION ? `영상 길이 ${mmss(VIDEO_DURATION)} (슬라이드 배정 ${secOf(6)}초, 나머지는 재생 전후 한 문장)` : `영상 길이는 최종본 기준으로 확인 (슬라이드 배정 ${secOf(6)}초)`;
  const lines = [`[${secOf(6)}초] ${NARRATION[6]}`, '', dur, '', `구간별 말할 것 (시각 출처: ${TIMELINE && TIMELINE.steps ? TIMELINE.name : '대략치 — timeline.json 이 생기면 다시 빌드'}):`];
  for (const [a, b, name, say] of VIDEO_CUES) lines.push(`${a}–${b}  ${name} — ${say}`);
  if (TIMELINE && !TIMELINE.steps) lines.push('', `타임라인 파일 (${TIMELINE.name}):`, TIMELINE.text);
  return lines.join('\n');
}

// ---------------------------------------------------------------- 도우미
function text(slide, str, o) {
  const opt = Object.assign({ fontFace: KO, color: C.ink, fontSize: 14, isTextBox: true, margin: 0, valign: 'top' }, o);
  slide.addText(str, opt);
}
function rect(slide, x, y, w, h, fill, o) {
  slide.addShape('rect', Object.assign({ x, y, w, h, fill: { color: fill }, line: { color: fill, width: 0 } }, o || {}));
}
function card(slide, x, y, w, h, o) {
  const opts = Object.assign({ x, y, w, h, fill: { color: C.card }, line: { color: C.card, width: 0 }, rectRadius: 0.12 }, o || {});
  slide.addShape('roundRect', opts);
}
function whiteCard(slide, x, y, w, h) {
  slide.addShape('roundRect', {
    x, y, w, h, fill: { color: C.white }, line: { color: C.line, width: 0.75 }, rectRadius: 0.1,
    shadow: { type: 'outer', color: '000000', blur: 4, offset: 1, angle: 90, opacity: 0.08 },
  });
}
function circleGlyph(slide, x, y, d, glyph, fill, color, size) {
  slide.addShape('ellipse', { x, y, w: d, h: d, fill: { color: fill }, line: { color: fill, width: 0 } });
  text(slide, glyph, { x, y, w: d, h: d, align: 'center', valign: 'middle', fontSize: size || 14, bold: true, color: color || C.white });
}
function chip(slide, x, y, w, h, label, fill, color, o) {
  slide.addShape('roundRect', { x, y, w, h, fill: { color: fill }, line: { color: fill, width: 0 }, rectRadius: 0.08 });
  text(slide, label, Object.assign({ x, y, w, h, align: 'center', valign: 'middle', fontSize: 10.5, bold: true, color }, o || {}));
}
function seal(slide, x, y, size) {
  slide.addShape('roundRect', { x, y, w: size, h: size, fill: { color: C.ink, transparency: 100 }, line: { color: C.accent, width: 2 }, rectRadius: size * 0.16 });
  text(slide, '證', { x, y, w: size, h: size, align: 'center', valign: 'middle', fontSize: size * 40, bold: true, color: C.accent, fontFace: 'Malgun Gothic' });
}
function footer(slide, num, dark) {
  const col = dark ? '9AA6B1' : C.muted;
  text(slide, FOOTER, { x: 0.55, y: 7.08, w: 9, h: 0.25, fontSize: 10, color: col });
  text(slide, String(num), { x: 11.8, y: 7.08, w: 0.98, h: 0.25, fontSize: 10, color: col, align: 'right' });
}
function header(slide, kicker, title, sub) {
  text(slide, kicker, { x: 0.55, y: 0.38, w: 8, h: 0.25, fontSize: 11, bold: true, color: C.accent, charSpacing: 1 });
  text(slide, title, { x: 0.55, y: 0.62, w: 12.2, h: 0.62, fontSize: 28, bold: true, color: C.ink });
  if (sub) text(slide, sub, { x: 0.55, y: 1.27, w: 12.2, h: 0.36, fontSize: 14, color: C.muted });
}
function notes(slide, n, extra) {
  const body = extra || `[${secOf(n)}초] ${NARRATION[n]}`;
  slide.addNotes(body);
}
function imgPath(name) { return path.join(SCREENS, name); }

// ---------------------------------------------------------------- 프레젠테이션
const pres = new pptxgen();
pres.layout = 'LAYOUT_WIDE'; // 13.33 × 7.5
pres.lang = 'ko-KR';
pres.title = '대구 증명지갑 — 10분 발표';
pres.author = '김수민';

// ===== 1 표지
{
  const s = pres.addSlide();
  s.background = { color: C.ink };
  seal(s, 0.9, 0.9, 1.0);
  text(s, '2026 AI Blockchain Challenge in Daegu  ·  공모주제 ⑤ 블록체인 기반 신뢰 인프라', { x: 0.9, y: 2.35, w: 11.5, h: 0.32, fontSize: 13, color: 'B9C2CB' });
  text(s, '대구 증명지갑', { x: 0.9, y: 2.75, w: 11.5, h: 1.0, fontSize: 44, bold: true, color: C.white });
  text(s, '낙인 없는 복지 집행을 위한 블록체인 신뢰 인프라', { x: 0.9, y: 3.8, w: 11.5, h: 0.55, fontSize: 22, color: 'DDE3E8' });
  text(s, '덜 보여주고, 더 받는다', { x: 0.9, y: 4.55, w: 11.5, h: 0.55, fontSize: 24, italic: true, color: 'F0C9C2' });
  rect(s, 0.9, 5.65, 0.06, 0.55, C.accent);
  text(s, [
    { text: '팀명  ', options: { color: 'B9C2CB' } },
    { text: '김수민', options: { color: C.white, bold: true } },
    { text: '     공모주제  ', options: { color: 'B9C2CB' } },
    { text: '⑤ 블록체인 기반 신뢰 인프라', options: { color: C.white, bold: true } },
  ], { x: 1.15, y: 5.65, w: 10, h: 0.55, fontSize: 15, valign: 'middle' });
  notes(s, 1);
}

// ===== 2 문제
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '01  문제', '너무 많이 보여주고, 카드를 내미는 순간 드러난다', '자격 하나를 확인받는 데 드는 비용 — 지원 가구 · 집행기관 · 가맹점 모두가 치릅니다');
  const items = [
    { g: '증', h: '증명 부담 · 과잉 노출', b: '복지를 신청할 때마다 소득·가족관계 서류를 새로 떼고, "자격이 된다"는 사실 하나를 확인받으려고 소득액·가족 구성까지 통째로 넘깁니다.' },
    { g: '낙', h: '결제 순간의 낙인', b: '자격 증명과 지원금이 한 장의 카드에 붙어 있어, 카드를 내미는 순간 가맹점과 주변에 지원 대상임이 드러납니다.' },
    { g: '편', h: '사용처 편중', b: '대구 아동급식카드 가맹점 4,659곳 중 편의점 비중', big: '36.1%', b2: '편의점 1,681곳. 가맹점 목록이 바뀌어도 결제 통제에 반영되기까지 별도 절차가 필요합니다.' },
    { g: '부', h: '부정사용 대응 한계', b: '카드깡·한도 쪼개기는 결제 이후 기록에서만 드러나고, 담당자가 가맹점 전체의 결제 기록을 일일이 살펴볼 수 없습니다.' },
  ];
  const x0 = 0.55, y0 = 1.85, w = 2.9, gap = 0.2, h = 4.35;
  items.forEach((it, i) => {
    const x = x0 + i * (w + gap);
    card(s, x, y0, w, h);
    circleGlyph(s, x + 0.3, y0 + 0.3, 0.62, it.g, C.ink, C.white, 16);
    text(s, it.h, { x: x + 0.3, y: y0 + 1.1, w: w - 0.6, h: 0.4, fontSize: 17, bold: true });
    if (it.big) {
      text(s, it.b, { x: x + 0.3, y: y0 + 1.6, w: w - 0.6, h: 0.7, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.25 });
      text(s, it.big, { x: x + 0.3, y: y0 + 2.3, w: w - 0.6, h: 0.6, fontSize: 30, bold: true, color: C.accent });
      text(s, it.b2, { x: x + 0.3, y: y0 + 2.95, w: w - 0.6, h: 1.3, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.25 });
    } else {
      text(s, it.b, { x: x + 0.3, y: y0 + 1.6, w: w - 0.6, h: 2.6, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.25 });
    }
  });
  text(s, '출처: 공공데이터포털 「대구광역시_아동급식카드가맹점정보」 (대구광역시 교육청소년과), 2022-11-01 기준', { x: 0.55, y: 6.4, w: 12.2, h: 0.3, fontSize: 10.5, color: C.muted });
  footer(s, 2);
  notes(s, 2);
}

// ===== 3 해결: 한 바퀴
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '02  핵심 솔루션', '한 바퀴: 증명이 들어가고, 자금이 나온다');
  text(s, '공모주제 ⑤의 세 갈래(신원 · 데이터 주권 · 토큰화)를 기능 셋으로 나열하지 않고, 같은 지갑 안에서 도는 한 사이클로 묶었습니다.', { x: 0.55, y: 1.35, w: 12.2, h: 0.4, fontSize: 15, color: C.muted });
  // 1566 × 354
  const w = 12.2, h = w * 354 / 1566;
  s.addImage({ path: path.join(PROPOSAL, '순환구조.png'), x: 0.55, y: 2.15, w, h });
  const rows = [
    ['신원', '지원금이 목적성을 가지려면 수급 자격이 검증돼 있어야 합니다.'],
    ['데이터 주권', '그 검증이 개인정보를 통째로 넘기지 않으려면 선택적 공개가 필요합니다.'],
    ['토큰화', '집행 이력이 다시 증명의 근거가 되면서 루프가 닫힙니다.'],
  ];
  const y0 = 5.2, cw = 3.93, gap = 0.2;
  rows.forEach(([k, v], i) => {
    const x = 0.55 + i * (cw + gap);
    card(s, x, y0, cw, 1.35);
    circleGlyph(s, x + 0.25, y0 + 0.25, 0.4, String(i + 1), C.blue, C.white, 12);
    text(s, k, { x: x + 0.78, y: y0 + 0.24, w: cw - 1.0, h: 0.4, fontSize: 16, bold: true });
    text(s, v, { x: x + 0.25, y: y0 + 0.72, w: cw - 0.5, h: 0.6, fontSize: 12, color: C.ink, lineSpacingMultiple: 1.2 });
  });
  text(s, '세 단계는 서로 없으면 성립하지 않습니다.', { x: 0.55, y: 6.65, w: 12.2, h: 0.3, fontSize: 11, color: C.muted, italic: true });
  footer(s, 3);
  notes(s, 3);
}

// ===== 4 구조
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '03  구조', '개인정보는 경계선을 넘지 않는다', '온체인에는 해시 · 서명 · 상태만 — 블록체인의 불변성과 개인정보보호법의 파기 의무가 충돌하지 않습니다');
  // 1830 × 1041
  const iw = 7.7, ih = iw * 1041 / 1830;
  s.addImage({ path: path.join(PROPOSAL, '구조도.png'), x: 0.55, y: 1.85, w: iw, h: ih });
  const x = 8.55, w = 4.25;
  text(s, '체인에 쓰는 것 / 쓰지 않는 것', { x, y: 1.85, w, h: 0.38, fontSize: 17, bold: true });
  const rows = [
    ['발급', '없음', true],
    ['지급', '가명 주소 · 금액 · 가명 번호 · 키 지문'],
    ['결제', '가맹점 · 금액 · 영수증 해시'],
    ['폐기', '상태 인덱스(무작위 32비트)'],
  ];
  let y = 2.35;
  rows.forEach(([k, v, hl]) => {
    rect(s, x, y, w, 0.62, hl ? C.soft : C.card);
    text(s, k, { x: x + 0.2, y, w: 0.9, h: 0.62, fontSize: 13, bold: true, valign: 'middle', color: hl ? C.accent : C.ink });
    text(s, v, { x: x + 1.05, y, w: w - 1.2, h: 0.62, fontSize: 12.5, valign: 'middle', bold: !!hl, color: hl ? C.accent : C.ink });
    y += 0.7;
  });
  // 0바이트 콜아웃
  card(s, x, y + 0.12, w, 1.42, { fill: { color: C.ink }, line: { color: C.ink, width: 0 } });
  text(s, '0 바이트', { x: x + 0.25, y: y + 0.25, w: w - 0.5, h: 0.6, fontSize: 30, bold: true, color: C.white });
  text(s, '이름 · 소득 · 아이 정보가 체인에 남는 양. 체인 기록 전체에 증명 속 값이 없는지 자동 테스트로 확인합니다.', { x: x + 0.25, y: y + 0.85, w: w - 0.5, h: 0.6, fontSize: 11, color: 'D5DBE0', lineSpacingMultiple: 1.15 });
  footer(s, 4);
  notes(s, 4);
}

// ===== 5 검증 6단계 · 컨트랙트가 강제하는 것
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '04  검증', '검증 6단계 — 실패한 단계에서 멈추고, 컨트랙트가 다시 확인한다');
  const steps = [
    ['이 증명에 서명한 키가 발급기관 신뢰 목록에 있는가', '온체인'],
    ['발급기관 서명이 맞고 유효기간 안인가', '오프체인'],
    ['공개한 항목이 서명된 원본에 들어 있는가', '오프체인'],
    ['제시한 사람이 증명의 주인인가 (보유자 키 · nonce · 수신기관)', '오프체인'],
    ['발급기관이 폐기하지 않았는가', '온체인'],
    ['요건 충족: 급식 대상 · 대구 거주 · 가명 번호 · 아동 수', '오프체인'],
  ];
  const lx = 0.55, lw = 7.05, y0 = 1.5, rh = 0.62, gap = 0.09;
  text(s, '집행기관이 차례로 확인하는 것', { x: lx, y: y0 - 0.05, w: lw, h: 0.35, fontSize: 15, bold: true, color: C.blue });
  steps.forEach(([t, where], i) => {
    const y = y0 + 0.4 + i * (rh + gap);
    const on = where === '온체인';
    card(s, lx, y, lw, rh);
    circleGlyph(s, lx + 0.18, y + 0.14, 0.4, String(i + 1), on ? C.blue : C.muted, C.white, 12);
    text(s, t, { x: lx + 0.72, y, w: lw - 1.95, h: rh, fontSize: 13, valign: 'middle', lineSpacingMultiple: 1.1 });
    chip(s, lx + lw - 1.12, y + (rh - 0.3) / 2, 0.97, 0.3, where, on ? C.blueSoft : 'E1E5E8', on ? C.blue : C.muted);
  });
  // 오른쪽: custom error 칩
  const rx = 7.9, rw = 4.88;
  text(s, '컨트랙트가 강제하는 것 — 이름 있는 거부 사유', { x: rx, y: y0 - 0.05, w: rw, h: 0.35, fontSize: 15, bold: true, color: C.accent });
  const errs = [
    ['CredentialRevoked', '폐기 비트 하나로 검증 · 지급 · 결제가 즉시 막힘. 폐기는 비가역'],
    ['UntrustedIssuerKey', '유출된 서명키만 폐기 → 그 키로 받은 잔액의 결제도 중지'],
    ['AlreadyGranted', 'HMAC 가명 번호로 같은 가구의 두 번째 지급 거부 (재발급은 잔액 연결)'],
    ['MerchantNotAllowed', '공공데이터 목록 = 온체인 화이트리스트. 목록 밖 · 정지 가맹점 거부'],
    ['ProgramEnded', '사업 종료 후 지급 · 연결 · 결제 거부. 이전 함수 없음 → 현금화 불가'],
    ['burnExpired → Expired', '종료 후 남은 잔액은 누구나 소각(반납) 호출 가능 · 멱등'],
  ];
  errs.forEach(([name, desc], i) => {
    const y = y0 + 0.4 + i * (rh + gap);
    whiteCard(s, rx, y, rw, rh);
    text(s, name, { x: rx + 0.2, y: y + 0.07, w: rw - 0.4, h: 0.24, fontSize: 12, bold: true, fontFace: MONO, color: C.accent });
    text(s, desc, { x: rx + 0.2, y: y + 0.31, w: rw - 0.4, h: 0.28, fontSize: 10.5, color: C.ink });
  });
  text(s, '결제는 수급자가 EIP-712 결제 의사에 서명만 하고 집행기관이 대신 제출합니다(가스비 대납). 오프체인 검증을 건너뛰어도 체인에서 막힙니다.', { x: 0.55, y: 6.42, w: 12.2, h: 0.3, fontSize: 11, color: C.muted });
  footer(s, 5);
  notes(s, 5);
}

// ===== 6 시연 영상
let videoStatus = 'poster';
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  text(s, '05  시연', { x: 0.55, y: 0.3, w: 3, h: 0.25, fontSize: 11, bold: true, color: C.accent, charSpacing: 1 });
  text(s, `시연 영상 — ${ON_TESTNET ? 'Polygon Amoy 테스트넷 ' : '한 번의 시연 '}${N_STEPS}단계${VIDEO_DURATION ? ` (${mmss(VIDEO_DURATION)})` : ''}`, { x: 6.0, y: 0.26, w: 6.75, h: 0.34, fontSize: 15, bold: true, color: C.ink, align: 'right' });
  const vw = 10.3, vh = vw * 9 / 16, vx = (13.333 - vw) / 2, vy = 0.62;
  const hasVideo = fs.existsSync(VIDEO_PATH);
  const hasPoster = fs.existsSync(POSTER_PATH);
  const posterFallback = imgPath('09_present_mode.png'); // 2880 × 1800 (16:9)
  const coverFile = hasPoster ? POSTER_PATH : posterFallback;
  if (PDF_VARIANT) {
    // PDF 인쇄본: 영상 대신 포스터 한 장 + 파일 안내 (영상을 PDF 에 넣으면 17MB 가 넘고 재생도 안 된다)
    s.addImage({ path: coverFile, x: vx, y: vy, w: vw, h: vh });
    chip(s, 1.55, 0.27, 4.2, 0.3, `영상 파일: docs/presentation/${path.basename(VIDEO_PATH)}`, C.ink, C.white, { fontSize: 10, bold: false });
    videoStatus = `pdf-variant (poster only; cover:${path.relative(ROOT, coverFile)})`;
  } else if (hasVideo) {
    const cover = 'image/png;base64,' + fs.readFileSync(coverFile).toString('base64');
    s.addMedia({ type: 'video', path: VIDEO_PATH, cover, x: vx, y: vy, w: vw, h: vh });
    videoStatus = `video:${path.relative(ROOT, VIDEO_PATH)} cover:${path.relative(ROOT, coverFile)}`;
  } else {
    s.addImage({ path: coverFile, x: vx, y: vy, w: vw, h: vh });
    rect(s, vx, vy, vw, vh, C.ink, { fill: { color: C.ink, transparency: 35 } });
    slideLabel(s, vx, vy, vw, vh);
    videoStatus = `poster-only (cover:${path.relative(ROOT, coverFile)}; 영상 파일 없음: ${path.relative(ROOT, VIDEO_PATH)})`;
  }
  s.addShape('rect', { x: vx, y: vy, w: vw, h: vh, fill: { color: C.ink, transparency: 100 }, line: { color: C.line, width: 0.75 } });
  // 아래 띠
  const sy = vy + vh + 0.12;
  card(s, 0.55, sy, 12.2, 0.4);
  text(s, [
    { text: '볼 것 4가지   ', options: { bold: true, color: C.accent } },
    { text: `① 발급은 체인에 0건   ② 집행기관이 받는 4항목   ③ 단말에는 금액 · 승인번호만   ④ 폐기 · 정지${N_STEPS === 12 ? ' · 종료' : ''}를 컨트랙트가 거부`, options: { color: C.ink } },
  ], { x: 0.8, y: sy, w: 11.8, h: 0.4, fontSize: 12.5, valign: 'middle' });
  footer(s, 6);
  notes(s, 6, videoNotes());
}
function slideLabel(s, vx, vy, vw, vh) {
  const bw = 4.6, bh = 1.1;
  const bx = vx + (vw - bw) / 2, by = vy + (vh - bh) / 2;
  s.addShape('roundRect', { x: bx, y: by, w: bw, h: bh, fill: { color: C.white }, line: { color: C.white, width: 0 }, rectRadius: 0.12 });
  text(s, '시연 영상 자리', { x: bx, y: by + 0.12, w: bw, h: 0.5, fontSize: 24, bold: true, align: 'center', color: C.ink });
  text(s, 'docs/presentation/시연영상_초안.mp4 가 생기면 다시 빌드', { x: bx, y: by + 0.62, w: bw, h: 0.35, fontSize: 11, align: 'center', color: C.muted });
}

// ===== 6-보조 (숨김) 시연 화면 3종
{
  const s = pres.addSlide();
  s.hidden = !process.env.SHOW_HIDDEN; // SHOW_HIDDEN=1 은 QA 렌더용
  s.background = { color: C.bg };
  header(s, '05  시연 (보조 — 영상 재생 불가 시)', '화면 3종 — 시민 지갑 · 집행기관 · 가맹점 단말');
  const y0 = 1.55, H = 4.3;
  const shots = [
    { f: '03_enroll_credential.png', iw: 752, ih: 1094, cap: '시민 지갑', sub: '증명 카드에서 공개할 항목만 골라 제시 — 체크한 4개만 집행기관에 보입니다' },
    { f: '03_enroll_operator.png', iw: 1244, ih: 1220, cap: '집행기관 (iM뱅크)', sub: '6단계 검증 — 받은 것은 "예/아니오"와 아동 수 · 가명 번호뿐' },
    { f: '04_pay_pos.png', iw: 1244, ih: 664, cap: '가맹점 단말', sub: '실제 공공데이터 가맹점 — 금액과 승인번호만' },
  ];
  const widths = shots.map((sh) => H * sh.iw / sh.ih); // 2.96, 4.38, 8.06→cap
  widths[2] = 4.2; // POS 는 가로가 기준
  const total = widths.reduce((a, b) => a + b, 0);
  const gap = (12.2 - total) / 2;
  let x = 0.55;
  shots.forEach((sh, i) => {
    const w = widths[i];
    const h = i === 2 ? w * sh.ih / sh.iw : H;
    const y = i === 2 ? y0 : y0;
    s.addImage({ path: imgPath(sh.f), x, y, w, h });
    s.addShape('rect', { x, y, w, h, fill: { color: C.ink, transparency: 100 }, line: { color: C.line, width: 0.75 } });
    const cy = y0 + H + 0.15;
    text(s, sh.cap, { x, y: cy, w, h: 0.3, fontSize: 13, bold: true });
    text(s, sh.sub, { x, y: cy + 0.32, w, h: 0.6, fontSize: 10.5, color: C.muted, lineSpacingMultiple: 1.15 });
    x += w + gap;
  });
  footer(s, '6-보조');
  s.addNotes('[보조 슬라이드 — 영상이 재생되지 않을 때] 화면 3종으로 같은 이야기를 합니다: 지갑에서 체크한 4개만 나가고, 집행기관은 6단계를 확인하되 받는 것은 예/아니오와 아동 수·가명 번호뿐이며, 가맹점 단말에는 금액과 승인번호만 뜹니다. 필요하면 로컬 서버(http://127.0.0.1:8700/?present=1)로 직접 시연합니다.');
}

// ===== 7 AI ① 복지 매칭
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '06  AI ①', 'AI 복지 매칭 — 받을 복지와 공개할 최소 항목을 함께 정한다', '보호자의 상황 설명 → 받을 수 있는 서비스와 이유 → 서비스마다 "보여줘야 할 최소한의 사실"');
  // 01_match_wallet.png 828 × 2270 → 위쪽 1,448px 만 (첫 결과 카드의 "보여줄 사실" 칩까지)
  const fullW = 2.8, fullH = fullW * 2270 / 828, cropH = fullW * 1448 / 828;
  const ix = 0.55, iy = 1.8;
  s.addImage({ path: imgPath('01_match_wallet.png'), x: ix, y: iy, w: fullW, h: fullH, sizing: { type: 'crop', x: 0, y: 0, w: fullW, h: cropH } });
  s.addShape('rect', { x: ix, y: iy, w: fullW, h: cropH, fill: { color: C.ink, transparency: 100 }, line: { color: C.line, width: 0.75 } });
  text(s, '시민 지갑 · 지원 찾기 (키 없이 규칙 기반)', { x: ix, y: iy + cropH + 0.08, w: fullW + 0.5, h: 0.25, fontSize: 10, color: C.muted });
  const rx = 4.0, rw = 8.75;
  const pts = [
    ['Claude 구조화 출력', '보호자의 자연어 상황 설명과 복지로 지자체복지서비스 후보를 읽고, 받을 수 있는 서비스와 보호자가 이해할 수 있는 이유, 서비스마다 공개해야 할 최소한의 사실을 돌려줍니다. (claude-opus-5 · Pydantic 구조화 출력 · 서버측 폴백)'],
    ['후보 밖 결과는 폐기', '모델이 목록에 없는 서비스를 답하면 결과에서 버립니다. 지원 금액 · 선정 기준은 추측하지 않고, 최종 자격은 담당 부서가 확인합니다.'],
    ['공개 항목을 최소로', '요구할 수 있는 항목을 고정 목록(DisclosableClaim)으로 제한해 필요 이상 정보를 요구할 수 없습니다. 이 결과가 지갑의 기본 공개 선택이 됩니다.'],
  ];
  let y = 1.8;
  pts.forEach(([h, b], i) => {
    card(s, rx, y, rw, 1.32);
    circleGlyph(s, rx + 0.25, y + 0.22, 0.5, String(i + 1), C.blue, C.white, 13);
    text(s, h, { x: rx + 0.95, y: y + 0.2, w: rw - 1.2, h: 0.4, fontSize: 16, bold: true });
    text(s, b, { x: rx + 0.95, y: y + 0.6, w: rw - 1.2, h: 0.7, fontSize: 12, color: C.ink, lineSpacingMultiple: 1.2 });
    y += 1.45;
  });
  text(s, '키가 없거나 호출이 실패하면 규칙 기반으로 계속 진행하고, 화면에 그 사실을 표시합니다. 복지서비스 목록은 API 키 적용 전에는 샘플로 표시됩니다.', { x: rx, y: 6.2, w: rw, h: 0.5, fontSize: 11, color: C.muted, lineSpacingMultiple: 1.15 });
  footer(s, 7);
  notes(s, 7);
}

// ===== 8 AI ② 부정사용 탐지
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '07  AI ②', 'AI 부정사용 탐지 — 가맹점 결제 패턴을 보고, 사람에게 정지를 권고한다');
  const lx = 0.55, lw = 5.6;
  const rules = [
    ['개인정보를 더 모으지 않는다', '입력은 집행기관이 원래 보는 가명 주소 · 가맹점 · 금액 · 시각뿐'],
    ['대상은 가맹점이다', '수급자 개인을 부정수급자로 판정하지 않는다 — 낙인을 다시 만들지 않기 위해'],
    ['AI는 권고만 한다', '온체인 정지는 담당자가 확인하고 누른다. 소명되면 해제'],
    ['실존 가맹점에 딱지를 붙이지 않는다', '시연은 가상 가맹점 120곳의 한 달치 모의 거래로'],
  ];
  let y = 1.55;
  rules.forEach(([h, b], i) => {
    card(s, lx, y, lw, 0.98);
    circleGlyph(s, lx + 0.2, y + 0.2, 0.42, String(i + 1), C.ink, C.white, 12);
    text(s, h, { x: lx + 0.8, y: y + 0.14, w: lw - 1.0, h: 0.32, fontSize: 14, bold: true });
    text(s, b, { x: lx + 0.8, y: y + 0.48, w: lw - 1.0, h: 0.45, fontSize: 11, color: C.ink, lineSpacingMultiple: 1.15 });
    y += 1.1;
  });
  text(s, 'Isolation Forest(비지도) · 업종 안 강건 z-점수 · 규모 대비 기대 건수 · 아동 수 기준 결제 자리 분석 · 정지 권고에는 서로 다른 증거 2개 이상', { x: lx, y: 6.0, w: lw, h: 0.6, fontSize: 10.5, color: C.muted, lineSpacingMultiple: 1.15 });
  // 오른쪽: 네이티브 막대 차트
  const rx = 6.55, rw = 6.23;
  whiteCard(s, rx, 1.55, rw, 4.9);
  text(s, '부정 가맹점을 손님 많은 곳으로 위장하고 부정 거래량을 줄였을 때 — 정지 권고 (120곳 중)', { x: rx + 0.25, y: 1.68, w: rw - 0.5, h: 0.5, fontSize: 12.5, bold: true, lineSpacingMultiple: 1.15 });
  s.addChart('bar', [{
    name: '정지 권고',
    labels: STRESS.map((r) => `부정 거래량 ${r.label}`),
    values: STRESS.map((r) => r.value),
  }], {
    x: rx + 0.15, y: 2.2, w: rw - 0.3, h: 3.55,
    barDir: 'col', barGapWidthPct: 60,
    chartColors: [C.blue],
    showValue: true, dataLabelPosition: 'outEnd', dataLabelFontSize: 12, dataLabelFontFace: KO, dataLabelColor: C.ink, dataLabelFormatCode: '0"곳"',
    showLegend: false, showTitle: false,
    catAxisLabelFontFace: KO, catAxisLabelFontSize: 11, catAxisLabelColor: C.muted,
    valAxisLabelFontFace: KO, valAxisLabelFontSize: 10, valAxisLabelColor: C.muted,
    valAxisMinVal: 0, valAxisMaxVal: 120, valAxisMajorUnit: 30,
    valGridLine: { color: 'E3E7EA', size: 0.5 }, catGridLine: { style: 'none' },
    valAxisLineShow: false, catAxisLineShow: false,
  });
  text(s, `합성 데이터 30개월 · 실제 성능 아님 · 오탐 ${FALSE_RECS}/${fmt(NON_FRAUD_EVALS)} (정상 가맹점 평가) · 정상 가맹점 검토 부담 월 ${REVIEWS_PER_MONTH}곳`, { x: rx + 0.25, y: 5.85, w: rw - 0.5, h: 0.5, fontSize: 10.5, color: C.muted, lineSpacingMultiple: 1.15 });
  text(s, '출처: docs/fraud_eval.json (scripts/eval_fraud.py, 시드 30개)', { x: rx, y: 6.55, w: rw, h: 0.25, fontSize: 10, color: C.muted });
  footer(s, 8);
  notes(s, 8);
}

// ===== 9 체인에 남은 것
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '08  기록', '한 번의 시연에서 체인에 남은 것');
  chip(s, 9.2, 0.7, 3.55, 0.4, 'Polygon Amoy 테스트넷 기록 · 2026-10-01', C.okSoft, C.ok, { fontSize: 11.5 });
  const sum = EV.summary;
  const kpis = [
    [`${sum.tx_count}건`, '트랜잭션 (배포 2건 포함)'],
    [`${sum.privacy_passed}/${sum.tx_count}`, '개인정보 검사 통과 — 이벤트 인자가 주소 · 해시 · 정수 · 불리언뿐'],
    ['0건', '증명 발급 때 체인 기록 — 표에 "발급" 행이 없다'],
    [fmt(sum.total_gas), '총 가스 (가맹점 화이트리스트 반영이 대부분)'],
  ];
  const kw = 2.9, kg = 0.2, ky = 1.45;
  kpis.forEach(([big, lab], i) => {
    const x = 0.55 + i * (kw + kg);
    card(s, x, ky, kw, 1.05);
    text(s, big, { x: x + 0.2, y: ky + 0.1, w: kw - 0.4, h: 0.5, fontSize: 24, bold: true, color: i === 2 ? C.accent : C.blue });
    text(s, lab, { x: x + 0.2, y: ky + 0.6, w: kw - 0.4, h: 0.42, fontSize: 10, color: C.muted, lineSpacingMultiple: 1.1 });
  });
  // 15건 중 대표 9건: 배포 · 발급기관 등록 · 화이트리스트 · 지급 · 결제 · 폐기 · 모의 가맹점 등록 2건 · 정지
  const pick = [0, 2, 3, 6, 7, 8, 9, 12, 13];
  const hdr = (t, o) => ({ text: t, options: Object.assign({ bold: true, color: C.muted, fontSize: 10.5, fontFace: KO, fill: { color: C.paper }, valign: 'middle' }, o || {}) });
  const rows = [[hdr('#'), hdr('기록'), hdr('이벤트'), hdr('가스', { align: 'right' }), hdr('트랜잭션 해시')]];
  pick.forEach((i, k) => {
    const r = EV.rows[i];
    const cell = (t, o) => ({ text: t, options: Object.assign({ fontSize: 11, fontFace: KO, color: C.ink, valign: 'middle' }, o || {}) });
    rows.push([
      cell(String(k + 1), { color: C.muted, align: 'center' }),
      cell(r.label),
      cell(eventLabel(r), { fontFace: MONO, fontSize: 10, color: C.blue }),
      cell(fmt(r.gas_used), { align: 'right' }),
      cell(shortHash(r.hash), { fontFace: MONO, fontSize: 10, color: C.muted }),
    ]);
  });
  s.addTable(rows, {
    x: 0.55, y: 2.7, w: 12.2, colW: [0.45, 5.2, 2.75, 1.2, 2.6],
    rowH: 0.36, border: { type: 'solid', color: C.line, pt: 0.5 }, margin: [0.03, 0.08, 0.03, 0.08], autoPage: false,
  });
  text(s, `Polygon Amoy 테스트넷 · chain id ${sum.chain_id} · CredentialRegistry ${sum.registry} · PurposeVoucher ${sum.voucher} · 체인에서 직접 읽음(docs/deck/testnet_evidence.js), 해시는 amoy.polygonscan.com 에서 검증. ${sum.tx_count}건 중 대표 9건.`, { x: 0.55, y: 6.4, w: 12.2, h: 0.5, fontSize: 9.5, color: C.muted, fontFace: KO, lineSpacingMultiple: 1.15 });
  footer(s, 9);
  notes(s, 9, `[${secOf(9)}초] ${NARRATION[9]}\n\n(운영 메모) 질문이 오면 docs/deck/testnet_evidence.md 의 Polygonscan 링크를 연다. 기록을 다시 만들려면 CHAIN_MODE=rpc 시연 뒤 scripts/testnet_evidence.py.`);
}

// ===== 10 정직한 범위
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '09  범위', '무엇이 실제이고 무엇이 모의인가');
  const cols = [
    { h: '실제', color: C.ok, soft: C.okSoft, items: [
      ['스마트컨트랙트 2종', `Polygon Amoy 테스트넷 실배포 · 시연 ${EV.summary.tx_count}건`],
      ['SD-JWT 선택적 공개', '표준 공저자 구현체와 양방향 교차 검증'],
      ['가맹점 화이트리스트 실데이터', '공공데이터 4,659곳 · 서구 259곳 온체인'],
      ['가스비 대납 결제', 'EIP-712 서명, 집행기관 제출'],
      ['사업 종료 소각', 'burnExpired — 누구나 호출, expiredTotal 로 대조'],
      ['AI 복지 매칭 · 부정사용 탐지', 'Claude(키 없으면 규칙 기반) · 실제 모델, 모의 거래'],
    ] },
    { h: '모의 · 시연용', color: C.ink, soft: C.card, items: [
      ['주민 정보 · 발급 판단', '구청 판정은 고정값 (실서비스: 사회보장정보시스템)'],
      ['지갑 키 보관', '서버 메모리 (실서비스: 단말 보안영역)'],
      ['복지서비스 목록', '샘플 — 복지로 API 키로 실데이터 전환'],
      ['금액', '월 150,000원 · 1회 9,000원은 설정값'],
      ['탐지 성능 수치', '합성 데이터 기준, 실제 성능 아님'],
      ['대구체인 프로필 · D마일', '자리만 비워 둠 · 모의 장부, 시연 미연결'],
    ] },
    { h: '미구현', color: C.muted, soft: 'E1E5E8', items: [
      ['마이데이터 연동', '본인신용정보관리업 허가 영역이라 범위 제외'],
      ['공개 체인 연결성 완화', '가명 주소–결제 이벤트 연결은 체인 분석으로 가능'],
      ['대구체인 실연동', '프로필 · 배포 스크립트만 준비 — RPC · chain id 확보 대기'],
    ] },
  ];
  const cw = 3.93, gap = 0.2, y0 = 1.55, ch = 5.3;
  cols.forEach((c, i) => {
    const x = 0.55 + i * (cw + gap);
    card(s, x, y0, cw, ch);
    chip(s, x + 0.25, y0 + 0.25, 1.5, 0.36, c.h, c.soft, c.color, { fontSize: 12.5 });
    let y = y0 + 0.85;
    c.items.forEach(([h, b]) => {
      text(s, h, { x: x + 0.25, y, w: cw - 0.5, h: 0.26, fontSize: 12.5, bold: true });
      text(s, b, { x: x + 0.25, y: y + 0.27, w: cw - 0.5, h: 0.4, fontSize: 10.5, color: C.muted, lineSpacingMultiple: 1.1 });
      y += 0.74;
    });
  });
  footer(s, 10);
  notes(s, 10);
}

// ===== 11 기대효과와 확장
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '10  기대효과', '덜 보여주고, 더 받는다 — 숫자로');
  const kpis = [
    ['4 / 10', '집행기관에 공개되는 항목', '사람에 대한 사실은 2개'],
    ['0건', '증명 발급 때 체인 기록', '체인에 남는 개인정보도 0'],
    [`${FALSE_RECS} / ${fmt(NON_FRAUD_EVALS)}`, '정상 가맹점 정지 권고 (오탐)', 'AI 권고 기준, 합성 데이터 30개월'],
    [`월 ${REVIEWS_PER_MONTH}곳`, '담당자가 검토할 정상 가맹점', '약 110곳 중, 합성 데이터'],
  ];
  const kw = 2.9, kg = 0.2, ky = 1.55, kh = 2.0;
  kpis.forEach(([big, lab, sub], i) => {
    const x = 0.55 + i * (kw + kg);
    card(s, x, ky, kw, kh);
    text(s, big, { x: x + 0.25, y: ky + 0.2, w: kw - 0.5, h: 0.8, fontSize: 30, bold: true, color: i % 2 ? C.blue : C.accent });
    text(s, lab, { x: x + 0.25, y: ky + 1.05, w: kw - 0.5, h: 0.5, fontSize: 13, bold: true, lineSpacingMultiple: 1.15 });
    text(s, sub, { x: x + 0.25, y: ky + 1.55, w: kw - 0.5, h: 0.3, fontSize: 10.5, color: C.muted });
  });
  text(s, '사업화 확장', { x: 0.55, y: 3.85, w: 6, h: 0.35, fontSize: 16, bold: true, color: C.blue });
  const ext = [
    ['다른 사업 · 지자체로', '증명 종류 · 가맹점 목록을 바꾸거나 발급기관만 신뢰 목록에 추가해 복제합니다.'],
    ['서민금융 연계', '같은 증명으로 금융기관의 서민금융 심사 서류를 대체해 비대면 채널로 확장합니다.'],
    ['대구체인 D마일 연동', '마일리지 · 지역화폐와 한 지갑으로 결제하면 가맹점은 지원금을 구분할 수 없어, 수급자가 시민 전체 속에 가려집니다.'],
  ];
  const ew = 3.93;
  ext.forEach(([h, b], i) => {
    const x = 0.55 + i * (ew + 0.2), y = 4.3;
    whiteCard(s, x, y, ew, 1.85);
    circleGlyph(s, x + 0.25, y + 0.25, 0.44, String(i + 1), C.blue, C.white, 12);
    text(s, h, { x: x + 0.82, y: y + 0.27, w: ew - 1.05, h: 0.4, fontSize: 14, bold: true });
    text(s, b, { x: x + 0.25, y: y + 0.8, w: ew - 0.5, h: 0.95, fontSize: 11.5, color: C.ink, lineSpacingMultiple: 1.2 });
  });
  text(s, '집행기관: 실제 결제 1건 처리 가스 약 14만, 지급 약 22만 (Polygon Amoy 테스트넷 실측). 시민: 서류 없이 지갑의 증명으로 신청, 결제 때 지원 대상임이 드러나지 않음.', { x: 0.55, y: 6.4, w: 12.2, h: 0.45, fontSize: 10.5, color: C.muted, lineSpacingMultiple: 1.15 });
  footer(s, 11);
  notes(s, 11);
}

// ===== 12 로드맵
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  header(s, '11  로드맵', '본선에서 할 것 — 여섯 단계');
  const items = [
    ['정상 결제 분포 검증', 'DIP 빅데이터활용센터 대구로 거래 데이터(아동급식 대상 여부 포함)로'],
    ['머클 루트 화이트리스트', '가맹점 등록 가스(현재 전체의 85%) 절감'],
    ['공개 체인 연결성 완화', '지급 주기별 주소 교체 · 일괄 정산'],
    ['대구체인 전환', 'Polygon Amoy 테스트넷 배포 · 시연은 완료(2026-10-01) — 대구시 플랫폼 RPC 확보 시 같은 스크립트로 이전'],
    ['복지로 API 실데이터', '샘플 복지서비스 목록을 대구 실제 서비스로'],
    ['봉사 증명 · 잔액 분리', '자원봉사센터를 발급기관으로 추가, 사업별 잔액 분리'],
  ];
  const n = items.length, x0 = 0.55, W = 12.2, cw = W / n, lineY = 2.55;
  s.addShape('line', { x: x0 + cw / 2, y: lineY, w: W - cw, h: 0, line: { color: C.line, width: 2 } });
  items.forEach(([h, b], i) => {
    const cx = x0 + cw * i + cw / 2;
    circleGlyph(s, cx - 0.3, lineY - 0.3, 0.6, String(i + 1), i === 3 ? C.accent : C.blue, C.white, 15);
    const tx = x0 + cw * i + 0.08, tw = cw - 0.16;
    text(s, h, { x: tx, y: lineY + 0.55, w: tw, h: 0.75, fontSize: 13.5, bold: true, align: 'center', lineSpacingMultiple: 1.15 });
    card(s, tx, lineY + 1.4, tw, 1.75);
    text(s, b, { x: tx + 0.15, y: lineY + 1.55, w: tw - 0.3, h: 1.5, fontSize: 11, color: C.ink, lineSpacingMultiple: 1.25 });
  });
  text(s, `지금까지 검증한 것: Polygon Amoy 테스트넷 실배포 · 시연 트랜잭션 ${EV.summary.tx_count}건 · 자동 테스트 126개 · 표준 SD-JWT 구현체와 상호운용 · 공공데이터 가맹점 4,659곳 반영`, { x: 0.55, y: 6.4, w: 12.2, h: 0.3, fontSize: 10.5, color: C.muted });
  footer(s, 12);
  notes(s, 12);
}

// ===== 13 마무리
{
  const s = pres.addSlide();
  s.background = { color: C.ink };
  seal(s, 0.9, 0.9, 0.9);
  text(s, '자격은 증명되지만,\n누가 지원받는지는 드러나지 않습니다.', { x: 0.9, y: 2.15, w: 11.5, h: 1.6, fontSize: 32, bold: true, color: C.white, lineSpacingMultiple: 1.2 });
  text(s, '덜 보여주고, 더 받는다.', { x: 0.9, y: 3.8, w: 11.5, h: 0.5, fontSize: 22, italic: true, color: 'F0C9C2' });
  // 실행 명령
  s.addShape('roundRect', { x: 0.9, y: 4.65, w: 6.6, h: 1.7, fill: { color: C.ink2 }, line: { color: '35434F', width: 0.75 }, rectRadius: 0.1 });
  text(s, [
    { text: '# Python 3.9 이상 · Node · Docker · 노드 · 테스트 코인 불필요', options: { color: '8E9AA5', breakLine: true } },
    { text: 'python3 -m venv .venv', options: { color: C.white, breakLine: true } },
    { text: '.venv/bin/pip install -r requirements.txt', options: { color: C.white, breakLine: true } },
    { text: '.venv/bin/python -m app', options: { color: C.white } },
  ], { x: 1.15, y: 4.8, w: 6.2, h: 1.45, fontSize: 13, fontFace: MONO, lineSpacingMultiple: 1.35 });
  text(s, '브라우저에서 http://127.0.0.1:8700\n서버를 켤 때마다 컨트랙트를 새로 배포하고 서구 가맹점 259곳을 온체인 화이트리스트에 등록합니다.', { x: 7.85, y: 4.65, w: 4.6, h: 1.1, fontSize: 12, color: 'DDE3E8', lineSpacingMultiple: 1.25 });
  text(s, '저장소  github.com/sumin9716/AI-Blockchain-Challenge-in-Daegu', { x: 0.9, y: 6.5, w: 7.5, h: 0.3, fontSize: 12, fontFace: MONO, color: 'B9C2CB' });
  text(s, '팀명 김수민 · 공모주제 ⑤ 블록체인 기반 신뢰 인프라', { x: 7.85, y: 6.5, w: 4.6, h: 0.3, fontSize: 12, color: 'B9C2CB' });
  footer(s, 13, true);
  notes(s, 13);
}

// ---------------------------------------------------------------- 대본 파일
function buildScript() {
  const L = [];
  L.push('# 발표대본 — 대구 증명지갑 (10분)');
  L.push('');
  L.push('말하기 속도 약 2.5글자/초 기준. 슬라이드 노트에도 같은 내용이 "[N초]" 로 들어 있습니다. 합계 600초.');
  L.push('');
  L.push('## 타이밍');
  L.push('');
  L.push('| 슬라이드 | 제목 | 초 | 누적 |');
  L.push('|---|---|---|---|');
  let acc = 0;
  for (const t of TIMING) { acc += t.sec; L.push(`| ${t.n} | ${t.title} | ${t.sec} | ${acc} (${Math.floor(acc / 60)}:${String(acc % 60).padStart(2, '0')}) |`); }
  L.push(`| 합계 | | ${TOTAL_SEC} | 10:00 |`);
  L.push('');
  L.push('숨김 슬라이드 "6-보조"(시연 화면 3종)는 영상이 재생되지 않을 때만 꺼내며 시간에 포함하지 않습니다.');
  L.push('');
  L.push('## 내레이션');
  L.push('');
  for (const t of TIMING) {
    L.push(`### ${t.n}. ${t.title} — ${t.sec}초`);
    L.push('');
    L.push(`[${t.sec}초] ${NARRATION[t.n]}`);
    L.push('');
  }
  L.push('## 시연 영상 구간 (슬라이드 6 · 210초)');
  L.push('');
  L.push('영상은 내레이션 없는 초안입니다. 재생 중 아래 구간에 맞춰 직접 말합니다.');
  if (VIDEO_DURATION) L.push(`영상 길이 ${mmss(VIDEO_DURATION)} — 슬라이드 배정 ${secOf(6)}초 중 나머지는 재생 전 한 문장("볼 것 네 가지")과 재생 후 한 호흡에 씁니다.`);
  L.push(`시각 출처: ${TIMELINE && TIMELINE.steps ? `docs/presentation/${TIMELINE.name} (record_demo.py 가 쓴 단계별 시작 시각)` : '대략치 — docs/presentation/timeline.json 이 생기면 다시 빌드'}.`);
  L.push('');
  L.push('| 구간 | 단계 | 말할 것 | 화면 자막 |');
  L.push('|---|---|---|---|');
  for (const [a, b, name, say, cap] of VIDEO_CUES) L.push(`| ${a}–${b} | ${name} | ${say} | ${cap || ''} |`);
  L.push('');
  if (TIMELINE && !TIMELINE.steps) {
    L.push(`타임라인 파일 \`${TIMELINE.name}\` 내용:`);
    L.push('');
    L.push('```');
    L.push(TIMELINE.text);
    L.push('```');
    L.push('');
  }
  L.push('## 발표 전 체크리스트');
  L.push('');
  L.push('- [ ] 영상 재생 테스트: 발표용 PC 에서 6번 슬라이드의 영상이 재생되는지(H.264 · 무음 초안이라 소리 설정은 무관). 안 되면 숨김 슬라이드 6-보조 또는 로컬 서버로 대체.');
  L.push('- [ ] 로컬 서버 백업: `.venv/bin/python -m app` 을 미리 띄우고 `http://127.0.0.1:8700/?present=1` 을 브라우저 탭에 열어 둔다(녹화 모드, → 키로 진행 — 로컬 EVM 12단계, `CHAIN_MODE=rpc` 테스트넷 11단계).');
  L.push('- [ ] 발표 화면 비율: 16:9 (13.33 × 7.5 in). 4:3 프로젝터면 PDF 로 대체하고 영상은 별도 창에서 재생.');
  L.push('- [ ] 글꼴: Malgun Gothic 이 없는 PC 면 PDF 사용.');
  L.push('- [ ] 9번 슬라이드 표는 Polygon Amoy 테스트넷 기록 — 질문이 오면 docs/deck/testnet_evidence.md 의 Polygonscan 링크를 바로 연다.');
  L.push('');
  return L.join('\n');
}

const OUT_PPTX = process.env.OUT_PPTX ? path.resolve(process.cwd(), process.env.OUT_PPTX) : path.join(OUT_DIR, '대구증명지갑_발표_10분.pptx');
pres.writeFile({ fileName: OUT_PPTX }).then(() => {
  console.log(`wrote ${path.relative(ROOT, OUT_PPTX)}`);
  if (!PDF_VARIANT) {
    fs.writeFileSync(path.join(OUT_DIR, '발표대본.md'), buildScript(), 'utf8');
    console.log('wrote docs/presentation/발표대본.md');
  }
  console.log(`video: ${videoStatus}`);
  console.log(`timeline: ${TIMELINE ? TIMELINE.name : 'none'}${VIDEO_DURATION ? ` (${VIDEO_DURATION}s)` : ''}`);
  console.log(`timing total: ${TOTAL_SEC}s`);
}).catch((e) => { console.error(e); process.exit(1); });

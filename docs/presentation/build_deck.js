#!/usr/bin/env node
/*
 * 대구 증명지갑 — 최종 발표자료 생성기 (pptxgenjs) — 10분판(발표 10분 + 질의응답 5분, 최종본)
 *
 *   node docs/presentation/build_deck.js                    # 10분판 (기본)
 *   DECK_MINUTES=15 node docs/presentation/build_deck.js    # 15분판(발표만 15분일 때) — 저장소에는 두지 않음
 *   VIDEO_PATH=docs/presentation/시연영상_초안.mp4 node docs/presentation/build_deck.js   # 기본은 정정판 시연영상_정정.mp4(있으면)
 *   PDF_VARIANT=1 OUT_PPTX=/tmp/print.pptx node docs/presentation/build_deck.js
 *   SHOW_HIDDEN=1 ...                                       # 숨김 보조 슬라이드도 보이게 (QA 렌더용)
 *   DEMO_URL=https://<이름>.onrender.com ...                 # 공개 시연 주소 + QR(→ /app, 11번·B27) — 없으면 docs/presentation/demo_url.txt 첫 줄, 그것도 없으면 본편은 '질의응답 때 노트북으로 세 화면', 보조는 '배포 주소: 발표 전 입력'
 *   IM_STYLE=0 ...                                          # iM뱅크 캐릭터·색을 빼고 예전 모습으로 (전후 비교용)
 *
 * 10분판은 본선 심사 배점표(A 데이터·기술 40 · B 완성도 30 · C 사업화 20 · D 발표력·질의응답 10)에 맞춰 고친 최종본이다
 * (수정 계획: docs/presentation/심사기준_점검.md). 15분판 구성은 생성기에 남아 있지만 이번 수정 전 상태다.
 * 숨김 보조 슬라이드 B1~B27 은 본편 뒤에 둔다(덱 번호: 10분판 11+n, 15분판 16+n).
 *
 * 출력: docs/presentation/대구증명지갑_발표_10분.pptx · 발표대본_10분.md · 발표대본.md(색인)
 * PDF 는 LibreOffice 로 따로 만든다 (README.md 참고).
 *
 * 숫자는 손으로 박지 않고 파일에서 읽는다:
 *   docs/proposal/제안요약서_본문.txt · docs/fraud_eval.json · docs/exp_children.json · docs/deck/testnet_evidence.js
 *   docs/ai/metrics.json · redteam.json · external.json · calibration.json(AI 표준 지표 · 블라인드 레드팀 · 외부 벤치마크 · 보정표 — docs/ai/AI_평가.md)
 *   docs/ai/llm/train_eval.json · generation.json · usage_ledger.jsonl(보조 B26 · Q31 — Claude API 로 만든 라벨 데이터로 지도학습, 합성 데이터 기준)
 *   app/world.py(증명 항목 수) · app/fraud.py(가상 가게·가구 수) · app/config.py(금액 · 공개 시연 초기화·자동 복구 시각) · app/web/demo/app.js(시연 사연 — 영상과 같은 화면)
 *   render.yaml · app/services/public_demo.py · residents.py · sessions.py · app/__main__.py · app/matching.py(공개 시연 서버 — 보조 B27 · Q32~Q41)
 *   docs/business/사업화_수치.json(사업화 — 출처 수치·계산 시나리오·가정; 출처 URL·원문은 docs/business/출처.md)
 *   docs/presentation/data/business_extra.json(수익 구조 한 줄 · 3인 인건비 · 경쟁·대체재 — WebFetch 로 확인한 원문만, 확인 날짜)
 *   docs/deck/testnet_reinforce.json(시험망 보강 9건 — 서구청 계정 분리 · 장부 거절 2건 · 정산 1건) · docs/presentation/design_bank_hole.json(은행 단독 구멍 설계 · xfail 시험 2개)
 *   docs/ai/ablation_if.json(IF 조건을 뺀 비교) · docs/presentation/media/live_clip.json(지금 제품 클립 25.7초) · docs/presentation/video_fixes.json(시연 영상 정정판)
 * 예외: 영상 회차의 블록·가스(영상 프레임에서 읽은 값)와 자동 테스트 수(pytest --collect-only)는 아래 상수로 둔다.
 *
 * 캐릭터 그림은 docs/presentation/assets/im/(팀장이 iM뱅크에서 받은 캐릭터 매뉴얼 패키지의 공식 PNG — 출처 SOURCES.md),
 * 배정·색·규칙은 docs/presentation/iM_브랜딩.md. 화면에는 출처 줄(IM_CREDIT)을 넣지 않는다(팀장 결정 2026-10-16 — 물으면 Q47처럼 말로 밝힌다).
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const OUT_DIR = __dirname;
const pptxgen = require(path.join(ROOT, 'tools', 'deck', 'node_modules', 'pptxgenjs'));

// 시연 영상 — 기본은 정정판(시연영상_정정.mp4 — 발표와 반대이던 자막·화면 8곳(위쪽 단계 막대 부제 2곳 포함)을 '정정' 표시와 함께 고친 판, docs/presentation/video_fixes.json).
// 정정판이 없으면 원본(시연영상_초안.mp4). 포스터도 같은 판의 것을 쓴다(원본 포스터에는 '지원금을 발행했습니다'가 보임)
const VIDEO_FIXED_PATH = path.join(OUT_DIR, '시연영상_정정.mp4');
const VIDEO_PATH = process.env.VIDEO_PATH
  ? path.resolve(process.cwd(), process.env.VIDEO_PATH)
  : (fs.existsSync(VIDEO_FIXED_PATH) ? VIDEO_FIXED_PATH : path.join(OUT_DIR, '시연영상_초안.mp4'));
const VIDEO_IS_FIXED = path.resolve(VIDEO_PATH) === VIDEO_FIXED_PATH && fs.existsSync(VIDEO_FIXED_PATH);
const POSTER_PATH = VIDEO_IS_FIXED && fs.existsSync(path.join(OUT_DIR, '시연영상_포스터_정정.png'))
  ? path.join(OUT_DIR, '시연영상_포스터_정정.png') : path.join(OUT_DIR, '시연영상_포스터.png');
const PDF_VARIANT = !!process.env.PDF_VARIANT; // PDF 변환용 — 영상 대신 포스터 (OUT_PPTX 로 출력 경로 지정)
const SHOW_HIDDEN = !!process.env.SHOW_HIDDEN; // QA 렌더용 — 숨김 보조 슬라이드도 보이게
const TIMELINE_CANDIDATES = ['timeline.json', '시연영상_타임라인.json', '시연영상_타임라인.md', '시연영상_타임라인.txt'];

const SCREENS = path.join(ROOT, 'docs', 'screens');

const EDITIONS = (() => {
  const v = process.env.DECK_MINUTES;
  if (!v) return [10]; // 기본은 10분판(최종본)만
  const n = parseInt(v, 10);
  if (n !== 15 && n !== 10) throw new Error(`DECK_MINUTES 는 15 또는 10 이어야 합니다: ${v}`);
  return [n];
})();

// ---------------------------------------------------------------- 팔레트 · 글꼴
// IM_STYLE=0 이면 iM뱅크 캐릭터·색을 빼고 예전 모습으로 만든다(전후 비교용 — 설계: docs/presentation/iM_브랜딩.md)
const IM_STYLE = process.env.IM_STYLE !== '0';
const C = {
  bg: 'FFFFFF',
  card: 'E9EDF0', // 회색 판(가시성 정리: EEF1F3 → 조금 진하게 — 흰 바탕 1.18:1 · 위 글자 ink 14.0:1 · muted 6.5:1 · gray E1E5E8 와 1.08:1)
  ink: '16202B',
  ink2: '243140', // 어두운 슬라이드 위 카드
  accent: 'AE3527', // 문제 · 주의
  blue: '2B4A6F', // 해결
  ok: '2C6A4D', // 정상
  muted: '4A5560', // 보조 글자·단서(가시성 정리: 59656F → 4A5560 — 투사 때 3:1 대로 떨어지던 것을 흰 바탕 7.6:1 · card 6.5 · gray 6.0 · mintSoft 6.4 · blueSoft 6.3 · ink 의 약 절반 밝기라 위계는 그대로)
  line: 'D5DBE0',
  paper: 'F7F8F9',
  white: 'FFFFFF',
  soft: 'F3E0DC', // accent 옅은 배경(F5E9E7 → 흰 바탕 1.27:1 · 위 글자 accent 4.94:1)
  blueSoft: IM_STYLE ? 'DFEAFB' : 'E6ECF3', // 해결 쪽 옅은 면(iM 파랑 옅은 면 E8F0FC → DFEAFB — 흰 바탕 1.21:1 · 위 글자 blue 7.48:1 · muted 6.27:1 · IM_STYLE=0 은 예전 값)
  okSoft: 'DAECE1', // '정상' 옅은 면(E4EFE9 → 흰 바탕 1.23:1 · 위 글자 ok 5.21:1 · ink 13.4:1)
  gray: 'E1E5E8',
  // iM 색 — 면·선 전용. 글자는 blue(진한 파랑)를 그대로 쓴다(im 글자는 card 위 4.47:1 이라 흰 바탕에서만)
  im: IM_STYLE ? '246BD5' : '2B4A6F', // iM 파랑(2D 매뉴얼 단디·똑디 소개 쪽) — 화살표·쉐브론·원 번호·제안 카드 테두리·막대 · 흰 바탕 5.07:1
  mint: '00C4A6', // iM 민트(CI 심벌) — 면·막대 전용, 위 글자는 ink 7.41:1 · 흰 바탕 글자 금지(2.22:1)
  mintSoft: 'DCEFF4', // 옅은 청록 — 표 머리 면·어두운 장의 캐릭터 받침판(캐릭터가 아니라 받침판 색). '정상' okSoft 와 헷갈리지 않게 파랑 쪽(E6F3F7 → DCEFF4 · 흰 바탕 1.19:1 · 위 글자 ink 13.9:1 · muted 6.4:1)
  imStep: 'DCE8FA', // 넓히는 길 ①·③ 쉐브론 면 — 흰 바탕에서 모양이 보이게(1.24:1 · 위 글자 ink 13.3:1)
  edge: 'B4BEC8', // 중립 판·쉐브론·구분선의 테두리(흰 바탕 1.89:1) — 선 전용, 글자 금지
  onDark: 'D2D9DF', // 어두운(ink) 장 위 보조 글자(11.6:1) — 표지·마무리의 B9C2CB 글자 자리
  onDarkMuted: 'C3CCD4', // 어두운 장 위 바닥글·출처 줄·코드 주석(10.1:1) — 예전 9AA6B1 · 8E9AA5 글자 자리
  // ---- 리디자인 토큰(2026-10, 참고 덱 '뮤지엄엘' 꼴 — 거의 검정 바탕 · 강조색 하나 · 큰 숫자). 대비는 scratchpad/redesign/styleguide.md 에 계산해 둠
  bgDark: '141414',     // 본편 어두운 장 바탕(참고 덱 #111~#1A1A1A)
  surface: '222222',    // 어두운 장의 판(카드·타일) — 바탕과 1.3:1 (면 구분용)
  surface2: '2B2B2B',   // 한 단 밝은 판(칩 · 쉐브론 ①③)
  onDarkHi: 'F4F5F6',   // 머리말 둘째 줄 · 큰 숫자 옆 단위(bgDark 16.9:1 · surface 14.6:1)
  onDarkDim: 'A4ACB3',  // 어두운 장의 캡션·출처·축 이름(≥12pt — bgDark 8.0:1 · surface 6.9:1)
  redOnDark: 'FF7B6B',  // 어두운 장의 '문제·정직 표기' 글자 — 드물게(bgDark 7.3:1 · surface 6.3:1). accent(AE3527)는 어두운 바탕 2.9:1 이라 글자 금지
  lineDark: '3A3F44',   // 어두운 장의 가는 테두리·규칙선(장식 — 글자 아님)
  dottedDark: '6B7278', // 어두운 장의 점선 안내선
  barGray: '474C52',    // 막대 그래프의 '나머지' 막대(강조 막대는 mint)
  bgLight: 'F2F3F4',    // 밝은 장(본편 11장 중 최대 2장) 바탕 — 글자 ink 14.8:1 · muted 6.9:1 · accent 5.7:1
  accentDark: IM_STYLE ? '00C4A6' : 'F0C9C2', // 어두운 장의 강조 하나 = iM 민트(bgDark 8.3:1 · 민트 면 위 ink 7.4:1). IM_STYLE=0 은 예전 표지 색
};
const KICKER = IM_STYLE ? C.im : C.accent; // 머리말 윗줄 · '한 줄 답' 머리 글자(흰 바탕 5.07:1) — 빨강은 '문제·주의'에만 남긴다
const MOMENT_CHIP = IM_STYLE ? [C.mint, C.ink] : [C.ink, C.white]; // '같은 하루, 증명지갑으로' 순간 칩 [바탕, 글자]
const TABLE_HEAD = IM_STYLE ? C.mintSoft : C.paper; // 보조 표 머리 면
// 대본·'한 줄 답'이 읽는 표 칸(숫자 그대로 — 모양만): 해결 쪽 · 문제 쪽
const ANS = { bold: true, color: C.blue, fill: { color: C.blueSoft } };
const ANS_RED = { bold: true, color: C.accent, fill: { color: C.soft } };
const STEP_SOFT = IM_STYLE ? C.imStep : C.blueSoft; // 넓히는 길 ①·③ 쉐브론 면(본편 10번 · B21)
const RADIUS = IM_STYLE ? { card: 0.16, white: 0.14 } : { card: 0.12, white: 0.1 }; // 둥근 모서리(iM 앱·매뉴얼처럼 조금 더 둥글게)
// 글자 크기 단계(가시성 정리, 2026-10) — 본편(main)과 숨김 보조(hidden). 바꿀 때는 여기서만.
const TS = {
  // 본편
  display: 48,  // 표지 이름
  title: 28,    // 장 제목(그대로)
  kicker: 13,   // 머리말 윗줄(굵게, 자간 0)
  sub: 16,      // 장 부제 · 한 줄 요약(C.muted)
  head: 17,     // 카드·블록 머리
  key: 20,      // 장마다 한두 줄인 결론(굵게)
  body: 14,     // 본문 바닥 — 본편 본문은 이보다 작게 쓰지 않는다(여유가 있으면 15)
  caveat: 13,   // 정직 표기·단서 — 본편 바닥(이보다 작게 쓰지 않는다)
  source: 11.5, // 출처 줄(본편 3번 한 줄뿐)
  footer: 10,   // 바닥글 · 쪽 번호 · iM 출처 줄(그대로)
  // 숨김 보조
  bAnswer: 18,  // 한 줄 답(그대로)
  bHead: 14,    // 상자·표 소제목
  bBody: 12.5,  // 본문 목표(12~14) — 바닥 11.5, 빽빽한 B10·B20·B21·B22 만 10.5
  bTable: 12,   // 표 본문 목표 — 바닥 11, B10·B20·B22 만 10.5 · 머리 = 본문 크기
  bSource: 10,  // 출처·해시·주소 바닥(9.5 금지)
  // 리디자인(어두운 본편) — 아래 수치보다 작게 쓰지 않는다: 머리말 둘째 줄 ≥ 30 · 본문 ≥ 16 · 캡션·단서·출처 ≥ 12 · 바닥글 10
  h1: 20,        // 2줄 머리말 첫 줄(보통 굵기 · 맥락)
  h2: 32,        // 2줄 머리말 둘째 줄(굵게 · 주장 — 낱말 하나만 민트)
  hero: 44,      // 큰 숫자
  heroText: 28,  // 숫자 대신 낱말이 큰 자리일 때('가상의 이름으로')
  heroUnit: 22,  // 큰 숫자 옆 단위('억 원' · '곳')
  kpi: 32,       // KPI 타일 값('28/120' 여섯 글자가 2.0in 타일 한 줄에 들어가는 크기)
  label: 16,     // 타일·칸의 이름 줄(본문 바닥)
  cardTitle: 18, // 세 칸 카드 제목
  cardBody: 16,  // 세 칸 카드 본문
  chip: 13,      // 칩(캡션 급)
  caption: 12.5, // 단서·출처 한 줄(캡션 바닥 12)
  kickerDark: 13,// 어두운 장의 작은 머리 라벨(가운데)
  bracket: 24,   // '[ … ]' 한 줄 구호
};
// 어두운 본편의 자리(인치, 13.33 × 7.5) — 머리말 띠 · 그림 띠 · 캡션 띠 · 바닥글
const G = { x: 0.75, w: 11.83, right: 12.58, kickerY: 0.40, h1Y: 0.76, ruleY: 2.0, bodyY: 2.2, bodyBottom: 6.3, captionY: 6.38, captionBottom: 6.98 }; // bodyY 2.2 = 3~10번 그림 띠의 실제 윗선(수정 3차)
const SAFE_BOTTOM = 6.95; // 바닥글(7.08) 위 — 본문은 여기까지
const KO = 'Malgun Gothic';
const MONO = 'Courier New';
const FOOTER = '대구 증명지갑 · 2026 AI Blockchain Challenge in Daegu';
const REPO = 'github.com/sumin9716/AI-Blockchain-Challenge-in-Daegu';

// ---------------------------------------------------------------- iM뱅크 캐릭터 단디·똑디·우디
// 팀장이 iM뱅크에서 받은 캐릭터 매뉴얼 패키지의 공식 PNG(여백 자르기·축소만 — assets/im/SOURCES.md).
// 배정: 보호자(김보호 님) = 우디 · 아이 = 단디 학생(2번 장면) · iM뱅크 집행 담당 = 똑디 · 표지·마무리 인사 = 세 캐릭터(iM_브랜딩.md 2절).
// 표지 사연 상자(인용문 옆)·낙인 말풍선의 익명 인물·현행 제도의 담당자는 픽토그램 그대로 둔다. 파일이 없거나 IM_STYLE=0 이면 예전 픽토그램으로 그리고
// 그 장에는 출처 줄도 붙지 않는다. 매뉴얼 규칙: 재채색·투명도·좌우 반전·늘이기·묶음 나누기 금지 · 캐릭터에게 새 말풍선 금지.
const IM_DIR = path.join(OUT_DIR, 'assets', 'im');
const IM_CAST = { guardian: 'woodi_front.png', child: 'dandi_student.png', bank: 'ddockdi_front.png', trio: 'trio_greet.png' };
const IM_CREDIT = '캐릭터 단디·똑디·우디 © iM금융그룹 · 발표 설명용 · iM뱅크 보증·제휴 아님';
function pngSize(p) {
  const b = fs.readFileSync(p);
  if (b.length < 24 || b.toString('ascii', 1, 4) !== 'PNG') throw new Error(`PNG 가 아닙니다: ${p}`);
  return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
}
// 빌드 때 자산 폴더를 검사한다(어긋나면 멈춤) — 덱이 쓰지 않는 그림, 장당 300 KB · 장변 1000px 초과, SOURCES.md 에 적힌 크기·sha256 과 다른 파일.
// (pytest 로 두지 않는 이유: 덱·README·인쇄물이 인용하는 자동 테스트 수(TESTS)가 바뀌지 않게)
function checkImAssets() {
  if (!fs.existsSync(IM_DIR)) return;
  const crypto = require('crypto');
  const used = new Set(Object.values(IM_CAST));
  const srcMd = fs.existsSync(path.join(IM_DIR, 'SOURCES.md')) ? fs.readFileSync(path.join(IM_DIR, 'SOURCES.md'), 'utf8') : '';
  for (const f of fs.readdirSync(IM_DIR).filter((n) => /\.png$/i.test(n))) {
    const p = path.join(IM_DIR, f);
    const { w, h } = pngSize(p);
    const bytes = fs.statSync(p).size;
    if (!used.has(f)) throw new Error(`assets/im/${f}: 덱이 쓰지 않는 그림 — IM_CAST 에 넣거나 지운다`);
    if (bytes > 300 * 1024 || Math.max(w, h) > 1000) throw new Error(`assets/im/${f}: ${bytes} B · ${w}×${h} — 장당 300 KB · 장변 1000px 이하`);
    const row = srcMd.split('\n').find((l) => l.startsWith(`| \`${f}\` |`));
    const sha = crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
    const last = row ? row.split('|').slice(-2, -1)[0] : '';
    if (!row || !row.includes('`캐릭터_PNG/') || !last.includes(`${w}×${h}`) || !last.includes(`${fmt(bytes)} B`) || !last.includes(sha)) {
      throw new Error(`assets/im/${f}: SOURCES.md 의 원본 경로·결과 크기·sha256 기록과 맞지 않음(${w}×${h} · ${bytes} B · ${sha})`);
    }
  }
}
function imAsset(role) {
  if (!IM_STYLE || !IM_CAST[role]) return null;
  const p = path.join(IM_DIR, IM_CAST[role]);
  if (!fs.existsSync(p)) return null;
  const { w, h } = pngSize(p);
  return { path: p, ar: w / h };
}
// 상자(인치) 안에 원본 비율 그대로 넣고 바닥에 붙인다 — 늘이기·반전·투명도 없음. anchor: 'center' | 'left' | 'right'
// 그림을 넣으면 true 를 돌려주고 그 장에 표시(_im)를 남긴다 — notes() 가 이 표시를 보고 발표자 노트에 IM_NOTE 를 붙인다(화면 출처 줄은 없음)
function imPlace(slide, role, box, anchor) {
  const a = imAsset(role);
  if (!a) return false;
  let h = box.h, w = h * a.ar;
  if (w > box.w) { w = box.w; h = w / a.ar; }
  const x = anchor === 'left' ? box.x : anchor === 'right' ? box.x + box.w - w : box.x + (box.w - w) / 2;
  slide.addImage({ path: a.path, x, y: box.y + box.h - h, w, h, altText: `iM뱅크 캐릭터 — ${IM_CAST[role].replace(/\.png$/, '')}` });
  slide._im = true;
  return true;
}
// 어두운 표지·마무리의 세 캐릭터 〈인사〉 — 오른쪽 위 같은 자리. 검정 외곽선이 어두운 바탕에 묻히지 않게 밝은 받침판을 뒤에만 둔다
// (캐릭터 자체는 손대지 않음 · 받침판과 그림 사이 0.12in). 말풍선 없음. 그림 파일이 없으면 받침판도 그리지 않는다
const IM_GREET_PLATE = { x: 9.75, y: 0.62, w: 2.7, h: 2.25 };
// box: 받침판 자리를 바꿀 때(마무리 10분판 — 아래 QR 카드와 양끝을 맞춘 3.23in 판). 그림은 높이 기준 같은 크기(2.01in)로 가운데 — 판이 넓어져도 캐릭터는 늘이지 않는다
function imGreet(slide, box) {
  if (!imAsset('trio')) return false;
  const b = box || IM_GREET_PLATE, m = 0.12;
  slide.addShape('roundRect', { x: b.x, y: b.y, w: b.w, h: b.h, fill: { color: C.mintSoft }, line: { color: C.mintSoft, width: 0 }, rectRadius: 0.16 });
  return imPlace(slide, 'trio', { x: b.x + m, y: b.y + m, w: b.w - 2 * m, h: b.h - 2 * m }, 'center');
}

// ---------------------------------------------------------------- 데이터 (파일에서 읽는다)
function read(rel) { return fs.readFileSync(path.join(ROOT, rel), 'utf8'); }
function grab(re, src, what) {
  const m = src.match(re);
  if (!m) throw new Error(`${what}: 원본에서 찾지 못했습니다 (${re})`);
  return m;
}
function must(cond, msg) { if (!cond) throw new Error(`발표 문장과 데이터가 어긋납니다 — ${msg}`); }

function loadEvidence() {
  const src = read('docs/deck/testnet_evidence.js');
  const head = 'window.TESTNET_EVIDENCE = ';
  const start = src.indexOf(head) + head.length;
  const end = src.lastIndexOf(';');
  return JSON.parse(src.slice(start, end));
}
const EV = loadEvidence();
const FRAUD = JSON.parse(read('docs/fraud_eval.json'));
const CHILD = JSON.parse(read('docs/exp_children.json'));
const PROP = read('docs/proposal/제안요약서_본문.txt');
const WORLD = read('app/world.py');
const FRAUD_PY = read('app/fraud.py');
const CONFIG_PY = read('app/config.py');
// 시연 영상과 같은 통합 화면(/demo)의 사연 — 시민 앱(/app)의 미리 채운 사연은 '아이 아빠가…'로 조금 달라 표지·2번 인용은 영상 쪽을 쓴다
const APP_JS = read('app/web/demo/app.js');

function fmt(n) { return Number(n).toLocaleString('en-US'); }
function shortHash(h) { return h.slice(0, 10) + '…' + h.slice(-6); }
function frac(s) { return s.split('/').map((v) => parseInt(v, 10)); }
function num(s) { return frac(s)[0]; }
const KOR = ['영', '한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉', '열'];
function kor(n) { if (!KOR[n]) throw new Error(`한글 수사 없음: ${n}`); return KOR[n]; }
function man(n) { return `${Math.round(n / 1e4)}만`; } // 142,848 → 14만
function kstIso(ts) { return new Date((ts + 9 * 3600) * 1000).toISOString().slice(0, 19); }

// 제안요약서
const M_SHOP = grab(/급식카드 가맹점 ([\d,]+)곳 중 편의점이 ([\d,]+)곳\(([\d.]+)%\)/, PROP, '제안요약서 가맹점 수');
const DAEGU_SHOPS = M_SHOP[1]; // 4,659
const CONV_SHOPS = M_SHOP[2]; // 1,681
const CONV_PCT = M_SHOP[3]; // 36.1
const SHOP_DATE = grab(/아동급식카드가맹점정보」[^)\n]*?(\d{4}-\d{2}-\d{2}) 기준/, PROP, '가맹점 데이터 기준일')[1];
const SHOP_SRC = `공공데이터포털 「대구광역시_아동급식카드가맹점정보」, ${SHOP_DATE} 기준`;
const SHOP_YEAR = SHOP_DATE.slice(0, 4); // 2022

// 앱
const N_CLAIMS = (grab(/CLAIM_LABELS = \{([\s\S]*?)\n\}/, WORLD, 'CLAIM_LABELS')[1].match(/^\s*"[a-z_]+":/gm) || []).length; // 10
const N_SHOWN = (grab(/REQUIRED = \{([^\n]*)\}/, WORLD, 'REQUIRED')[1].match(/"[a-z_]+":/g) || []).length; // 4
const STORY = grab(/story: "([^"]+)"/, APP_JS, '시연 사연')[1];
const STORY_LINES = STORY.split(/(?<=\.) /); // 문장 단위
const MONTHLY = parseInt(grab(/PROGRAM_MONTHLY_AMOUNT", "(\d+)"/, CONFIG_PY, '월 지원액')[1], 10); // 150000
const PER_PAY = parseInt(grab(/PROGRAM_MAX_PER_PAYMENT", "(\d+)"/, CONFIG_PY, '1회 한도')[1], 10); // 9000
const N_REST = parseInt(grab(/n_restaurants: int = (\d+)/, FRAUD_PY, '모의 음식점 수')[1], 10); // 80
const N_CONV = parseInt(grab(/n_convenience: int = (\d+)/, FRAUD_PY, '모의 편의점 수')[1], 10); // 40
const N_HH = parseInt(grab(/n_households: int = (\d+)/, FRAUD_PY, '모의 가구 수')[1], 10); // 160
const N_SIM_SHOPS = N_REST + N_CONV; // 120
const CAMO_HH = parseInt(grab(/if camouflage:[\s\S]*?rng\.sample\(households, k=(\d+)\)/, FRAUD_PY, '위장 손님 가구 수')[1], 10); // 40
const N_COUNT_FEATURES = (grab(/FEATURES = \{([\s\S]*?)\n\}/, FRAUD_PY, 'FEATURES')[1].match(/^\s*"[a-z_]+":/gm) || []).length;
// 정지 권고의 AI 조건 — Isolation Forest 이상 점수 그 달 상위 몇 %(app/fraud.py 의 np.quantile 문턱). B15 표 · Q6(C6) 답이 같이 읽는다
const IF_TOP = 1 - parseFloat(grab(/np\.quantile\(anomaly, ([\d.]+)\)/, FRAUD_PY, 'Isolation Forest 상위 컷')[1]); // 0.1
const IF_PCT = `${Math.round(IF_TOP * 100)}%`;

// 부정사용 탐지 평가 (fraud_eval.json)
const FS = FRAUD.summary;
const SEEDS = FS.seeds; // 30
const [FR_HIT, FR_ALL] = frac(FS.fraud_recommended); // 120/120
const FRAUD_PER_MONTH = FR_ALL / SEEDS; // 4
const NON_FRAUD_EVALS = FS.non_fraud_merchant_evaluations; // 3193
const FALSE_RECS = FS.false_recommendations_total; // 0
const REVIEWS_PER_MONTH = FS.normal_reviews_per_month; // 1.7
const SCORED_PER_MONTH = Math.round(FS.merchants_scored_per_month); // 110
const STRESS_ALL = FS.stress_camouflaged.slice().sort((a, b) => b.intensity - a.intensity);
function stressAt(x) {
  const r = STRESS_ALL.find((t) => Math.abs(t.intensity - x) < 1e-9);
  if (!r) throw new Error(`fraud_eval.json 에 intensity ${x} 가 없습니다`);
  return r;
}
const STRESS_LABEL = { 1: '100%', 0.5: '50%', 0.3: '30%', 0.1: '10%' }; // 남긴 부정 규모(100% = 그대로)
const STRESS = [1.0, 0.5, 0.3, 0.1].map((x) => ({ label: STRESS_LABEL[x], value: num(stressAt(x).fraud_recommended) }));
const ST50 = stressAt(0.5);
const ST10 = stressAt(0.1);
const ST10_REC = num(ST10.fraud_recommended); // 28
const ST10_ANY = num(ST10.fraud_flagged_any); // 54
must(FR_HIT === FR_ALL, '심은 부정을 모두 정지 권고했다');
must(FALSE_RECS === 0, '정상 가게 잘못된 정지 권고 0번');
must(num(ST10.by_pattern.card_cashing) === 0 && num(ST10.by_pattern.split_payment) === 0 && num(ST10.by_pattern.month_end_drain) === ST10_REC,
  '10분의 1에서 남은 정지 권고는 모두 월말 몰아 쓰기');
must(REVIEWS_PER_MONTH < 2, '목록에 오르는 정상 가게는 한 달 두 곳이 안 됨');
must(STRESS_ALL.every((r) => r.false_recommendations === 0), '위장 시험에서도 정상 가게 정지 권고 0');

// 회피형 쪼개기 (exp_children.json)
function childRow(style, cond, det) {
  const r = CHILD.detection.find((t) => t.split_style === style && t.condition === cond && t.detector === det);
  if (!r) throw new Error(`exp_children.json 에 ${style}/${cond}/${det} 가 없습니다`);
  return r;
}
const EVA_OLD = childRow('evasive', '기본', '기존');
const EVA_NEW = childRow('evasive', '기본', '아동 수');
must(EVA_OLD.split_recommended.startsWith('0/') && EVA_OLD.split_reviewed.startsWith('0/'), '회피형 쪼개기를 처음엔 한 번도 못 잡음');
must(num(EVA_NEW.split_reviewed) === frac(EVA_NEW.split_reviewed)[1], '아동 수 특징으로 회피형 쪼개기를 모두 검토 목록에');

// AI 표준 지표 · 블라인드 레드팀 · 외부 벤치마크 · 보정표 (docs/ai/*.json — 보고서 docs/ai/AI_평가.md 와 같은 파일)
const AIM = JSON.parse(read('docs/ai/metrics.json'));
const AIR = JSON.parse(read('docs/ai/redteam.json'));
const AIX = JSON.parse(read('docs/ai/external.json'));
const AIC = JSON.parse(read('docs/ai/calibration.json'));
function aiCond(id, src) {
  const r = ((src || AIM).conditions || []).find((c) => c.id === id);
  if (!r) throw new Error(`docs/ai JSON 에 조건 ${id} 가 없습니다`);
  return r;
}
const f2 = (x) => Number(x).toFixed(2);
const f3 = (x) => Number(x).toFixed(3);
// 발표 자료(덱·대본·청중용 한 장)에는 라이선스가 허락하는 데이터만 — 비상업 라이선스(BAF)는 결과도 개수 집계도 보고서에만
const X_DECK_DS = Object.entries(AIX.datasets).filter(([k, d]) => d.status === 'ok' && ((AIX.comparison || []).find((t) => t.dataset === k) || {}).license_deck_ok !== false);
const X_FAMILIES_ALL = new Set(Object.values(AIX.datasets).filter((d) => d.status === 'ok').map((d) => d.folder)).size; // 4 — 보고서
const X_FAMILIES = new Set(X_DECK_DS.map(([, d]) => d.folder)).size; // 3 — creditcard · Sparkov · PaySim
const X_GEN_FAMILIES = new Set(X_DECK_DS.filter(([, d]) => !(d.nature || '').startsWith('실거래')).map(([, d]) => d.folder)).size; // 2 — 생성기 합성
const X_NODECK = Object.entries(AIX.datasets).filter(([k]) => !X_DECK_DS.some(([j]) => j === k)).map(([k]) => k.toUpperCase()); // ['BAF']
const KOR_N = ['영', '하나', '둘', '셋', '넷', '다섯', '여섯', '일곱', '여덟', '아홉', '열'];
function korN(n) { if (!KOR_N[n]) throw new Error(`한글 수 없음: ${n}`); return KOR_N[n]; }
const AM_BASE = aiCond('base');
const AM_C50 = aiCond('camo_50');
const AM_C10 = aiCond('camo_10');
const lvl = (c) => c.auc.level; // 운영 점수 (c)
const op = (c, k) => c.operating_points[k];
const RT_B = aiCond('redteam_base', AIR);
const RT_C100 = aiCond('redteam_camo_100', AIR);
const RT_H = AIR.headline.redteam_base;
const RT_N = AIR.n_patterns; // 4
const RT_HIT = RT_H.patterns_reviewed_any; // 2
const RT_NAME = AIR.pattern_short_names;
const REF_B = aiCond('existing_base', AIR.reference_existing_patterns);
const AI_FP_ALL = AIM.conditions.reduce((a, c) => a + op(c, 'suspend').fp, 0) + AIR.conditions.reduce((a, c) => a + op(c, 'suspend').fp, 0);
const XS = (ds, m) => { const r = AIX.summary.find((t) => t.dataset === ds && t.method === m); if (!r) throw new Error(`external.json 에 ${ds}/${m} 가 없습니다`); return r; };
const X_OURS = XS('creditcard', 'robust_z_iforest');
const X_LR = XS('creditcard', 'logreg');
const X_MM = XS('sparkov_mm', 'detector_level');
const X_CMP = (ds) => { const r = (AIX.comparison || []).find((t) => t.dataset === ds); if (!r) throw new Error(`external.json comparison 에 ${ds} 가 없습니다`); return r; };
const RT_A = (cid) => aiCond(cid, AIR).population_scored; // 모집단 A(판정 대상) — 합성 조건과 같은 단위로 나란히 놓는다
const RT_BA = RT_A('redteam_base');
const RT_HA = RT_H.auc_population_scored; // 레드팀 기본 · 모집단 A 의 점수 분해 { rule, anomaly_pct, level }
const RT_HIT_STRICT = RT_H.patterns_reviewed_any_excl_borderline; // 경계 사례(평가자 판정)를 뺀 집계
const RT_N_STRICT = RT_H.n_patterns_excl_borderline;
const RT_BORDER = RT_H.borderline.map((k) => RT_NAME[k] || k);
const RT_AXES = [...new Set(Object.values(RT_H.caught_exposed_axes).filter(Boolean))];
const PS10 = AM_C10.prevalence_sensitivity.subsample.k1; // 유병률 민감도 — 한 달 부정 1곳
const PS10_AN = AM_C10.prevalence_sensitivity.analytic.review; // 해석적 환산
const DIAG10 = AM_C10.diagnostic_auc.suspend_then_ai; // 사후 진단: 정지 권고 먼저 + AI 순위
// 판정 최소 결제 수(app/fraud.py MIN_TX) — 이보다 결제가 적은 가맹점-월은 판정 보류('판정 대상' 모집단 A 의 경계 · B15 ① · B25 노트)
const MIN_TX = parseInt(grab(/^MIN_TX = (\d+)/m, FRAUD_PY, '판정 최소 결제 수')[1], 10); // 8
must(AIM.min_tx === MIN_TX && AIR.min_tx === MIN_TX, '판정 최소 결제 수가 app/fraud.py 와 metrics.json · redteam.json 에서 같다');
const DAEGU = AIM.daegu_scale; // 대구 가맹점 수 비례(크기 감각)
const DAEGU_SUS_UP = DAEGU.conditions.base.monthly_false_suspend_upper;
const CAL_SUM = AIC.summary.counts;
const BENIGN_RATIO = AIC.benign_edge_check.popular_lunch.measured.default.lunch_ratio.mean;
const calN = (stat, prof) => calRow(stat).synthetic[prof].normal.mean; // 보정표 — 정상 결제만(공식과 비교하는 기준)
const ACQ_OK = Object.values((AIX.acquisition || {}).sources || {}).filter((v) => v.identical).length;
const ACQ_N = Object.keys((AIX.acquisition || {}).sources || {}).length;
// 받은 경로의 종류(external_acquisition.json kind) — '공식(OpenML)' · '공식(Kaggle 공개 API, 인증 없음)' · '비공식 미러(Hugging Face) — 원 출처 …'
const ACQ_SRC = Object.values((AIX.acquisition || {}).sources || {}).map((v) => {
  const where = ((/\(([^,)]+)/.exec(v.kind || '') || [])[1] || v.kind || '').replace('Hugging Face', 'HF');
  return (v.kind || '').startsWith('비공식') ? `${where} 미러(${String(v.dataset).toUpperCase()})` : where;
});
const ACQ_WHERE = [...new Set(ACQ_SRC)].join(' · '); // OpenML · Kaggle 공개 API · HF 미러(BAF)
const ACQ_KINDS = Object.entries(ACQ_SRC.reduce((a, k) => ({ ...a, [k]: (a[k] || 0) + 1 }), {})).map(([k, n]) => `${k} ${n}곳`).join(' · ');
function calRow(stat) { const r = AIC.rows.find((t) => t.stat === stat); if (!r) throw new Error(`calibration.json 에 ${stat} 가 없습니다`); return r; }
const pct1 = (x) => `${(x * 100).toFixed(1)}%`;
const kn2 = (v) => `${v[0]}/${v[1]}`;
// 보조 B23 덱 전용 그림(scripts/deck_figures.py) — 그림의 범례 값이 지금 metrics.json 과 같은가
const B23_FIG_PNG = path.join(ROOT, 'docs', 'presentation', 'fig', 'b23_roc_pr.png');
const B23_FIG = JSON.parse(read('docs/presentation/fig/b23_roc_pr.json'));
must(fs.existsSync(B23_FIG_PNG) && Object.entries(B23_FIG.conditions).every(([id, v]) => v.roc === lvl(aiCond(id)).roc && v.ap === lvl(aiCond(id)).ap),
  'B23 그림(docs/presentation/fig/b23_roc_pr.png)의 AUC 가 metrics.json 과 같다 — 다르면 scripts/deck_figures.py 로 다시 그린다');
const PR_BASE_LO = Math.min(AM_C10.prevalence, RT_B.ap_random_baseline);
const PR_BASE_HI = Math.max(AM_BASE.prevalence, AM_C10.prevalence);
// 발표 문장이 데이터와 맞는지 — 어긋나면 빌드 중단
must(op(AM_BASE, 'suspend').tp === FR_HIT && op(AM_BASE, 'suspend').tp + op(AM_BASE, 'suspend').fn === FR_ALL && op(AM_BASE, 'suspend').fp === FALSE_RECS
  && op(AM_BASE, 'suspend').tn + op(AM_BASE, 'suspend').fp === NON_FRAUD_EVALS, 'metrics.json 기본 조건 정지 권고 = fraud_eval.json 120/120 · 0/3,193');
must(op(AM_C10, 'suspend').tp === ST10_REC, 'metrics.json 위장 10% 정지 권고 = fraud_eval.json 28건');
must(op(AM_C50, 'suspend').tp === num(ST50.fraud_recommended), 'metrics.json 위장 50% 정지 권고 = fraud_eval.json');
must(AI_FP_ALL === 0, `합성 ${AIM.conditions.length}조건 · 레드팀 ${AIR.conditions.length}조건 각각 정상 가맹점 정지 권고 0(같은 정상 한 달을 공유 — 합친 0건은 독립 증거가 아님)`);
must(RT_HIT_STRICT === 1 && RT_N_STRICT === 3 && RT_BORDER.length === 1, "레드팀: 경계 사례를 빼면 '셋 중 하나'");
must(RT_H.missed_unexposed.length === 2 && RT_AXES.length === 2, '레드팀: 잡힌 둘은 부록 A 에 드러난 축, 드러나지 않은 둘은 0/30');
must(X_CMP('sparkov').beats_trivial_pr === false && X_CMP('sparkov_mm').beats_trivial_pr === false && X_CMP('sparkov_mm').beats_trivial_roc === false,
  '외부 벤치마크: Sparkov 두 평가는 금액만 쓴 자명 기준선보다 PR AUC 가 낮다(가맹점-월은 ROC 도)');
must(lvl(AM_C10).ap < AM_C10.auc.anomaly_pct.ap && Math.abs(DIAG10.ap - AM_C10.auc.anomaly_pct.ap) < 0.005, '숨긴 조건: 운영 순서 < AI 점수, 정지 권고 먼저 + AI 순위 = AI 점수');
must(RT_HA.anomaly_pct.ap - RT_HA.rule.ap < AM_C10.auc.anomaly_pct.ap - AM_C10.auc.rule.ap, '레드팀에서는 AI 점수의 몫(규칙 대비)이 순환 평가보다 작다');
must(PS10['level:ap'].mean < lvl(AM_C10).ap && PS10_AN['precision_at_0.0090'].point < op(AM_C10, 'review').precision, '유병률을 낮추면 PR AUC 와 검토 정밀도가 떨어진다');
must(calN('night_amount_share', 'official_2025') < calRow('night_amount_share').official.value, '보정표: 정상 결제만의 심야 비율은 공식보다 낮다');
must(calN('unspent_share', 'official_2025') > calN('unspent_share', 'default') && calN('amount_per_child_month', 'official_2025') < calN('amount_per_child_month', 'default'), '보정 프로필에서 미사용·집행액은 공식 값에서 멀어진다');
must(calRow('tx_per_child_month').comparable === false, '아동당 건수는 단위 불일치(공식 1건 ≈ 1.7식)');
must(ACQ_N === 5 && ACQ_OK === ACQ_N, '외부 데이터 받은 경로 5곳 모두 다시 받아 sha256 일치');
must(X_NODECK.join() === 'BAF' && X_FAMILIES === X_FAMILIES_ALL - 1, "발표 자료에서 빼는 외부 데이터는 비상업 라이선스인 BAF 하나('BAF 는 보고서에만')");
must(RT_HIT === 2 && RT_N === 4, "레드팀: 새 수법 '넷 중 둘'만 검토 목록");
must(Object.values(RT_H.per_pattern_review).filter((v) => v[0] > 0).length === RT_HIT, '레드팀 검토 목록에 오른 수법 수');
must(lvl(AM_C10).ap > PR_BASE_HI * 10 && lvl(RT_B).ap > RT_B.ap_random_baseline * 10, 'PR AUC 가 무작위 기준선보다 열 배 이상');
must(AIX.summary.filter((t) => t.method === 'robust_z_iforest').every((t) => t.ap < XS(t.dataset, 'logreg').ap) && X_MM.ap < XS('sparkov_mm', 'logreg').ap,
  '외부 벤치마크: 우리 방법의 PR AUC 는 모든 데이터에서 지도 기준선보다 낮다');

// Claude API 로 만든 라벨 데이터로 지도학습 (보조 B26 · Q31) — docs/ai/llm/train_eval.json(scripts/train_supervised.py) · generation.json · usage_ledger.jsonl
// 모두 합성 데이터 기준. 생성기는 Claude 가 탐지기 특징을 보지 않고 쓴 시나리오이고, 지도 모델은 운영 탐지기(app/fraud.py)에 넣지 않았다
const LT = JSON.parse(read('docs/ai/llm/train_eval.json'));
const LG = JSON.parse(read('docs/ai/llm/generation.json'));
const LH = LT.headline;
const L_TRAIN = LT.data.training;
const L_GEN = LG.summary.passed; // 48
const L_FAM = Object.keys(LG.summary.by_family).length; // 8
const L_HOLD = Object.keys(LG.holdout_methods).length; // 7 — 평가 전용 수법(기존 3 + 레드팀 4)
const L_COST = LG.cost.ledger_total_usd;
const L_CALLS = LG.cost.ledger_calls;
const L_BUDGET = LG.cost.budget_usd;
const L_LEDGER = read('docs/ai/llm/usage_ledger.jsonl').split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l));
const L_RT = ['redteam_base', 'redteam_camo_100', 'redteam_camo_50'];
const L_EV = (id) => { const r = LH.eval_only[id]; if (!r) throw new Error(`train_eval.json headline.eval_only 에 ${id} 가 없습니다`); return r; };
const L_REV = (id, op, k) => L_EV(id).per_pattern_review[op][k]; // [잡힌 수, 30]
const L_NV = (id) => LH.no_volume.eval_only[id].auc.sup_hgb; // 규모 특징(결제 건수·수급자 수·매출 합계)을 뺀 부스팅
const L_PI = LT.permutation_importance.hgb; // 평가 전용 데이터에서 뒤섞었을 때 PR AUC 감소량(큰 순)
const L_VAC = LH.stress_busy_vacant.full_features; // 부정 없이 손님만 40가구 더 붙은 정상 자리(vacant)
const L_NAP = LT.ablation_closest_holdout.results.night_adult_proxy; // 가장 가깝다고 적은 시나리오를 뺀 재학습
const L_FPR_B = LH.normal_fpr_base;
const L_OPS = LT.lofo.pooled.operating_points;
const pctL = (x) => `${(x * 100).toFixed(1)}%`;
const L_FAMS = LH.lofo_family; // 계열 8개 각각의 PR AUC 요약(최솟값·최댓값·계열 단위 t-구간) — 합산 CI 는 달 단위 부트스트랩
const L_RANGE = (k) => `${f2(L_FAMS[k].min)}~${f2(L_FAMS[k].max)}`;
const L_R1 = LH.leak_combined.a_drop_r1_self_reported; // 레드팀 R1 4종 중 하나라도 '가장 가깝다'고 적은 생성기를 모두 뺀 재학습
const L_R1NV = LH.leak_combined.b_drop_r1_self_reported_no_volume; // 위 + 규모 특징 3개 제외
const L_RND = LH.leak_random_controls.random_drop_same_count; // 대조: 같은 수를 무작위로 뺀 재학습(평균)
const L_RNDNV = LH.leak_random_controls.random_drop_same_count_no_volume; // 대조: 무작위로 빼고 + 규모 특징 제외
const L_R1D = LH.leak_combined.d_drop_r1_self_reported_or_auto_near_no_volume; // 자기 보고 ∪ 자동 근접 판정(R1 근처) 제외 + 규모 특징 제외
const L_ML = ['card_custody', 'card_lending']; // R1 에서 기존 검토 목록이 놓친 둘
const L_CL = (v, id) => L_ML.map((k) => v.per_pattern_review[id].op_hyb_hgb_review[k][0]).join(' · '); // 맡기기 · 대여 (30건 중)
const L_CLR = (v, id) => L_ML.map((k) => Math.round(v.summary[id].op_hyb_hgb_review[k].mean)).join(' · ');
const L_NEAR = LG.scenarios.filter((x) => Object.keys(LT.eval_only.pattern_short_names).includes(x.closest_holdout) && LT.eval_only.redteam_patterns.includes(x.closest_holdout));
const L_NEAR_ML = L_NEAR.filter((x) => L_ML.includes(x.closest_holdout)).length;
const L_TF = LG.models.taxonomy_fallback; // 분류 체계 첫 응답 — 서버측 폴백 모델
const L_OUT = LG.cost.outside_ledger; // 헬퍼 도입 전 키 확인 2회(원장 밖)
must(LT.api_calls === 0 && L_LEDGER.length === L_CALLS && Math.abs(L_LEDGER.reduce((a, r) => a + r.cost_usd, 0) - L_COST) < 1e-4 && L_COST < L_BUDGET,
  'B26: 학습·평가 단계 API 0회 · 원장 호출 수·비용 합계가 generation.json 과 같고 예산 안');
must(LG.summary.total === L_GEN && LT.args.generators === L_GEN && L_TRAIN.pos_unscored === 0, 'B26: 생성기 전부 통과 · 학습에 쓴 생성기 수 · 판정 보류된 양성 0');
must(LT.primary_model === 'hgb' && LH.lofo_pooled.sup_hgb.ap > LH.lofo_pooled.sup_lr.ap, "B26: 주 모델(부스팅)은 미리 정한 규칙(교차검증 PR AUC)대로");
must(L_RT.every((id) => LH.eval_only[id].auc.level_score.ap === lvl(aiCond(id, AIR)).ap && LH.eval_only[id].auc.level_score.roc === lvl(aiCond(id, AIR)).roc)
  && LH.eval_only.existing_camo_10.auc.level_score.ap === lvl(AM_C10).ap && Object.values(LH.eval_only).every((c) => c.reference_check_all_same === true),
  'B26: 다시 계산한 기존 운영 점수가 redteam.json · metrics.json 과 같다');
must(L_RT.every((id) => ['card_custody', 'card_lending'].every((k) => L_REV(id, 'op_existing_review', k)[0] === 0 && L_REV(id, 'op_hyb_hgb_review', k)[0] >= 28)),
  "B26: 기존 검토 목록이 놓친 카드 맡기기·대여를 하이브리드는 세 조건 모두 30건 중 28건 이상 검토 목록에");
must(L_RT.concat(['existing_base', 'existing_camo_50', 'existing_camo_10']).every((id) => L_EV(id).normal_fp.op_existing_suspend === 0) && L_FPR_B.op_existing_suspend[0] === 0,
  'B26: 구조상 지도 모델은 정지 권고를 만들 수 없다 — 하이브리드의 정지 권고는 기존 규칙과 같다(결과가 아니라 설계)');
must(L_R1.n_excluded === L_NEAR.length && L_R1NV.n_excluded === L_NEAR.length && L_RND.n_excluded === L_NEAR.length && L_NEAR_ML === LG.scenarios.filter((x) => L_ML.includes(x.closest_holdout)).length,
  'B26: 결합 누수 점검이 뺀 생성기 수 = generation.json 에서 R1 수법을 가장 가깝다고 적은 생성기 수');
must(L_RT.every((id) => L_ML.every((k) => L_R1NV.per_pattern_review[id].op_hyb_hgb_review[k][0] < L_R1.per_pattern_review[id].op_hyb_hgb_review[k][0]
  && L_R1NV.per_pattern_review[id].op_hyb_hgb_review[k][0] < L_RNDNV.summary[id].op_hyb_hgb_review[k].mean))
  && L_RT.reduce((a, id) => a + L_ML.reduce((b, k) => b + L_R1NV.per_pattern_review[id].op_hyb_hgb_review[k][0], 0), 0) <= 0.25 * 30 * 2 * L_RT.length,
  "B26: R1 근처 생성기와 규모 특징을 함께 빼면 맡기기·대여 검토가 대부분 사라진다(무작위 대조보다 낮음) — 한 줄 답 '합성·근접 분포에서만'의 근거");
must(Object.values(LH.supervised_only).every((x) => x.existing_evidence_max === 0), "B26: 지도 표시(지도 모델로만 대기열에 오른 가게)는 모두 규칙 이유 0개 — '이유 없음' 등급의 근거");
must(L_TF.fell_back === true && L_TF.served_model === 'claude-opus-4-8' && L_OUT.calls === 2, 'B26: 분류 체계 첫 응답 폴백 모델 · 원장 밖 호출 2회 기록');
must(LH.lofo_family.sup_hgb.min <= LH.lofo_pooled.sup_hgb.ap && LH.lofo_pooled.sup_hgb.ap <= LH.lofo_family.sup_hgb.max, 'B26: 합산 PR AUC 가 계열별 범위 안');
must(L_PI[0].feature === 'n_tx' && L_RT.slice(1).every((id) => LH.volume_only_auc[id].ap > LH.eval_only[id].auc.level_score.ap) && LT.lofo.pooled.auc.n_tx.ap > LH.lofo_pooled.level_score.ap,
  "B26: '규모 지름길' — 중요도 1위가 결제 건수이고, 결제 건수만으로도 레드팀 위장 조건·교차검증 PR AUC 가 기존 운영 점수보다 높다");
must(L_VAC.op_existing_review.vacant[0] === 0 && L_VAC.op_sup_hgb_review.vacant[0] > 0, "B26: 부정 없는 '바쁜 정상 자리'를 지도 확인 필요 문턱이 표시한다");
must(LH.no_volume.lofo_pooled.sup_hgb.ap < LH.lofo_pooled.sup_hgb.ap && L_RT.every((id) => L_NV(id).ap < L_EV(id).auc.sup_hgb.ap), 'B26: 규모 특징을 빼면 PR AUC 가 내려간다');
must(L_NAP.conditions.redteam_base.sup_hgb.ablated.ap < L_NAP.conditions.redteam_base.sup_hgb.full.ap - 0.1, 'B26: 가장 가까운 시나리오를 빼면 심야 보호자 대리 사용 PR AUC 가 크게 떨어진다(누수)');

// 테스트넷 기록 (testnet_evidence.js)
const SUM = EV.summary;
const ON_TESTNET = SUM.network === 'amoy';
const DEPLOY_DATE = kstIso(SUM.first_timestamp).slice(0, 10); // 2026-10-01
const DEPLOY_MD = `${parseInt(DEPLOY_DATE.slice(5, 7), 10)}월 ${parseInt(DEPLOY_DATE.slice(8, 10), 10)}일`;
const EV_FIRST = kstIso(SUM.first_timestamp).slice(11, 19);
const EV_LAST = kstIso(SUM.last_timestamp).slice(11, 19);
const FIRST_GRANT = EV.rows.findIndex((r) => r.counts && r.counts.Granted);
const SETUP_ROWS = EV.rows.slice(0, FIRST_GRANT);
const SEOGU_SHOPS = SETUP_ROWS.reduce((a, r) => a + ((r.counts || {}).MerchantUpdated || 0), 0); // 259
const SEOGU_REG_GAS = SETUP_ROWS.filter((r) => (r.counts || {}).MerchantUpdated).reduce((a, r) => a + r.gas_used, 0);
const SEOGU_REG_TX = SETUP_ROWS.filter((r) => (r.counts || {}).MerchantUpdated).length;
const SETUP_GAS = SETUP_ROWS.reduce((a, r) => a + r.gas_used, 0);
function evRow(kind) { const r = EV.rows.find((t) => t.kind === kind); if (!r) throw new Error(`testnet_evidence 에 ${kind} 가 없습니다`); return r; }
const PAY_ROW = evRow('결제');
const PAY_GAS = PAY_ROW.gas_used;
const GRANT_GAS = evRow('지원금 지급').gas_used;
const REVOKE_GAS = evRow('증명 폐기').gas_used;
const REBIND_GAS = evRow('재발급 증명에 잔액 연결').gas_used;
const SUSPEND_GAS = evRow('가맹점 이용 정지').gas_used;
const PAY_TIME = kstIso(PAY_ROW.timestamp).slice(11, 19); // 12:51:16
const PAY_NO = EV.rows.indexOf(PAY_ROW) + 1; // 8번
const GAS_PER_SHOP = SEOGU_REG_GAS / SEOGU_SHOPS;
const DAEGU_REG_GAS = GAS_PER_SHOP * parseInt(DAEGU_SHOPS.replace(/,/g, ''), 10);
must(SEOGU_SHOPS === parseInt(grab(/서구 가맹점 (\d+)곳/, PROP, '제안요약서 서구 가맹점')[1], 10), '서구 가맹점 수가 제안요약서와 같다');
const sha256File = (p) => require('crypto').createHash('sha256').update(fs.readFileSync(p)).digest('hex');

// 시험망 보강 회차 (docs/deck/testnet_reinforce.json — scripts/amoy_reinforce.py, 같은 배포에 2026-10-09 거래 9건)
// 서구청 관리 계정 분리(대구시 역할이 교체) → 새 계정의 폐기 → 폐기된 증명·정지된 가게 결제를 장부가 거절(status 0) → 정상 결제 → 정산.
// 실제 Amoy 실행이 끝났고(status complete) 모든 단계가 예상대로일 때만 RF.ok — 아니면 '보강 스크립트 준비(실행 전)'로만 적는다
const RF = (() => {
  const p = path.join(ROOT, 'docs', 'deck', 'testnet_reinforce.json');
  if (!fs.existsSync(p)) return { ok: false, why: '기록 파일 없음' };
  const j = JSON.parse(fs.readFileSync(p, 'utf8'));
  const st = (k) => (j.steps || []).find((x) => x.key === k);
  const need = ['set_controller', 'revoke_a', 'pay_revoked', 'pay_suspended', 'pay_ok', 'settle'];
  if (!(j.status === 'complete' && j.network === 'amoy' && need.every(st) && j.steps.every((x) => x.outcome === 'as_expected'))) return { ok: false, why: `status ${j.status}` };
  const rev = st('pay_revoked'), sus = st('pay_suspended'), setc = st('set_controller'), rvk = st('revoke_a'), pay = st('pay_ok'), stl = st('settle');
  const chk = (j.checks || []).find((c) => c.key === 'operator_cannot_revoke');
  const ts = j.steps.map((x) => x.timestamp);
  return {
    ok: true, j, rev, sus, setc, rvk, pay, stl, chk,
    date: kstIso(Math.min(...ts)).slice(0, 10), t0: kstIso(Math.min(...ts)).slice(11, 19), t1: kstIso(Math.max(...ts)).slice(11, 19),
    gap: Math.round((Math.max(...ts) - Math.min(...ts)) / (j.steps.length - 1)), // 거래 사이 간격(초) — 스크립트가 보내고 영수증을 기다린 주기(블록 시간이 아님)
    span: Math.max(...ts) - Math.min(...ts), // 첫 거래 ~ 끝 거래(초)
    blockSec: (Math.max(...ts) - Math.min(...ts)) / (j.totals.last_block - j.totals.first_block), // Amoy 블록 간격 실측(초/블록)
    n: j.totals.tx_count, nOk: j.totals.succeeded, nRev: j.totals.reverted, gas: j.totals.gas_used, fee: parseFloat(j.totals.fee_pol),
    blocks: `${j.totals.first_block}~${j.totals.last_block}`,
    ctlBefore: j.accounts.operator.address, ctlAfter: j.accounts.issuer_controller.address,
  };
})();
if (RF.ok) {
  const evr = EV.reinforce && EV.reinforce.summary;
  must(evr && evr.tx_count === RF.n && evr.total_gas === RF.gas && evr.reverted === RF.nRev && evr.issuer_controller_after === RF.ctlAfter, '보강 기록이 testnet_evidence.js 의 reinforce 와 같다');
  must(RF.j.registry === SUM.registry && RF.j.voucher === SUM.voucher && RF.j.base_evidence.tx_count === SUM.tx_count, '보강은 같은 배포(재배포 없음) · 기본 기록 15건은 그대로');
  must(RF.rev.status === 0 && RF.rev.revert.error === 'CredentialRevoked' && RF.sus.status === 0 && RF.sus.revert.error === 'MerchantNotAllowed', "보강: 장부 거절 2건 — CredentialRevoked · MerchantNotAllowed(status 0)");
  must(RF.rvk.from === RF.ctlAfter && RF.ctlAfter !== RF.ctlBefore && RF.chk && RF.chk.result === 'NotIssuerController', '보강: 폐기는 새 서구청 계정이 보냈고, 운영 계정의 폐기는 NotIssuerController');
  must(RF.stl.status === 1 && RF.pay.status === 1 && RF.nRev === 2 && RF.nOk === RF.n - 2, '보강: 정상 결제·정산 성공 · 거절 2건');
  must((RF.j.limits || []).some((l) => /대구시\(governor\)와 iM뱅크 집행\(operator\)은 여전히 같은 계정/.test(l)), "보강 기록의 한계: '대구시·은행은 아직 한 계정'");
}
const RF_MD = RF.ok ? `${parseInt(RF.date.slice(5, 7), 10)}월 ${parseInt(RF.date.slice(8, 10), 10)}일` : '';
const RF_MMDD = RF.ok ? RF.date.slice(5) : '';
// 화면에 적는 한 줄 — 실행 전이면 '보강 스크립트 준비(실행 전)'
const RF_LINE = RF.ok ? `서구청 계정 분리 · 장부 거절 기록 ${RF.nRev}건 · 정산 1건` : '보강 스크립트 준비(실행 전)';
const RF_STILL = '대구시·은행은 아직 한 계정';
// 운영 지갑 잔액(B11 · Q39) — 보강 회차 끝의 체인 잔액(testnet_reinforce.json final_state)에서 읽는다. 기록이 없으면 report ch5 의 값
const OPERATOR_POL = RF.ok && RF.j.final_state && RF.j.final_state.operator_balance_pol != null
  ? `약 ${parseFloat(RF.j.final_state.operator_balance_pol).toFixed(2)} POL(${RF.date} 보강 뒤)` : '약 0.66 POL(2026-10-05)';

// 은행 단독 권한 구멍 — 고칠 설계(확정)와 '실패해야 하는' 시험(xfail) 2개 (docs/presentation/design_bank_hole.json · tests/test_contracts.py)
const BH = JSON.parse(read('docs/presentation/design_bank_hole.json'));
const CONTRACTS_TEST_PY = read('tests/test_contracts.py');
const BH_XFAIL = (CONTRACTS_TEST_PY.match(/^@BANK_ONLY_HOLE$/gm) || []).length; // 2
must(BH.meta.tests.length === BH_XFAIL && BH_XFAIL === 2 && /xfail\(\s*strict=True/.test(CONTRACTS_TEST_PY)
  && BH.meta.tests.every((t) => CONTRACTS_TEST_PY.includes(`def ${t.id.split('::')[1]}(`)), '은행 단독 구멍: 설계 파일의 시험 2개가 tests/test_contracts.py 에 strict xfail 로 있다');
must(BH.changes.map((c) => c.id).join() === 'C1,C2,C3' && BH.gas.testnet_projection.pay.delta_high === 0, '고칠 설계 C1~C3 · 결제 가스는 그대로');
const BH_G = BH.gas.testnet_projection.grant, BH_R = BH.gas.testnet_projection.rebind_new_wallet;
const BH_GRANT_PCT = `${BH_G.pct_low.toFixed(1)}~${BH_G.pct_high.toFixed(1)}%`; // 4.1~4.7%
const BH_REBIND_PCT = `${BH_R.pct_low.toFixed(1)}~${BH_R.pct_high.toFixed(1)}%`; // 5.5~6.7%
const BH_GRANT_SPOKEN = `약 ${Math.floor(BH_G.pct_low)}~${Math.ceil(BH_G.pct_high)}%`; // 약 4~5%
const BH_REBIND_SPOKEN = `약 ${Math.round((BH_R.pct_low + BH_R.pct_high) / 2)}%`; // 약 6% — 재연결(새 지갑) 5.5~6.7%의 가운데
const BH_GAS_SPAN = `+${Math.floor(Math.min(BH_G.pct_low, BH_R.pct_low))}~${Math.ceil(Math.max(BH_G.pct_high, BH_R.pct_high))}%`; // +4~7% — 지급·재연결을 합친 범위(9번 ② 고칠 방법 한 줄)
// B5 — 지어낸 가명 번호 시험(scenario B)의 발행 금액은 tests/test_contracts.py 의 값(가짜 번호 수 × 1건 금액)에서 읽고 design_bank_hole.json 의 기록과 맞춘다
const BH_B = (() => {
  const m = grab(/holders = \[bank_wallet\] \+ \[Account\.create\(\) for _ in range\((\d+)\)\][\s\S]*?v\.grant\(h\.address, ([\d_]+),/, CONTRACTS_TEST_PY, '지어낸 가명 번호 시험의 발행 수·금액');
  const n = 1 + parseInt(m[1], 10), per = parseInt(m[2].replace(/_/g, ''), 10);
  must(BH.meta.tests[1].scenario === 'B' && BH.meta.tests[1].today.includes(`${n}개로 ${fmt(n * per)}원`), 'B5: 지어낸 가명 번호 수 × 1건 금액이 design_bank_hole.json 기록과 같다');
  return { n, per, total: n * per };
})();

// IF 조건을 뺀 비교 (docs/ai/ablation_if.json — scripts/eval_if_ablation.py). 탐지기는 바꾸지 않았고 '규칙만' 판은 비교용
const ABL = JSON.parse(read('docs/ai/ablation_if.json'));
const ABL_S = ABL.headline.synthetic, ABL_R = ABL.headline.redteam_r1;
const ABL_C10 = ABL.conditions.find((c) => c.id === 'camo_10');
const ABL_BRK = ABL.camo_10_suspend_breakdown;
const ABL_N = ABL_S.conditions + ABL_R.conditions; // 19
const ABL_AP10 = [ABL_C10.versions.current.auc.ap, ABL_C10.versions.rule_only.auc.ap]; // 0.77 → 0.39
const ABL_NOTE_FRAUD = ['card_cashing', 'split_payment'].reduce((a, k) => a + (ABL_BRK.levels_by_pattern[k].current['참고'] || 0), 0); // 숨김 10%에서 '참고'에 머문 부정
must(ABL.detector_changed === false && ABL.source.sha256['app/fraud.py'] === sha256File(path.join(ROOT, 'app', 'fraud.py')), 'ablation_if.json 은 지금 app/fraud.py 로 만든 것(바뀌면 scripts/eval_if_ablation.py 로 다시)');
must(ABL_S.if_condition_changed_suspend === 0 && ABL_R.if_condition_changed_suspend === 0 && ABL_S.suspend_tp.current === ABL_S.suspend_tp.rule_only
  && ABL_S.suspend_fp.current === 0 && ABL_S.suspend_fp.rule_only === 0 && ABL_S.review_queue_identical === true, 'IF 조건을 빼도 정지 권고·검토 목록이 19조건 모두 같다');
must(ABL_BRK.current_suspend_total === ST10_REC && ABL_BRK.current_suspend_by_pattern.month_end_drain[0] === ST10_REC
  && ABL_BRK.current_suspend_by_pattern.card_cashing[0] === 0 && ABL_BRK.current_suspend_by_pattern.split_payment[0] === 0, '숨김 10%의 정지 권고 28건은 모두 월말 몰아 쓰기(ablation_if.json)');
must(Math.abs(ABL_AP10[0] - lvl(AM_C10).ap) < 1e-3 && ABL_AP10[1] < ABL_AP10[0], 'ablation 지금 판 PR AUC = metrics.json, 규칙만 판이 낮다');

// 지금 제품이 움직이는 클립 (docs/presentation/media/live_clip.json — scripts/record_live_clip.py) — 7번
const CLIP_JSON = path.join(OUT_DIR, 'media', 'live_clip.json');
const CLIP = fs.existsSync(CLIP_JSON) ? JSON.parse(fs.readFileSync(CLIP_JSON, 'utf8')) : null;
const CLIP_MP4 = CLIP ? path.join(OUT_DIR, 'media', CLIP.video.file) : null;
const CLIP_POSTER = CLIP ? path.join(OUT_DIR, 'media', CLIP.poster.file) : null;
if (CLIP) {
  must(fs.existsSync(CLIP_MP4) && sha256File(CLIP_MP4) === CLIP.video.sha256 && sha256File(CLIP_POSTER) === CLIP.poster.sha256, '클립 파일·포스터가 live_clip.json 의 sha256 과 같다');
  must(CLIP.server.chain_mode === 'local' && CLIP.contract_rejection.api_error === 'CredentialRevoked' && CLIP.video.audio_streams === 0 && CLIP.video.under_max_bytes, '클립: 로컬 장부 · 폐기 뒤 결제를 장부가 거절 · 무음 · 3MB 이하');
}
const CLIP_SEC = CLIP ? CLIP.video.duration_s : 0;
const CLIP_LEN = CLIP ? `${CLIP_SEC.toFixed(1)}초` : '';
const CLIP_PAY_MS = CLIP ? CLIP.local_timings_ms.pay_approve_ms : null; // 누름 → 결제 승인(이 컴퓨터 · 로컬 장부)
const CLIP_RESIDENT = CLIP ? grab(/^RESIDENT_NAME = "([^"]+)"/m, read('scripts/record_live_clip.py'), '클립의 데모 주민')[1] : ''; // 박서연 — 7번 캡션 '데모 주민 박서연'

// 시연 영상 정정판 (docs/presentation/video_fixes.json — scripts/fix_demo_video.py)
const VFIX = fs.existsSync(path.join(OUT_DIR, 'video_fixes.json')) ? JSON.parse(read('docs/presentation/video_fixes.json')) : null;
if (VIDEO_IS_FIXED) {
  must(VFIX && sha256File(VIDEO_PATH) === VFIX.output.sha256 && VFIX.output.frames === VFIX.source.frames && VFIX.leak_check.frames_with_original_text === 0
    && sha256File(POSTER_PATH) === VFIX.poster.sha256, '정정판 영상·포스터가 video_fixes.json 과 같고, 원래 문구가 남은 프레임 0');
}
const VFIX_PLACES = VFIX ? VFIX.places.length : 0; // 8곳(위쪽 단계 막대 부제 2곳 포함)

// ---------------------------------------------------------------- 사업화 수치 (docs/business/사업화_수치.json)
// kind: source(출처 있는 공개 수치) · computed(출처 수치에서 계산한 시나리오 — 식·입력 id) · assumption(가정).
// 슬라이드는 display(반올림 문자열)와 items 를 읽고, 아래에서 둘이 서로 맞는지, 저장소 실측과 같은지 검사한다.
const BIZ = JSON.parse(read('docs/business/사업화_수치.json'));
const BD = BIZ.display;
function biz(id) { const it = BIZ.items[id]; if (!it) throw new Error(`사업화_수치.json 에 ${id} 가 없습니다`); return it; }
function bizv(id) { const v = biz(id).value; if (typeof v !== 'number') throw new Error(`사업화_수치.json ${id} 는 숫자가 아닙니다: ${v}`); return v; }
function bizs(id) { return String(biz(id).value); }
const near = (a, b, tol) => Math.abs(a - b) <= tol;
const D1 = (v) => v.toFixed(1);
const eok = (v, d) => `${Number((v / 1e8).toFixed(d == null ? 1 : d)).toLocaleString('en-US')}억`; // 3,678,900,000 → 36.8억
const jo = (v) => `${Number((v / 1e12).toFixed(1))}조`;
const manw = (v) => `${fmt(Math.round(v / 1e4))}만`; // 2,167,627 → 217만
const GWEI = bizv('K-F05'); // 255.928 (base + priority)
const POL_KRW = bizv('K-F01'); // 146
const PRICE_DATE = biz('K-F01').published; // 2026-10-06
const chainKrw = (gas) => gas * GWEI * 1e-9 * POL_KRW;
const POL = (gas) => gas * GWEI * 1e-9; // B11 — B20 과 같은 단가 기준
const FEE_BASE = bizv('ASSUME-FEE-RATE-BASE'); // 0.001
const FEE_PCT = `${FEE_BASE * 100}%`; // 0.1%
const FEE_HI_PCT = `${grab(/~([\d.]+)/, bizs('C-F13'), '운영대행 수수료 상한')[1]}%`; // 1.1%
const FEE_RANGE_PCT = `${bizs('C-F13')}%`; // 0~1.1% — 하한 0%(가맹점 수수료로 회수하는 경우)까지 그대로 적는다
const CARD86 = bizv('C-F14-CARD'); // 86
const M_C14 = grab(/지류 ([\d,]+) \/ 모바일 ([\d,]+) \/ 카드형 ([\d,]+)/, bizs('C-F14'), '지역사랑상품권 10만 원당 운영수수료');
const MERCHANT_FEE_LO = grab(/가맹점 ([\d,]+)~([\d,]+)/, bizs('C-F15'), '가맹점 카드수수료 범위');
const DRP_BASE_CHEON = `${Math.round(bizv('C-F24-2026') / 1e11)}천억`; // 3천억
const GJ = { budget: eok(bizv('D-F28-BUDGET'), 0), kids: fmt(bizv('D-F28-KIDS')), shops: fmt(bizv('D-F28-SHOPS')) }; // 광주 참조 — 대구 수치 아님
const SOM2 = eok(bizv('GJ-FEE-0_1') + bizv('DRP-FEE-0_1')); // 3.2억
const DONGBAEK_BID = grab(/낙찰 ([\d.]+억)/, biz('C-F18').label, '동백전 낙찰가')[1];
// 저장소 실측·설정과 같은가
must(bizv('REPO-GAS-PAY') === PAY_GAS && bizv('REPO-GAS-GRANT') === GRANT_GAS && bizv('REPO-GAS-REVOKE') === REVOKE_GAS && bizv('REPO-GAS-REBIND') === REBIND_GAS, '사업화_수치.json 의 가스 실측이 testnet_evidence 와 같다');
must(bizv('REPO-GAS-SEOGU-REG') === SEOGU_REG_GAS && bizv('REPO-SEOGU-SHOPS') === SEOGU_SHOPS, '사업화_수치.json 의 서구 등록 가스·가맹점 수가 testnet_evidence 와 같다');
must(bizv('REPO-DEMO-MONTHLY') === MONTHLY && bizv('REPO-DEMO-PER-PAY') === PER_PAY && bizv('D-F18') === parseInt(DAEGU_SHOPS.replace(/,/g, ''), 10), '사업화_수치.json 의 시연 설정·가맹점 수가 앱·제안요약서와 같다');
// 계산값이 식대로인가 (가스 × 단가 × 시세, 운영료율, 합계)
[['REPO-GAS-PAY', 'CHAIN-PAY-KRW'], ['REPO-GAS-GRANT', 'CHAIN-GRANT-KRW'], ['REPO-GAS-REVOKE', 'CHAIN-REVOKE-KRW'], ['REPO-GAS-REBIND', 'CHAIN-REBIND-KRW'],
  ['REPO-GAS-SEOGU-REG', 'CHAIN-SEOGU-REG-KRW'], ['REPO-GAS-DEPLOY', 'CHAIN-DEPLOY-KRW'], ['REPO-GAS-ISSUER', 'CHAIN-ISSUER-KRW']]
  .forEach(([g, k]) => must(near(chainKrw(bizv(g)), bizv(k), 0.02), `${k} = ${g} × ${GWEI} gwei × ${POL_KRW}원`));
must(near(bizv('CHAIN-SETUP-ONE-PROGRAM'), bizv('CHAIN-DEPLOY-KRW') + bizv('CHAIN-ISSUER-KRW') + bizv('CHAIN-SEOGU-REG-KRW'), 0.05), '사업 1개 신규 설정 = 배포 + 발급기관 + 가맹점 등록');
must(near(bizv('CHAIN-PER-SHOP-KRW'), bizv('CHAIN-SEOGU-REG-KRW') / SEOGU_SHOPS, 0.01), '가맹점 1곳 = 259곳 등록 ÷ 259');
must(near(bizv('SEOGU-MEALS-HI'), bizv('D-F23') / bizv('D-F14'), 1) && near(bizv('SEOGU-KIDS'), bizv('D-F23') / (MONTHLY * 12), 1), '서구 결제 건수·아동 수 시나리오');
must(near(bizv('SEOGU-CHAIN-TOTAL'), bizv('SEOGU-MEALS-HI') * bizv('CHAIN-PAY-KRW') + bizv('SEOGU-GRANTS') * bizv('CHAIN-GRANT-KRW') + bizv('CHAIN-SEOGU-REG-KRW'), 5), '서구 연 체인 비용 = 결제 + 지급 + 등록');
must(near(bizv('CHAIN-PER-100K-KRW'), bizv('SEOGU-CHAIN-TOTAL') / bizv('D-F23') * 1e5, 0.1) && near(bizv('SEOGU-CHAIN-PCT'), bizv('SEOGU-CHAIN-TOTAL') / bizv('D-F23') * 100, 0.001), '10만 원당 체인 비용 = 서구 연 체인비 ÷ 예산');
must(near(bizv('SEOGU-FEE-0_1'), bizv('D-F23') * FEE_BASE, 1) && near(bizv('DRP-FEE-0_1'), bizv('C-F24-2026') * FEE_BASE, 1) && near(bizv('TAM-MEAL-0_1'), bizv('D-F06-CHARGE') * FEE_BASE, 1)
  && near(bizv('TAM-LOCAL-0_1'), bizv('C-F12') * FEE_BASE, 1) && near(bizv('GJ-FEE-0_1'), bizv('D-F28-BUDGET') * FEE_BASE, 1) && near(bizv('TAM-MEAL-1_1'), bizv('D-F06-CHARGE') * 0.011, 1), '운영료 0.1%·1.1% 계산');
must(near(bizv('PAY-CARD-FEE-AVG'), bizv('NAT-AVG-PAY') * bizv('C-F01') / 100, 0.1), '가맹점 체크카드 수수료 = 평균 결제액 × 0.15%');
must(near(bizv('CHAIN-GWANGJU-REG-KRW'), bizv('CHAIN-PER-SHOP-KRW') * bizv('D-F28-SHOPS') + bizv('CHAIN-DEPLOY-KRW'), 20) && bizv('CHAIN-GWANGJU-REG-KRW') < 1e5, '광역시 1곳 추가 체인 고정비 10만 원 미만');
must(['D-F23', 'D-F14', 'D-F06-CHARGE', 'C-F24-2026', 'C-F12', 'C-F14-CARD', 'C-F18', 'C-F13', 'K-F05', 'K-F01', 'D-F28-BUDGET'].every((id) => biz(id).kind === 'source' && biz(id).source_url), '슬라이드에 올리는 출처 수치는 모두 URL 이 있는 source');
// 화면 문자열(display)이 items 와 맞는가
must(BD.pay_krw === `${D1(bizv('CHAIN-PAY-KRW'))}원` && BD.grant_krw === `${D1(bizv('CHAIN-GRANT-KRW'))}원` && BD.revoke_krw === `${D1(bizv('CHAIN-REVOKE-KRW'))}원`, 'display 건당 체인 비용');
must(BD.pay_krw_spoken === `약 ${Math.round(bizv('CHAIN-PAY-KRW'))}원` && BD.per_100k === `약 ${Math.round(bizv('CHAIN-PER-100K-KRW'))}원`, 'display 말로 하는 건당·10만 원당');
must(BD.seogu_year_chain === `약 ${manw(bizv('SEOGU-CHAIN-TOTAL'))} 원` && BD.seogu_chain_pct === `${bizv('SEOGU-CHAIN-PCT').toFixed(2)}%` && BD.seogu_budget === `${eok(bizv('D-F23'))} 원`, 'display 서구 1년');
must(BD.seogu_fee_0_1 === `연 ${manw(bizv('SEOGU-FEE-0_1'))} 원` && BD.seogu_fee_1_1 === `연 ${manw(bizv('SEOGU-FEE-1_1'))} 원`, 'display 서구 운영료');
must(BD.setup_one_program === `${Math.round(bizv('CHAIN-SETUP-ONE-PROGRAM'))}원` && BD.per_shop === `${bizv('CHAIN-PER-SHOP-KRW').toFixed(2)}원` && BD.city_add === '10만 원 미만', 'display 복제 고정비');
must(BD.drp_fee_0_1 === `연 ${eok(bizv('DRP-FEE-0_1'), 0)} 원` && BD.drp_base === `${eok(bizv('C-F24-2026'), 0)} 원`, 'display 대구로페이');
must(BD.tam_meal === `${(bizv('TAM-MEAL-0_1') / 1e8).toFixed(1)}~${eok(bizv('TAM-MEAL-1_1'))} 원` && BD.tam_local_0_1 === `${eok(bizv('TAM-LOCAL-0_1'), 0)} 원`, 'display 시장');
must(BD.pay_range === `${D1(bizv('CHAIN-PAY-LOW'))}~${D1(bizv('CHAIN-PAY-SEP'))}원` && BD.seogu_chain_range === `${manw(bizv('SEOGU-CHAIN-GAS-LOW'))}~${manw(bizv('SEOGU-CHAIN-GAS-SEP'))} 원`, 'display 가스 변동 범위');
must(BD.price_basis.includes(PRICE_DATE) && BD.price_basis.includes(`${D1(GWEI)} gwei`) && BD.price_basis.includes(`POL ${POL_KRW}원`), 'display 단가 기준');
const PER_100K = `${Math.round(bizv('CHAIN-PER-100K-KRW'))}원`; // 59원
// 정부 집계(국무조정실·보건복지부 2026-06-24, D-F05~D-F08) — 3번 띠 · 5번 비교 · 10번 경로. 값은 사업화_수치.json 에서 읽고 서로 맞는지 검사한다
const GOV = (() => {
  const f8 = biz('D-F08'), f6 = biz('D-F06'), f7 = biz('D-F07'), f5 = biz('D-F05');
  const m8 = grab(/(\d+)억원\(([\d.]+)%\) \/ (\d+)명 약 ([\d.]+)억원/, bizs('D-F08'), 'D-F08 심야·허위 결제');
  const m6 = grab(/([\d,.]+) \/ ([\d,.]+) \/ ([\d,.]+)/, bizs('D-F06'), 'D-F06 충전·집행·미집행');
  const m7 = grab(/부적정 업종 사용 \(B\) ([\d,]+) ([\d,]+) ([\d,]+)/, f7.quote || '', 'D-F07 부적정 업종 결제 금액');
  const govs = grab(/(\d+)개/, bizs('D-F05'), 'D-F05 지자체 수')[1];
  const charge = parseFloat(m6[1].replace(/,/g, '')), unspent = parseFloat(m6[3].replace(/,/g, ''));
  const improperEok = parseInt(m7[3].replace(/,/g, ''), 10) / 1e5; // 천원 → 억 원
  must(near(unspent / charge * 100, 7.8, 0.05), '미집행 소멸 7.8% = 171.3 ÷ 2,207.4');
  must(near(improperEok / (bizv('D-F07-AMOUNT') / 1e8) * 100, bizv('D-F07-IMPROPER'), 0.05), '부적정 업종 0.6% = 12.5억 ÷ 2,096억');
  must(/가상의 이름/.test((f8.note || '') + (f8.quote || '')), "D-F08 에 '가상의 이름으로 카드 발급' 인용이 있다");
  must([f5, f6, f7, f8].every((x) => x.kind === 'source' && x.source_url && String(x.published).startsWith('2026-06')), '정부 집계 네 항목은 2026-06 출처');
  return { night: m8[1], nightPct: m8[2], fakeN: m8[3], fakeEok: m8[4], unspentEok: Math.round(unspent), unspentPct: (unspent / charge * 100).toFixed(1),
    improperEok: improperEok.toFixed(1), improperPct: bizv('D-F07-IMPROPER'), govs, ym: String(f8.published).slice(0, 7), date: f8.published };
})();
const CARD_FEE_PCT = `${bizv('C-F01')}%`; // 체크카드 영세 0.15%
const MERCHANT_FEE_SAVED = manw(bizv('SEOGU-MERCHANT-FEE-SAVED')); // 552만 — 가맹점이 내던 수수료(지자체 절감 아님)
must(near(bizv('SEOGU-MERCHANT-FEE-SAVED'), bizv('D-F23') * bizv('C-F01') / 100, 1), '가맹점 수수료 절감(목표) = 서구 예산 × 0.15%');
const CITY_ADD_MANW = `${(bizv('CHAIN-GWANGJU-REG-KRW') / 1e4).toFixed(1)}만 원`; // 9.5만 원
const CITY_ADD_SHOPS = fmt(bizv('D-F28-SHOPS')); // 48,000
must(bizv('CHAIN-SETUP-ONE-PROGRAM') < 1000, '사업 하나 더 얹는 장부 비용이 천 원 미만');
const IM_PRIOR = grab(/개편 (\d{4}-\d{2})-\d{2}/, bizs('C-F10'), 'iM뱅크 급식카드 운영 종료 시점')[1]; // 2022-11
const IM_PAY_YEARS = grab(/(\d{4})~(\d{4})-\d{2}/, bizs('C-F23-OPR'), '대구행복페이 운영대행 기간'); // 2022~2024
const PREPAID_PRIVATE_PCT = `${bizv('C-F21')}%`; // 37.3%
must(/iM샵|iM뱅크/.test(biz('K-F16').quote || ''), 'K-F16 — 대구로페이 전환 창구가 iM뱅크');
// 사업 구조 보강 (docs/presentation/data/business_extra.json — WebFetch 로 원문을 확인한 것만, 확인 날짜)
// 수익 구조(가설): 대구로페이 발급·충전 은행(iM뱅크) 등과 컨소시엄을 꾸려 기술 공급 — 참여·배분 모두 합의 전(컨소시엄은 아직 없음 · 운영대행 계약 형태 미확인)
// 인건비: 3인 × 2025년 적용 SW기술자 평균임금(응용SW개발자) × 12 — 가정치 · 경쟁·대체재: 조폐공사 '착' · 카드사 급식카드 · 정부 개선안
const BX = JSON.parse(read('docs/presentation/data/business_extra.json'));
const BX_L = BX.labor;
const LABOR_YEAR = `${(BX_L.team_year_krw / 1e8).toFixed(1)}억`; // 2.5억
must(BX_L.monthly_krw * BX_L.assumption.team * BX_L.assumption.months === BX_L.team_year_krw && BX_L.display === `연 약 ${LABOR_YEAR} 원` && BX_L.assumption.team === 3,
  'business_extra.json 인건비 = 월평균임금 × 3인 × 12');
must([BX_L.source, BX_L.corroboration, ...BX.revenue_structure.evidence, ...BX.alternatives.flatMap((a) => a.sources)].every((x) => /^https:\/\//.test(x.url) && x.checked === BX.checked),
  'business_extra.json 의 출처는 모두 https URL 과 확인 날짜가 있다');
must(BX.alternatives.map((a) => a.id).join() === 'chak,card_meal,gov_plan', "경쟁·대체재 세 줄 — 조폐공사 '착' · 카드사 급식카드 · 정부 개선안");
must(BX_L.team_year_krw < bizv('DRP-FEE-0_1') * 1.0 && BX_L.team_year_krw > bizv('SEOGU-FEE-0_1') * 10, '3인 인건비는 서구 급식 운영료의 열 배 넘고, 대구로페이 한 지갑 운영료보다 조금 작다(그 대부분 — 대구 한 지갑만으론 어려움)');
const BX_REV = BX.revenue_structure.line; // (가설) 대구로페이 발급·충전 은행(iM뱅크) 등과 컨소시엄을 꾸려 기술 공급 — 참여·배분 모두 합의 전
// 손익분기 몫 — 3인 인건비 ÷ 대구로페이 한 지갑 운영료(0.1%). 서버·고객센터 등 다른 운영비를 빼기 전이라 실제로 필요한 몫은 더 크다
const BE_SHARE = BX_L.team_year_krw / bizv('DRP-FEE-0_1'); // 0.833
const BE_PCT = `${Math.floor(BE_SHARE * 100)}%`; // 83%
must(BE_SHARE > 0.8 && BE_SHARE < 1 && BX_L.versus.includes(`${BE_PCT} 이상`) && /복제/.test(BX_L.versus), `business_extra.json labor.versus 가 손익분기 몫(${BE_PCT} 이상 · 복제가 전제)과 같다`);
must(/^\(가설\)/.test(BX_REV) && /참여·배분 모두 합의 전/.test(BX_REV) && !/운영 은행/.test(BX_REV), "수익 구조 한 줄은 '(가설)'로 시작하고 참여·배분 모두 합의 전 — '운영 은행'이라 단정하지 않음");
// 보조 B21 시장 표에서 뺀 '비고' 열(12pt 로 키우며 노트로 옮김)
const B21_DROPPED = () => `시장 표에서 뺀 비고: 전국 급식카드 — 예산 전체 ${eok(bizv('D-F04'), 0)}은 단체급식 포함이라 상한만, 전부 온체인이면 체인비 ${eok(bizv('NAT-CHAIN-TOTAL'), 2)} · 지역사랑상품권 — 2024 지자체 운영비 ${eok(bizv('C-F14-OPEX'))}이 대체 대상(분모 18.2조 — 자료 기준 다름) · 광역시 1곳 — ${GJ.kids}명, 체인비 ${manw(bizv('GJ-CHAIN-TOTAL'))} 원, 지자체당 평균 충전액 ${eok(bizv('TAM-MEAL-PER-GOV'))} → ${FEE_PCT}면 ${manw(bizv('TAM-MEAL-PER-GOV') * FEE_BASE)} 원 · 대구로페이 — 체인비 상한 ${eok(bizv('DRP-CHAIN-TOTAL-UPPER'), 2)}, 공개 체인 +${eok(bizv('DRP-NET-0_1-PUBLIC'), 2)} / 대구체인(수수료 0) +${eok(bizv('DRP-NET-0_1-DAEGUCHAIN'))} — 시 예산 의존.`;
const BIZ_NOT_COUNTED = '운영 서버·정산 송금 미산정 · 인건비는 가정치'; // 운영 서버 = 실서비스 지갑·검증 서버(규모·이중화·보안 운영) — 공개 시연 서버 1대 비용은 B20 에 따로(demo_server.json). 인건비 = 3인 가정치(business_extra.json)
const BIZ_CAVEAT = `${BIZ_NOT_COUNTED} · 은행·대구시와 합의 전 · 선불·가상자산·개인정보 규제는 법률 검토 전 · 가게 0원은 원화 정산 설계 전 목표`;
const BIZ_ASSUMED = (ed) => `출처 수치에 가정을 얹어 계산한 시나리오(${PRICE_DATE} 단가 스냅샷) · 1회 ${fmt(PER_PAY)}원·월 ${fmt(MONTHLY)}원은 시연 설정(지급 횟수 추정에만 사용, 2026 대구 단가 ${fmt(bizv('D-F14'))}원) · 식과 출처는 보조 B20·B21(${ed.N + 20}·${ed.N + 21}번), 규제는 B22(${ed.N + 22}번)`;

// 저장소 파일에 없는 값 — 출처를 적어 둔다
const TESTS = 489; // .venv/bin/python -m pytest --collect-only -q (2026-10-16, claude/deploy-render — 446 + 시험망 보강 12 · 은행 단독 구멍 xfail 2 · IF 비교 5 · 제품 클립 9 · 영상 정정판 6 + 자율 개선 1라운드 8(가구 번호 자격 폐기 1 · 매칭 입력 한도 2 · 발급기관 조회 실패 로그 1 · 공개 시연 재발급 이전 증명 없음 1 · 프로그램 안내 1 · 단말 기본 PIN 표시 1 · 동의 두 번 누름 e2e 1) + 2라운드 1(단말 잠금 뒤에도 10분 창 유지). 외부 데이터 1개는 EXTDATA_DIR 가 있을 때만, 교차 검증 3개는 requirements-dev 가 있을 때만 실행)
const TESTS_E2E = 22; // pytest --collect-only -q tests/e2e — 실제 브라우저(Playwright) 시험: 지갑 코어 자체 점검 18(test_wallet_core — Chromium 11 · WebKit 7) + 세 화면 /app·/admin·/pos 한 바퀴 1 + 동의 두 번 누름 회귀 1(test_full_flow) + /demo 녹화·특수 상태 2(test_demo_and_reset). 브라우저가 없으면 건너뜀
const TESTS_E2E_WEBKIT = 7; // pytest -rs: 그중 tests/e2e/test_wallet_core.py 의 Safari(WebKit) 확인 7개는 WebKit 이 있을 때만 — 2026-10-16 전체 실행 479 통과 · 8 건너뜀(이 7개 + 외부 데이터 1개) · 2 xfail(은행 단독 구멍)
const TESTS_E2E_RUN = TESTS_E2E - TESTS_E2E_WEBKIT; // 15 — Chromium 으로 실제로 돈 것(지갑 코어 11 · 세 화면 한 바퀴 1 · 동의 두 번 누름 1 · /demo 2) — '세 화면 15개'라고 하지 않는다
const CONTRACT_TESTS = 30; // pytest --collect-only -q tests/test_contracts.py (은행 단독 구멍 xfail 2 포함)
const TESTS_XFAIL = BH_XFAIL; // 2 — '실패해야 하는' 시험(strict xfail). 계약을 고치면 통과로 바뀌어 표시를 지운다
const TESTS_PASSED_LOCAL = TESTS - TESTS_E2E_WEBKIT - 1 - TESTS_XFAIL; // 479 — 2026-10-16 전체 로컬 실행의 통과 수(모은 489 − WebKit 7 · 외부 데이터 1 건너뜀 − xfail 2). R2 의 '로컬에서 통과한 자동 시험'
must((CONTRACTS_TEST_PY.match(/^def test_/gm) || []).length === CONTRACT_TESTS, 'tests/test_contracts.py 시험 수 = CONTRACT_TESTS');
const VIDEO_RUN = { // 시연 영상 회차 — 영상 프레임 기준(저장소 파일에 없음)
  time: '13:34~13:37 KST', blocks: '49006853~49006975', rebind: 49006853, pay: 49006877, payGas: 124908,
  revoke: 49006905, mockReg: '49006951·49006953', suspend: 49006975,
};
// 영상 ③ 잔액의 내력 (docs/deck/rebind_trace.json — scripts/trace_rebind_chain.py 가 체인에서 직접 읽음 · 거래 없음)
// 영상 ③의 재연결은 이전 증명을 폐기하지 않은 채 옮겼고(시나리오 C — C2 가 막을 경우), 그 잔액은 구청이 폐기한 증명의 지급분을
// 11번에서 은행 혼자 새 증명에 다시 이은 것이다(시나리오 A — C1 이 막을 경우). '정상 재발급(이전 증명을 먼저 폐기)'이라고 쓰지 않는다
const RT = (() => {
  const j = JSON.parse(read('docs/deck/rebind_trace.json'));
  must(j.registry === SUM.registry && j.voucher === SUM.voucher && j.chains.length === 1, 'rebind_trace: 같은 배포 · 재연결된 가명 번호 하나');
  const c = j.chains[0];
  const no = (h) => EV.rows.findIndex((r) => r.hash === h) + 1; // 대표 기록 표 번호(없으면 0)
  const [a, b, v] = c.rebinds;
  const rev0 = c.revocations.find((x) => x.status_index === c.grant.status_index);
  const revV = c.revocations.find((x) => x.status_index === v.new_status_index);
  must(c.rebinds.length === 3 && v.block === VIDEO_RUN.rebind && no(c.grant.hash) > 0 && no(a.hash) > 0 && no(b.hash) > 0 && no(v.hash) === 0,
    `rebind_trace: 지급·재연결 둘은 대표 기록 표에, 마지막 재연결은 영상 회차(블록 ${VIDEO_RUN.rebind})`);
  must(rev0 && no(rev0.hash) > 0 && a.prev_revoked_before && a.prev_revoked_by === rev0.hash && !b.prev_revoked_before && !v.prev_revoked_before
    && c.scenario_A_revoked_then_rebound.join() === a.hash && c.scenario_C_rebound_without_prior_revoke.join() === [b.hash, v.hash].join(),
    'rebind_trace: 11번은 구청이 폐기한 증명의 잔액(A), 15번·영상 ③은 이전 증명이 살아 있는 채(C)');
  must(a.balance === b.balance && b.balance === v.balance && c.now.is_revoked[String(v.prev_status_index)] === false && revV && revV.block === VIDEO_RUN.revoke,
    'rebind_trace: 같은 잔액이 세 번 옮겨졌고, 영상 ③ 앞의 증명은 지금도 폐기되지 않았으며, 영상 ⑤가 새 증명을 폐기했다');
  const nA = no(a.hash), nB = no(b.hash), nG = no(c.grant.hash), nR = no(rev0.hash);
  const memo = () => `체인 기록(docs/deck/rebind_trace.json — scripts/trace_rebind_chain.py 로 직접 읽음): 영상 ③(블록 ${v.block})은 가명 번호 ${c.nullifier.slice(0, 10)}…의 잔액 ${fmt(v.balance)}원을 증명 #${v.prev_status_index} → #${v.new_status_index} 로 옮긴 재연결이다. 그 앞에서 이전 증명(#${v.prev_status_index})은 폐기되지 않았고 지금도 유효하다(시나리오 C — C2 가 막을 경우). 녹화 때 코드(커밋 e80e1a7 의 app/world.py issue)는 이전 증명을 서버 메모리로만 기억해, 서버를 다시 켠 뒤의 재발급에서는 이전 증명을 폐기하지 못했다. 그 ${fmt(v.balance)}원은 증명 #${c.grant.status_index}의 지급분(${nG}번 ${fmt(c.grant.amount)}원 − 결제 ${fmt(c.grant.amount - a.balance)}원)이고, 구청이 ${nR}번에서 폐기한 그 증명의 잔액을 ${nA}번에서 은행 혼자 새 증명 #${a.new_status_index} 에 다시 이었다 — 시나리오 A(구청이 끝낸 자격 되살리기)가 시험망에 실제로 남은 것(C1 이 막을 경우 · 장부에는 폐기 사유가 없어 '자격 상실'이었는지는 체인으로 알 수 없다). ${nB}번도 이전 증명(#${b.prev_status_index})을 폐기하지 않은 채 옮겼다(C). 지금 코드(${REF_GRANT_FOR})는 이전 증명이 폐기됐을 때만 잇는다 — C 는 이제 앱이 막지만 A 는 폐기 사유를 몰라 앱도 통과시킨다.`;
  return { j, c, a, b, v, nA, nB, nG, nR, memo };
})();
const MIN_DEPLOY_POL = parseFloat(grab(/MIN_BALANCE_POL = ([\d.]+)/, read('scripts/deploy_amoy.py'), '배포 최소 잔액')[1]);

// ---------------------------------------------------------------- 공개 시연 서버 (render.yaml · app/services/public_demo.py) — 4·7·11번 · 보조 B18·B19·B20·B27 · Q32~Q41
// 값은 모두 파일에서 읽는다. 주소(DEMO_URL)만 팀장이 Render 에 배포한 뒤 알 수 있어 환경 변수 → docs/presentation/demo_url.txt 순서로 읽는다
const RENDER_YAML = read('render.yaml');
const PUBLIC_DEMO_PY = read('app/services/public_demo.py');
const RESIDENTS_PY = read('app/services/residents.py');
const SESSIONS_PY = read('app/services/sessions.py');
const MAIN_START_PY = read('app/__main__.py');
const CITIZEN_APP_JS = read('app/web/app/app.js');
const DEMO_APP_JS = APP_JS;
const renderEnv = (key) => grab(new RegExp(`key: ${key}\\b[^\\n]*\\n\\s*value: "?([^"\\n]+)"?`), RENDER_YAML, `render.yaml ${key}`)[1].trim();
const secs = (expr) => expr.split('*').reduce((a, t) => a * parseInt(t.trim(), 10), 1); // '60 * 60' → 3600
const PUB = {
  plan: grab(/^\s*plan:\s*(\w+)/m, RENDER_YAML, 'render.yaml plan')[1], // free
  chain: renderEnv('CHAIN_MODE'), // local
  matching: renderEnv('MATCHING_ENGINE'), // rule
  resetHour: parseInt(grab(/public_demo_reset_hour: int = (\d+)/, CONFIG_PY, '공개 시연 매일 초기화 시각')[1], 10), // 4
  endResetMin: parseInt(grab(/public_demo_end_reset_minutes: int = (\d+)/, CONFIG_PY, '사업 종료 뒤 초기화')[1], 10), // 20
  restoreMin: parseInt(grab(/public_demo_restore_minutes: int = (\d+)/, CONFIG_PY, '정지 자동 복구')[1], 10), // 15
  pendingH: secs(grab(/^PENDING_TTL = ([\d *]+)/m, PUBLIC_DEMO_PY, '대기 신청 자동 반려')[1]) / 3600, // 1
  pool: parseInt(grab(/^POOL_SIZE = (\d+)/m, RESIDENTS_PY, '데모 주민 1명당 가구 수')[1], 10), // 500
  residents: (grab(/RESIDENTS = \{([\s\S]*?)\n\}/, RESIDENTS_PY, 'RESIDENTS')[1].match(/^    "R-\d{3}": \{/gm) || []).length, // 4
  adminH: secs(grab(/^ADMIN_TTL = ([\d *]+)/m, SESSIONS_PY, '관리자 세션')[1]) / 3600, // 8
  posH: secs(grab(/^POS_TTL = ([\d *]+)/m, SESSIONS_PY, '단말 세션')[1]) / 3600, // 12
  pwMin: parseInt(grab(/^PUBLIC_PASSWORD_MIN = (\d+)/m, MAIN_START_PY, '공개 시연 비밀번호 길이')[1], 10), // 12
  pinMin: parseInt(grab(/^PUBLIC_PIN_MIN = (\d+)/m, MAIN_START_PY, '공개 시연 PIN 길이')[1], 10), // 6
};
const MATCH_MODEL = grab(/^MODEL = "([^"]+)"/m, read('app/matching.py'), 'AI 복지 매칭 모델')[1];
// 복지서비스 목록은 샘플(data/samples — 실제 API 응답이 아님) · 매칭(Claude 경로) 호출은 앱 원장(var/ — gitignore, 저장소 밖)에 남아 저장소에는 실제 호출 기록이 없다 — 4번 띠 · B12 · 9번 ③
const WELFARE_SAMPLE = JSON.parse(read('data/samples/daegu_welfare_services.sample.json'));
const WELFARE_N = WELFARE_SAMPLE.records.length; // 8
must(WELFARE_SAMPLE.source.sample === true && /샘플/.test(WELFARE_SAMPLE.source.name) && /가상의 요약/.test(WELFARE_SAMPLE.source.note) && WELFARE_N === 8, '복지서비스 목록은 샘플 8건(가상 요약 · 복지로 API 응답 형식)');
// 연구 원장(docs/ai/llm/usage_ledger.jsonl)의 '매칭 호출 0회'는 근거로 쓰지 않는다 — app/matching.py 는 처음부터 그 원장이 아니라 앱 원장(var/)에 적으므로 0 은 구조상 당연하다.
// 대신 실제로 참인 것을 확인한다: 매칭 호출의 원장은 llm_client.app_ledger_path()(var/ — .gitignore) · Claude 경로 시험은 모의 응답(FakeMessages)
must(/ledger=llm_client\.app_ledger_path\(\)/.test(read('app/matching.py')) && /^var\/$/m.test(read('.gitignore')) && /class FakeMessages/.test(read('tests/test_matching.py')),
  'B12: 매칭 호출은 앱 원장(var/ — 저장소 밖)에 적힌다 · Claude 경로는 tests/test_matching.py 의 모의 응답으로만 확인');
// 7번 아래 카드 — 실제 브라우저 시험 1개(tests/e2e/test_full_flow.py 의 test_full_flow)가 세 화면을 끝까지 누른다(신청 → … → 감사 대조).
// 같은 파일의 test_consent_double_tap_still_shows_result(동의 두 번 누름 회귀, 2026-10-15)는 ③ 화면까지만 가므로 '한 바퀴' 수에 넣지 않는다 — TESTS_E2E 주석의 '한 바퀴 1 + 회귀 1'과 맞춤
const FULL_FLOW_PY = read('tests/e2e/test_full_flow.py');
const FULL_FLOW_TESTS = (FULL_FLOW_PY.match(/^def (test_\w+)\(/gm) || []).map((l) => l.replace(/^def /, '').replace(/\($/, ''));
const N_FULL_FLOW = FULL_FLOW_TESTS.filter((n) => n === 'test_full_flow').length; // 1
must(N_FULL_FLOW === 1 && FULL_FLOW_TESTS.length === 2 && FULL_FLOW_TESTS.includes('test_consent_double_tap_still_shows_result') && ['1. 시민 A: 지갑 만들기', '2. 서구청', '3. 시민 A: 자동 받기', '4. 단말 M1', '10. 서구청: 발급 대장', '11. 시민 A: 홈의 막힘 띠', '12. iM뱅크: 부정 의심 검토', '14. iM뱅크: 정산', '16. iM뱅크: 사업 종료', '17. 감사(읽기 전용)'].every((k) => FULL_FLOW_PY.includes(`# ── ${k}`)),
  '7번 아래 카드: test_full_flow 한 개가 신청·발급·지급·결제·폐기·거절·분석·정지·정산·종료·감사 대조를 끝까지 누른다');
must(PUB.chain === 'local' && PUB.matching === 'rule' && renderEnv('PUBLIC_DEMO') === '1' && renderEnv('DEMO_API_ENABLED') === '0',
  '공개 시연 서버 = 로컬 장부 · 규칙 기반 매칭 · 공개 시연 보호 장치 켬 · /demo 닫음(render.yaml)');
must(PUB.plan === 'free' && /발표 날은[^\n]*Starter/.test(RENDER_YAML), "공개 시연 서버는 평소 무료, 발표 날만 Starter(render.yaml plan 주석)");
must(/"규칙 기반"/.test(CITIZEN_APP_JS), "시민 앱은 규칙 기반 매칭일 때 화면에 '규칙 기반'을 표시한다");
must(/모의 본인확인/.test(grab(/^NOTICE = "([^"]+)"/m, RESIDENTS_PY, '모의 본인확인 안내')[1]), '시민 앱 본인확인은 모의(데모 주민 선택)');
must(PUB.residents === 4 && /매일[^\n]*처음 상태/.test(PUBLIC_DEMO_PY), '데모 주민 4명 · 매일 처음 상태로');
const PUB_LINE = `로컬 장부 · 합성 데이터 · 본인확인 모의 · 매일 ${String(PUB.resetHour).padStart(2, '0')}시 초기화`;
const PLAN_KO = PUB.plan === 'free' ? '무료' : PUB.plan; // 화면에는 'free' 대신 '무료'
// 데모 주민 — 자격 있는 주민과 일부러 거절되는 주민(residents.py). 심사위원이 거절 사례를 고르면 '고장'처럼 보이지 않게 미리 말한다
const RESIDENT_LIST = [...grab(/RESIDENTS = \{([\s\S]*?)\n\}/, RESIDENTS_PY, 'RESIDENTS')[1].matchAll(/"display_name": "([^"(]+?) \(데모\)"[\s\S]*?"eligible": (True|False), "children": (\d+), "reasons": \[([^\]]*)\]/g)]
  .map((m) => ({ name: m[1].trim(), ok: m[2] === 'True', kids: parseInt(m[3], 10), why: (m[4].match(/"([^"]+)"/) || [])[1] || '' }));
const RES_OK = RESIDENT_LIST.filter((r) => r.ok), RES_NO = RESIDENT_LIST.filter((r) => !r.ok);
must(RESIDENT_LIST.length === PUB.residents && RES_OK.length === 2 && RES_NO.length === 2 && RES_NO.every((r) => r.why), '데모 주민 4명 — 자격 있음 2 · 거절 사례 2(사유 있음)');
const RES_OK_TXT = RES_OK.map((r, i) => `${r.name}(${i ? '' : '아동 '}${r.kids}명)`).join('·'); // 박서연(아동 1명)·이도윤(3명)
const josaEun = (w) => { const c = w.charCodeAt(w.length - 1) - 0xac00; return c >= 0 && c < 11172 && c % 28 ? '은' : '는'; }; // 받침 있으면 '은'
const RES_NO_NAMES = RES_NO.map((r) => r.name).join('·');
const RES_NO_TXT = `${RES_NO_NAMES}${josaEun(RES_NO_NAMES)} 거절 사례(${RES_NO.map((r) => r.why).join(' · ')})`;
const RES_OK_NAMES = RES_OK.map((r) => r.name).join('·');
// 분실 시연(B27 노트 · 체크리스트) — 새 폰의 '다른 폰에서 이어 하기'에 넣는 번호 모양은 시민 앱의 안내 문구에서 읽는다(app/web/app/app.js)
const RESIDENT_CODE_HINT = grab(/\((R-\d{3}-\d{3} 모양)\)/, CITIZEN_APP_JS, "시민 앱 '다른 폰에서 이어 하기' 번호 안내")[1]; // R-101-007 모양
must(/recovering \? "다른 폰에서 이어 하기[^"]*" : "다른 폰에서 이어 하기"/.test(CITIZEN_APP_JS) && /NO_PREVIOUS/.test(read('app/services/issuance.py')), "분실 시연: 시민 앱의 이어 하기 칸 이름이 분실 경로(recover)에서도 '다른 폰에서 이어 하기'로 시작하고, 이전 증명이 없는 가구의 분실 접수는 NO_PREVIOUS 로 막힌다");
// 로그인 실패 잠금(공개 서버 보안 질문 Q37) — sessions.py · ratelimit.py
const ADMIN_LOCK = grab(/^ADMIN_LOCK = \((\d+), (\d+), (\d+)\)/m, SESSIONS_PY, '관리자 로그인 실패 잠금').slice(1).map((v) => parseInt(v, 10)); // [5, 60, 60]
const RATELIMIT_PY = read('app/services/ratelimit.py');
// 체크리스트 ③ ②의 배포 확인 — 시민 앱 프로그램 응답의 public_demo 항목(이 판의 코드부터)과 /healthz 가 코드 판을 알려 주지 않는다는 말을 코드에서 확인한다
must(/"public_demo": bool\(/.test(read('app/services/enrollment.py')) && /JSONResponse\(\{"ok": True\}\)/.test(read('app/main.py')), "배포 확인: /api/citizen/program 에 public_demo 항목 · /healthz 는 {ok:true} 뿐");
const POS_FAIL_GLOBAL = parseInt(grab(/^POS_FAIL_GLOBAL = (\d+)/m, RATELIMIT_PY, '단말 PIN 실패 전체 한도')[1], 10);
const PAY_LOOKUP_PER_CLIENT = parseInt(grab(/^PAY_LOOKUP_PER_CLIENT = (\d+)/m, RATELIMIT_PY, '결제 번호 조회 실패 한도')[1], 10);
// 코드 인용 줄 번호도 파일에서 찾는다(병합으로 줄이 밀려도 맞게)
function lineNo(src, re, what, from) {
  const L = src.split('\n');
  for (let i = from || 0; i < L.length; i++) if (re.test(L[i])) return i + 1;
  throw new Error(`${what}: 줄을 찾지 못했습니다 (${re})`);
}
const lineSpan = (src, a, b, what) => { const x = lineNo(src, a, what); return `${x}-${lineNo(src, b, what, x)}`; };
const REF_WHITELIST = `app/world.py:${lineSpan(WORLD, /def _register_whitelist\(/, /"operator",/, '가맹점 허용 목록 등록')}`;
const REF_GRANT_FOR = `app/world.py:${lineSpan(WORLD, /def grant_for\(/, /"result": "rebound"/, '지급·재연결(grant_for)')}`;
const REF_DEMO_SUSPEND = `app/web/demo/app.js:${lineSpan(DEMO_APP_JS, /case "suspend": \{/, /level === "정지 권고"/, '녹화 모드 1순위 정지')}`;
const REF_NOT_RECEIVED = `app/web/demo/app.js:${lineSpan(DEMO_APP_JS, /"받지 않은 정보"/, /"급식 지원 대상 여부"/, '단말이 받지 않은 정보')}`;

// 배포 주소 — 있으면 주소와 QR(→ /app), 없으면 '배포 주소: 발표 전 입력' 자리(빌드 끝에 경고)
const DEMO_URL_FILE = path.join(OUT_DIR, 'demo_url.txt');
const DEMO_URL = (() => {
  let v = (process.env.DEMO_URL || '').trim();
  if (!v && fs.existsSync(DEMO_URL_FILE)) v = (fs.readFileSync(DEMO_URL_FILE, 'utf8').split('\n').map((l) => l.trim()).find((l) => l && !l.startsWith('#')) || '');
  if (!v) return null;
  v = v.replace(/\/+$/, '');
  if (!/^https:\/\/[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/i.test(v)) {
    throw new Error(`DEMO_URL 은 경로 없는 https 주소여야 합니다(예: https://daegu-wallet.onrender.com): ${v}`);
  }
  return v;
})();
// 시연 서버 1대 비용(보조 B20 · Q34) — Render 청구 화면 값을 팀장이 넣는 파일. 없으면 '청구 화면 값 발표 전 입력'(요금표 값은 이 세션에서 확인하지 못해 넣지 않음)
const DEMO_SERVER_FILE = path.join(OUT_DIR, 'demo_server.json');
const DEMO_SERVER = (() => {
  if (!fs.existsSync(DEMO_SERVER_FILE)) return null;
  const j = JSON.parse(fs.readFileSync(DEMO_SERVER_FILE, 'utf8'));
  if (typeof j.plan !== 'string' || typeof j.usd_month !== 'number' || !/^\d{4}-\d{2}-\d{2}$/.test(j.checked || '') || (j.source_url && !/^https:\/\//.test(j.source_url))) {
    throw new Error('docs/presentation/demo_server.json 은 {"plan": "Starter", "usd_month": 숫자, "checked": "YYYY-MM-DD", "source_url": "https://…"(선택)} 형식');
  }
  return j;
})();
const DEMO_HOST = DEMO_URL ? DEMO_URL.slice('https://'.length) : null; // 화면에 적는 주소(입구 — 시민 앱 · 담당자 · 단말 카드)
const QR_PAYLOAD = DEMO_URL ? `${DEMO_URL}/app` : null; // QR 은 시민 앱으로 바로
// QR — tools/deck 의 qrcode-generator(1.4.4, 의존성 없음)로 모듈 행렬을 얻어 흑백 PNG 를 빌드 때 만든다(파일로 남기지 않고 덱에 바로 넣음)
let QR_INFO = null;
const QR_PNG = (() => {
  if (!QR_PAYLOAD) return null;
  let qrcode;
  try { qrcode = require(path.join(ROOT, 'tools', 'deck', 'node_modules', 'qrcode-generator')); } catch (e) {
    throw new Error('DEMO_URL 이 있으면 QR 생성기가 필요합니다: cd tools/deck && npm ci (qrcode-generator 1.4.4)');
  }
  const zlib = require('zlib');
  const qr = qrcode(0, 'M'); // 오류 정정 M(약 15%) — 프로젝터 화면을 2~3m 에서 찍을 때
  qr.addData(QR_PAYLOAD, 'Byte');
  qr.make();
  const n = qr.getModuleCount(), quiet = 4, scale = 16, size = (n + 2 * quiet) * scale;
  const raw = Buffer.alloc((size + 1) * size, 255);
  for (let y = 0; y < size; y++) {
    raw[y * (size + 1)] = 0; // 필터 없음
    const my = Math.floor(y / scale) - quiet;
    for (let x = 0; x < size; x++) {
      const mx = Math.floor(x / scale) - quiet;
      if (my >= 0 && my < n && mx >= 0 && mx < n && qr.isDark(my, mx)) raw[y * (size + 1) + 1 + x] = 0;
    }
  }
  const CRC = new Int32Array(256).map((_, k) => { let c = k; for (let j = 0; j < 8; j++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c; });
  const crc32 = (b) => { let c = -1; for (const v of b) c = CRC[(c ^ v) & 0xff] ^ (c >>> 8); return (c ^ -1) >>> 0; };
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
    return Buffer.concat([len, td, crc]);
  };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(size, 0); ihdr.writeUInt32BE(size, 4); ihdr[8] = 8; ihdr[9] = 0; // 8비트 회색조
  QR_INFO = { version: (n - 17) / 4, modules: n, quiet, px: size };
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
})();
if (DEMO_URL) must(QR_PAYLOAD === `${DEMO_URL}/app` && `https://${DEMO_HOST}` === DEMO_URL && QR_INFO && QR_INFO.version <= 5, 'QR 에 넣은 주소 = 화면에 적은 주소 + /app (QR 버전 5 이하)');
// QR 카드 — 흰 바탕(어두운 장에서도) · 주소는 고정폭 14pt 이상. 주소가 없으면 점선 자리(숨김 B27 에만 — 본편에는 자리 표시를 그리지 않는다)
function demoQr(s, x, y, d) {
  if (QR_PNG) {
    s.addImage({ data: 'image/png;base64,' + QR_PNG.toString('base64'), x, y, w: d, h: d, altText: `QR — ${QR_PAYLOAD}` });
  } else {
    s.addShape('rect', { x, y, w: d, h: d, fill: { color: C.white }, line: { color: C.muted, width: 1.25, dashType: 'dash' } });
    text(s, 'QR', { x, y, w: d, h: d, fontSize: Math.max(14, Math.round(d * 14)), bold: true, color: C.line, align: 'center', valign: 'middle' });
  }
}
// 주소 줄 — 고정폭(Courier New · 대체 글꼴 Liberation Mono — 글자 폭 0.6em) 14pt, 줄이지 않는다.
// 칸 한 줄에 안 들어가면 '.onrender.com' 앞에서 두 줄로 나누고(높이는 호출하는 쪽이 addrLines 로 미리 잡음), 그래도 넘치면 빌드를 멈춘다
// — Render 서비스 이름은 20자 이하(예: daegu-wallet)로 정한다(대본 체크리스트)
const QR_WARN = [];
const ADDR_EM = 0.61; // 0.6em + 여유
function addrLines(w, fs0) {
  if (!DEMO_HOST) return [];
  const fits = (t) => t.length * ADDR_EM * fs0 / 72 <= w;
  if (fits(DEMO_HOST)) return [DEMO_HOST];
  const cut = DEMO_HOST.indexOf('.');
  const parts = [DEMO_HOST.slice(0, cut), DEMO_HOST.slice(cut)];
  if (!parts.every(fits)) throw new Error(`공개 시연 주소 ${DEMO_HOST} 가 ${w.toFixed(2)}in 칸(${fs0}pt 고정폭)에 두 줄로도 들어가지 않습니다 — Render 서비스 이름을 20자 이하로 줄이세요`);
  const wmsg = `주소 ${DEMO_HOST} 가 ${w.toFixed(2)}in 칸 한 줄보다 길어 '${parts[1]}' 앞에서 두 줄로 나눴습니다 — 렌더에서 확인`;
  if (!QR_WARN.includes(wmsg)) QR_WARN.push(wmsg);
  return parts;
}
const ADDR_LINE_H = (fs0) => fs0 * 1.25 / 72; // 고정폭 한 줄 높이(인치)
function demoAddr(s, x, y, w, h, o) {
  const oo = o || {};
  if (!DEMO_HOST) { text(s, '배포 주소: 발표 전 입력', Object.assign({ x, y, w, h, fontSize: 14, bold: true, color: C.accent, valign: 'middle' }, oo)); return; }
  const fs0 = oo.fontSize || 14;
  const ls = addrLines(w, fs0);
  text(s, ls.join('\n'), Object.assign({ x, y, w, h: Math.max(h, ls.length * ADDR_LINE_H(fs0)), fontFace: MONO, bold: true, color: C.ink, valign: 'middle', lineSpacingMultiple: 1.0 }, oo, { fontSize: fs0 }));
}

// ---------------------------------------------------------------- 시연 영상 (timeline.json)
function mmss(sec) { const s = Math.round(sec); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }
function mmss1(sec) { const m = Math.floor(sec / 60); return `${m}:${(sec - m * 60).toFixed(1).padStart(4, '0')}`; }

function loadTimeline() {
  for (const name of TIMELINE_CANDIDATES) {
    const p = path.join(OUT_DIR, name);
    if (!fs.existsSync(p)) continue;
    const t = fs.readFileSync(p, 'utf8').trim();
    if (name.endsWith('.json')) {
      try {
        const j = JSON.parse(t);
        if (j && Array.isArray(j.steps)) return { name, text: t, duration: j.duration, steps: j.steps };
      } catch (e) { /* 아래 텍스트로 처리 */ }
    }
    return { name, text: t };
  }
  return null;
}
const TIMELINE = loadTimeline();
const VIDEO_DURATION = (TIMELINE && TIMELINE.duration) || 200.7;

// 구간별 내레이션 — 쉬운 말. 영상 속 자막은 읽지 않고, 과장된 자막·카운터는 말로 바로잡는다.
// [단계, 말할 것, 자막·화면 정정]
const STEP_SAY = [
  // 구간별 글자/초는 리허설 목표(RATE_TARGET) 아래로 — 시작·③·⑩ 은 9.6·23.7·18.3초 구간이라 짧게
  ['시작 화면', VIDEO_IS_FIXED ? '왼쪽이 지갑, 오른쪽이 장부입니다. 위 0은 이름·소득 기록이 없다는 뜻입니다.' : '왼쪽이 지갑, 오른쪽이 장부입니다. 개인정보 0은 이름과 소득이 없다는 뜻입니다.', "오른쪽 위 '개인정보 기록 0' 카운터 — 이름·소득이 없다는 뜻으로만 말한다"],
  ['① 지원 찾기', '보호자가 사정을 적으면 받을 수 있는 지원과 보여 줄 최소한의 사실을 골라 줍니다. 이 녹화는 AI 대신 미리 정한 규칙으로 돌렸습니다.', "자막 'AI가 … 정합니다' — 녹화는 규칙 기반"],
  ['② 증명 발급', '구청이 전자 증명을 지갑에 넣어 줍니다. 오른쪽 기록 수가 그대로입니다. 발급은 장부에 아무것도 남기지 않습니다.', '—'],
  ['③ 골라 보여 주고 지원금 받기', `${kor(N_CLAIMS)} 가지 중 ${kor(N_SHOWN)} 가지만 은행에 갑니다. 대구에 산다, 지원 대상이다, 금액 계산에 쓰는 아이 수와, 같은 달 두 번 받기를 막는 번호입니다. 이번 달 몫을 이미 받은 가정이라, 새 돈 없이 남은 돈을 새 증명에 이어 붙입니다.`, "가운데 문구 '지원금을 발행했습니다' — 실제 기록은 '재발급된 증명에 기존 지원금 연결(추가 지급 없음)'"],
  ['④ 가게에서 결제', '공공데이터 속 서구 가맹점을 골라 시험용 지원금 8천 원을 냅니다. 가게 단말에는 금액과 승인번호만 뜹니다. 이름도, 증명 내용도 가지 않습니다.', "화면 '받지 않은 정보: 급식 지원 대상 여부' — 지원금 전용 결제라 가게는 지원금 결제인 줄 안다. 이 줄은 말로 되풀이하지 않는다"],
  ['⑤ 급식카드 가맹점이 아닌 가게', '급식카드 가맹점이 아닌 가게를 고르면 장부의 규칙이 결제를 거절합니다.', "화면 '[데모] 급식카드 미가맹 업소'와 일치 · 거절은 장부 규칙을 미리 돌려 본 결과 — 장부에 보내지 않아 기록 없음(Q11)"],
  ['⑥ 자격 종료', '형편이 바뀌어 구청이 자격을 끝냅니다. 이름과 소득은 없지만, 이름 대신 쓰는 지갑 번호의 기록은 장부에 남습니다.', "자막 '이름이나 개인정보는 기록되지 않습니다' — 말로는 '자막과 달리'라 하지 않고 사실만 말한다"],
  ['⑦ 같은 증명 다시 내기', '같은 증명을 다시 내 봅니다. 은행은 아무것도 고치지 않았는데, 자격이 끝났는지 보는 단계에서 바로 걸립니다. 구청의 표시를 장부에서 직접 읽었기 때문입니다.', "자막 '다섯 번째 확인' — 말로는 '자격이 끝났는지 보는 단계'"],
  ['⑧ 자격 종료 뒤 결제', '결제도 장부의 규칙이 직접 거절합니다. 은행이 손댈 필요가 없습니다.', '거절은 미리 돌린 장부 규칙의 결과 — 기록 없음(Q11)'],
  ['⑨ 한 달 결제 살피기', `담당자 화면입니다. 실존 가게에 의심을 붙이지 않도록, 가상 가게 ${N_SIM_SHOPS}곳의 한 달 결제를 살핍니다. 같은 업종의 보통 가게보다 튀는 점을 이유로 붙여 정지를 권고합니다.`, '—'],
  ['⑩ 담당자가 누르는 정지', 'AI는 스스로 정지하지 않습니다. 담당자가 누르면 허용 목록에서 그 가게가 멈추고, 기록도 장부에 남습니다. 시연에선 1순위 가게를 바로 골랐습니다.', `버튼 '1순위 가맹점 온체인 정지' — 녹화 모드는 1순위 가게를 자동으로 고른다(${REF_DEMO_SUSPEND}). 자동 정지가 아님을 말로 밝힌다`],
  ['⑪ 정지된 가게 결제', '정지된 가게에서는 결제가 거절됩니다. 나머지 가게는 그대로 쓸 수 있습니다.', "'소명 확인 → 정지 해제' 버튼은 말하지 않는다(영상의 통합 화면 버튼일 뿐 — 소명 접수는 사람별 화면의 은행 콘솔에 있고 절차는 기관 검증 전, Q8)"],
  ['마무리', '한 바퀴 끝입니다. 이름 대신 쓴 지갑 번호의 기록은 남습니다.', "자막 '누가 지원받았는지는 체인에 남지 않았습니다' — 말로는 사실만 말한다"],
];
// 로컬 장부 녹화(12단계)라면 '사업 종료' 단계 큐를 끼운다 — 테스트넷 녹화(11단계)에는 없다
if (TIMELINE && TIMELINE.steps && TIMELINE.steps.some((s) => /종료/.test(s.label || ''))) {
  STEP_SAY.splice(STEP_SAY.length - 1, 0, ['⑫ 사업 종료', '사업 종료일이 지나면 남은 잔액은 장부에서 거둬들이고, 그 뒤 결제는 거절됩니다.', '로컬 녹화에만 있음']);
}
// 정정판이면 영상에서 고친 자리(video_fixes.json)는 '자막·화면 정정' 열을 '정정판에서 고침'으로 바꾼다 — 말로 바로잡던 것이 이제 화면에서 고쳐짐
const VFIX_BY_CUE = {};
if (VIDEO_IS_FIXED && VFIX) {
  VFIX.fixes.forEach((f) => f.script_rows.forEach((row) => {
    const i = STEP_SAY.findIndex(([name]) => row.endsWith(` ${name}`));
    must(i >= 0, `video_fixes.json 의 구간 '${row}' 가 대본 구간 표에 있다`);
    (VFIX_BY_CUE[i] = VFIX_BY_CUE[i] || []).push(`'${f.original}' → '${f.corrected}'`);
  }));
  Object.entries(VFIX_BY_CUE).forEach(([i, arr]) => { STEP_SAY[i][2] = `정정판에서 고침(화면에 '정정' 표시) — ${arr.join(' · ')}`; });
}
const N_STEPS = STEP_SAY.length - 2; // 시작·마무리 제외
const DEFAULT_STEP_T = [0, 9.6, 25.4, 39.5, 63.2, 81.7, 92.1, 108.4, 126.9, 137.2, 161.3, 179.6, 192.0, 196.0];

// [시작, 끝, 단계, 말할 것, 영상 자막, 정정, 길이]
const VIDEO_CUES = (() => {
  const starts = (TIMELINE && TIMELINE.steps ? TIMELINE.steps.map((s) => s.t) : DEFAULT_STEP_T).slice(0, STEP_SAY.length);
  // timeline 0번(시작 화면)은 3.6초에 시작하지만, 재생 직후 첫 화면부터 한 구간으로 말한다
  return STEP_SAY.map(([name, say, fix], i) => {
    const a = i === 0 ? 0 : starts[i];
    const b = i + 1 < starts.length ? starts[i + 1] : VIDEO_DURATION;
    const cap = TIMELINE && TIMELINE.steps && TIMELINE.steps[i] ? TIMELINE.steps[i].caption : '';
    return { a, b, name, say, cap, fix, len: b - a };
  });
})();

// ---------------------------------------------------------------- 대본 (판별)
// 마무리의 '직접 써 보기' 한 문장 — 주소가 있을 때와 없을 때 길이가 같게(600초 배분이 바뀌지 않게). 600초를 넘기면 이 문장부터 깎는다(화면 오른쪽 아래 카드에 같은 내용)
// 주소가 있어도 발급 승인은 1인 팀이라 질의응답 뒤에 한다(B27) — '질의응답 동안 직접 써 보기'라고 하지 않는다
const CLOSING_LIVE = DEMO_URL ? '폰으로 QR을 찍어 신청하시면 질의응답 뒤 바로 승인합니다.' : '질의응답 동안 노트북에서 세 화면을 직접 보여 드리겠습니다.';
const SAY = {
  // 15분판
  cover15: '안녕하세요, 대구 증명지갑 팀 김수민입니다. 공모주제 5번 신뢰 인프라에 대한 저희 답은 한 줄입니다. 덜 보여주고, 더 받는다. 오늘은 가상의 한 가정이 보내는 하루로 설명드리겠습니다.',
  family: `김보호 님은 시연을 위해 만든 가상의 보호자입니다. 지원을 찾으며 이렇게 적었습니다. ${STORY} 이 가정의 하루를 신청 창구, 계산대, 형편이 바뀐 날 순서로 보겠습니다.`,
  scene1: "첫 장면은 신청 창구입니다. 김보호 님은 어떤 지원이 있는지부터 스스로 찾아야 하고, 몰라서 놓치는 지원도 생깁니다. 찾고 나면 신청할 때마다 소득과 가족관계 서류를 새로 뗍니다. 기관이 정말 알고 싶은 건 '이 가정은 지원 대상이 맞다'는 한 줄입니다. 그런데 그 한 줄을 위해 소득이 얼마인지, 가족이 어떻게 이루어졌는지까지 통째로 넘깁니다.",
  scene2: "두 번째 장면은 계산대입니다. 아이가 급식카드로 밥값을 냅니다. 지금 방식에서는 자격 증명과 지원금이 카드 한 장에 붙어 있습니다. 그래서 카드를 내미는 순간, 가게와 주변 사람들에게 이 아이가 지원 대상이라는 사실이 드러납니다. 밥값을 내는 일과 '나는 지원 대상'이라고 밝히는 일이 한 동작으로 묶여 있습니다.",
  scene3: '세 번째는 형편이 바뀐 날입니다. 예를 들어 아빠가 다시 일을 시작해 더는 지원 대상이 아니게 됐다고 해 보겠습니다. 구청은 자격을 끝냅니다. 그런데 자격을 정하는 곳은 구청, 돈을 내주는 곳은 은행, 사업을 관리하는 곳은 대구시로 서로 다릅니다. 기관마다 장부가 따로라면, 구청의 결정은 통보와 카드 정지 절차를 거쳐야 계산대에 닿습니다. 언제 반영됐는지, 기록이 나중에 바뀌지 않았는지도 다른 기관이 직접 확인하기 어렵습니다.',
  scene4: `마지막은 계산대 뒤편, 담당자의 고민입니다. 어떤 가게는 밥을 팔지 않고 결제만 일으켜 현금으로 바꿔 줍니다. 카드깡입니다. 한도를 넘는 금액을 여러 번 쪼개 결제하기도 합니다. 그 돈은 원래 아이들 밥값입니다. 이런 일은 결제가 끝난 뒤 기록에서만 드러나는데, ${SHOP_YEAR}년 공공데이터 기준 대구 급식카드 가맹점은 ${DAEGU_SHOPS}곳이라 담당자가 다 살펴볼 수 없습니다.`,
  after15: `같은 하루를 증명지갑으로 다시 보겠습니다. 창구에서는 AI가 사정을 읽고 받을 수 있는 지원과 보여 줄 최소한의 사실을 알려 줍니다. 구청은 서류 대신 전자 증명을 지갑에 넣어 줍니다. 보호자 이름, 아이 이름, 소득 구간, 한부모 여부까지 ${kor(N_CLAIMS)} 가지가 들어 있지만, 은행에는 ${kor(N_SHOWN)} 가지만 보여 줍니다. 계산대에서는 지정 가게에서만 쓰이는 디지털 지원금으로 내고, 단말에는 금액과 승인번호만 뜹니다. 형편이 바뀐 날, 구청이 은행·대구시와 함께 보는 장부에 '끝났다'고 표시하면 다음 결제부터 멈춥니다. 계산대 뒤편은 AI가 가게 결제를 살펴, 수상한 곳을 이유와 함께 담당자에게 알립니다.`,
  why15: "왜 블록체인일까요. 방금 본 기능 대부분은 은행 서버 하나로도 만들 수 있습니다. 필요한 것만 보여 주기, 단말에 금액만 띄우기, 같은 가정에 한 달 두 번 주지 않기, 수상한 가게 찾기는 블록체인 덕이 아닙니다. 블록체인이 하는 일은 두 가지입니다. 첫째, 여러 기관이 같은 장부를 봅니다. 함께 보는 장부에는 규칙을 프로그램으로 올려 둘 수 있어서, 결제 때마다 그 규칙이 구청의 '끝났다' 표시를 직접 확인합니다. 둘째, 남긴 지급, 결제, 자격 종료 기록은 은행도 몰래 고치거나 지울 수 없고, 감사기관이 원본을 직접 봅니다. 대신 기록마다 수수료가 들고, 규칙을 고치기 어렵습니다. 기관이 하나뿐이거나 모두가 믿는 운영자가 있다면 은행 서버로 충분합니다. 은행 혼자 되돌릴 수 있는 지금의 구멍은 뒤에서 말씀드립니다.",
  ai1: `다시 계산대 뒤편입니다. 장부의 규칙은 지원금을 남에게 넘기는 것은 막지만, 가게와 짜고 결제만 일으키는 카드깡은 못 막습니다. AI는 가정이 아니라 가게를 판정하고, 정지는 사람이 누릅니다. 시험은 가짜 데이터로 했습니다. 실제 결제 데이터가 아직 없고, 실존 가게에 의심 딱지를 붙일 수 없기 때문입니다. 불을 어디 놓았는지 아는 소방 훈련용 건물과 같습니다. 가상 가게 ${N_SIM_SHOPS}곳의 한 달 결제를 만들고, 그중 ${kor(FRAUD_PER_MONTH)} 곳에 카드깡, 한도 쪼개기, 월말 몰아 쓰기를 심었습니다. 정상인데 수상해 보이는 학교 앞 분식집과 24시 편의점도 넣었습니다.`,
  ai2: `이런 한 달을 ${SEEDS}번 새로 만들었습니다. 심은 부정 ${FR_ALL}건을 모두 정지 권고했고, 정상 가게를 ${fmt(NON_FRAUD_EVALS)}번 판정하는 동안 잘못된 정지 권고는 없었습니다. 하지만 문제를 낸 저희가 답을 맞힌 셈이라 실제 성능은 아닙니다. 부정 가게에 정상 손님을 섞고 부정을 절반으로 줄이면 ${FR_ALL}건 중 정지 권고가 ${num(ST50.fraud_recommended)}건, 10분의 1이면 ${ST10_REC}건으로 떨어집니다. 10분의 1에서 카드깡과 쪼개기는 한 건도 없었고, 남은 ${ST10_REC}건은 남은 돈을 다 쓰게 심은 월말 몰아 쓰기입니다. 그래서 자동 차단이 아니라 담당자가 볼 목록으로만 씁니다.`,
  limits15: '부족한 점입니다. 첫째, 장부에 이름과 소득은 없지만, 이름 대신 쓰는 지갑 번호의 지원 금액과 결제한 가게, 시각은 남습니다. 가게 주인이 손님 기록을 따라갈 수 있습니다. 둘째, 은행이 혼자 남은 지원금을 다른 증명에 옮겨 붙이면, 구청이 끝낸 가정도 다시 결제할 수 있습니다. 시험용 블록체인에서는 세 기관의 서명 열쇠를 하나로 썼습니다. 셋째, AI 수치는 가짜 데이터 기준입니다. 넷째, 자격 판정과 금액은 시연용이고, 아이 혼자 결제는 설계 전이며, 가게 정산과 잔액 회수는 시험용 블록체인에서 돌리지 않았습니다.',
  effects: `정리하면 이렇게 달라집니다. 김보호 님은 서류 뭉치 대신 ${kor(N_CLAIMS)} 가지 중 ${kor(N_SHOWN)} 가지만 보여 주고 신청합니다. 계산대에서는 급식카드 대신 금액만 뜨는 결제로 밥값을 냅니다. 다만 가게는 지원금 결제인 줄 압니다. 구청의 결정은 다음 결제부터 적용되고, 그 기록은 누구도 몰래 고칠 수 없습니다. 담당자는 모든 가게 대신 이유가 붙은 몇 곳부터 봅니다. 가짜 데이터 기준, 목록에 오르는 정상 가게는 한 달 두 곳이 안 됩니다.`,
  next: '다음 단계는 셋입니다. 은행 혼자 되돌리는 구멍을 구청 승인과 기관별 열쇠로 막아 장부를 새로 올리고, 실제 결제 데이터로 AI를 다시 검증하고, 결제가 이어지는 단서를 줄이며 법률 검토를 받겠습니다. 대구체인으로 옮길 준비는 했지만 접속 정보를 받아야 확인됩니다. 증명 종류와 가게 목록만 바꾸면 다른 사업과 지자체에도 쓸 수 있고, 지역화폐와 한 지갑으로 쓰는 것도 계획입니다.',
  biz15: `지원금은 지금처럼 지방비, 구축비와 연 운영료는 지자체가 운영사인 저희에게, 블록체인 수수료는 은행이 냅니다. 시민은 0원, 가게도 0원이 목표입니다. 결제 한 건의 체인 비용이 ${BD.pay_krw_spoken}이라 서구 1년 ${BD.seogu_budget}을 집행해도 ${BD.seogu_year_chain}입니다. 급식 하나로는 운영료가 ${BD.seogu_fee_0_1}이라 사업이 아닙니다. 대구로페이 ${DRP_BASE_CHEON} 원을 한 지갑에 올리면 ${FEE_PCT}로 운영료 수입 ${BD.drp_fee_0_1}, 전국 지역화폐 ${jo(bizv('C-F12'))} 원이면 ${BD.tam_local_0_1} 시장입니다. 인건비 전이고, 규제와 은행·대구시 합의는 아직입니다.`,
  closing15: '저희가 만들고 싶은 건, 아이가 끼니를 거르지 않으면서 그 사실이 계산대에서 드러나지 않는 하루입니다. 급식 하나가 아니라 대구의 지원금을 한 지갑에 담을 때, 이 하루는 사업이 됩니다. 덜 보여주고, 더 받는다. 감사합니다.',
  // 10분판 (최종본 — 심사기준_점검.md 4절의 대본 전문. 목표 3.8자/초 이하, 상한 4.0)
  // 1번 — 태그라인('덜 보여주고, 더 받는다')으로 열고 11번이 같은 말로 닫는다(북엔드). '시연용 가상' 표시 유지
  cover10: '안녕하세요, 대구 증명지갑 팀 김수민입니다. 덜 보여주고, 더 받는다. 자격은 구청 증명으로, 돈은 지정 가게 전용 지원금으로 나눕니다. 시연용 가상 가정 김보호 님의 하루를 따라가겠습니다.',
  // 2번 — 화면의 ①②와 맞춰 '첫 장면 … 둘째,' 로 번호를 말한다
  scenes12: "첫 장면은 신청 창구입니다. 기관이 알고 싶은 건 '지원 대상이 맞다' 한 줄인데, 소득과 가족관계 서류를 통째로 넘깁니다. 둘째, 계산대에서는 자격과 지원금이 카드 한 장에 붙어 있어, 아이가 카드를 내미는 순간 가게와 주변에 지원 대상임이 드러납니다.",
  // 3번 — '넷째' 로 장면 넷을 세고, 정부 집계는 화면(Q44)과 같은 숫자(부적정 업종 ·억 원 · 심야 ·억 원)로. 가맹점 수의 연도(SHOP_YEAR)는 화면 출처 줄에만
  scenes34: `세 번째는 형편이 바뀐 날입니다. 구청이 자격을 끝내도 돈을 내주는 곳은 은행이라, 장부가 따로라면 그 결정은 통보와 정지 절차를 거쳐야 계산대에 닿습니다. 넷째, 계산대 뒤편입니다. 밥 없이 결제만 찍어 현금으로 바꾸는 카드깡은 결제 뒤에야 드러나고, 대구 가맹점 ${DAEGU_SHOPS}곳을 담당자가 다 볼 수 없습니다. 정부 집계도 가상의 이름으로 카드가 발급될 수 있었고, 부적정 업종 결제 ${GOV.improperEok}억 원, 심야 결제 ${GOV.night}억 원을 적었습니다.`,
  // 4번 — 화면 ①~④ 중 ② 계산대('금액과 승인번호만')도 말한다. '(이 시연은 규칙)' 구절은 넣지 않음 — 화면 띠('영상·공개 서버는 규칙 기반')와 Q19·B12 가 맡는다
  after10: `같은 하루를 증명지갑으로 보겠습니다. 창구에서는 AI가 사정 글을 읽고 미리 넣어 둔 목록 안에서만 지원을 골라 주고, 보호자는 구청 전자 증명 ${kor(N_CLAIMS)} 가지 중 ${kor(N_SHOWN)} 가지만 은행에 보여 줍니다. 계산대 단말엔 금액과 승인번호만 뜹니다. 구청이 함께 보는 장부에 '끝났다'고 표시하면 다음 결제부터 멈추고, AI는 수상한 가게를 이유와 함께 담당자에게 알립니다.`,
  // 5번 — 2번에서 말한 '카드 한 장' 반복은 빼고, 9번(은행 혼자 되돌리는 구멍)을 예고한다(번호는 아래 must 가 EDITION 과 맞춘다)
  why10: "왜 블록체인일까요. 대부분은 은행 서버로도 됩니다. 블록체인 몫은 둘입니다. 첫째, 여러 기관이 같은 장부를 보고, 장부의 규칙이 결제 때마다 구청의 '끝났다' 표시를 직접 확인합니다. 둘째, 남긴 기록은 은행도 몰래 못 고칩니다. 기관이 하나면 은행 서버로 충분합니다. 지역화폐 앱은 돈만 다룹니다. 저희는 자격과 돈을 나누고, 자격 종료 확인을 장부 규칙에 맡깁니다. 은행 혼자 되돌리는 구멍은 9번에서 말씀드립니다.",
  // 7번 — 지금 제품 클립(25.7초)이 도는 동안 말한다. 클립 순서(신청 → 구청 승인 → 동의·지원금 → 단말 번호 → 결제 → 폐기 → 장부 거절)대로. '옛 통합 화면' 표시는 첫 문장에(면책으로 끝나지 않게)
  screens10: CLIP
    ? `방금 영상은 옛 통합 화면, 이건 지금 코드를 실제로 누른 화면입니다. 보호자 앱이 신청하면 구청이 승인하고, 은행에 보낼 ${kor(N_SHOWN)} 가지에 동의하면 지원금이 들어옵니다. 가게 단말은 번호와 금액만 다루고, 구청이 폐기하면 다음 결제를 장부가 거절합니다.`
    : `실제 서비스는 사람마다 화면이 다릅니다. 보호자 앱은 은행에 보낼 ${kor(N_SHOWN)} 가지에 동의를 받고, 가게 단말은 번호와 금액만 다루며, 기관 콘솔은 구청·은행·대구시·감사 역할마다 권한이 다릅니다. ${DEMO_URL ? '공개 서버에서 돌고' : '구현을 마쳤고'}, 영상은 그 전 통합 화면입니다.`,
  // 8번 — 네 절(시험 → 숨김 → 새 수법 → 한계)을 문장 하나씩. 정지 권고는 분모(FR_ALL)와 함께, PR AUC 는 그 뒤. '이상치 모델이 순위를…'(A1-05)은 3.82/s 가 되어 넣지 않았다(목표 3.80) — 모델 이름은 B15·Q6
  ai10: `카드깡은 장부 규칙으로 못 막아 AI가 맡습니다. 가게를 판정하고, 정지는 사람이 누릅니다. 같은 업종보다 튀는 정도로 순위를 매기고, 이유가 붙은 것만 권고합니다. 가상 가게 ${N_SIM_SHOPS}곳의 한 달을 ${SEEDS}번 만들어 부정 ${korN(AIM.patterns.length)}을 심었습니다. 저희가 낸 문제라, 숨기고 10분의 1로 줄이면 정지 권고는 ${FR_ALL}건 중 ${ST10_REC}건, PR AUC는 ${f2(lvl(AM_C10).ap)}입니다. 특징을 보지 않은 별도 AI의 새 수법은 ${korN(RT_N)} 중 ${korN(RT_HIT)}만 검토 목록에 올랐습니다. 숫자는 합성 데이터 기준이고, 외부 사기 데이터 ${X_FAMILIES}종은 방법만 점검했습니다.`,
  // 9번 — 소명은 '절차 검증 전'(은행 콘솔에 소명 접수 칸은 구현 — Q8·Q16 과 같은 말), '아직'은 아이 혼자 결제·원화 정산·잔액 회수에만
  limits10: '부족한 점입니다. 장부에 이름과 소득은 없지만, 지갑 번호의 지원 금액, 결제한 가게, 시각은 남습니다. 지금은 은행이 혼자 남은 지원금을 다른 증명에 옮겨 붙이면 구청이 끝낸 가정도 다시 결제됩니다. AI 수치는 합성 데이터 기준이고, 금액과 자격 판정은 시연용입니다. 아이 혼자 결제, 원화 정산과 잔액 회수는 아직이고, 가게 소명은 절차 검증 전입니다.',
  // 10번 — 가설 표시는 짧은 문장 둘로, 83% 는 '3인 인건비만으로 그 83%'(분모 = 대구로페이 한 지갑 운영료), 연도는 화면 ①②③(2027·2028·2029~)과 같게. 은행 역할 구절은 넣지 않음(화면 '누가 내나' 칸의 '은행 컨소시엄(가설)' 줄이 맡음 — 3.8 초과 방지)
  biz10: `운영료는 지자체가 내고, 저희는 발급 은행과 컨소시엄을 꾸려 기술을 댑니다. 가설이고, 모두 합의 전입니다. 급식만으론 ${BD.seogu_fee_0_1}이라 사업이 아니고, 대구로페이 한 지갑도 ${BD.drp_fee_0_1}이라 3인 인건비만으로 그 ${BE_PCT}가 듭니다. 그래서 복제가 전제인데, 증명과 가게 목록만 바꾸면 돼 사업 하나 더 얹는 장부 비용이 천 원이 안 됩니다. 2027년 서구 시범, 2028년 대구 전역, 2029년부터 다른 시로 복제합니다.`,
  // 11번 — 태그라인이 마지막 말(1번과 북엔드). 깎을 문장(CUT_FIRST)은 그 앞
  closing10: `아이가 끼니를 거르지 않으면서, 그 사실이 계산대에서 드러나지 않는 하루. 급식 하나가 아니라 대구의 지원금을 한 지갑에 담을 때 사업이 됩니다. ${CLOSING_LIVE} 덜 보여주고, 더 받는다. 감사합니다.`,
};
// 600초를 넘기면 깎을 문장(10분판 11번 마무리 — 화면 오른쪽 아래 카드에 같은 내용: 주소가 있으면 QR 카드, 없으면 '노트북으로 세 화면 시연' 카드) — 리허설 체크리스트에 적는다.
// 예전 첫 후보였던 10번 은행 가설 문장('은행은 집행과 정산을 맡아 …')은 이미 뺐다(10번 55→48초, 11번 21→28초 — 화면 '누가 내나' 칸의 '은행 컨소시엄(가설)' 줄에 같은 내용)
const CUT_FIRST = CLOSING_LIVE;
must(SAY.closing10.includes(CUT_FIRST) && !/접점을 얻는 가설/.test(SAY.biz10), '깎을 문장이 11번 대본에 있고, 10번 은행 가설 문장은 뺐다');
must(Math.abs(nchar('폰으로 QR을 찍어 신청하시면 질의응답 뒤 바로 승인합니다.') - nchar('질의응답 동안 노트북에서 세 화면을 직접 보여 드리겠습니다.')) <= 1, '마무리 두 갈래 문장 길이가 같다');
// 시연 슬라이드 재생 전후 말
const VIDEO_TALK = {
  15: { pre: '공개 시험용 블록체인에서 실제로 돌린 녹화입니다.', post: `기록은 누구나 조회할 수 있고, 서구 가맹점 ${SEOGU_SHOPS}곳이 허용 목록에 있습니다.` },
  // 10분판 — 재생 후 말은 없다(post ''): 배정 211초 − 영상 200.7초에서 재생 전 말을 빼면 클릭 여유가 1초대라, '기록은 누구나 조회할 수 있습니다' 는 이 슬라이드 띠와 Q11 에 맡기고 영상 마지막 구간 뒤 바로 다음 장으로 간다
  10: { pre: '공개 시험용 블록체인에서 돌린 녹화입니다.', post: '' },
};

// ---------------------------------------------------------------- 판 구성 (TIMING)
// key 는 아래 DRAW 의 그리기 함수, say 는 대본, rubric 은 그 슬라이드가 답하는 심사 항목(A1 데이터·AI · A2 기술 타당성·차별성 · B1 구성 · B2 완결성 · C1 금융·시민 편익 · C2 지속·확장)
const EDITION = {
  15: {
    total: 900,
    slides: [
      { key: 'cover15', title: '표지', sec: 21 },
      { key: 'family', title: '오늘 따라갈 한 가정', sec: 28 },
      { key: 'scene1', title: '장면 1 · 신청 창구 — 서류 뭉치', sec: 38 },
      { key: 'scene2', title: '장면 2 · 계산대 — 카드를 내미는 순간', sec: 34 },
      { key: 'scene3', title: '장면 3 · 형편이 바뀐 날 — 장부가 셋', sec: 47 },
      { key: 'scene4', title: '장면 4 · 계산대 뒤편 — 새는 밥값', sec: 39 },
      { key: 'after15', title: '같은 하루, 증명지갑으로', sec: 64 },
      { key: 'why15', title: '왜 블록체인인가 — 장부가 따로일 때, 은행 서버 하나, 함께 보는 장부', sec: 77 },
      { key: 'video', title: '시연 영상 — 같은 하루, 실제 화면', sec: 219 },
      { key: 'ai1', title: 'AI 부정탐지 ① — 가게를 보고, 가짜 한 달로 시험', sec: 58 },
      { key: 'ai2', title: 'AI 부정탐지 ② — 숨기면 어디까지 잡히나', sec: 56 },
      { key: 'limits15', title: '아직 부족한 점', sec: 56 },
      { key: 'effects', title: '하루가 이렇게 달라집니다', sec: 43 },
      { key: 'next', title: '다음 단계와 넓히기', sec: 42 },
      { key: 'biz15', title: '수익화와 사업화 — 누가 내고, 얼마가 들어오나', sec: 54 },
      { key: 'closing15', title: '마무리', sec: 24 },
    ],
  },
  10: { // 최종본 — 심사기준_점검.md 3절 배분표
    total: 600,
    slides: [
      { key: 'cover10', title: '표지 · 서비스 정의 · 오늘 따라갈 한 가정', sec: 23, rubric: 'B1' },
      { key: 'scenes12', title: '장면 1·2 · 신청 창구와 계산대', sec: 29, rubric: 'C1(시민 편익의 출발)' },
      { key: 'scenes34', title: '장면 3·4 · 형편이 바뀐 날과 계산대 뒤편 + 정부 집계', sec: 49, rubric: 'C1 · A2' },
      { key: 'after10', title: '같은 하루, 증명지갑으로 + 쓴 데이터·AI', sec: 40, rubric: 'A1 · B2' },
      { key: 'why10', title: '왜 블록체인인가 + 기존 것과 다른 점', sec: 48, rubric: 'A2' },
      { key: 'video', title: '시연 영상 — 같은 하루, 실제 화면', sec: 211, rubric: 'B2 · A2' },
      { key: 'screens10', title: '사람마다 자기 화면 — 시민 앱 · 기관 콘솔 · 가게 단말', sec: 28, rubric: 'B2 · C1' },
      { key: 'ai10', title: 'AI 부정탐지 — 가짜 한 달로 시험하고, 숨기고, 따로 만든 문제로 다시 재기', sec: 56, rubric: 'A1' },
      { key: 'limits10', title: '아직 부족한 점', sec: 40, rubric: 'A2 · B2 · A1' },
      { key: 'biz10', title: '돈은 이렇게 돌고, 이렇게 넓힙니다', sec: 48, rubric: 'C1 · C2' },
      { key: 'closing10', title: DEMO_URL ? '마무리 · 직접 써 보기(QR)' : '마무리 · 질의응답 때 세 화면 시연', sec: 28, rubric: 'B1 · C2 · B2 · D' },
    ],
  },
};
for (const m of [15, 10]) {
  const ed = EDITION[m];
  const tot = ed.slides.reduce((a, t) => a + t.sec, 0);
  if (tot !== ed.total) throw new Error(`${m}분판 타이밍 합계가 ${ed.total}초가 아닙니다: ${tot}`);
  ed.minutes = m;
  ed.slides.forEach((t, i) => { t.n = i + 1; });
  ed.N = ed.slides.length;
  ed.no = (key) => { const t = ed.slides.find((x) => x.key === key || x.key.startsWith(key)); return t ? t.n : null; };
}
function slideSay(ed, t) {
  if (t.key === 'video') { const v = VIDEO_TALK[ed.minutes]; return `[재생 전] ${v.pre} [영상 ${mmss(VIDEO_DURATION)} 재생 — 구간별 내레이션] [재생 후] ${v.post}`; }
  return SAY[t.key];
}

// 말하기 속도 — 공백 제외 글자 수 ÷ 초 (시연 슬라이드는 영상 밖 시간만)
function nchar(s) { return s.replace(/\[[^\]]*\]/g, '').replace(/\s/g, '').length; }
function rateOf(ed, t) {
  if (t.key === 'video') { const v = VIDEO_TALK[ed.minutes]; const c = nchar(v.pre + v.post); return { c, avail: t.sec - VIDEO_DURATION, r: c / (t.sec - VIDEO_DURATION) }; }
  const c = nchar(SAY[t.key]);
  return { c, avail: t.sec, r: c / t.sec };
}
const RATE_LIMIT = 4.0; // 빌드가 막는 상한
const RATE_TARGET = 3.8; // 리허설 목표(심사기준_점검.md) — 넘으면 경고만

// ---------------------------------------------------------------- 질의응답 대비 (5분 구성 — 핵심 12 · 위험 5 · 시나리오 3, 2026-10-19 qa_plan)
// b: 보조 목록 — 'B7' 은 숨김 보조(덱 번호를 붙여 출력), '§screens' 처럼 § 뒤에 본편 key 를 쓰면 본편 번호로 바꾼다. core 는 그 문항이 합쳐진 핵심 문항(C1~C12), rubric 은 심사 항목
// 핵심 문항의 답(A_C1~A_C12)은 아래 CORE 표와, 그 핵심에 '같은 문장'으로 묶인 Q 가 한 상수를 읽는다(외울 답은 하나)
// 화면 번호는 [대괄호] 안에 둔다 — 말하지 않는 표시라 글자 수(nchar)에서 빠진다. 핵심 답은 '결론 한 문장 → 근거 하나 → 한계 또는 다음 한 줄'
const N10 = (k) => EDITION[10].no(k); // 10분판 본편 번호(대본·답의 화면 번호)
// 복지서비스 목록 샘플 건수(Q19) — app/matching.py load_services 가 스냅샷이 없을 때 읽는 파일. 공개 서버·녹화는 이 샘플
const N_WELFARE = WELFARE_N; // 8 — 같은 파일을 두 번 세지 않는다(WELFARE_N 과 한 값)
must(N_WELFARE > 0 && N_WELFARE < 50, `복지서비스 목록은 샘플(${N_WELFARE}건) — 실데이터 스냅샷이 아니다`);
// 단말 PIN 실패의 클라이언트별 잠금(한도, 창 초, 잠금 초) — 체크리스트 ③ '회장 와이파이 IP 하나' 경고에 쓴다(sessions.py)
const POS_CLIENT_LOCK = grab(/^POS_CLIENT_LOCK = \((\d+), (\d+), (\d+)\)/m, SESSIONS_PY, '단말 PIN 실패 클라이언트별 잠금').slice(1).map((v) => parseInt(v, 10)); // [20, 600, 120] — 잠금 120초(K3, 회장 NAT)
// 5번 대본이 예고하는 '9번'(은행 혼자 되돌리는 구멍)은 '아직 부족한 점' 의 본편 번호다 — 배분이 바뀌면 여기서 멈춘다
must(new RegExp(`구멍은 ${N10('limits')}번에서 말씀드립니다`).test(SAY.why10), "5번 대본의 '9번' 예고는 '아직 부족한 점' 의 본편 번호와 같다");
// ---- 핵심 12문항의 말할 답(A_C1~A_C12) — 숫자는 위 상수에서 읽는다. 80~110자(≈ 22~29초, 3.8글자/초) 목표, 120자 상한은 빌드가 막는다
// 은행 단독 구멍의 시험 2개는 시나리오 A(폐기된 자격 되살리기)·B(지어낸 번호로 발행)만 재현한다 — 영상 ③(15번 재연결)은 C(이전 증명을 살려 둔 채 옮김)라 '영상 ③을 시험으로 고정'이라고 말하지 않는다
must(BH.meta.tests.map((t) => t.scenario).join() === 'A,B' && BH.scenarios.find((x) => x.id === 'C').test === null, '은행 단독 구멍 시험 2개는 시나리오 A·B — 영상 ③의 C 는 시험 없음');
// C1 — 손익분기: 3인 인건비를 처음 넘는 몫은 대구로페이 한 지갑의 운영료 0.1%, 공개 체인이면 체인비 상한을 빼고 인건비에 못 미친다(대구체인 이식이 전제)
must(bizv('TAM-MEAL-0_1') < BX_L.team_year_krw && bizv('DRP-FEE-0_1') > BX_L.team_year_krw && bizv('DRP-NET-0_1-PUBLIC') < BX_L.team_year_krw
  && near(bizv('DRP-NET-0_1-PUBLIC'), bizv('DRP-FEE-0_1') - bizv('DRP-CHAIN-TOTAL-UPPER'), 1), 'C1: 전국 급식 0.1% < 3인 인건비 < 대구로페이 0.1% · 공개 체인이면 순수입이 인건비에 못 미침');
const A_C1 = `급식만으론 손익분기가 안 납니다. ${kor(BX_L.assumption.team)} 명 인건비 ${BX_L.display}을 처음 넘는 건 대구로페이 한 지갑의 운영료 ${BD.drp_fee_0_1}입니다. 공개 체인이면 체인비를 빼고 모자라서, 대구체인으로 옮기는 게 전제입니다. 서버 비용은 아직 안 셌고, 모두 합의 전 가설입니다.`;
// C2 — 실제 성능: 합성 데이터 · 숨기고 10분의 1(8번 화면과 같은 말) · 실데이터는 아직(docs/REALDATA.md) · 첫 결과는 검토 가게 수
const A_C2 = `실제 성능은 모릅니다. 합성 데이터에 부정을 직접 심었고, 부정을 숨기고 규모도 10분의 1로 줄이면 정지 권고는 ${FR_ALL}건 중 ${ST10_REC}건이었습니다. 실제 결제 데이터는 아직 못 받았고, 받아도 정답이 없어 첫 결과는 탐지율이 아니라 한 달에 사람이 볼 가게 수입니다.`;
// C3 — 왜 블록체인: 구멍(C5)은 묻지 않으면 꺼내지 않는다. '못 고친다'는 '공개 장부'를 붙여서만, 허가형 한 기관이면 DB와 같다는 한계로 닫는다
const A_C3 = `기관이 하나면 DB로 충분하지만, 여기선 구청과 은행이 다릅니다. 구청이 쓴 '끝났다'를 결제 때마다 장부 규칙이 직접 읽고, 공개 장부라 은행도 몰래 못 고칩니다.${RF.ok ? ' 시험망에 거절 기록도 있습니다.' : ''} 다만 한 기관이 노드를 다 돌리면 허가형도 DB와 같습니다.`;
const A_C3_BANK = `불신이 아니라 기록의 문제입니다. 은행 DB에 연동하면 구청의 '끝났다'를 지키는 게 은행 서버가 됩니다. 장부에 두면 결제 때마다 장부 규칙이 직접 읽고, 공개 장부라 은행도 몰래 못 고칩니다.${RF.ok ? ' 시험망에 그 거절 기록이 있습니다.' : ''}`;
// C4 — 은행 몫: 금액 이득 없음이 결론. 가맹점 수수료·충전금 이자는 설계상 갖지 않는다(사업화_계획.md 한 장 요약 2줄 · 예치 이자는 지자체 세외수입). iM뱅크의 2022 급식카드 이력은 꺼내지 않는다
const A_C4 = `금액으로 드릴 이득은 아직 없습니다. 은행 몫은 집행과 정산, 그리고 가게와 보호자 창구입니다. 대구로페이 발급·충전 창구가 이미 iM뱅크라, 한 지갑으로 묶으면 그 위에 얹습니다. 가게 수수료와 충전금 이자는 받지 않는 설계이고, 모두 합의 전입니다.`;
// C5 — 은행 단독 구멍: 결론(지금은 은행 혼자 된다) → 장부가 보장하는 것 → 영상 ③도 같은 함수 → 시험 2개는 A·B → 구청 승인으로 막겠다(계획)
const A_C5 = `지금은 은행 혼자 옮겨 붙일 수 있습니다. 장부가 보장하는 건 구청이 폐기한 증명으론 결제가 안 된다는 것까지이고, 영상 ③도 그 재연결 함수입니다. 은행 혼자 되살리기와 지어낸 번호 발행을 시험 ${BH_XFAIL}개로 재현해 두었고, 구청 승인 서명으로 막겠습니다.`;
// C6 — AI 의 몫(IF 조건을 뺀 비교, docs/ai/ablation_if.json): 정지 권고는 규칙, AI 는 검토 순서(PR AUC)
const A_C6 = `정지 권고는 규칙이 정하고, AI 이상치 모델은 누구를 먼저 볼지 정합니다. 이 모델을 빼도 정지 권고는 한 건도 안 바뀌었고, 부정을 숨기고 규모를 줄인 시험에서 순서 점수 PR AUC만 ${f2(ABL_AP10[0])}에서 ${f2(ABL_AP10[1])}로 떨어졌습니다. 합성 데이터 기준입니다.`;
// C7 — 누가 누르나: 기관을 먼저(구청 폐기 · 은행 담당자 정지 · AI 권고) → 정지 버튼의 조건(app/services/oversight.py — 결제 기록 열람 30분 · 메모·공개 사유) → 합성 숫자 → 배상 기준은 합의 전
must(FALSE_RECS === 0 && /VIEW_WINDOW = 30 \* 60/.test(read('app/services/oversight.py')), 'C7: 정상 가게 정지 권고 0번 · 정지는 결제 기록 열람 30분 안에만');
const DAEGU_REVIEW = Math.round(DAEGU.conditions.base.monthly_normal_review_point); // 73 — 검토 목록에 오르는 정상 가게(대구 단순 비례, 크기 감각용)
const A_C7 = `자격 폐기는 구청이, 가게 정지는 은행 담당자가 누르고 AI는 권고만 합니다. 정지 버튼은 결제 기록을 열어 보고 사유를 적어야 눌립니다. 합성 데이터에선 정상 가게 정지 권고가 ${fmt(NON_FRAUD_EVALS)}번 중 한 번도 없었습니다. 배상 기준은 기관과 정할 일이고 합의 전입니다.`;
// C8 — 공개 장부와 개인정보: '괜찮다'·'개인정보 0' 금지. 지급액(월 지원액 × 아동 수)으로 아이 수가 드러난다는 연결 경로를 말한다
const A_C8 = `괜찮다고 말씀드리지 않습니다. 장부에 이름과 소득은 없지만, 지갑 번호마다 금액과 가게, 시각이 남아 가명정보로 봅니다. 지급액으로 아이 수도 드러납니다. 지갑 번호를 바꿔 쓰는 방법과 허가형 장부는 법률 검토와 함께 정하겠습니다.`;
// C9 — 다음 3개월(보고서 그림 9-1 ①)과 바라는 것 — 대구체인 접속은 대구테크노파크(K-F14). 날짜·성과는 약속하지 않는다
const A_C9 = '다음 석 달 계획은 구멍을 막아 시험망에 다시 올리고, 배달앱 대구로의 결제 데이터 반출을 신청하고, 기관 협의와 법률 검토를 시작하는 것입니다. 은행에는 원화 정산 검토를, 대구테크노파크에는 대구체인 접속 정보를 부탁드립니다. 합의된 건 아직 없습니다.';
// C10 — 경쟁: 가격으로 싸우지 않는다(0원 입찰은 가맹점 수수료로 회수 — C-F13) → 차이 → 해자는 아직 없다
const A_C10 = "가격으로는 못 이기고, 가격으로 싸우지도 않습니다. 0원 입찰은 가게 수수료로 메우는 구조인데, 저희는 가게 0원이 목표입니다. 차이는 결제 때마다 장부가 구청의 자격과 폐기를 직접 본다는 점입니다. 해자는 아직 없고, 첫 시범 실적이 해자여야 합니다.";
// C11 — 아이 혼자 결제: 지금은 못 한다(결제는 보호자 폰 승인 — app/services/payments.py). 실물 카드·QR 은 후보일 뿐(설계 전), 현행 카드 병행은 팀 가정
const A_C11 = '지금은 못 합니다. 결제를 보호자 폰이 승인하는 방식이라, 아이 혼자서나 폰이 없는 가정은 쓸 수 없습니다. 아이용 실물 카드나 QR은 후보일 뿐 아직 설계 전입니다. 그래서 시범도 지금 카드와 함께 쓰는 걸 전제로 합니다.';
// C12 — 원화 정산: 결론(원화는 안 움직인다)을 맨 앞에 — 은행 콘솔은 모의 이체 번호(app/services/payments.py), 시험망 정산 1건(testnet_reinforce.json)
const A_C12 = `원화는 아직 움직이지 않습니다. 장부에서 가게 몫을 정산하면 은행 콘솔엔 모의 이체 번호만 남${RF.ok ? `고, 시험망에선 ${fmt(RF.stl.amount)}원 1건을 정산했습니다` : '습니다'}. 실제 송금과 주기, 대사는 은행 시스템과 설계할 몫이고, 선불 해당 여부도 법률 검토 전입니다.`;
must(/모의이체-/.test(read('app/services/payments.py')), 'C12: 은행 콘솔의 정산은 모의 이체 번호');
must(AM_C10.auc.anomaly_pct.ap > AM_C10.auc.rule.ap, 'Q6: 숨긴 조건에서 AI 점수만의 PR AUC 가 규칙만보다 높다');
const MEMO_Q6 = `'AI' = Isolation Forest(IF). 근거는 docs/ai/ablation_if.json(scripts/eval_if_ablation.py — 탐지기는 그대로, '규칙만' 판은 비교용): 합성 ${ABL_S.conditions}·레드팀 ${ABL_R.conditions}조건 모두 IF 조건을 빼도 정지 권고(합성 ${fmt(ABL_S.suspend_tp.current)}/${fmt(ABL_S.positives)} · 오권고 0)와 검토 목록이 같다 — 규칙을 채운 가맹점은 모두 이미 IF 상위 ${IF_PCT} 안(최저 백분위 ${ABL_S.rule_eligible_min_anomaly_pct}). PR AUC(운영 순서 → IF 를 뺀 운영 순서 — 등급 + 규칙 점수, 이유 없는 곳은 동률) 중앙값 ${f2(ABL_S.ap_median.current)} → ${f2(ABL_S.ap_median.rule_only)}, 숨기고 10분의 1 ${f2(ABL_AP10[0])} → ${f2(ABL_AP10[1])}(${N10('ai')}번 아래 줄의 'AI 점수만 ${f2(AM_C10.auc.anomaly_pct.ap)}'과 B23 의 '규칙 점수만 ${f2(AM_C10.auc.rule.ap)}'은 점수 하나로 줄 세운 다른 셈 — 이 '빼면' 비교와 섞어 말하지 않는다), 레드팀 기본 ${f2(ABL.headline.redteam_r1.ap_by_condition ? ABL.headline.redteam_r1.ap_by_condition.redteam_base.current : 0)} → ${f2(ABL.headline.redteam_r1.ap_by_condition ? ABL.headline.redteam_r1.ap_by_condition.redteam_base.rule_only : 0)}. 다만 IF 순위의 몫은 지금 운영에 거의 안 쓰인다 — '참고'(IF 상위인데 이유 없음) 등급은 검토 목록에 오르지 않아 숨김 10%에서 부정 ${ABL_NOTE_FRAUD}곳(카드깡·쪼개기)이 정상 가게와 함께 '참고'에 머문다. 점수별 순위(규칙 점수만 ${f2(AM_C10.auc.rule.ap)} · AI 점수만 ${f2(AM_C10.auc.anomaly_pct.ap)} · 운영 순서 ${f2(lvl(AM_C10).ap)})는 B23, 운영 순서가 AI 점수보다 낮은 이유는 Q27. 외부 데이터를 물으면 Q25(B24). 모두 합성 데이터 기준.`;
const A_Q25 = `합성 데이터를 만드는 데가 아니라 방법 점검에 썼습니다. 라벨 있는 공개 사기 데이터 ${X_FAMILIES}종(${korN(X_GEN_FAMILIES)}은 생성기 데이터)에서 같은 방법은 PR AUC가 지도학습보다 낮았고, 가장 닮은 Sparkov에선 금액만 본 기준선보다도 낮았습니다. 다른 도메인이라 저희 성능이 아닙니다.`;
const A_Q26 = `건수와 심야 비율은 공식 집계 쪽으로 옮겼지만 심야는 아직 낮고, 미사용 비율과 집행액은 1회 ${fmt(PER_PAY)}원 한도 구조로 맞출 수 없어 오히려 멀어졌습니다. 그래서 현실과 같다고 하지 않고, 분포를 옮겨도 지표가 무너지지 않는지만 봤습니다.`;
const A_Q27 = `맞습니다. 운영 순서는 이유가 붙은 가게를 먼저 올려 24시 편의점 같은 정상 가게가 앞에 섭니다. 정지 권고만 앞에 두고 나머지를 AI 순위로 놓으면 합성 데이터 기준 ${f2(DIAG10.ap)}이지만 결과를 본 뒤 잰 것이라, 새 수법으로 따로 재고 바꾸겠습니다.`;
const A_Q28 = '탐지기를 만들지 않은 별도 AI 세션이 부록만 보겠다고 선언하고 수법을 먼저 커밋한 뒤 평가했습니다. 같은 계열 모델이라 상식이 겹치고 지시문에 건수 힌트도 있어 하한으로만 쓰고, 사람 외부인 재시험이 다음 과제입니다.';
const A_Q29 = '카드 맡기기는 같은 지갑이 같은 가게에서 매일 같은 시각·금액으로 결제하는 규칙성을, 카드 대여는 평소 동네와 먼 결제를 봐야 잡힙니다. 지금 특징엔 없어 다음 라운드 후보이고, 고치면 새 작성자의 새 수법으로 다시 잽니다.';
const A_Q30 = `합성 데이터의 PR AUC ${f2(lvl(AM_C10).ap)}은 한 달 ${SCORED_PER_MONTH}곳 중 ${FRAUD_PER_MONTH}곳이 부정이라는 가정 위의 값입니다. 1곳으로 줄이면 ${f2(PS10['level:ap'].mean)}로 떨어지고 검토 목록 정밀도도 낮아집니다. 그래서 정밀도보다 사람이 볼 정상 가게 수, 한 달 ${REVIEWS_PER_MONTH}곳을 함께 말합니다.`;
// Q31 — Claude API 로 만든 라벨 데이터로 지도학습(B26 · docs/ai/llm/train_eval.json). Claude 를 미세조정한 것이 아니다
const A_Q31 = `네, Claude 자체가 아니라 Claude가 탐지기를 보지 않고 쓴 부정 시나리오 ${L_GEN}개 합성 라벨로 모델을 학습했습니다. 놓친 맡기기·대여도 잡혔지만 Claude가 그 설명을 보고 근처 시나리오를 써서 처음 보는 수법 시험은 아니고, 규모 지름길도 섞여 운영엔 안 넣었습니다.`;
const FIRST_COMMIT = '2026-09-17'; // git log --reverse 첫 커밋(Q23)
const DECK_DATE = '2026-10-15'; // 이 자료의 기준 날(Q23 '약 N주' 의 끝점 — 결정적 빌드를 위해 Date.now() 대신 상수. 대본을 다시 손볼 때 갱신)
const WEEKS = Math.round((Date.parse(DECK_DATE) - Date.parse(FIRST_COMMIT)) / (7 * 864e5)); // 4
must(WEEKS >= 3 && WEEKS <= 12, `개발 기간 ${WEEKS}주 — DECK_DATE(${DECK_DATE}) 가 첫 커밋 뒤 3~12주 안에 있다`);
const CHAK_GOVS = grab(/(\d+)여 지자체/, BX.alternatives.find((x) => x.id === 'chak').what, "'착' 지자체 수")[1]; // 80 — 2023 기사
const FRAUD_MIN_TX = MIN_TX; // 같은 값(app/fraud.py MIN_TX — '판정 최소 결제 수'에서 이미 읽음) — 두 번 읽지 않는다
const FRAUD_WINDOW_LINE = lineNo(FRAUD_PY, /timedelta\(days=30\)/, '부정탐지 분석 창(30일)');
const LIVE_FALLBACK = DEMO_HOST
  ? `(라이브 요청 시) 공개 시연 서버(${DEMO_HOST} — §closing의 QR · B27) → 안 되면 같은 브랜치 로컬 서버 /app · /admin · /pos → 그것도 안 되면 §screens 캡처와 B18`
  : '(라이브 요청 시) 발표 노트북의 같은 브랜치 로컬 서버 /app · /admin · /pos → 안 되면 §screens 캡처와 B18 · 공개 시연 서버는 배포 준비(주소 발표 전 입력 — B27)';
const QA = [
  { core: 'C3', rubric: 'A2', q: "은행 DB에 '끝났다' 칸 하나 두면 되지 않나요? 왜 블록체인입니까?", a: A_C3, b: ['§why', 'B2', 'B3', 'B10', '(허가형이면 DB와 같은가) B9'], memo: "C3 과 같은 문장(한 상수). 은행 심사위원이 물으면 C3 은행용 답('불신이 아니라 기록의 문제입니다'로 시작)으로 답한다. 은행 혼자 되돌리는 구멍은 묻지 않으면 먼저 꺼내지 않는다(되물으면 C5). '못 고친다'는 '공개 장부'를 붙여서만 — 한 기관이 노드를 다 돌리는 허가형이면 DB와 같다(B9). 나머지 기능은 은행 서버로도 된다는 말은 본편 5번에 있다." },
  { core: 'C5', rubric: 'A2', q: '은행이 혼자 되돌릴 수 있다면 블록체인 의미가 있습니까? 탈중앙입니까?', a: A_C5, b: ['§limits', 'B5', 'B4', 'B6'], memo: `C5 와 같은 문장(한 상수). 묻는 말이 '탈중앙입니까?'면 '탈중앙은 주장하지 않습니다'를 먼저 붙인다. 시험 ${BH_XFAIL}개는 시나리오 A(폐기된 자격 되살리기)·B(지어낸 번호로 발행)만 재현하고, 영상 ③(15번 재연결)은 C(이전 증명을 살려 둔 채 옮김 — 시험 없음)다. 설계(팀 확정 · 기관 합의 전, 계약은 아직 그대로): C1 지급·재연결에 구청 EIP-712 승인 · C2 재연결 전 이전 증명 폐기 확인 · C3 가게 등록·복구는 대구시 — 가스는 결제 그대로 · 지급 +${BH_GRANT_PCT} · 재연결 +${BH_REBIND_PCT}(로컬 시험 사본 기준 추정, docs/presentation/design_bank_hole.json). 고친 뒤에도 은행·구청 두 기관 담합은 못 막는다 — '어느 한 기관도 혼자서는 발행·이전·폐기 해제를 할 수 없다'는 고쳐서 다시 배포하고 시험 ${BH_XFAIL}개의 xfail 표시를 지운 뒤에만 말한다.` },
  { core: 'C8', rubric: 'A2 · B2', q: '공개 장부면 누가 어디서 밥을 먹었는지 보이지 않습니까?', a: '이름, 소득, 아이 정보는 없지만 이름 대신 쓰는 지갑 번호의 지원 금액, 결제한 가게, 시각은 보입니다. 가명정보라서 개인정보가 없다고 말하지 않습니다. 기간마다 지갑 번호 바꾸기, 장부에 남는 번호 줄이기, 허가받은 기관만 보는 장부를 검토하고 법률 검토를 받겠습니다.', b: ['B7', 'B9'], memo: '"어디까지 보이나"를 되물을 때의 보충.' },
  { core: 'C1', rubric: 'C1 · C2', q: '운영 비용은 얼마이고, 누가 냅니까? 사업성은 있습니까?', a: `결제 한 건 ${BD.pay_krw_spoken}, 10만 원당 ${PER_100K}이고 은행이 내는 설계입니다. 급식만으론 운영료가 ${BD.seogu_fee_0_1}이고, 대구로페이 한 지갑도 ${BD.drp_fee_0_1}이라 3인 인건비에 ${BE_PCT} 이상이 듭니다. 복제가 손익의 전제이고, 은행 컨소시엄은 가설이라 참여·배분·규제 모두 합의 전입니다.`, b: ['B20', 'B21'], memo: `(누가 내나를 물으면) 지자체·은행·시민 0원·가게 0원 목표가 첫 문장. 운영료율 ${FEE_PCT}는 부산 동백전 2022 조건(부산은행 '수익 안 내겠다' — 운영비 포함 총수입 기준율), 대구로페이 ${BD.drp_base}은 2026 발행 계획. 수익 구조: ${BX_REV}(대구로페이 발급·충전 창구가 iM뱅크·iM샵 — 한국경제 2025-07-29 · K-F16, '운영대행' 계약 형태는 원문 미확인이라 '발급·충전 은행'이라 부른다 · 컨소시엄은 아직 없는 가설 — docs/presentation/data/business_extra.json). 3인 운영팀 인건비 ${BX_L.display}(2025년 적용 SW기술자 평균임금 응용SW개발자 월 ${fmt(BX_L.monthly_krw)}원 × 3 × 12, 가정) = 대구로페이 한 지갑 운영료의 ${(BE_SHARE * 100).toFixed(1)}% — 운영료 0.1%는 부산 선례상 운영사의 총수입(서버·고객센터·인원 포함)이라, 대구 한 지갑만으론 인건비도 대기 어렵다. 다른 사업·광역시 복제(넓히는 길 ②③)가 손익의 전제. 체인 비용은 ${PRICE_DATE} 단가 스냅샷. B11은 가스 실측·재배포 조건만(원화 환산은 B20).` },
  { core: 'C2', rubric: 'A1', q: `부정을 직접 심고 직접 잡았으니 ${FR_ALL}건 모두 잡은 건 당연하지 않습니까?`, a: A_C2, b: ['B16', 'B25', 'B23', 'B13', '(실데이터 경로) §limits'], memo: `C2 와 같은 문장(한 상수). 숨긴 조건의 ${ST10_REC}건은 모두 월말 몰아 쓰기였다(B16). (블라인드 레드팀을 되물으면) 탐지기를 만들지 않은 같은 계열 모델(Claude)의 별도 세션이 특징을 보지 않겠다고 선언하고 낸 수법이고 — 금지 파일이 든 전체 체크아웃 위에서 선언으로만 눈가림(docs/ai/redteam.json prompt_caveats) — 선커밋으로 순서를 지켰다(사람 외부인 재시험은 다음 과제 — Q28). 잡힌 둘(${RT_AXES.join('·')})은 부록에 드러난 축이고, ${RT_BORDER.join('·')}는 평가자 판정 경계라 빼면 ${korN(RT_N_STRICT)} 중 ${korN(RT_HIT_STRICT)}. 놓친 둘은 카드 맡기기·카드 대여(Q29). 정상 가게 정지 권고는 레드팀에서도 ${AI_FP_ALL}.` },
  { core: 'C6', rubric: 'A1', q: '그게 AI입니까? 이상치 모델을 빼면 무엇이 달라집니까?', a: A_C6, b: ['B15', 'B23', 'B25', '(외부 데이터를 물으면) B24 — Q25', '(복지 매칭이 이어지면) B12 — Q19'], memo: MEMO_Q6 },
  { rubric: 'A1', q: '부정업자가 탐지 기준을 알면 피해 가지 않습니까?', a: `피해 갑니다. 한도보다 조금 적은 8천 원대로 쪼개면 처음엔 ${frac(EVA_OLD.split_reviewed)[1]}번 중 한 번도 못 잡았습니다. 그래서 한 자리에서 아이 수에 비해 너무 많이 결제하면 보게 했더니 ${num(EVA_NEW.split_reviewed)}번 모두 검토 목록에 올랐지만, 숨기면 다시 떨어집니다. 그래서 자동 차단이 아니라 사람이 볼 목록으로 씁니다.`, b: ['B17', 'B16', 'B25'], memo: `특징을 보지 않기로 선언한 별도 AI 세션이 만든 새 수법(블라인드 레드팀 — 선언에 기댄 눈가림, C2 되물음)은 ${korN(RT_N)} 중 ${korN(RT_HIT)}만 검토 목록에 올랐고 잡힌 것도 부록에 드러난 축뿐이었다(B25) — '기준을 모르고 만든 수법도 빠져나간다'는 증거로 쓴다. 대책은 Q29.` },
  { core: 'C7', rubric: 'A1 · C1', q: 'AI가 잘못 짚어 멀쩡한 가게가 정지되면 누가 책임집니까? 가게가 해명할 절차는 있습니까?', a: A_C7, b: ["§screens(iM뱅크 콘솔 '소명 접수 대기' 칸)", "B15 '사람의 역할'", 'B23', 'B18'], memo: `C7 과 같은 문장(한 상수). AI 심사위원이면 C7 AI용 답(95% 상한 월 약 ${Math.round(DAEGU_SUS_UP)}곳 · 검토 목록 월 약 ${DAEGU_REVIEW}곳을 먼저), 구청 잘못 폐기를 물으면 C7 공공용 답(Q54). 소명 접수 칸은 은행 콘솔에 구현했고 절차는 기관 검증 전. 오권고율 정확 구간 상한 ${(op(AM_BASE, 'suspend').fpr_ci_exact[1] * 100).toFixed(2)}% × 대구 가맹점 ${fmt(DAEGU.merchants)}곳(D-F18) = 월 약 ${DAEGU_SUS_UP}곳 — 판정 대상 비율·업종이 달라 크기 감각용 단순 비례(docs/ai/metrics.json daegu_scale). 정지 권고 정밀도 1.00 은 분모가 작으면(레드팀 9/9) 95% 하한이 ${f2(RT_BA.operating_points.suspend.precision_ci_exact[0])}까지 내려간다.` },
  { rubric: 'A1', q: 'AI 복지 안내가 틀린 서비스를 알려 주면요? 보호자 사연은 어디로 갑니까?', a: '목록 밖 답은 버리고 금액·기준은 지어내지 않게 했습니다. AI는 미리 넣어 둔 복지 서비스 목록 안에서만 고르고, 최종 자격은 담당 부서가 확인합니다. 사연은 지원 찾기에만 쓰이고 증명이나 장부에 들어가지 않으며, 외부 AI로 보내는 동의 절차는 실서비스 전 과제입니다.', b: ['B12'] },
  { rubric: 'C1', q: '정말 낙인이 없어집니까? 그 지갑을 꺼내는 것 자체가 표시 아닙니까?', a: '완전히는 아닙니다. 단말에 급식카드 같은 표시는 없지만, 지금은 지원금 전용 결제라 가게는 알 수 있고, 지원 가정만 쓰는 지갑이면 지갑이 곧 표시입니다. 지역화폐와 한 지갑으로 묶는 건 계획이고, 아이가 혼자 결제하는 방식도 아직 설계 전입니다.', b: ['B19', 'B7', 'B18'] },
  { rubric: 'A2', q: '시연은 정말 블록체인 위에서 돈 겁니까? 지금 확인할 수 있습니까?', a: RF.ok
    ? `네. 조회 사이트에서 지금 열 수 있습니다. ${RF_MD} 보강에서 서구청 계정을 따로 두고, 폐기된 증명과 정지된 가게 결제를 장부가 거절한 기록 ${RF.nRev}건과 정산 1건을 남겼습니다. 다만 대구시와 은행은 아직 한 계정입니다.`
    : '네. 공개 시험용 블록체인에 남은 기록을 지금 조회 사이트에서 열어 보여 드릴 수 있습니다. 다만 세 기관 역할을 열쇠 하나로 돌렸고, 거절은 장부 규칙을 미리 돌려 본 결과라 규칙이 내지만 장부에 보내지 않아 기록은 없습니다.', b: ['B10'], memo: `${RF.ok ? `보강 회차(${RF.date} ${RF.t0}~${RF.t1} KST, 블록 ${RF.blocks}, 같은 배포 — docs/deck/testnet_reinforce.json · testnet_evidence.md 끝 표): 서구청 관리 계정 ${RF.ctlBefore.slice(0, 6)}…→${RF.ctlAfter.slice(0, 6)}…(대구시 역할이 교체) · 새 계정이 폐기 · 폐기 증명 결제 거절 ${shortHash(RF.rev.hash)}(${RF.rev.revert.error}) · 정지 가게 결제 거절 ${shortHash(RF.sus.hash)}(${RF.sus.revert.error}) · 정산 ${shortHash(RF.stl.hash)}. 거절 거래는 status 0 으로 블록에 남고 수수료가 든다. 서구청 키는 운영 키에서 유도해 장부 위 권한만 나뉘었고 키 보관은 나뉘지 않았다 — 물으면 그대로 말한다. 영상 회차의 거절은 여전히 미리 돌린 결과라 기록이 없다. ` : ''}영상 회차 해시의 Polygonscan 링크와 docs/deck/testnet_evidence.md 링크를 미리 열어 둔다. 계약 소스를 검증·공개하지 않아 조회 사이트에는 함수 이름이 풀리지 않은 원시 값이 보일 수 있다 — 열기 전에 그렇게 말한다. 자동 점검은 제안요약서 제출 시점 124개, 지금 ${TESTS}개(pytest --collect-only, 실제 브라우저 E2E ${TESTS_E2E}개 — Safari용 ${TESTS_E2E_WEBKIT}개는 WebKit 있을 때만 — · 교차 검증 3개 포함). README 의 '255개 · E2E 14개'는 예전 값이라 인용하지 않는다. 공개 시연 서버의 거래는 로컬 장부라 Polygonscan 에 없다 — 조회할 수 있는 것은 시험망 기록 ${SUM.tx_count}건${RF.ok ? ` · 보강 ${RF.n}건` : ''}과 영상 회차뿐(Q36).` },
  { rubric: 'A2', q: '기관 사이 반영이 늦다는 근거가 있습니까? 실제로 적용하려면 무엇이 남았습니까?', a: '현행 급식카드에서 기관끼리 정보를 주고받는 방식은 아직 조사하지 못했습니다. 저희 주장은 장부가 따로일 때의 구조에 대한 것이고, 대구시와 은행 확인이 첫 단계입니다. 대구체인 접속 정보와 실제 결제 데이터도 기다리는 중이고, 블록체인이 멈추면 지금은 결제가 안 됩니다.', b: ['B4', 'B18', 'B9'] },
  { rel: 'C1', rubric: 'C1', q: '현행 급식카드보다 정말 쌉니까? 대구시가 지금 얼마를 내는지 아십니까?', a: `계약 조건이 비공개라 현행보다 싸다고 말하지 않고, 지자체가 새로 낼 돈의 자릿수만 드립니다. 지역화폐 운영대행 ${FEE_RANGE_PCT}, 저희 기본값 ${FEE_PCT}입니다. 가게 수수료 0원이 목표이고, 급식카드 고유 요율은 미확인이라 영세 체크카드 요율 ${CARD_FEE_PCT}로 셌습니다.`, b: ['B20', 'B21'], memo: `비교는 변동비(체인) vs 총 운영비라 자릿수 참고만(카드형 지역사랑상품권 10만 원당 ${CARD86}원은 B20). 0%는 가맹점 수수료로 회수하는 경우(인천e음) — 저희는 택하지 않음. 가맹점 수수료 0원은 원화 정산 설계 전이라 목표이고, 연 ${MERCHANT_FEE_SAVED} 원은 서구 예산 × 영세 체크카드 ${CARD_FEE_PCT}(C-F01) — 급식카드가 체크카드형인지, 고유 요율이 얼마인지는 출처가 없다.` },
  { rel: 'C8', rubric: 'C2', q: '토큰이 선불전자지급수단이나 가상자산이면 사업 구조가 바뀌지 않습니까?', a: '바뀝니다. 선불이면 전자금융거래법 등록과 충전금 별도관리가 붙고, 발행 주체가 은행인지에 따라 면제 여부가 갈립니다. 가상자산 해당 여부와 은행의 가스용 코인 보유도 쟁점이라, 허가형 대구체인으로 옮기는 게 답일 수 있습니다. 모두 법률 검토 전입니다.', b: ['B22', 'B9'], memo: '조문은 전자금융거래법 2조 14호·28조 2·3항, 가상자산이용자보호법 2조 1호·시행령 2조, 개인정보보호법 2조 1호·21조·22조의2. 지역사랑상품권법 운영대행 위탁 조항(조문 번호는 검토 때 확인) — 팀 법인 단독 운영대행 불가 시 은행 컨소시엄 전제. 대구체인 이식은 가상자산 쟁점만 풀고 운영대행 자격·선불 쟁점은 그대로. 모두 법률 검토 전.' },
  // ---- Q15~Q22 신설 (심사기준_점검.md 5절)
  { rubric: 'A2', q: '모바일 신분증 · DID 지갑 · 지역화폐 앱(대구로페이) · 현행 급식카드와 무엇이 다릅니까?', a: "모바일 신분증은 '누구인지'만, 지역화폐 앱은 '돈'만, 현행 급식카드는 자격과 돈이 카드 한 장입니다. 저희는 구청이 서명한 자격 증명과 지정 가게 전용 지원금을 나눠 들고, 자격 종료 확인을 장부 규칙으로 묶습니다. 본인확인은 모바일 신분증을 그대로 쓰는 전제입니다.", b: ['§why', 'B3'], memo: '표준 호환은 README 의 교차 검증 사실만 — DID 일반론은 주장하지 않는다.' },
  { rubric: 'B2', q: '실제 서비스로 쓰려면 무엇이 남았습니까? 폰을 잃어버리거나, 가게가 억울하게 정지되거나, 정산은 어떻게 합니까?', a: `폰을 잃으면 구청이 본인 확인 뒤 남은 돈만 새 폰으로 옮기고, 가게가 소명하면 정지를 풀며 정지 중 정산은 보류합니다. 사람별 화면에 구현했고 ${DEMO_URL ? '공개 시연 서버에서 보실 수 있습니다' : '노트북에서 바로 보여 드릴 수 있습니다'}. 남은 것은 은행 혼자 되돌리는 구멍, 실제 본인확인과 원화 정산 연동, 기관별 열쇠입니다.`, b: ['§screens', 'B18', '(체인이 멈추면?) 지금은 결제가 안 되고 오프라인 대비는 미구현 — 현행 카드 병행 기간을 전제', LIVE_FALLBACK], memo: '예전 ★6 은 묻는 칸마다 나눠 답한다 — 억울한 정지·구청 잘못 폐기는 C7, 원화 정산·어디가 먼저 터지나는 C12, 기관별 열쇠는 R1. 이 문장은 예외 절차를 한 번에 물을 때(남은 것 셋을 먼저 — "예외 절차는 구현했다"로 시작하지 않는다). 분실 시연은 Q32 메모.' },
  { core: 'C11', rubric: 'B2', q: '스마트폰이 없는 아이, 디지털이 서툰 보호자는 어떻게 합니까?', a: A_C11, b: ['B18', '§limits'], memo: "C11 과 같은 문장(한 상수). (조부모·디지털이 서툰 보호자를 물으면) '정부 조사의 미사용 원인에 사용방법 미숙지도 있어, 먼저 풀 과제로 봅니다.'(D-F06 note) — 실물 카드·QR 이 분실과 계산대 낙인을 어떻게 풀지는 구청과 정할 일. 후보(실물 카드·QR)는 구현·검증한 것이 아니다 — '설계 전'을 먼저 말한다. 장부 쪽 바뀜은 없다(결제 서명 주체만 다름). 9번 ④ '아이 혼자 결제는 설계 전'과 같은 말." },
  { rel: 'C1', rubric: 'C1 · C2', q: '신한카드가 운영 중인데 대구시·iM뱅크가 왜 바꿉니까? 대구로페이는 누가 언제 결정합니까?', a: `현행보다 싸다고는 말하지 않습니다. 이유는 자격과 돈을 나눠 계산대 낙인을 줄이고, 구청 결정이 다음 결제부터 닿고, 발급·사용처·잔액 통제가 장부에 남는 것입니다. 정부 개선안이 ${GOV.govs}개 지자체에 적용될 시점이고, 대구로페이 결정은 대구시 몫이며 합의 전입니다.`, b: ['B21', 'B22'], memo: `iM뱅크 선례(${IM_PRIOR}까지 급식카드 운영사 · 대구행복페이 운영대행 계약 ${IM_PAY_YEARS[1]}~${IM_PAY_YEARS[2].slice(2)} — 발행은 2023년 중단, 후속이 대구로페이)는 화면에 없고 물으면 먼저 '발행 중단 2023'까지 말한다. '${GOV.govs}개 지자체 시스템이 바뀐다'는 팀 해석(정부 개선안은 발급 등록 의무화·자격변동 알림 개선·결제제한 확대). 대구로페이 운영대행 계약 주기는 미확인이라 '창이 언제 열리는지 모른다'고 답한다. 2022년 교체 사유는 "대구은행과 합의를 이루지 못해"까지만(C-F10 note, 매일신문 2022-07-28) — 그 이상은 추측하지 않고 "그래서 이번엔 구청·대구시·은행이 같은 장부를 보는 구조"로 잇는다(Q49). 수익 구조는 ${BX_REV} — 은행과 경쟁하지 않고 함께 컨소시엄을 꾸리는 그림이지만 컨소시엄은 아직 없다(B21).` },
  { rel: 'C6', rubric: 'A1', q: '복지 매칭에서 AI가 실제로 하는 일은 무엇입니까? 목록은 실데이터입니까, 맞는지 평가했습니까?', a: `키가 있으면 AI가 보호자 사연을 읽고 미리 걸러 둔 후보 안에서만 고르고, 보여 줄 사실도 고정 항목 안에서 정합니다. 다만 녹화·공개 서버는 규칙이고, 목록은 샘플 ${N_WELFARE}건이며, 실제 호출 기록과 매칭 품질 수치는 아직 없습니다.`, b: ['B12', "§after '쓴 데이터 · AI' 띠"], memo: `복지서비스 목록은 ${N_WELFARE}건 샘플(build_deck.js 가 data/samples/daegu_welfare_services.sample.json 의 records 를 센 수 — app/matching.py load_services 가 스냅샷이 없을 때 읽는 파일). 녹화(영상 ①)와 공개 서버(render.yaml MATCHING_ENGINE=${PUB.matching})는 규칙 기반이라 'AI 가 골랐다'고 말하지 않는다(Q38). Claude 호출 기록·매칭 정답지는 저장소에 없다 — 부정탐지 쪽 평가(Q5·Q6)와 섞어 말하지 않는다.` },
  { core: 'C2', rubric: 'A1 · C2', q: '실제 결제 데이터는 언제, 어떻게 쓰고 개인정보는 어떻게 합니까?', a: '대구 빅데이터활용센터의 대구로 결제 반출본을 받으면 정한 열만 읽고 회원 식별값은 가명으로 바꾸며 결과는 집계만 남깁니다. 설정 두 줄만 바꾸면 돌아갑니다. 아직 파일은 받지 못했고, 실데이터엔 정답이 없어 탐지율 대신 한 달에 사람이 봐야 할 가게 수를 봅니다.', b: ['B18', "README '실데이터 전환' 행 · docs/REALDATA.md"] },
  { rel: 'R3', rubric: 'C1', q: '구청·은행 담당자 일이 늘지 않습니까?', a: '줄어든다고 말씀드리지 못합니다. 구청은 가구마다 발급 승인과 폐기 사유를 직접 누르고, 은행 담당자는 검토 목록의 가게를 열어 보고 정지를 정합니다. 시연은 구청 판정이 고정값이라 업무량은 재지 않았고, 현행 조사 뒤에 말씀드리겠습니다.', b: ['§screens(iM뱅크 콘솔)', '§after ③④ 캡처'] },
  { rubric: 'B2', q: '현행 사회보장정보시스템(행복e음)과 어떻게 연결합니까?', a: '시연에서 구청의 자격 판정은 고정값입니다. 실서비스는 사회보장정보시스템 판정 결과를 받아 증명을 발급하는 구조를 전제하며, 그 연결 방식과 현행 급식카드의 기관 간 연동은 아직 조사하지 못했습니다. 대구시·구청 확인이 첫 단계입니다.', b: ["B18 '모의' 칸", 'B4'] },
  // ---- Q23·Q24 신설 (재채점 — 팀·개발 과정, 가게 정산)
  { rubric: 'D', q: '팀 구성과 역할, 개발 기간, 외부 도움(AI 코딩 도구 포함)은 어떻게 됩니까?', a: `1인 팀입니다. 설계·구현·문서를 제가 맡았고, 첫 커밋 ${FIRST_COMMIT.slice(5, 7).replace(/^0/, '')}월 ${FIRST_COMMIT.slice(8).replace(/^0/, '')}일부터 이 자료 기준 약 ${WEEKS}주입니다. 코드와 문서 작성에 AI 코딩 도구를 썼고 저장소 이력에 공동 저자로 남아 있습니다. 은행·대구시와는 합의 전이고 기관 자문은 아직 없습니다.`, b: ['B18', '저장소 커밋 이력(첫 커밋 ' + FIRST_COMMIT + ')'], memo: '인원·기간·도구는 저장소 커밋 이력 기준(AI 도구는 커밋 공동 저자 표기) — 사실대로만. 교수 멘토링이나 외부 자문을 받은 것이 있으면 그 사실을 더해 말하고, 없으면 "없다"고 한다. 숨기지 않는다.' },
  { core: 'C12', rubric: 'C1 · B2', q: '가게는 언제 어떻게 원화를 받습니까? 정산 주기·주체·수수료는요?', a: A_C12, b: ['B10', 'B20', '§screens', 'B18'], memo: `C12 와 같은 문장(한 상수) — '장부 안 정산은 구현했다'로 시작하지 않는다(원화가 도는 것처럼 들림). 은행 콘솔의 일괄 정산과 단말의 정산 내역은 있고, 가게 수수료 0원은 목표. ARCHITECTURE.md L11 — 장부의 정산 함수는 정지 가맹점도 받는다(보류는 앱 규칙). ${RF.ok ? `시험망 정산은 보강 회차 1건(${shortHash(RF.stl.hash)}, ${fmt(RF.stl.amount)}원 — 정산 대기액이 0원이 됨)뿐이고 잔액 회수(소각)는 시험망에서 돌리지 않았다(본편 '아직 부족한 점' ④).` : "가맹점 정산·잔액 회수는 시험용 블록체인에서 돌리지 않았다(본편 '아직 부족한 점' ④)."} 원화 송금 주체·주기·수수료는 은행과 합의 전.` },
  // ---- Q25~Q30 신설 (AI 검토 반영 — 외부 데이터 · 합성 대 현실 · 운영 순서 · 블라인드의 한계 · 놓친 수법 · 유병률)
  { rubric: 'A1', q: '외부 데이터(캐글 등)로 검증했습니까? 그 숫자가 이 탐지기의 성능입니까?', a: A_Q25, b: ['B24', 'B23'], memo: `creditcard(실거래 PCA): 같은 방법 ROC ${f2(X_OURS.roc_auc)} · PR ${f3(X_OURS.ap)}, 지도 ${f2(X_LR.roc_auc)} · ${f2(X_LR.ap)}. Sparkov 거래: 우리 PR ${f3(X_CMP('sparkov').ours.ap)} < 금액만 ${f3(X_CMP('sparkov').trivial.ap)}. Sparkov 가맹점-월(탐지기 그대로): ROC ${f2(X_MM.roc_auc)} < 평균 금액만 ${f2(X_CMP('sparkov_mm').trivial.roc)}, 정지 권고 전체 월 ${X_CMP('sparkov_mm').suspend_all_months.flagged}건 중 정답 ${X_CMP('sparkov_mm').suspend_all_months.tp} — 양성이 도난 카드가 쓰인 가맹점이라 공모와 다르지만 일반화 근거로도 쓰지 않는다. BAF(계좌 개설)는 비상업 라이선스라 결과도 개수 집계도 덱에 싣지 않고 보고서에만(위 ${X_FAMILIES}종은 BAF 제외 — 보고서는 ${X_FAMILIES_ALL}종). 받은 경로 ${ACQ_N}곳 모두 인증 없이 다시 받아 sha256 일치(Kaggle 자격 증명 안 씀).` },
  { rel: 'C2', rubric: 'A1', q: '가짜(합성) 데이터가 현실과 얼마나 다릅니까?', a: A_Q26, b: ['B24', 'B13'], memo: `정상 결제만 기준(B24): 아동당 월 결제 ${f2(calN('tx_per_child_month', 'default'))}→${f2(calN('tx_per_child_month', 'official_2025'))}건 vs 공식 ${f2(calRow('tx_per_child_month').official.value)}(단, 공식 1건 ≈ ${calRow('per_tx_meals').official.value.toFixed(1)}식이라 단위가 다름) · 심야(금액) ${pct1(calN('night_amount_share', 'default'))}→${pct1(calN('night_amount_share', 'official_2025'))} vs ${pct1(calRow('night_amount_share').official.value)} · 미사용 ${pct1(calN('unspent_share', 'default'))}→${pct1(calN('unspent_share', 'official_2025'))} vs ${pct1(calRow('unspent_share').official.value)}. 공식은 전국, 편의점 비중만 대구 공공데이터.` },
  { lead: { id: 'C6', k: 'f' }, rubric: 'A1', q: 'AI 점수만 쓰면 PR AUC가 더 높은데, 규칙이 성능을 깎는 것 아닙니까?', a: A_Q27, b: ['B23'], memo: `숨기고 10분의 1(합성 데이터 기준): AI 점수만 ${f2(AM_C10.auc.anomaly_pct.ap)} · 운영 순서 ${f2(lvl(AM_C10).ap)} · 진단 정렬(정지 권고 먼저 + AI 순위) ${f2(DIAG10.ap)}. 진단 정렬은 결과를 본 뒤 추가 — 운영 규칙 아님. 정지 권고는 설명할 이유가 있어야 해서 그대로 둔다.` },
  { rel: 'C2', rubric: 'A1', q: '레드팀 작성자가 같은 계열 AI라면 블라인드라고 할 수 있습니까?', a: A_Q28, b: ['B25'], memo: `지시문 원문 docs/ai/redteam_prompt.md(sha256 ${AIR.blind_protocol.prompt_sha256.slice(0, 12)}…, 저장소에 커밋). 건수 힌트('패턴 1곳당 10~60건')는 결제를 판정 문턱 아래로 흩는 회피를 쓰지 않게 이끌었을 수 있다 — 실제로 레드팀 가맹점은 모두 판정 대상이었다. 패턴 선커밋 ${AIR.git.pattern_commit.commit.slice(0, 7)} → 탐지기 수정 없이 평가.` },
  { rubric: 'A1', q: '놓친 카드 맡기기·카드 대여는 어떻게 잡습니까?', a: A_Q29, b: ['B25'], memo: '라운드 2 후보(미구현): 같은 지갑·같은 가게 결제의 시각·금액 분산 · 평소 결제 동네 대비 거리(동 단위, 가명 이력만 — 개인정보 최소화 검토 먼저) · 심야 건수형 특징 · 같은 수급자의 한도 결제 반복 건수. 고쳐도 라운드 1 결과는 그대로 둔다.' },
  { rubric: 'A1', q: 'PR AUC는 유병률 가정 위의 값인데, 실제 부정 가게가 더 드물면요?', a: A_Q30, b: ['B23'], memo: `숨기고 10분의 1(합성 데이터 기준): 한 달 1곳(유병률 ${f3(PS10.prevalence)})이면 운영 순서 PR AUC 평균 ${f2(PS10['level:ap'].mean)}(추첨 범위 ${f2(PS10['level:ap'].range[0])}~${f2(PS10['level:ap'].range[1])}), 검토 목록 정밀도 해석적 환산 ${f2(op(AM_C10, 'review').precision)} → ${f2(PS10_AN['precision_at_0.0090'].point)}(0.9%) → ${f2(PS10_AN['precision_at_0.0050'].point)}(0.5%).` },
  // ---- Q31 신설 (Claude API 로 만든 라벨 데이터로 지도학습 — B26)
  { rubric: 'A1', q: 'AI를 학습시켰나요?', a: A_Q31, b: ['B26', '(놓친 수법은) B25 — Q29', '(외부 데이터의 지도 기준선은) B24 — Q25'], memo: `합성 데이터 기준. Claude 미세조정이 아니라 Claude(요청 ${LG.models.requested.codegen} — 분류 체계 첫 응답과 생성기 일부는 서버측 폴백으로 ${L_TF.served_model})가 생성기 코드 ${L_GEN}개(${L_FAM}계열)를 썼다. API ${L_CALLS}회 $${L_COST.toFixed(2)}(원장 기준 보수적 추정 — 캐시 읽기 0.1배, 예산 $${L_BUDGET}; 헬퍼 도입 전 키 확인 ${L_OUT.calls}회 ≈$${L_OUT.cost_usd_approx}는 원장 밖) — 학습·평가 단계 API ${LT.api_calls}회. 교차검증 PR AUC: 기존 운영 ${f3(LH.lofo_pooled.level_score.ap)} → 부스팅 ${f3(LH.lofo_pooled.sup_hgb.ap)}(달 단위 CI ${f2(LH.lofo_pooled.sup_hgb.ap_ci[0])}–${f2(LH.lofo_pooled.sup_hgb.ap_ci[1])}, 계열별 ${L_RANGE('sup_hgb')}, 무작위 ${f3(LH.lofo_ap_random_baseline)}). 근접성: 생성기를 쓴 Claude는 평가 전용 ${L_HOLD}종의 행동 명세(시각·금액·빈도·거리)를 봤고 ${L_GEN}개 중 ${L_NEAR.length}개가 R1 수법을 가장 가깝다고 적었다(맡기기·대여 ${L_NEAR_ML}개). 그 ${L_NEAR.length}개를 빼고 규모 특징도 빼면 맡기기·대여 검토(30건 중, 기본·위장 100%·50%) ${L_RT.map((id) => L_CL(L_R1NV, id)).join(' / ')} — 같은 수를 무작위로 빼고 규모 특징을 뺀 대조 평균 ${L_RT.map((id) => L_CLR(L_RNDNV, id)).join(' / ')}. 구조상 지도 모델은 정지 권고를 만들 수 없다. 사전 등록 증빙 없음. 운영 탐지기(app/fraud.py)는 바꾸지 않았다.` },
  // ---- Q32~Q41 신설 (공개 시연 서버 — render.yaml · app/services/public_demo.py. 주소는 DEMO_URL 이 있을 때만 '지금 써 볼 수 있다'고 말한다)
  { rubric: 'B2 · D', q: '지금 직접 써 볼 수 있습니까?', a: DEMO_URL
    ? `네. 제 노트북에서 신청, 구청 승인, 단말 결제, 폐기 뒤 거절까지 1분이면 직접 보여 드립니다. 폰으로는 화면 QR에서 데모 주민 ${RES_OK[0].name}을 골라 신청하시면 질의응답 직후 승인합니다. ${CLIP ? `${N10('screens')}번 클립이 같은 동선이고, ` : ''}로컬 장부·합성 데이터입니다.`
    : '네. 같은 코드를 이 노트북에서 켜 시민 앱·기관 콘솔·가게 단말을 바로 보여 드립니다. 본인확인은 데모 주민을 고르는 모의이고, 장부는 서버 안 로컬 장부, 데이터는 합성입니다. 공개 시연 주소는 배포 뒤 드립니다.',
    b: ['B27', '§closing', '§screens'], memo: `공개 시연 서버(render.yaml — CHAIN_MODE=${PUB.chain} · MATCHING_ENGINE=${PUB.matching} · PUBLIC_DEMO=1 · /demo 닫음). 주소: ${DEMO_HOST ? `${DEMO_HOST}(QR → ${QR_PAYLOAD})` : '아직 없음 — 배포 뒤 DEMO_URL 로 다시 빌드'}. 발급은 서구청 콘솔의 승인이 있어야 한다(자동 승인 없음 — app/services/issuance.py approve). 1인 팀이라 심사위원이 신청하면 질의응답 직후 승인하고, 대기 신청은 ${PUB.pendingH}시간 뒤 자동 반려된다. 자격 있는 데모 주민은 ${RES_OK_TXT} — ${RES_NO_TXT}(app/services/residents.py)라 고르기 전에 말한다. 비밀번호·PIN 은 화면에 띄우지 않는다. 분실 시연: 처음 폰 화면의 시연 주민 번호(${RESIDENT_CODE_HINT})를 새 폰의 '다른 폰에서 이어 하기'에 넣는다 — 데모 주민 카드를 다시 고르면 빈 가구가 새로 배정돼 분실 재발급이 아니라 새 가구가 된다(app/web/app/app.js · residents.py POOL).` },
  { rubric: 'B2', q: '심사위원 여러 명이 동시에 쓰면 서로 막히지 않습니까?', a: `막히지 않게 했습니다. 데모 주민을 고를 때마다 빈 가구를 따로 배정해 신청·지급이 겹치지 않고, ${kor(PUB.pendingH)} 시간 동안 처리되지 않은 신청은 자동 반려됩니다. 모두에게 영향 주는 조치는 확인을 받고, 정지는 ${PUB.restoreMin}분 뒤 풀리며 사업 종료는 ${PUB.endResetMin}분 뒤 모두 처음 상태가 됩니다.`,
    b: ['B27'], memo: `app/services/public_demo.py 1~4항 · residents.py(데모 주민 ${PUB.residents}명 × 가구 ${PUB.pool}개 — 빈 가구가 없으면 신청 없이 오래된 창구 세션의 가구를 다시 씀) · app/config.py(발급기관·가맹점 정지는 ${PUB.restoreMin}분, 사업 종료·유출 대응 키 교체는 ${PUB.endResetMin}분 뒤 처음 상태). 방문자 모두가 메모리 속 시연 세계 하나를 같이 쓴다 — 대구시 담당자의 [시연 초기화]는 모두를 처음으로 돌린다.` },
  { rubric: 'C1', q: '서버 비용은 얼마이고 사업화 계산에 들어 있습니까?', a: `시연 서버는 Render 한 대로 평소엔 무료, 발표 날만 유료 Starter로 올립니다. 실서비스의 지갑·검증 서버, 이중화, 보안 운영비는 출처가 없어 아직 계산하지 않았고, 체인 비용만 결제 한 건 ${BD.pay_krw_spoken}으로 셌습니다.`,
    b: ['B20', 'B21'], memo: `${DEMO_SERVER ? `시연 서버 청구 화면 값: ${DEMO_SERVER.plan} 월 $${DEMO_SERVER.usd_month}(${DEMO_SERVER.checked} 확인 — docs/presentation/demo_server.json)` : 'Starter 월 금액은 확인 전이라 말하지 않는다 — Render 청구 화면 값을 docs/presentation/demo_server.json 에 넣으면 B20 에 나온다'}. 시연 서버 1대 값은 운영 서버(규모·이중화·보안 운영) 비용이 아니다. 사업화 문서(docs/business/사업화_계획.md)의 '서버 미산정'은 그대로다.` },
  { rubric: 'B2', q: '시연 데이터가 지워지면 기록은 어떻게 됩니까?', a: `시연 서버는 기관 기록을 메모리에 둬서 매일 새벽 ${PUB.resetHour}시, 또는 무료 서버가 잠들었다 깨면 처음 상태로 돌아갑니다. 공개 시험용 블록체인의 기록 ${SUM.tx_count}건${RF.ok ? `과 보강 ${RF.n}건` : ''}은 그대로 조회됩니다. 실서비스에선 기관 기록을 DB에 보존하는 것이 과제입니다.`,
    b: ['B10', 'B18'], memo: 'ARCHITECTURE.md L2(기관 기록이 메모리 — 세션·발급 신청·발급 대장·결정·관리 조치 기록) · app/services/public_demo.py 4항(초기화는 World.reset — 로컬 장부도 새로 배포돼 시민 증명이 쓸모없어지고 앱이 알아채 안내).' },
  { rubric: 'A2', q: '공개 시연 서버의 거래도 블록체인 조회 사이트에서 보입니까?', a: `아닙니다. 공개 시연 서버는 속도 때문에 같은 계약 코드를 서버 안 로컬 장부에 올려 씁니다. 조회 사이트에서 보이는 건 영상 회차와 시험망 기록 ${SUM.tx_count}건${RF.ok ? `, 보강 ${RF.n}건` : ''}이고, 시연 서버의 거래는 나오지 않습니다.`,
    b: ['B10', 'B9'], memo: `render.yaml CHAIN_MODE=${PUB.chain} — 테스트넷은 거래마다 수 초가 걸린다(README). 서버를 켤 때마다 계약을 새로 배포하고 서구 ${SEOGU_SHOPS}곳을 허용 목록에 올린다. Q11 의 조회 화면은 시험망 기록만.` },
  { rubric: 'B2', q: '인터넷에 연 서버인데 누가 장난치거나 관리자 화면에 들어가면요?', a: `관리자는 역할마다 ${PUB.pwMin}자 이상 서로 다른 비밀번호, 단말은 ${PUB.pinMin}자리 이상 PIN이 없으면 서버가 켜지지 않고, 로그인은 ${ADMIN_LOCK[1]}초에 ${ADMIN_LOCK[0]}번 틀리면 잠깁니다. 비밀번호는 화면에 띄우지 않고 서버 설정에만 있습니다. 인증 없는 옛 화면은 닫았고 외부 보안 감사는 아직입니다.`,
    b: ['B18', 'B27'], memo: `app/__main__.py(공개 시연 시작 검사 — 역할마다 ${PUB.pwMin}자 이상·서로 다른 비밀번호, ${PUB.pinMin}자리 이상 PIN) · app/services/ratelimit.py · sessions.py(관리자 로그인 실패: (클라이언트, 역할) ${ADMIN_LOCK[1]}초 ${ADMIN_LOCK[0]}회 → ${ADMIN_LOCK[2]}초 잠금 · 단말 PIN 실패: 가게·클라이언트별 잠금 + 전체 10분 ${POS_FAIL_GLOBAL}회 한도) · render.yaml DEMO_API_ENABLED=0. 한계 — ARCHITECTURE.md L13: 6자리 결제 번호는 추측할 수 있다(조회 실패 클라이언트별 1분 ${PAY_LOOKUP_PER_CLIENT}회 제한으로 늦출 뿐 — 다른 수급자가 맞히면 남의 결제를 취소할 수 있고 단말은 새 번호를 낸다) · L14: 역할별 공용 비밀번호·공용 단말 PIN이라 담당자 개인 책임 추적은 약하다(이름은 스스로 적는 값). 비밀번호는 Render 대시보드에만 있다(sync: false).` },
  { rubric: 'A1', q: "공개 서버에서 지원 찾기를 해 보니 '규칙 기반'이라고 나오는데 AI가 맞습니까?", a: "공개 서버에는 Claude 키를 넣지 않아 지원 찾기가 규칙 기반으로 돌고, 화면에 '규칙 기반' 표시가 뜹니다. 키를 넣으면 AI가 미리 넣은 후보 안에서만 고르며, 매칭 품질을 잰 수치는 아직 없습니다. 부정탐지 AI는 합성 한 달 결제로 돕니다.",
    b: ['B12', 'B15'], memo: `render.yaml MATCHING_ENGINE=${PUB.matching} · 키를 넣을 때의 모델은 ${MATCH_MODEL}(app/matching.py) · 시민 앱의 'AI'/'규칙 기반' 표시는 app/web/app/app.js · 복지 매칭의 AI 설명은 Q19, 부정탐지는 iM뱅크 콘솔의 '지난 30일 결제 분석'(가상 가게 ${N_SIM_SHOPS}곳 합성 한 달).` },
  { rubric: 'B2', q: '영상 화면과 지금 써 보는 화면이 다른데 왜입니까?', a: VIDEO_IS_FIXED
    ? `영상은 그 전 통합 화면을 시험망에서 녹화한 것이고, 발표와 반대이던 자막·화면 ${VFIX_PLACES}곳은 정정판에서 '정정' 표시와 함께 고쳤습니다. 거래와 화면 동작은 그대로입니다. 지금 화면은 ${N10('screens')}번 클립과 공개 서버이고, 같은 동선은 브라우저 자동 시험이 누릅니다.`
    : '영상은 그 전 통합 시연 화면을 공개 시험용 블록체인에서 녹화한 것입니다. 그 뒤 사람마다 화면을 나눠 구현했고, 테스트 코인이 부족해 영상은 다시 찍지 않았습니다. 같은 동선은 실제 브라우저 자동 시험이 끝까지 누릅니다.',
    b: ['§video', '§screens', 'B1'], memo: `운영 지갑 ${OPERATOR_POL}, 배포 스크립트 최소 ${MIN_DEPLOY_POL} POL(B11) · 새 구성 영상(record_split_demo.py)은 만들지 않았다 · 같은 동선의 E2E 는 tests/e2e/test_full_flow.py. ${VIDEO_IS_FIXED ? `정정판(시연영상_정정.mp4)은 원본과 프레임·길이가 같고, 고친 곳·원문·근거는 docs/presentation/video_fixes.json(scripts/fix_demo_video.py). 원본(시연영상_초안.mp4)은 그대로 저장소에 있다. 공개 서버의 /demo 화면(app/web/demo/app.js)에는 원래 문구가 남아 있다 — 물으면 그대로 말한다.` : ''}${CLIP ? ` ${N10('screens')}번 클립은 지금 코드(로컬 장부 · 합성 데이터)를 실제 브라우저로 눌러 녹화했다(scripts/record_live_clip.py · docs/presentation/media/live_clip.json).` : ''}` },
  { rubric: 'B2 · D', q: '발표장에서 공개 서버가 안 열리면 어떻게 합니까?', a: '같은 코드를 발표 노트북에서 켜 세 화면을 보여 드리고, 그것도 안 되면 사람별 화면 캡처로 설명합니다. 무료 서버는 잠들면 처음 상태라 발표 날은 유료로 올려 두고 미리 열어 봅니다.',
    b: ['§screens', 'B1', 'B27'], memo: `render.yaml plan 주석(무료는 15분 무접속 시 잠들고 깨면 처음 상태) · 발표 전 체크리스트의 공개 시연 서버 항목. 순서: 공개 시연 서버(${DEMO_HOST || '배포 주소 발표 전 입력'}) → 같은 브랜치 로컬 서버 /app · /admin · /pos → 사람별 화면 캡처와 실제·모의·미구현 보조 슬라이드.` },
  { rubric: 'A2 · B2', q: '자동 테스트 수가 왜 늘었고 무엇을 검사합니까?', a: `사람별 화면과 공개 시연 보호 장치를 더하며 ${TESTS}개가 됐고, 그중 ${TESTS_E2E}개는 실제 브라우저 시험(지갑 서명·세 화면 한 바퀴 등)으로 Safari용 ${TESTS_E2E_WEBKIT}개를 뺀 ${TESTS_E2E_RUN}개가 여기서 돕니다. 위조·재사용·끝난 자격 거절도 봅니다.`,
    b: ['§video', 'B18'], memo: `pytest --collect-only(${TESTS} · tests/e2e ${TESTS_E2E} · tests/test_contracts.py ${CONTRACT_TESTS}). 2026-10-16 전체 실행 ${TESTS - TESTS_E2E_WEBKIT - 1 - TESTS_XFAIL} 통과 · ${TESTS_E2E_WEBKIT + 1} 건너뜀 · ${TESTS_XFAIL} xfail(은행 단독 구멍을 '실패해야 하는' 시험으로 고정 — 계약을 고치면 통과로 바뀌어 표시를 지움) — Safari(WebKit) E2E ${TESTS_E2E_WEBKIT}개와 외부 데이터 1개. E2E ${TESTS_E2E}개 = 지갑 코어 자체 점검 페이지(/static/shared/selftest.html) 18개(Chromium 11 · WebKit 7) + 세 화면 /app·/admin·/pos 한 바퀴 1개 + 동의 두 번 누름 회귀 1개(tests/e2e/test_full_flow.py) + /demo 녹화·특수 상태 2개 — '세 화면 시험 ${TESTS_E2E_RUN}개'라고 말하지 않는다. README 의 '255개 · E2E 14개'는 예전 값이라 인용하지 않는다. E2E 는 Playwright·Chromium 이 있을 때만 돈다(없으면 건너뜀 — CI 는 ubuntu 한 줄에서 따로 설정했지만 2026-10-15 현재 GitHub 결제 문제로 시작되지 않아 근거로 들지 않는다 — Q55). 외부 보안 감사는 아직이다.` },
  // ---- Q42~Q48 신설 (발표 기준 점검 보완 — 경쟁·대체재 · 영상 ③ · 정부 지적 셋 · 탐지 시간 · 가게 도입·결제 시간 · 캐릭터 · 1인 팀)
  { core: 'C10', rubric: 'C1 · C2', q: "조폐공사 '착', 카드사 급식카드, 정부 개선안이 이미 있는데 왜 이것입니까?", a: A_C10,
    b: ['B21', '§why', 'B22'], memo: `C10 과 같은 문장(한 상수). 예전 답('경쟁보다 함께 씁니다 — 착은 ${CHAK_GOVS}여 지자체의 돈만…')은 사업 심사위원에게 회피로 들려 바꿨다. 0원 입찰이 가맹점 수수료로 회수한다는 것은 NABO 출처(C-F13)까지만. 근거(WebFetch 로 원문 확인 ${BX.checked} — docs/presentation/data/business_extra.json): ${BX.alternatives.map((x) => `${x.name} — ${x.what}(${x.sources.map((y) => `${y.org} ${y.published}`).join(' · ')})`).join(' / ')}. '착'의 지자체 수는 2023년 기사 기준(2026 수치 미확인), '함께 쓰는 결제 층'은 협의 없는 가설. "착도 블록체인 아니냐"고 되물으면: ${BX.alternatives.find((x) => x.id === 'chak').blockchain_note} 정부 개선안은 기존 카드사 시스템 안에서 발급 등록·변동 알림·품목 결제제한을 고치는 대체재이고, 저희가 더하는 것은 자격과 돈의 분리(계산대 낙인)와 구청 폐기의 장부 확인 — 팀 해석. (변동 알림이 되면 충분하지 않나) '줄어듭니다. 정부 개선안의 변동 알림은 통보를 빠르게 하는 것이고, 저희는 결제 때마다 장부가 구청 표시를 직접 읽어 통보 자체를 없앱니다. 개선안이 적용되면 늦다는 문제는 작아지고, 남는 차별은 계산대 낙인과 기록을 못 고치는 것입니다.'(팀 해석)` },
  { core: 'C5', rubric: 'A2 · B2', q: '영상 ③에서 은행이 새 증명에 지원금을 이었는데, 9번에서 말한 그 구멍과 같은 것입니까?', a: `네, 같은 재연결 함수입니다. 영상 ③은 이전 증명을 살려 둔 채 옮겼고, 시험망 기록을 따라가 보면 그 잔액도 구청이 폐기한 증명에서 은행 혼자 이어 온 돈이었습니다. 은행 혼자 되살리기와 지어낸 번호 발행은 시험 ${BH_XFAIL}개로 재현해 두었습니다. [화면 ${N10('limits')}번 ② · B5]`,
    b: ['B5', '§limits', '§video'], memo: `영상 ③(0:39.5–1:03.2) — ${RT.memo()} 그래서 '정상 재발급'이라고 말하지 않는다. 문제의 뿌리는 장부가 상태 번호가 진짜 구청 발급분인지, 폐기가 왜 됐는지 모른다는 것: 은행 혼자 발급된 적 없는 번호로 같은 호출을 보내도 통과한다. 시험: ${BH.meta.tests.map((t) => t.id.split('::')[1]).join(' · ')}(strict xfail — 지금은 공격이 통과). 고칠 설계 C1~C3 는 팀 확정(기관 합의 전 · 계약은 그대로): 결제 가스 그대로 · 지급 +${BH_GRANT_PCT} · 재연결 +${BH_REBIND_PCT}(로컬 시험 사본 기준 추정). 두 기관 담합은 고친 뒤에도 남는다(B5).` },
  { rubric: 'C1 · A2', q: '3번의 정부 지적 — 가상 이름 발급, 부적정 업종 결제, 심야 결제 — 은 각각 무엇으로 줄입니까?', a: `셋 다 줄이지만 다 막지는 못합니다. 가상 이름 발급은 은행 서버가 구청 서명을 확인해야 지급하지만 장부는 아직 강제하지 못해 고쳐야 막습니다. 부적정 업종 ${GOV.improperEok}억 원은 허용 목록 밖 가게를 장부가 거절하고, 심야 결제는 AI가 이유를 붙여 알립니다. 편의점 안 품목은 남습니다. [화면 ${N10('scenes34')}번 · ${N10('ai')}번 · B10 · B5]`,
    b: ['B10', 'B25', 'B5'], memo: `① 가상 이름(허위 결제 ${GOV.fakeN}명 약 ${GOV.fakeEok}억 원): 은행 서버의 검증 6단계가 구청 서명을 확인한다(B8 은 한계 줄이 지금 코드와 어긋나 띄우지 않음) — 장부만으로는 은행이 지어낸 번호로 발행할 수 있어(B5 시나리오 B) 고친 뒤에야 장부가 막는다. ② 부적정 업종 ${GOV.improperEok}억 원(${GOV.improperPct}%): 허용 목록 = 급식카드 가맹점 공공데이터(서구 ${SEOGU_SHOPS}곳) — 목록 밖·정지 가게는 MerchantNotAllowed${RF.ok ? `(시험망 거절 기록 ${shortHash(RF.sus.hash)})` : ''}. 허용된 편의점 안의 술·담배 품목은 장부가 모른다(정부 개선안의 결제제한 몫). ③ 심야 ${GOV.night}억 원(${GOV.nightPct}%): 심야 결제 비율이 같은 업종보다 튀면 이유로 붙는다 — 블라인드 레드팀의 '심야 보호자 대리 사용'은 30번 모두 검토 목록(B25 — 부록에 드러난 축이라 쉬운 경우). 24시 편의점 같은 정상 가게와의 구분은 담당자가. 미집행 소멸 ${GOV.unspentEok}억 원은 아이가 못 쓴 혜택이라 셋에 넣지 않는다. 정부 개선안의 '자격변동 알림 연내 개선'(business_extra.json gov_plan)은 통보를 빠르게 하는 것 — 저희는 결제 때 장부가 구청 폐기를 직접 확인하므로 통보 자체가 필요 없다(팀 해석, Q42 메모와 같은 말).` },
  { rubric: 'A1 · B2', q: '부정은 결제 뒤 얼마 만에 잡힙니까? 실시간입니까?', a: `담당자가 '지난 30일 결제 분석'을 누를 때마다 어제 밤까지 결제로 판정하고, 결제 ${FRAUD_MIN_TX}건이 쌓인 가게부터 봅니다. 월말 몰아 쓰기는 월말이 지나야 보입니다. 정지를 누르면 다음 결제부터 장부가 막고, 분석 주기는 기관과 정할 일입니다.`,
    b: ['B15', '§screens', 'B17'], memo: `app/fraud.py:${FRAUD_WINDOW_LINE}(분석 창 = 30일 전 자정 ~ 어제 밤) · MIN_TX = ${FRAUD_MIN_TX}(이보다 적으면 판정 안 함) · iM뱅크 콘솔의 '지난 30일 결제 분석'(app/services/oversight.py operator.scan). 실시간 차단(장부 규칙)은 정상 가구가 너무 많이 거절돼 기각했다(B17). 정지 반영은 정지 거래가 블록에 담긴 다음 결제부터. 자동 실행 주기·야간 배치는 미구현 — 정하지 않았다고 말한다.` },
  { rubric: 'B2 · C1', q: '가게는 무엇을 갖춰야 도입할 수 있고, 결제 한 번에 얼마나 걸립니까?', a: `가게는 새 기계 없이 브라우저 단말에 PIN으로 들어오고, 장부 허용 목록에 있어야 받습니다. 결제는 ${CLIP ? `녹화한 컴퓨터의 로컬 장부에서 누르고 승인까지 ${(CLIP_PAY_MS / 1000).toFixed(1)}초였고` : '로컬 장부에선 1초 안쪽이고'}, ${RF.ok ? `시험망 보강 ${RF.n}건은 ${RF.span}초 동안 차례로 블록에 담겼습니다` : '시험망은 블록마다 몇 초가 걸립니다'}. 실서비스 측정은 아직입니다.`,
    b: ['§screens', 'B10', 'B18'], memo: `${CLIP ? `docs/presentation/media/live_clip.json local_timings_ms — 결제 승인 ${CLIP.local_timings_ms.pay_approve_ms}ms · 단말에 승인이 보이기까지 ${CLIP.local_timings_ms.pos_sees_approval_ms}ms(1초 폴링) · 폐기 뒤 거절 ${CLIP.local_timings_ms.reject_ms}ms — 이 컴퓨터 · 로컬 장부 · 헤드리스 브라우저라 시험망·실서비스 처리 시간이 아니다. ` : ''}${RF.ok ? `시험망 보강 ${RF.n}건이 ${RF.date} ${RF.t0}~${RF.t1}(블록 ${RF.blocks})에 차례로 담겼다 — 스크립트가 보내고 영수증을 기다린 뒤 다음을 보내 ${RF.gap}초마다 하나씩 담겼고, Amoy 블록 간격은 이 회차 실측 약 ${RF.blockSec.toFixed(1)}초. 확정 대기 포함 결제 체감 시간은 재지 않았다. ` : ''}가맹점 등록은 지금 은행 권한(설계 C3 에서 대구시로) · 서구 ${SEOGU_SHOPS}곳은 공공데이터(${SHOP_DATE} 기준, 휴·폐업 미반영). 단말 PIN 은 역할별 공용(모의 — B18). 원화 정산은 Q24.` },
  { rubric: 'D', q: '발표에 나온 iM뱅크 캐릭터는 사용 허락을 받았습니까?', a: '매뉴얼은 iM뱅크에서 받았지만 별도 이용 허락서는 없어 쓰는 범위를 확인 중입니다. 설명용으로 원본 그대로 썼고 iM뱅크의 보증·제휴가 아닙니다. 저장소를 공개하기 전엔 빼거나 조건을 확인합니다.',
    b: ['docs/presentation/iM_브랜딩.md', 'assets/im/SOURCES.md'], memo: `화면 출처 줄('${IM_CREDIT}')은 팀장 결정으로 모든 장에서 뺐다(2026-10-16) — 물으면 이 답처럼 말로 밝힌다. 매뉴얼 규칙대로 재채색·투명도·좌우 반전·늘이기·새 말풍선 없이 원본 그대로(여백 자르기·축소만 — SOURCES.md 의 sha256). 합의·제휴처럼 들리지 않게 '설명용'을 먼저 말한다. 패키지 안에 따로 된 이용 허락 문서는 없다(assets/im/SOURCES.md) — 쓰는 범위(발표 덱만인지, 저장소·시연 영상까지인지)는 팀장이 확인 중이라 '허락받았다'고 하지 않는다. '공식 승인 아님' 대신 '보증·제휴 아님'(iM_브랜딩.md 6절). IM_STYLE=0 으로 빼고 빌드할 수 있다.` },
  { rubric: 'D · C2', q: '1인 팀인데 실서비스 유지보수와 운영은 누가 합니까?', a: `혼자 실서비스를 운영할 수는 없습니다. 대구로페이 발급 은행과 컨소시엄을 꾸려 기술을 공급하는 구조를 생각하지만 가설이고 합의 전입니다. 3인 운영팀 인건비는 ${BX_L.display}으로 잡았고, 지금은 자동 시험 ${TESTS}개가 고칠 때마다 되돌아감을 잡습니다.`,
    b: ['B21', 'B18', 'Q23', '(인계 자료는) Q55'], memo: `인건비: ${BX_L.source.org} '${BX_L.source.title}'(${BX_L.source.published}) ${BX_L.role} 월 ${fmt(BX_L.monthly_krw)}원(기본급·제수당·상여금·퇴직급여충당금·4대보험 포함) × 3인 × 12 = ${fmt(BX_L.team_year_krw)}원 — 3인 모두 같은 단가로 둔 가정(PM·운용자를 섞으면 더 큼), 사무실·서버·보안 감사 제외. 2026년 적용 값은 원문을 열지 못해 쓰지 않았다. 대구로페이 한 지갑 운영료 ${BD.drp_fee_0_1}의 ${BE_PCT} 이상을 받아야 인건비만 겨우 댄다 — 대구 한 지갑만으론 어렵고 복제(②③)가 손익의 전제. 컨소시엄은 아직 없는 가설(참여·배분 모두 합의 전). 유지보수 체계(당직·장애 대응)는 은행 운영 체계에 얹는 가설.` },
  // ---- Q49~Q51 신설 (사업 쪽 보강 — 은행 이득 · 은행이 거절하면 · 대구체인 이식). 출처는 docs/business/사업화_수치.json 의 ID(C-F10 · C-F20 · C-F23-OPR · K-F16 · C-F25 · K-F14 · K-F27)와 docs/ADAPTERS.md
  { core: 'C4', rubric: 'C1', q: 'iM뱅크 같은 은행이 왜 참여해야 합니까? 은행에 무슨 이득이 있습니까?', a: A_C4,
    b: ['§biz', 'B21', 'B22'], memo: `C4 와 같은 문장(한 상수). iM뱅크의 2022 급식카드 이력·교체 사유는 먼저 꺼내지 않는다 — 물으면 아래 출처 수치까지만. 가맹점 수수료·충전금 이자·낙전 수입은 설계상 갖지 않고, 예치 이자는 지자체 세외수입이라 은행 수익으로 적지 않는다(docs/business/사업화_계획.md). 선례는 C-F10(매일신문 2022-07-28 — ${IM_PRIOR} 개편 전까지 운영사) · C-F23-OPR(대구행복페이 운영대행 ${IM_PAY_YEARS[1]}~${IM_PAY_YEARS[2]} — 발행은 2023년 중단, 후속이 대구로페이) · K-F16(iM샵 전환 창구), 업계 발언은 C-F20(머니투데이 2022-01-18 — 카드사가 지역화폐 대행을 수익보다 고객 확보로 본다) — 은행 이득의 금액 환산 출처는 없다. 2022년 교체 사유는 "대구은행과 합의를 이루지 못해"까지만(C-F10 note) — 그 이상은 추측하지 않고 "그래서 이번엔 구청·대구시·은행이 같은 장부를 보는 구조"로 잇는다. 심사위원에 iM뱅크 소속이 있다고 전제하고 선례는 출처 수치까지만.` },
  { rel: 'C4', rubric: 'C2', q: 'iM뱅크가 참여를 거절하면 이 사업은 어떻게 됩니까?', a: '그러면 집행·정산 주체가 없어 이 구조는 서지 않습니다. 대안은 다른 집행 금융기관이나 공공 직영(2011 복지부 전자바우처 직영 선례)인데, 직영이면 수탁 수입이 사라져 사업성은 다시 셉니다. 장부·증명 기술은 은행이 바뀌어도 같습니다.',
    b: ['B21', 'B22', 'B19'], memo: 'C-F25(이투데이 2011-10-31 — 복지부 전자바우처 자체결제망 전환, 연 80억 카드수수료 제거) · 사업화_계획 7.2 "공공 직영" 행 — 공공 직영이면 수익이 공공 절감으로 귀속되므로 수탁 구조를 전제로만 사업성을 주장한다. 운영료 0원 착지(인천e음·서울페이)는 하한 시나리오(7.2 "운영료 하락·0원 입찰" 행). 은행이 바뀌어도 장부·증명 코드는 같다 — 역할 주소(operator)만 바뀜(docs/ADAPTERS.md roles).' },
  { rubric: 'C2 · A2', q: '대구체인으로 정말 옮길 수 있습니까? 확인했습니까? 안 되면 복제 수치는요?', a: "접속 정보를 받지 못해 실연동은 못 했습니다. 대구시 사이트의 '수수료 무료'와 시민 서비스 운영 중인 것만 확인했고, 코드는 장부 접속 층을 바꿔 끼우는 구조라 로컬 장부와 공개 시험망 둘로 돌렸습니다. 허가형이면 기관별 노드·열쇠가 있어야 DB와 다릅니다.",
    b: ['B9', 'B18', 'B20', '(안 되면) 결제 1건 가스 범위 — B20'], memo: `K-F14(대구시 대구체인 사이트 '수수료 무료' — 신청 대구테크노파크) · K-F27(다대구 운영 부서) · K-F16(D마일·대구로페이 전환 — 대구체인 사이트의 시민 서비스) · docs/ADAPTERS.md(ChainAdapter — local · amoy · daeguchain 세 프로필, 대구체인은 EVM 호환 가정 · API 확보 대기) · 사업화_계획 7.2 '가스 변동' 행(대구체인 이식 = 변동비 0 · 시 예산 의존). 사업 하나 더 얹는 ${BD.setup_one_program}·광역시 1곳 ${CITY_ADD_MANW}은 대구체인이 아니라 Polygon 메인넷 단가 스냅샷(${PRICE_DATE})으로 센 값임을 먼저 말한다 — 대구체인이면 그 변동비가 0 이 되는 대신 시 예산에 기댄다.` },
  // ---- Q52~Q54 신설 (2027 현실성 · 체인이 멈추면 · 구청이 잘못 폐기하면). 출처는 docs/business/사업화_계획.md 6절, 보조 B18 '미구현' 칸, app/services/issuance.py approve + tests/test_citizen_api.py
  { rubric: 'C2', q: '2027년 서구 시범이 현실적입니까? 누가 발주하고 예산은 어디서 옵니까?', a: '합의된 것은 없습니다. 2026년 4분기는 제안·협의 단계이고 서구 2027 본예산은 2026년 12월 의결이라, 입구는 2027년 지자체 정보화 발주나 차기 블록체인·AI 사업 안의 실증 과제입니다. 구축비 제안가는 아직 없고 발주 규모의 자릿수만 참고합니다.',
    b: ['B22', 'B21', '§biz'], memo: "사업화_계획.md 6절 '진입 경로와 일정' 첫 행(2026-Q4 제안·협의 → 2027 서구 시범) — 2026 블록체인·AI 융합 사업(K-F20)은 과제 선정이 끝난 뒤라 합류 근거 없음, 구축비 제안가 없음(발주 규모 자릿수: 공모 사업 26.3억 D-F21 · 메인넷 시비 21억 K-F21). 상대: 대구시 교육청소년과·반도체소프트웨어과(다대구, K-F27)·서구청 아동보육과·대구테크노파크(대구체인 접속, K-F14)·iM뱅크(집행 — 합의 전). 조례(아동복지법 35조 5항 · 대구시 아동급식 지원 조례) 개정 여부는 확인 전(D-F30). 모두 합의 전 — '현실적'이라고 단정하지 않고 입구와 상대만 말한다." },
  { rel: 'C12', rubric: 'C1 · B2', q: '블록체인이 멈추거나 느려지면 아이는 밥을 못 먹습니까?', a: `지금은 결제가 안 됩니다. 장부가 결제 때마다 구청 표시를 확인하는 구조라 장부가 멈추면 결제도 멈추고, 오프라인 대비는 아직 구현하지 않았습니다. 그래서 현행 카드와 병행하는 기간을 전제합니다. 시험망에선 거래마다 몇 초가 걸립니다.`,
    b: ['B18', 'B9', 'B4'], memo: `B18 '미구현' 칸 '오프라인 결제 대비(체인이 멈추면 결제 안 됨)' · Q16 보조와 같은 말(현행 카드 병행 기간 전제 — 팀 가정, 기관 합의 전). 시험망 속도: README(테스트넷은 거래마다 수 초)${RF.ok ? ` · 보강 회차 블록 간격 실측 약 ${RF.blockSec.toFixed(1)}초/블록(docs/deck/testnet_reinforce.json — 확정 대기 포함 체감 시간은 재지 않았다)` : ''}. 허가형 대구체인이면 노드 운영·장애 대응이 시 몫이 되는데 접속 정보 전이라 확인 못 함(B9). 결제 취소·환불도 미구현(B18).` },
  { lead: { id: 'C7', k: 'var', i: 0 }, rubric: 'B2 · C1', q: '구청이 잘못 폐기하면 어떻게 되돌립니까? 폐기는 비가역이라고 했는데요.', a: `폐기 표시는 되돌리지 않고 다시 발급합니다. 자격 사유 폐기면 판정이 '대상 아님'이 돼 그냥은 승인되지 않고, 담당자가 소명 자료를 확인한 메모를 적어야 승인되며 감사 기록에 별도 조치로 남습니다. 기기 변경 같은 기술 사유 폐기는 메모 없이 다시 승인됩니다. [화면 ${N10('screens')}번 · B5]`,
    b: ['B5', 'B18', '§screens(서구청 콘솔 — 발급 신청 승인)'], memo: 'app/services/issuance.py approve — 폐기 뒤 판정(assessment after_revoke)이 "대상 아님"이면 override_note(앞뒤 공백 빼고 5자 이상 — common.note_ok) 가 있어야 승인되고 감사 기록 action 은 issuer.approve_after_revoke(감사 콘솔 /audit/actions) · 기술 사유(technical) 폐기는 assessment_changed False 라 재신청이 메모 없이 [발급 승인]으로 승인(서구청이 누르는 것은 같다 — 자동 승인 없음, 새 폰이면 본인 확인도) — tests/test_citizen_api.py(자격 사유 폐기 → 재신청 NOT_ELIGIBLE → 짧은 메모 "확인"도 거절 → 소명 메모로 승인). 재발급 승인은 이전 증명의 남은 지원금을 새 증명으로 옮긴다(D20) — 그 재연결 함수가 은행 혼자도 부를 수 있는 구멍(Q43 · B5). 공개 시연 서버는 이 흐름이 든 코드(residents.mark_ineligible 가구 번호 키 · world.py 판정이 실제로 바뀔 때만 assessment_changed — tests/test_render_deploy.py::test_eligibility_revoke_flips_only_the_pooled_household)를 다시 배포한 뒤에만 같은 흐름이다 — 공개 서버에서 직접 눌러 보지는 않았다. 배포 확인(체크리스트 ③의 배포 확인) 전이면 노트북 로컬 서버로 보여 준다. 정오표 "폐기는 비가역, 재발급으로만 복구"와 같은 말.' },
  // ---- Q55·Q56 신설 (지속 가능성 · 금융서비스 연계 — 인계 자료 · 은행 몫). 출처는 저장소 자체(.github/workflows/tests.yml · ARCHITECTURE.md · docs/ADAPTERS.md), 은행 콘솔 코드, B18, K-F16
  { rubric: 'C2 · D', q: '1인 팀이 손을 떼면 누가 이어받습니까? 인계 자료는 있습니까?', a: `저장소에 코드와 설계 문서, 자동 시험 ${TESTS}개와 CI 설정이 함께 있습니다. 체인 접속은 설정 프로필로 갈라 둬 은행·대구시 개발자가 이어받을 수 있습니다. 운영 인계 절차와 당직 체계는 컨소시엄 가설 위라 합의 전입니다.`,
    b: ['B18', 'B21', '저장소 문서 — README.md · ARCHITECTURE.md · docs/ADAPTERS.md · docs/presentation/README.md', '(유지보수 체계는) Q48 · (개발 과정은) Q23'], memo: `CI(.github/workflows/tests.yml — main 에 밀어 넣거나 PR 을 열 때 pytest)는 설정만 있고, 2026-10-15 현재 GitHub 계정 결제 문제로 작업이 시작되지 않는다(실행 기록 failure — 마지막 성공 2026-10-07) — 'CI가 돈다'고 말하지 않는다. 시험 근거는 로컬 전체 실행(Q41). ARCHITECTURE.md(구조 · '알려진 한계' 절) · docs/ADAPTERS.md(체인 프로필 local · amoy · daeguchain — 설정 두 줄로 갈라짐) · docs/presentation/README.md(덱·대본 빌드). 자동 시험 ${TESTS}개는 pytest --collect-only 기준(Q41). 사람 인계 계획과 문서 품질의 외부 검토는 없다 — '있다'고만 말하고 품질은 주장하지 않는다. 유지보수(당직·장애 대응)는 Q48 과 같은 말: 은행 운영 체계에 얹는 가설, 합의 전.` },
  { rubric: 'C1', q: 'iM뱅크의 어떤 금융서비스와 어떻게 이어집니까? 은행 앱 안에 들어갑니까?', a: '지금 코드에서 은행 몫은 지급, 결제 수수료 대납, 정산, 가맹점 정지·해제이고 은행 콘솔에 있습니다. 보호자·가맹점 계좌로 원화를 보내는 일과 은행 앱 탑재는 설계 전이고, 대구로페이 발급·충전 창구와 한 지갑으로 묶는 것이 다음 계획입니다. 모두 합의 전입니다.',
    b: ['B21', '§screens(iM뱅크 콘솔)', 'B20', '(정산은) Q24 · (은행 이득은) Q49', '(규제를 물으면) B22 — Q14'], memo: `은행(집행기관 operator) 역할 — 지급·재연결·결제 중계·가맹점 등록·정지 거래를 은행 계정이 보내고 가스를 낸다(app/world.py "operator" · 결제는 시민의 EIP-712 서명을 은행이 올림 — contracts/PurposeVoucher.sol payWithSig), 일괄 정산·소명 접수는 은행 콘솔(app/web/admin). 원화 송금·계좌 연동·은행 앱 탑재는 미구현(B18 — 은행 API 는 쓰지 않았다, 원화 정산은 Q24). 대구로페이 발급·충전 창구가 iM뱅크·iM샵(한국경제 2025-07-29 · K-F16)이라 '한 지갑'은 그 창구에 얹는 그림 — 컨소시엄과 함께 가설(B21). '금융서비스 연계'가 선불·가상자산 규제를 뜻하면 Q14(B22).` },
  // ---- Q57 신설 (2026-10-19 — 핵심 C9 '다음 3개월과 바라는 것'. 56문항에 없던 질문 · 보고서 그림 9-1 ①)
  { core: 'C9', rubric: 'C2 · D', q: '다음 3개월 동안 무엇을 하고, 은행·대구시·주최 측에 바라는 것은 무엇입니까?', a: A_C9, b: ['B22', 'B5', '(2027 시범의 현실성) Q52'],
    memo: `C9 와 같은 문장(한 상수). 보고서 그림 9-1 ①(2026-10 ~ 2027-01 — 팀 계획, 어느 칸도 기관과 합의하지 않음): 은행 단독 구멍(설계 C1~C3 → 시험 → 앱 → 역할별 열쇠로 시험망 재배포 — 완료 = xfail 표시를 지운 시험 ${BH_XFAIL}개 통과) · 레드팀 라운드 2(사람 외부인, 건수 힌트 없이) · 빅데이터활용센터 대구로 결제 반출본 신청 · 서구청·대구시·집행 은행 제안·협의 · 법률 검토 의뢰. 대구체인 접속 정보는 대구테크노파크에 신청한다(K-F14). 날짜·성과는 약속하지 않는다. CI 재가동은 계획 칸에 있지만 'CI가 돈다'고 말하지 않는다. 투자·자금 계획은 저장소에 없어 물으면 '이번 자료에 넣지 않았습니다'.` },
];
must(QA.length === 57, '질의응답은 Q1~Q57');
const qa = (n) => QA[n - 1];

// ---------------------------------------------------------------- 질의응답 5분 구성 — 핵심 12 · 위험 5 · 시나리오 3 (2026-10-19, 예전 상위 8 ★1~★8 을 대신함)
// 순서는 다섯 심사 모의(은행 · 공공/복지 · 기술 · AI · 사업)의 질문 확률 P = 1 − Π(1 − p) × 중요도(1~3, 아이 혼자 결제만 2.5)로 정한 크기 감각이다.
// 필드: id · title(묶음) · kw(카드의 질문 키워드) · who(주로 묻는 사람) · q(대표 질문) · a(말할 답 — A_C*, 외움) · f(꼬리 — k 카드 키워드 · q 되물음 · a 한 줄, 외움)
//       · vars(심사위원별 변형 — mem: true 면 외움·카드 PDF 에 실음, 아니면 연습만) · alts(다른 되물음 — 연습만) · short(4:00 뒤 짧은 답) · b(띄울 화면) · see(참고 Q) · memo
// 각 Q 의 core 는 그 Q 가 합쳐진 핵심 — Q 의 답이 핵심 답과 다르면 메모 첫머리에 'C n 핵심 답을 먼저'를 붙인다(아래 CORE_DIFF 에서 센다 — 손으로 적지 않는다)
const BNO = (id) => EDITION[10].N + parseInt(String(id).slice(1), 10); // 숨김 보조 B n 의 10분판 덱 번호
// C5 꼬리의 가스 범위는 9번 ② 와 같은 BH_GAS_SPAN(지급·재연결 합친 범위를 바깥으로 반올림 — +4~7%). 따로 Math.round 하면 재연결 5.5% 가 6 으로 올라간다
const PAY_TTL = parseInt(grab(/^PAYMENT_TTL = (\d+)/m, read('app/services/payments.py'), '결제 승인 대기 시간')[1], 10); // 180
must(DECK_DATE.startsWith('2026') && String(GOV.ym).startsWith('2026'), "핵심 답의 '올해·내년'은 2026년 기준(서구 2027 본예산 · 정부 조사 2026-06)");
const CORE = [
  { id: 'C1', title: '사업성 — 손익분기와 그 전제', kw: '손익분기 · 급식 하나로 사업?', who: '사업 · 공공 · 은행', rubric: 'C1 · C2',
    q: `급식만으론 사업이 아니라는데, 손익분기는 정확히 어디서 납니까? ${BX_L.assumption.team}명 인건비는 언제 나옵니까?`,
    a: A_C1,
    f: { k: '전제가 남의 손?', q: '그 전제(대구로페이 한 지갑·대구체인)는 둘 다 남의 손 아닙니까?', a: '맞습니다, 둘 다 저희가 정할 수 없습니다. 그래서 2027년 서구 시범은 사업이 아니라 실증으로 잡았습니다.' },
    vars: [{ who: '공공 — 예산이 줄어드나, 늘어나나', a: `줄어든다고는 말하지 못합니다. 지원금 본체는 지금처럼 지방비이고, 새로 드는 건 운영료와 구축비, 대구체인이면 노드 운영비입니다. ${FEE_PCT}면 서구 운영료 ${BD.seogu_fee_0_1}이고 구축비 제안가는 없습니다. 현행 계약이 비공개라 더 싸다고도 하지 않습니다.` }],
    alts: [
      { who: '은행', q: '체인 수수료는 은행이 얼마나 냅니까?', a: `공개 체인 단가로 서구 시범이면 상한 연 ${BD.seogu_year_chain}, 결제 한 건 ${BD.pay_krw_spoken}꼴입니다. 은행이 대신 내는 설계이고 합의 전입니다.` },
      { who: '사업', q: '시장이 없는 것 아닙니까?', a: `전국 급식카드를 다 가져도 ${FEE_PCT}면 연 ${eok(bizv('TAM-MEAL-0_1'))} 원이라, 시장은 같은 지갑에 얹을 지역화폐입니다.` },
      { who: '사업', q: "'천 원이 안 된다'는 게 복제 비용입니까?", a: `아닙니다, ${BD.setup_one_program}은 장부에 올리는 비용뿐입니다. 여러 구청·사업을 올리는 개발과 연동비는 아직 세지 않았습니다.` },
    ],
    short: '급식만으론 손익분기가 안 나고, 대구로페이 한 지갑과 대구체인이 전제입니다. 합의 전입니다.',
    b: ['§biz', 'B21', `(단위 비용·${BD.setup_one_program} 내역) B20`], see: [48, 51, 34],
    memo: `${FEE_PCT}는 이익률이 아니라 운영비를 포함한 총수입(부산 동백전 2022 — C4 꼬리). 공개 체인이면 대구로페이 체인비 상한 연 ${eok(bizv('DRP-CHAIN-TOTAL-UPPER'))} 원을 빼고 ${eok(bizv('DRP-NET-0_1-PUBLIC'), 2)} 원(인건비·서버 전)만 남는다(사업화_수치.json DRP-NET-0_1-PUBLIC). 대구체인이면 체인비는 0원이지만 노드·운영은 시 예산이다. 은행 체인비 되물음의 상한(서구 ${BD.seogu_year_chain})과 시장 되물음의 연 ${eok(bizv('TAM-MEAL-0_1'))} 원은 다른 숫자 — 한 답에 같이 쓰지 않는다. 서구 아동 ${fmt(bizv('SEOGU-KIDS'))}명은 시나리오 값이라 말하지 않는다. 현행 카드사 이름(2022 교체)은 먼저 꺼내지 않는다.` },
  { id: 'C2', title: 'AI 성능 — 합성 데이터와 실제 데이터', kw: '실제 성능 · 실데이터는 언제', who: 'AI·데이터', rubric: 'A1',
    q: `부정을 직접 심고 직접 잡았는데 ${FR_ALL}건 다 잡은 게 의미가 있습니까? 실제 데이터로는 언제 어떻게 검증합니까?`,
    a: A_C2,
    f: { k: '라벨은 어디서?', q: '실데이터엔 정답 라벨이 없는데 어디서 구합니까?', a: '담당자가 확인한 결과를 정답으로 쌓아 같은 지표로 잽니다. 다만 올린 가게 위주라 놓친 부정은 안 보입니다.' },
    alts: [
      { who: 'AI', q: '같은 Claude가 만든 수법이면 블라인드입니까?', a: `완전한 블라인드는 아닙니다. 별도 Claude 세션이 특징을 안 보기로 선언하고 낸 수법은 ${korN(RT_N)} 중 ${korN(RT_HIT)}만 검토 목록에 올랐고, 같은 계열 모델이라 사람 재시험이 남았습니다.` },
      { who: 'AI', q: '가상 가게 데이터는 무엇에 근거했습니까?', a: '설정은 모두 저희 가정입니다. 공식 통계에 맞춰 봐도 심야 결제 비율은 아직 낮고, 미사용 비율은 오히려 멀어졌습니다. 그래서 현실과 같다고 하지 않습니다.' },
      { who: 'AI', q: '실데이터는 언제 받습니까?', a: '반출 신청은 다음 석 달 계획에 있고, 받는 날짜는 아직 말씀드릴 수 없습니다.' },
    ],
    short: '실제 성능은 모릅니다. 합성 데이터 값이고, 실제 결제 데이터는 아직 못 받았습니다.',
    b: ['B16', 'B25', '(실데이터 경로) §limits', '(합성 근거) B24'], see: [],
    memo: `반출본 = 대구디지털혁신진흥원 빅데이터활용센터의 대구로 결제 반출본(신청 전 — 합의한 것 없음, docs/REALDATA.md). '탐지율 몇 %'로 바꿔 말하지 않는다. 블라인드는 선언으로만 지킨 눈가림이다(금지 파일이 든 전체 체크아웃 · 지시문의 건수 힌트 — docs/ai/redteam.json prompt_caveats). 검토 목록에 오른 둘 중 ${RT_BORDER.join('·')}는 평가자 판정 경계라 빼면 ${korN(RT_N_STRICT)} 중 ${korN(RT_HIT_STRICT)}(B25), 정지 권고까지 간 것은 더 적다. 실데이터 라벨은 확인 편향이 있다(탐지기가 올린 가맹점 위주 — REALDATA.md).` },
  { id: 'C3', title: '왜 블록체인 — 공유 DB·은행 DB면 안 되나', kw: '왜 블록체인 · 공유 DB면?', who: '기술 · 은행', rubric: 'A2',
    q: '기관들이 같이 보는 공유 DB에 수정 불가 로그를 붙이면 똑같지 않나요? 은행 DB에 구청 연동만 붙이면요?',
    a: A_C3,
    f: { k: '원장 DB도 변조 잡는데?', q: '원장 DB(해시 체인)도 변조는 잡지 않습니까?', a: '원장 DB도 변조는 잡습니다. 차이는 운영자가 고칠 수 있느냐이고, 모두가 믿는 운영자가 있으면 DB로 충분합니다.' },
    vars: [{ who: '은행 — 은행 DB에 구청 연동만 붙이면', a: A_C3_BANK, mem: true, ptr: '은행이 물으면' }],
    alts: [
      { who: '기술', q: '허가형 대구체인 노드는 누가 돌립니까?', a: '대구체인 노드 구성은 접속 정보를 못 받아 아직 모릅니다. 기관마다 노드와 열쇠를 둬야 옮기는 의미가 있습니다.' },
      { who: '기술', q: '지금 조회 사이트에서 보여 주세요', a: '네, 보조 화면의 계약 주소로 열 수 있습니다. 계약 소스 검증 전이라 원시 값이 보일 수 있습니다.' },
    ],
    short: "결제 때마다 장부 규칙이 구청의 '끝났다'를 직접 읽습니다. 기관이 하나면 DB로 충분합니다.",
    b: ['§why', 'B2', 'B10', '(허가형) B9'], see: [11, 51],
    memo: `은행 혼자 되돌리는 구멍은 묻지 않으면 먼저 꺼내지 않는다 — 되물으면 바로 C5. '위변조 불가'는 '공개 장부에서는'을 붙여서만. 시험망 보강 회차의 장부 거절 기록 ${RF.ok ? `${RF.nRev}건(status 0 — ${shortHash(RF.rev.hash)} · ${shortHash(RF.sus.hash)})` : '없음'}. 조회 화면은 B10 아래 줄의 계약 주소(전체 표기)로 연다 — 화면의 거래 해시는 줄인 표기라, 전체 해시는 docs/deck/testnet_evidence.md · testnet_reinforce.json. 계약 소스 검증 전이라 원시 값이 보일 수 있다고 먼저 말한다.` },
  { id: 'C4', title: '은행이 얻는 것 — 수수료 0원인데 왜 들어가나', kw: '은행에 남는 것', who: '은행 · 사업', rubric: 'C1',
    q: '이 구조에 은행이 왜 들어가야 합니까? 가게 수수료 0원에 체인 수수료는 은행이 내면, 은행에 남는 게 뭡니까?',
    a: A_C4,
    f: { k: "0.1%는 '수익 안 내겠다' 조건?", q: `${FEE_PCT}는 부산은행이 '수익 안 내겠다'며 받은 조건 아닙니까?`, a: `맞습니다. 그래서 ${FEE_PCT}는 이익이 아니라 운영비를 포함한 총수입으로 셌고, 공개 체인이면 대구 한 지갑만으론 손익이 안 맞습니다.` },
    alts: [
      { who: '은행', q: '은행 앱·계좌와는 어떻게 잇습니까?', a: '지금은 은행 앱이 아니라 웹 시민 앱이고 보호자는 계좌 없이 씁니다. 보호자 창구는 한 지갑과 묶을 때의 가설입니다.' },
      { who: '사업', q: '은행이 거절하거나 직접 만들면요?', a: '그러면 집행·정산 주체가 없어 이 구조는 서지 않습니다. 장부·증명 코드는 은행이 바뀌어도 같습니다.' },
    ],
    short: '금액 이득은 아직 없고, 은행 몫은 집행과 정산, 가게·보호자 창구입니다. 합의 전입니다.',
    b: ['§biz', 'B21'], see: [56],
    memo: "iM뱅크의 2022 급식카드 이력·교체 사유는 꺼내지 않는다('대구로페이 발급·충전 창구가 iM뱅크'까지만 — 운영대행 계약 형태 미확인, K-F16). '보호자 창구'는 10번 화면의 가설 표현이다 — 지금 앱에는 계좌가 없으므로 되물으면 첫 되물음 줄로 바로 인정한다. 가맹점 수수료·충전금 이자·낙전 수입은 설계상 갖지 않고, 예치 이자는 지자체 세외수입이라 은행 수익으로 적지 않는다(docs/business/사업화_계획.md). 컨소시엄은 가설(참여·배분 모두 합의 전)." },
  { id: 'C5', title: '은행 혼자 되돌리는 구멍 — 체인이 지금 보장하는 것', kw: '은행 혼자 옮기면 · 탈중앙?', who: '기술 · 공공(되물음)', rubric: 'A2 · B2',
    q: '은행 혼자 지원금을 다른 증명에 옮겨 붙일 수 있다면, 이 체인이 실제로 보장하는 게 뭡니까? 탈중앙입니까?',
    a: A_C5,
    f: { k: '고치면 다 막히나 · 비용', q: '고치면 다 막힙니까? 비용은요?', a: `아니요, 은행과 구청이 담합하면 고쳐도 못 막습니다. 결제 가스는 그대로이고, 로컬 추정으로 지급·재연결이 ${BH_GAS_SPAN.slice(1)} 늘어납니다.` },
    alts: [{ who: '기술', q: '영상 ③이 그 구멍과 같은 겁니까?', a: '네, 같은 재연결 함수입니다. 영상 ③은 이전 증명을 살려 둔 채 옮겼고, 그 잔액도 앞서 구청이 폐기한 증명에서 은행 혼자 이어 온 돈이었습니다.' }],
    short: `지금은 은행 혼자 우회할 수 있고, 구청 승인 서명으로 막겠습니다. ${BNO('B5')}번 화면입니다.`,
    b: ['§limits', 'B5', '(말할 수 있는 것) B6'], see: [],
    memo: `'탈중앙입니까?'면 '탈중앙은 주장하지 않습니다'를 먼저 붙인다. '고치면 어느 기관도 혼자 못 한다'는 다시 배포하고 xfail 표시를 지운 뒤에만 — 지금은 '막겠습니다'(계획). 시험 ${BH_XFAIL}개는 시나리오 A·B만 재현하고 영상 ③(15번 재연결)은 C(이전 증명을 살려 둔 채 — 시험 없음). 가스 비율은 로컬 시험 사본 기준 추정(지급 +${BH_GRANT_PCT} · 재연결 +${BH_REBIND_PCT}). 세 번째 되물음이면: 고친 뒤에도 대구시가 구청 관리 계정을 바꾸는 경로(setIssuerController)는 남아, 관리 계정 교체 지연(timelock)이 설계 밖 과제다(design_bank_hole.json).` },
  { id: 'C6', title: 'AI의 몫 — 규칙 엔진 아닌가', kw: '그게 AI인가 · 규칙 엔진?', who: 'AI·데이터 · 기술', rubric: 'A1',
    q: '이상치 모델을 빼도 정지 권고가 한 건도 안 바뀐다면 결국 규칙 엔진 아닙니까? 그게 AI입니까?',
    a: A_C6,
    f: { k: `AI 점수만 쓰면 ${f2(AM_C10.auc.anomaly_pct.ap)}?`, q: `AI 점수만 쓰면 ${f2(AM_C10.auc.anomaly_pct.ap)}인데 왜 낮은 순서를 씁니까?`, a: `AI 점수만 쓰면 ${f2(AM_C10.auc.anomaly_pct.ap)}인 건 맞습니다. 정지 권고는 이유를 설명해야 해서 이유 붙은 가게를 앞에 둡니다. 순서를 바꿀지는 새 수법으로 다시 재고 정하겠습니다.` },
    alts: [
      { who: 'AI', q: "'규칙만' 판은 동률이라 불공정한 비교 아닙니까?", a: '맞습니다, 그 비교는 AI 쪽에 유리합니다. 규칙만 쓰면 이유 없는 가게가 모두 같은 순위라 점수가 낮게 나옵니다. 그래서 AI 몫은 순서로만 말합니다.' },
      { who: 'AI', q: '복지 매칭에서 AI는 무엇을 합니까?', a: `규칙으로 좁힌 후보 안에서 Claude가 서비스를 고르고 이유를 씁니다. 그 경로는 가짜 응답 시험으로만 확인했고, 품질은 재지 않았으며 목록은 샘플 ${N_WELFARE}건, 시연은 규칙 결과입니다.` },
    ],
    short: '정지는 규칙이 정하고 AI는 검토 순서를 정합니다. 합성 데이터 기준입니다.',
    b: ['B15', 'B23', '(복지 매칭) B12'], see: [],
    memo: `'AI' = Isolation Forest. ${f2(AM_C10.auc.rule.ap)}(규칙 점수만) · ${f2(AM_C10.auc.anomaly_pct.ap)}(AI 점수만) · ${f2(ABL_AP10[1])}(IF 를 뺀 운영 순서)는 서로 다른 셈 — 섞어 말하지 않는다. 운영 순서가 AI 점수보다 낮은 이유는 Q27(진단 정렬 ${f2(DIAG10.ap)}은 결과를 본 뒤 잰 것이라 운영 규칙이 아니다). '참고' 등급이 검토 목록 밖이라 숨김 10%의 부정 ${ABL_NOTE_FRAUD}곳이 거기 머문다는 점은 동률 되물음 뒤 한 문장으로만. 복지 매칭의 Claude 경로는 모의 응답 시험(tests/test_matching.py)으로만 확인했다(app/matching.py — 규칙이 후보를 좁히고 Claude 가 고름).` },
  { id: 'C7', title: '오권고·오정지 — 누가 누르고 누가 책임지나', kw: '멀쩡한 가게 정지 · 책임', who: '은행 · AI·데이터 · 공공', rubric: 'A1 · C1',
    q: '정지는 담당자가 누른다는데 그 담당자가 은행 직원 아닙니까? 멀쩡한 가게를 세우면 책임은 어떻게 나눕니까?',
    a: A_C7,
    f: { k: '검토 목록 부담은?', q: '검토 목록 부담은요? 대구 전체로는?', a: `검토 목록엔 정상 가게도 오릅니다. 대구 전체로 단순 비례하면 월 약 ${DAEGU_REVIEW}곳이고, 규모만 보는 합성 수치입니다.` },
    vars: [
      { who: '공공 — 구청이 잘못 폐기하면 아이가 거절되나', a: '네, 거절됩니다. 단말엔 사유 없이 거절만 뜹니다. 구청이 소명 메모를 적어 다시 발급하면, 남은 지원금은 새 증명으로 옮겨집니다.', mem: true, ptr: '잘못 폐기면' },
      { who: 'AI·데이터 — 대구 전체로 오탐이 얼마나', a: `자격 폐기는 구청이, 가게 정지는 은행 담당자가 누르고 AI는 권고만 합니다. 합성 데이터에선 정상 가게 정지 권고가 없었지만, 95% 상한으론 대구 월 약 ${Math.round(DAEGU_SUS_UP)}곳까지 가능합니다. 검토 목록엔 정상 가게가 대구 단순 비례로 월 약 ${DAEGU_REVIEW}곳 오릅니다.` },
    ],
    alts: [{ who: '은행', q: '오정지로 깎인 매출은 누가 물어 줍니까?', a: '배상 기준은 아직 없습니다. 지금 있는 건 소명 접수, 정지 중 정산 보류, 해제 기록뿐이고 절차는 기관 검증 전입니다.' }],
    short: '폐기는 구청이, 정지는 은행 담당자가 누르고 AI는 권고만 합니다.',
    b: ['§screens', 'B15', '(숫자) B23'], see: [16],
    memo: `구청 잘못 폐기(Q54) 흐름은 공개 시연 서버가 재배포 전(main ca54191 — 로컬 장부)인 동안 노트북 로컬 서버로만 보인다(체크리스트의 배포 확인). 담당자 이름은 스스로 적는 값(역할별 공용 비밀번호 — ARCHITECTURE.md L14)이라 '개인 책임 추적'은 장담하지 않는다. 숫자는 합성 데이터 × 대구 가맹점 ${fmt(DAEGU.merchants)}곳 단순 비례(크기 감각용 — docs/ai/metrics.json daegu_scale, 검토 목록 월 ${DAEGU.conditions.base.monthly_normal_review_ci_exact.map((v) => Math.round(v)).join('~')}곳 구간).` },
  { id: 'C8', title: '공개 장부와 개인정보 — 가명이면 괜찮나', kw: '공개 장부 개인정보 · 법', who: '기술 · 공공 · 은행', rubric: 'A2 · B2',
    q: '공개 체인에 지갑 주소별 지급·결제가 남으면 가명이어도 다 이어지지 않습니까? 개인정보보호법상 괜찮습니까?',
    a: A_C8,
    f: { k: '영지식 증명은?', q: '영지식 증명이나 연결 불가능성은요?', a: '영지식 증명은 쓰지 않았습니다. 지금 방식인 SD-JWT는 일부 항목만 보여 줄 뿐, 같은 사람이 낸 증명끼리 이어지는 건 못 막습니다.' },
    alts: [
      { who: '공공', q: '14세 미만·파기 의무는?', a: '파기 의무와 14세 미만 아동 정보 처리는 아직 풀지 못했고, 법률 검토 전입니다.' },
      { who: '은행', q: '금융거래 비밀은?', a: '맞는 지적입니다. 결제를 장부에 올리는 주체가 은행이라 생기는 쟁점인데, 저희 법률 검토 목록엔 아직 없어 더하겠습니다.' },
      { who: '은행', q: '선불전자지급수단 아닙니까?', a: '해당 여부는 아직 법률 검토 전입니다. 해당하면 등록과 충전금 별도 관리가, 발행 주체가 은행이면 면제 여부가 쟁점입니다.' },
    ],
    short: '괜찮다고 말하지 않습니다. 가명정보로 보고 법률 검토와 함께 정하겠습니다.',
    b: ['B7', '(법) B22'], see: [],
    memo: `'개인정보 0'·'가명이라 괜찮다' 금지(정오표). 지급액 = 월 ${fmt(MONTHLY)}원 × 아동 수(app/config.py)라 아동 수가 드러난다. 시민 앱이 은행에 보낼 ${kor(N_SHOWN)} 가지(자격·거주 시도·가명 번호·아동 수)를 보여 주고 동의받는다(Q3·Q14). 금융거래 비밀(금융실명법)은 저장소 법 표에 없는 빈칸 — 아는 척하지 않고 '더하겠다'.` },
  { id: 'C9', title: '다음 단계와 바라는 것', kw: '다음 3개월 · 바라는 것', who: '사업 · 은행', rubric: 'C2 · D',
    q: '다음 3개월 동안 구체적으로 뭘 하십니까? 은행·대구시에 원하는 게 정확히 뭡니까?',
    a: A_C9,
    f: { k: '3개월 뒤 성공 기준?', q: '3개월 뒤 무엇으로 진척을 판단하면 됩니까?', a: `은행 혼자 하는 공격을 재현한 시험 ${BH_XFAIL}개가 장부에서 거절되고, 기관별 열쇠로 시험망에 다시 배포되는 것입니다.` },
    alts: [
      { who: '은행', q: '은행이 개발비를 대야 합니까?', a: '저희 설계에선 아닙니다. 구축비는 지자체 발주가 전제이고, 제안가는 아직 없습니다.' },
      { who: '사업', q: '2027 서구 시범은 현실적입니까?', a: '합의된 건 없습니다. 서구 내년 본예산은 올해 12월에 의결돼서, 들어갈 길은 내년 정보화 발주나 실증 과제입니다.' },
    ],
    short: '계획은 구멍 막고 재배포, 데이터 반출 신청, 기관·법률 검토 시작입니다. 합의된 건 없습니다.',
    b: ['B22', '(구멍) B5'], see: [52, 56],
    memo: '보고서 그림 9-1 ①을 세 동사로 줄인 답이다(Q57 메모). 대구체인 접속 정보는 대구테크노파크(K-F14). 날짜·성과는 약속하지 않는다.' },
  { id: 'C10', title: '경쟁과 해자 — 0원 입찰 시장에서 어떻게 이기나', kw: '경쟁 · 해자 · 0원 입찰', who: '사업', rubric: 'C1 · C2',
    q: "지역화폐 운영대행은 '착', 코나아이, 카드사가 0원까지 입찰하는 시장입니다. 어떻게 이깁니까? 해자가 뭡니까?",
    a: A_C10,
    f: { k: "'착'도 블록체인?", q: "'착'도 블록체인 아닙니까?", a: "맞습니다, '착'도 블록체인입니다. 다만 '착'은 돈만 장부에 올리고, 저희는 자격 증명과 폐기 확인까지 결제 때 장부가 봅니다." },
    alts: [
      { who: '사업', q: '은행·카드사가 따라 하면요?', a: '따라 하는 걸 막을 수는 없습니다. 코드만으론 해자가 아니라서, 먼저 시범을 해 본 기술 공급자로 남는 게 목표이고 배분은 합의 전입니다.' },
      { who: '공공', q: '정부 개선안의 변동 알림이면 충분하지 않습니까?', a: '변동 알림은 통보를 빠르게 하는 것이고, 저희는 결제 때마다 장부가 구청 표시를 직접 읽습니다.' },
    ],
    short: '가격으로 싸우지 않고, 첫 시범 실적이 해자여야 합니다. 지금 해자는 없습니다.',
    b: ['B21'], see: [],
    memo: "'착'과의 차이를 '블록체인이라서'로 답하지 않는다. '현행보다 싸다' 금지. 0원 입찰 구조(가맹점 수수료로 회수)는 NABO 출처(C-F13)까지만. 가게 0원은 원화 정산 설계 전이라 목표. 변동 알림 비교는 팀 해석." },
  { id: 'C11', title: '아이 혼자 결제 · 폰 없는 가정', kw: '아이 혼자 결제 · 폰 없는 가정', who: '공공', rubric: 'B2',
    q: '아이들이 혼자 식당이나 편의점에서 쓰는데, 보호자 폰으로 승인해야 하면 아이 혼자는 못 쓰는 거죠? 폰 없는 가정은요?',
    a: A_C11,
    f: { k: '병행하면 일이 두 배?', q: '병행하면 구청 일은 두 배 아닙니까?', a: '병행 기간엔 구청 일이 겹치는 게 맞고, 병행 방식과 규모는 구청과 정해야 합니다.' },
    alts: [{ who: '공공', q: '조부모·디지털이 서툰 보호자는요?', a: "정부 조사의 미사용 원인에 '사용방법 미숙지'도 있어, 먼저 풀 과제로 봅니다." }],
    short: '지금은 못 합니다. 보호자 폰 승인이라 지금 카드와 함께 쓰는 게 전제입니다.',
    b: ['B18', '§limits'], see: [],
    memo: `마지막 장 '아이가 끼니를 거르지 않으면서'와 바로 이어지는 질문이라 중요도 2.5. 결제는 보호자 폰이 ${PAY_TTL}초 안에 승인한다(app/services/payments.py PAYMENT_TTL). 실물 카드·QR 을 해법처럼 말하지 않는다(구현·검증 없음). '현행 카드 병행'은 팀 가정, 기관 합의 전.` },
  { id: 'C12', title: '원화 정산 — 토큰과 원화는 어디서 맞추나', kw: '원화 정산 · 대사', who: '은행', rubric: 'C1 · B2',
    q: '가게는 결국 원화로 받아야 합니다. 장부 토큰 잔액과 실제 원화는 어디서 맞춥니까? 정산 주기나 대사는 설계돼 있습니까?',
    a: A_C12,
    f: { k: '원화는 어느 계정에?', q: '토큰 잔액만큼 원화는 어느 계정에 묶여 있습니까?', a: '그 계정 구조도 설계 전입니다. 집행 전 예산 이자는 지자체 몫이라 은행 수익으로 세지 않았습니다.' },
    alts: [{ who: '은행', q: '실제로 서비스하면 어디가 먼저 터집니까?', a: '장부가 멈추면 결제도 멈추고, 결제 취소·환불이 없고, 기관 열쇠가 한 서버에 있습니다. 그래서 현행 카드 병행이 전제입니다.' }],
    short: '원화는 아직 안 움직입니다. 송금·주기·대사는 은행과 설계할 몫입니다.',
    b: ['B10', 'B20', '(미구현) B18'], see: [16],
    memo: '토큰 담보 계정·펌뱅킹 구조를 지어내지 않는다(설계 없음). 장부의 정산 함수는 정지 가맹점도 받는다 — 보류는 앱 규칙(ARCHITECTURE.md L11), 물으면 그대로. 원화 이체는 모의(비목표 N7 — app/world.py).' },
];
must(CORE.length === 12 && CORE.every((c, i) => c.id === `C${i + 1}`), '핵심 문항은 C1~C12');
// 위험 문항 — 정직한 답이 '아직 · 모릅니다 · 가설'인 것. '아직'을 먼저 말하고 계획으로 끝낸다
const RISKS = [
  { id: 'R1', title: '키 관리 — 은행 키가 털리면', who: '기술', q: '구청·대구시·은행·시민 키를 각각 누가 어디에 보관합니까? 은행 운영 키가 털리면 어떻게 됩니까?',
    a: '아직 한 계정, 한 서버입니다. 시험망에선 대구시와 은행 역할이 한 계정이고, 서구청 키도 거기서 만들어 권한만 나눴습니다. 은행 키가 새면 지원금을 마음대로 발행할 수 있어서, 다시 배포할 때 최소한 세 역할의 열쇠는 나누겠습니다.',
    dont: ["'기관별로 키를 나눴다' — 장부 위 주소만 나뉘었고 보관은 아님", "'은행 키는 바꿀 수 있다' — 은행(operator) 계정은 배포 때 고정이라 새면 재배포", "'멀티시그로 막는다' — 설계 밖 · 기관 합의 전", 'HSM·개인 계정이 있는 것처럼', '비밀번호·PIN·키 값 — 필요하면 발표자에게 받음'],
    b: ['B4'], see: [11, 16] },
  { id: 'R2', title: '1인 팀 — 실행이 됩니까', who: '사업', q: '1인 팀이시죠. 솔직히 실행이 됩니까? 개발은 누가 했고 운영은 누가 합니까?',
    a: `혼자 실서비스는 못 합니다. 약 ${WEEKS}주 동안 제가 AI 코딩 도구로 앱과 장부, 검증을 만들었고, 로컬에서 통과한 자동 시험 ${TESTS_PASSED_LOCAL}개가 근거입니다. 운영은 은행 컨소시엄 안에 ${kor(BX_L.assumption.team)} 명 팀을 두는 가설이고 합의 전입니다.`,
    dont: ["'CI가 돈다' — GitHub 결제 문제로 멈춤, 근거는 로컬 실행", "AI 도구 사용을 숨기거나 'AI가 다 만들었다'", '법인·채용·자문·투자를 저장소 근거 없이'],
    b: ['B18'], see: [23, 48, 55],
    memo: `'${TESTS_PASSED_LOCAL}개'는 마지막 전체 로컬 실행(2026-10-16)의 통과 수 — 모은 시험은 ${TESTS}개(pytest --collect-only)이고 ${TESTS_E2E_WEBKIT + 1} 건너뜀(WebKit ${TESTS_E2E_WEBKIT} · 외부 데이터 1) · ${TESTS_XFAIL} xfail(은행 단독 구멍 — 일부러 실패하게 고정, Q41). '다 통과했나'를 물으면 이 셋을 그대로. 첫 커밋 ${FIRST_COMMIT}.` },
  { id: 'R3', title: '구청 업무량 · 행복e음 연계', who: '공공', q: '이게 들어오면 담당자가 가구마다 승인·폐기·분실 재발급까지 해야 하잖아요. 일이 늘어나는 것 아닙니까? 행복e음과 연계는 됩니까?',
    a: '줄어든다고 말씀드리지 못합니다. 지금은 구청이 가구마다 발급 승인과 폐기 사유를 직접 누르고, 업무량은 재지 않았습니다. 행복e음 연계도 아직 없습니다. 판정 결과를 받아 승인 대기에 올리는 게 첫 과제이고, 방식은 조사 전입니다.',
    dont: ["'구청은 승인과 폐기만 합니다'(예전 Q21 의 '만')", "'자동 발급' — 자동 승인 없음", "'행복e음과 연동된다'"],
    b: ['§screens', "B18 '모의' 칸"], see: [21, 22] },
  { id: 'R4', title: '낙인이 정말 줄었나 — 마지막 장의 약속', who: '공공', q: "폰으로 결제해도 가게 주인은 지원금 결제인 걸 알지 않나요? '계산대에서 드러나지 않는 하루'라고 하셨는데 확인해 보셨어요?",
    a: '완전히는 아닙니다. 단말엔 이름과 증명 내용이 가지 않지만, 지원금 전용 결제라 가게는 압니다. 줄었는지는 재 보지 않았고, 마지막 장은 목표입니다. 시범에서 재고, 대구로페이와 한 지갑으로 묶어 구분을 어렵게 하는 것도 계획입니다.',
    dont: ["'드러나지 않습니다'(정오표 금지)", '선택 공개 얘기로 돌리기', '면담·설문을 한 것처럼'],
    b: ['B19', 'B7'], see: [10] },
  { id: 'R5', title: '고객 검증 · 지불 의사', who: '사업', q: '구청 담당자나 보호자를 인터뷰해 봤습니까? 지자체가 이 돈을 새로 낼 의사가 있는지 확인했습니까?',
    a: `아직 못 했습니다. 문제 크기는 올해 ${parseInt(String(GOV.ym).slice(5, 7), 10)}월 정부 조사 수치로 잡았고, 담당자·보호자 인터뷰나 지불 의사 확인은 없습니다. 서구청에 제안할 때 무엇에 돈을 낼지부터 묻겠습니다.`,
    dont: ['교수 멘토링·심사 피드백을 고객 검증처럼', '인터뷰·설문을 지어내기', "'현행보다 싸다' — 계약 조건 비공개", "'서구청과 협의 중' — 제안도 아직"],
    b: ['(되물으면) B21'], see: [13, 18] },
];
must(RISKS.length === 5 && RISKS.every((r, i) => r.id === `R${i + 1}`), '위험 문항은 R1~R5');
// 마무리 — 25초 이상 남으면 full(마지막 장 태그라인으로 닫음), 그보다 적으면 short. '못 고친다'는 '공개 장부'를 붙여서만
must(/덜 보여주고, 더 받는다/.test(SAY.cover10), '마무리 한 문장의 끝말 = 1번 태그라인');
const CLOSING = {
  full: "저희 주장은 둘뿐입니다. 결제 때마다 장부가 구청의 '끝났다'를 직접 보고, 공개 장부라 그 기록은 은행도 몰래 못 고칩니다. 나머지는 합성 데이터와 합의 전 가설입니다. 덜 보여주고, 더 받는다.",
  short: "결제 때마다 장부가 구청의 '끝났다'를 직접 봅니다. 나머지는 합성 데이터와 합의 전 가설입니다. 감사합니다.",
  demo: "직접 보시겠다면 제 노트북에서 신청, 구청 승인, 결제, 폐기 뒤 거절까지 1분이면 보여 드립니다.",
  demoLater: '끝나고 바로 보여 드리겠습니다.',
};
// 시나리오의 시간 모델(초) — 질문 듣기(머리말 포함) · 되짚기 · 되물음 듣기 · 다음 심사위원으로 넘김 · 보조 화면 띄우기. 답 초 = 글자 ÷ 3.8
// 시각은 모두 질의응답 기준(스톱워치를 질의응답 시작에 0으로). shortAfter 뒤에 시작하는 답은 짧은 답(R 은 첫·끝 문장), oneLine 뒤면 한 줄(짧은 답의 첫 문장 + 단서 문장 · R 은 첫 문장 — 되물음·화면 없이)
// askStress: 심사위원이 머리말('발표 잘 들었습니다')을 붙여 질문이 길어지는 경우의 점검용 — 이때는 5:00 를 넘길 수 있고, 5:00 뒤에 시작하는 답은 한 줄이어야 한다
const QA_T = { ask: 18, askStress: 25, echo: 3, follow: 7, hand: 5, slide: 4, total: 300, shortAfter: 240, oneLine: 270, fullClose: 25, shortClose: 14, demoMin: 90 };
const QA_SEC = (s) => nchar(s) / RATE_TARGET;
const QA_MEM_VARS = CORE.flatMap((c) => (c.vars || []).filter((v) => v.mem).map((v) => `${c.id} ${v.who.split(' — ')[0]}용`)); // 외우는 변형 — C3 은행용 · C7 공공용
const sentencesOf = (a) => a.split(/(?<=다\.) /); // 말할 문장 나눔 — 핵심·위험·짧은 답의 문장은 모두 '…다.'로 끝난다(아래 검사)
const firstSentence = (a) => sentencesOf(a)[0];
// 4:30 뒤 한 줄 = 짧은 답의 첫 문장 + 단서 문장(합의 전 · 가설 · 합성 · 추정 · 아직 · 없습니다)만 — 시간이 없어도 단서는 떼지 않는다(카드에서 이 문장들을 굵게)
const QA_CAVEAT = /합의|가설|합성|추정|아직|없습니다/;
const oneLiner = (a) => sentencesOf(a).filter((x, i) => i === 0 || QA_CAVEAT.test(x)).join(' ');
const riskShort = (r) => { const x = sentencesOf(r.a); return x.length > 1 ? `${x[0]} ${x[x.length - 1]}` : r.a; }; // 위험 R 의 4:00 뒤 짧은 답 = 첫 문장 + 마지막 문장(카드에서 굵게)
must([...CORE.flatMap((c) => [c.a, c.short]), ...RISKS.map((r) => r.a)].every((a) => sentencesOf(a).every((x) => /다\.$/.test(x))), "핵심 답·짧은 답·위험 답의 문장은 모두 '…다.'로 끝난다(첫 문장 · 첫·끝 문장을 자르는 기준)");
RISKS.forEach((r) => must(nchar(riskShort(r)) <= 60, `${r.id} 4:00 뒤 짧은 답(첫·끝 문장) ${nchar(riskShort(r))}자 — 60자 이하`));
const qaItem = (id) => { const x = [...CORE, ...RISKS].find((y) => y.id === id); if (!x) throw new Error(`문항 ${id} 없음`); return x; };
// '누가 물으면' — 소속별로 먼저 볼 문항(주로 묻는 사람의 첫 소속 · 외우는 변형 · 위험). 카드 1쪽 한 줄
const QA_WHO = ['은행', '기술', 'AI', '공공', '사업'];
const firstWho = (w) => w.split(' · ')[0].replace(/·데이터$/, '').replace(/\(.*\)$/, '');
const QA_WHO_INDEX = QA_WHO.map((j) => `${j} ${[...CORE.filter((c) => firstWho(c.who) === j).map((c) => c.id), ...CORE.flatMap((c) => (c.vars || []).filter((v) => v.mem && v.who.startsWith(j)).map(() => `${c.id}▸2쪽`)), ...RISKS.filter((r) => firstWho(r.who) === j).map((r) => r.id)].join(' ')}`).join(' · ');
must([...CORE, ...RISKS].every((x) => (QA_WHO_INDEX.match(new RegExp(`\\b${x.id}\\b(?!▸)`, 'g')) || []).length === 1) && QA_MEM_VARS.length === (QA_WHO_INDEX.match(/▸2쪽/g) || []).length,
  `'누가 물으면' 줄에 핵심·위험 문항이 한 번씩, 외우는 변형이 모두 — ${QA_WHO_INDEX}`);
// 운영 원칙 — 대본(k · t)과 무대용 카드(card — 짧은 판, 없으면 카드에 싣지 않음)가 같은 데이터를 읽는다
const QA_RULES = [
  { k: '시간', t: `${QA_T.total}초 = 질문 4~5개 + 되물음 1~2개 — 다섯째는 대개 ${mmss(QA_T.shortAfter)} 뒤라 짧은 답이다. 한 문항 = 질문 듣기 약 ${QA_T.ask}초(머리말 포함) + 되짚기 ${QA_T.echo}초 + 답 22~30초. 시각은 질의응답 기준이다(스톱워치를 질의응답 시작에 0으로). ${mmss(QA_T.shortAfter)} 뒤에 시작하는 답은 짧은 답 + 화면 번호(위험 R 은 첫 문장 + 마지막 문장), ${mmss(QA_T.oneLine)} 뒤면 짧은 답의 첫 문장과 단서 문장(합의 전 · 합성 · 아직 없음 — 카드에서 굵게)만, 위험 R 은 첫 문장만(되물음·화면 없이). 질문이 끝나고 ${QA_T.fullClose}초 이상 남으면 마무리 한 문장, ${QA_T.shortClose}~${QA_T.fullClose}초면 짧은 마무리, ${QA_T.shortClose}초 미만이면 '감사합니다'만.`,
    card: `스톱워치는 질의응답 시작에 0 · ${mmss(QA_T.shortAfter)} 뒤 시작하는 답 = 짧은 답(2쪽 · R 은 굵은 두 문장) · ${mmss(QA_T.oneLine)} 뒤 = 짧은 답의 굵은 문장만(R 은 첫 문장) · 끝나고 ${QA_T.fullClose}초↑ 마무리 한 문장 / ${QA_T.shortClose}~${QA_T.fullClose}초 짧은 마무리 / 그 아래 '감사합니다'.` },
  { k: '답의 틀', t: "결론 한 문장(네 · 아니오 · 맞습니다 · 아직입니다 · 주장하지 않습니다) → 근거 하나(숫자는 둘까지, '합성 데이터 기준 · 합의 전 · 추정'을 숫자 옆에) → 한계 또는 다음 한 줄. 한 문장 = 한 호흡. 속도를 올리지 않는다.",
    card: "결론 한 문장 → 근거 하나(숫자 둘까지, '합성 · 합의 전 · 추정'을 옆에) → 한계 또는 다음 한 줄." },
  { k: '되짚기', t: "질문을 끝까지 듣고 핵심 명사 하나를 메모한 뒤 '○○를 물으셨습니다'(3초) → 결론. 두 가지를 물으면 묻는 순서대로 20초씩, 셋 이상이면 앞의 둘만 답하고 '세 번째는 ○번 화면에 있습니다'. 심사위원 소속을 보고 그 사람용 변형을 고른다.",
    card: "끝까지 듣고 '○○를 물으셨습니다'(3초) → 결론. 셋 이상 물으면 둘만 답하고 화면 번호." },
  { k: '외울 것', t: `핵심 ${CORE.length}문항의 답과 꼬리 줄 ${CORE.length}개, 변형 ${korN(QA_MEM_VARS.length)}(${QA_MEM_VARS.join(' · ')})만 외운다. 다른 변형·되물음 줄은 연습만 하고, 떠오르지 않으면 기본 답과 꼬리 줄로 답한다(무대용 카드 PDF 에는 외우는 것만 — 원본 질의응답_카드.md 에는 변형 모두). 위험 ${RISKS.length}문항(특히 R2)도 30초로 말해 본다.` },
  { k: '심사위원별 말', t: "은행 → 역할 · 돈 흐름 · 합의 전(iM뱅크의 2022 급식카드 이력·교체 사유는 먼저 꺼내지 않음) · 공공 → 복지 실무 말(재연결 · xfail · PR AUC · 가스 같은 말 금지) · 기술 → 정확한 용어 그대로, 단서 포함 · AI → '합성 데이터 기준'을 답마다 한 번 · 사업 → 숫자 1~2개와 '가설'.",
    card: "은행: 역할·돈 흐름·합의 전(2022 이력 꺼내지 않음) · 공공: 실무 말(재연결·xfail·PR AUC·가스 금지) · 기술: 정확한 용어 · AI: '합성 데이터 기준' · 사업: 숫자 1~2개와 '가설'." },
  { k: '누가 물으면', t: `소속별로 먼저 볼 문항 — ${QA_WHO_INDEX}. '▸2쪽'은 카드 2쪽의 외우는 변형(${QA_MEM_VARS.join(' · ')})이고, 핵심 줄의 빨간 표시('… → 2쪽')가 같은 곳을 가리킨다. 다른 소속이 물어도 기본 답이 먼저다.`,
    card: QA_WHO_INDEX },
  { k: '보조 화면', t: `묻거나 숫자를 되물을 때만, 한 문항에 한 장. 쇼 모드에서 번호 + Enter(B n = ${EDITION[10].N} + n). 번호를 누르며 결론을 먼저 말하고 화면 맨 위 '한 줄 답'만 가리킨다. 끝나면 ${EDITION[10].no('closing')} + Enter 로 QR 화면에 돌아온다. B8(${BNO('B8')}번)은 한계 줄('지급 주소가 증명에 묶이지 않음')이 지금 코드(app/services/enrollment.py — 요청 번호에 지급 주소를 넣고 KB-JWT 가 서명)와 어긋나 띄우지 않는다.`,
    card: `묻거나 숫자를 되물을 때만 · 화면 칸 'B n→굵은 번호'의 굵은 번호 + Enter · 복귀 ${EDITION[10].no('closing')} + Enter · B8 은 띄우지 않음.` },
  { k: '함정 질문', t: "맞는 부분부터 인정('맞습니다, ○○는 사실입니다') → 사실 하나 → 그래서 하는 일. 반박하지 않고, 틀린 전제는 끝에 한 문장으로만 바로잡는다(예: '다만 정지는 AI가 아니라 담당자가 누릅니다'). 위험 문항은 '아직'을 먼저 말하고 계획으로 끝낸다.",
    card: "맞는 부분부터 인정 → 사실 하나 → 그래서 하는 일. 틀린 전제는 끝에 한 문장으로만. 모르면 '확인하지 못했습니다' + 누구에게 확인할지." },
  { k: '모르는 질문', t: '"그 부분은 확인하지 못했습니다. 지금 아는 것은 [한 문장]이고, [무엇을 · 누구에게] 확인하면 답할 수 있습니다. 그 결과가 [어떻게] 나오면 저희 결론 중 [무엇]이 바뀝니다." — 예: 금융거래 비밀(금융실명법) 쟁점, 현행 급식카드의 기관 간 연동(Q12), 대구로페이 운영대행 계약 주기(Q18), 행복e음 연결 방식(Q22), 대구체인 노드 구성. 추측으로 채우지 않는다.',
    card: '"그 부분은 확인하지 못했습니다. 지금 아는 것은 …이고, …에게 확인하면 답할 수 있습니다." 추측으로 채우지 않는다.' },
  { k: '쓰지 않는 말', t: `탈중앙 · 조건 없는 '위변조 불가' · 개인정보 0 · '드러나지 않는다' · 표준 호환 · 실시간 · 검증 완료 · 운영 준비 · 협의 중 · 제휴 · 허락받았다 · 정상 재발급 · 'CI가 돈다' · '고치면 어느 기관도 혼자 못 한다'(지금 시제) · 탐지율·실제 성능 수치 · 서구 아동 ${fmt(bizv('SEOGU-KIDS'))}명(시나리오 값).`,
    card: "탈중앙 · 조건 없는 '위변조 불가' · 개인정보 0 · '드러나지 않는다' · 실시간 · 운영 준비 · 협의 중 · 제휴 · 허락받았다 · 'CI가 돈다' · 탐지율." },
  { k: '시연·조회', t: `공개 시연 서버는 재배포 전까지 main ca54191 코드(로컬 장부)라 구청 잘못 폐기(Q54) 흐름·단말 잠금은 노트북 로컬 서버로 보인다. 직접 시연 제안은 질문이 끊기고 ${QA_T.demoMin}초 이상 남았고 노트북 탭을 미리 열어 둔 때만. 조회 사이트를 열기 전 '계약 소스 검증 전이라 원시 값이 보일 수 있습니다'. 비밀번호·PIN 은 말하거나 띄우지 않는다(발표자에게 받음).`,
    card: "공개 서버는 재배포 전 ca54191 — Q54·단말 잠금은 노트북 로컬 · 조회 사이트는 '소스 검증 전'부터 · 비번·PIN 은 말·화면 금지." },
  { k: '캐릭터', t: `iM뱅크 캐릭터를 물으면 Q47 문장 그대로 — 화면 출처 줄을 모두 뺐으므로 이 말이 유일한 밝힘이다: "${qa(47).a}"`,
    card: `(Q47 — 화면에 출처 줄 없음) ${sentencesOf(qa(47).a).slice(0, 2).join(' ')}` },
];
const SCEN = [
  { id: 'S1', name: '은행 중심 패널(은행 2 · 사업 1)', steps: [
    { c: 'C4', who: '은행', follow: true }, { c: 'C7', who: '은행' }, { c: 'C12', who: '은행', slide: 'B10' }, { c: 'C3', who: '은행', v: 0 }, { c: 'C9', who: '사업' }] },
  { id: 'S2', name: '기술·AI 중심 패널(기술 1 · AI 1)', steps: [
    { c: 'C3', who: '기술', follow: true }, { c: 'C5', who: '기술', follow: true, slide: 'B5' }, { c: 'C6', who: 'AI' }, { c: 'C2', who: 'AI' }] },
  { id: 'S3', name: '공공·사업 중심 패널(공공 1 · 사업 1)', steps: [
    { c: 'C11', who: '공공', follow: true }, { c: 'R3', who: '공공' }, { c: 'C1', who: '사업' }, { c: 'C8', who: '공공', follow: true }, { c: 'C9', who: '사업' }] },
];
const coreOf = (id) => { const c = CORE.find((x) => x.id === id); if (!c) throw new Error(`핵심 문항 ${id} 없음`); return c; };
// 시나리오 계산 — 답이 시작하는 시각(질문 + 되짚기 뒤)으로 단계를 고른다: 4:00 전 말할 답 · 4:00~4:30 짧은 답(R 은 첫·끝 문장) · 4:30 뒤 한 줄(oneLiner · R 은 첫 문장). 끝나고 남는 시간으로 마무리를 고른다
function runScenario(sc, opt = {}) {
  const ask = opt.ask || QA_T.ask;
  let t = 0, end = 0;
  const rows = sc.steps.map((st, i) => {
    const c = qaItem(st.c);
    const risk = /^R/.test(c.id);
    must(!risk || (!st.follow && st.v == null), `${sc.id} ${c.id}: 위험 문항엔 꼬리·변형이 없다`);
    const start = t;
    const ansAt = start + ask + QA_T.echo;
    const lvl = ansAt > QA_T.oneLine ? 2 : ansAt > QA_T.shortAfter ? 1 : 0;
    const say = lvl === 2 ? (risk ? firstSentence(c.a) : oneLiner(c.short)) : lvl === 1 ? (risk ? riskShort(c) : c.short) : (st.v != null ? c.vars[st.v].a : c.a);
    const mode = lvl === 2 ? `${risk ? '첫 문장만' : '짧은 답의 굵은 문장만'}(${mmss(QA_T.oneLine)} 뒤)` : lvl === 1 ? `${risk ? '첫·끝 문장' : '짧은 답'}(${mmss(QA_T.shortAfter)} 뒤)` : st.v != null ? `${c.vars[st.v].who.split(' — ')[0]}용 답` : risk ? '위험 답' : '말할 답';
    const fol = lvl === 0 && st.follow ? { q: c.f.q, a: c.f.a } : null;
    const slide = lvl === 0 && st.slide ? st.slide : null;
    const dur = ask + QA_T.echo + QA_SEC(say) + (slide ? QA_T.slide : 0) + (fol ? QA_T.follow + QA_SEC(fol.a) : 0);
    end = start + dur;
    t = end + QA_T.hand;
    return { i, c, who: st.who, start, ansAt, end, say, mode, lvl, late: lvl > 0, fol, slide, ansSec: QA_SEC(say), folSec: fol ? QA_SEC(fol.a) : 0 };
  });
  const left = QA_T.total - end;
  const close = left >= QA_T.fullClose ? { kind: '마무리 한 문장', text: CLOSING.full } : left >= QA_T.shortClose ? { kind: '짧은 마무리', text: CLOSING.short } : { kind: '인사만', text: '감사합니다.' };
  const finish = end + QA_SEC(close.text);
  const tag = `${sc.id}${opt.ask ? `(질문 ${ask}초)` : ''}`;
  if (!opt.ask) must(finish <= QA_T.total, `${tag} 시나리오가 5분 안에 끝난다(${finish.toFixed(0)}초)`);
  rows.forEach((r) => must(r.ansAt < QA_T.total || r.lvl === 2, `${tag} ${r.c.id}: 5:00 뒤에 시작하는 답은 한 줄(짧은 답의 굵은 문장 · R 은 첫 문장)만`));
  return { ...sc, ask, rows, end, left, close, finish };
}
const SCEN_RUN = SCEN.map((sc) => runScenario(sc));
const SCEN_STRESS = SCEN.map((sc) => runScenario(sc, { ask: QA_T.askStress })); // 질문이 25초씩일 때 — 대본에 끝 시각만 적는다
must(SCEN_RUN.some((sc) => sc.close.kind === '짧은 마무리') && SCEN_RUN.some((sc) => sc.rows.some((r) => /^R/.test(r.c.id))), '시나리오에 짧은 마무리와 위험 문항이 한 번 이상 나온다(리허설에서 그 갈래를 밟는다)');
// 카드 2쪽의 시계 줄 — 시나리오에서 첫째·둘째·셋째 문항이 가장 늦게 끝난 시각(10초 올림). 이보다 늦으면 다음 답은 짧은 답
const QA_CLOCK = [0, 1, 2].map((k) => Math.ceil(Math.max(...SCEN_RUN.filter((sc) => sc.rows[k]).map((sc) => sc.rows[k].end)) / 10) * 10);
must(QA_CLOCK.every((v, k) => k === 0 || v > QA_CLOCK[k - 1]) && QA_CLOCK[2] < QA_T.shortAfter, `시계 줄 ${QA_CLOCK.map(mmss).join(' · ')} — 오름차순이고 ${mmss(QA_T.shortAfter)} 전`);
const QA_CLOCK_LINE = `시계 ${QA_CLOCK.map(mmss).join(' · ')} — 첫째·둘째·셋째 문항이 이보다 늦게 끝나면 다음 답은 짧은 답`;
// QA_LENGTHS=1 이면 말할 문장의 글자 수를 먼저 찍는다(다듬을 때 — 빌드 결과는 같다)
if (process.env.QA_LENGTHS) {
  CORE.forEach((c) => console.log(`${c.id} 답 ${nchar(c.a)} · 꼬리 ${nchar(c.f.a)} · 짧은 ${nchar(c.short)} · 변형 ${(c.vars || []).map((v) => nchar(v.a)).join('/') || '-'} · 되물음 ${(c.alts || []).map((v) => nchar(v.a)).join('/') || '-'}`));
  RISKS.forEach((r) => console.log(`${r.id} 답 ${nchar(r.a)} · 첫·끝 ${nchar(riskShort(r))}`));
  console.log(`마무리 ${nchar(CLOSING.full)} · 짧은 ${nchar(CLOSING.short)} · 누가 물으면 ${QA_WHO_INDEX.length}자 · ${QA_CLOCK_LINE}`);
  [...SCEN_RUN, ...SCEN_STRESS].forEach((sc) => console.log(`${sc.id}(질문 ${sc.ask}초) 끝 ${mmss(sc.end)} · 남음 ${Math.round(sc.left)}초 · ${sc.close.kind} · 마침 ${mmss(sc.finish)} · ${sc.rows.map((r) => `${r.c.id}${['', '(짧음)', '(한 줄)'][r.lvl]} ${mmss(r.start)}-${mmss(r.end)}`).join(' / ')}`));
}
// 길이 검사 — 핵심 답 80~120자(목표 110 이하), 꼬리 70자 이하, 짧은 답 45자 이하, 변형·위험 답 120자 이하
CORE.forEach((c) => {
  must(nchar(c.a) >= 80 && nchar(c.a) <= 120, `${c.id} 답 ${nchar(c.a)}자 — 80~120자`);
  must(nchar(c.f.a) <= 70, `${c.id} 꼬리 줄 ${nchar(c.f.a)}자 — 70자 이하`);
  must(nchar(c.short) <= 45, `${c.id} 짧은 답 ${nchar(c.short)}자 — 45자 이하`);
  (c.vars || []).forEach((v) => must(nchar(v.a) <= 120, `${c.id} 변형(${v.who}) ${nchar(v.a)}자 — 120자 이하`));
  (c.alts || []).forEach((v) => must(nchar(v.a) <= 80, `${c.id} 되물음(${v.q}) ${nchar(v.a)}자 — 80자 이하`));
  c.b.forEach((id) => must(!/B8\b/.test(id), `${c.id} 보조에 B8 을 두지 않는다(한계 줄이 지금 코드와 어긋남 — 고치기 전엔 띄우지 않음)`));
});
RISKS.forEach((r) => must(nchar(r.a) >= 60 && nchar(r.a) <= 120, `${r.id} 답 ${nchar(r.a)}자 — 60~120자`));
must(nchar(CLOSING.full) <= 90 && nchar(CLOSING.short) <= 50, '마무리 한 문장 90자 · 짧은 마무리 50자 이하');
// 쓰지 않는 말 — 핵심·위험·마무리의 말할 문장과 전체 Q 의 답(QA[].a)에서 막는다. 두 번째 칸은 부정문으로만 허용하는 꼴(예: '보증·제휴가 아닙니다')
const QA_SPOKEN = [...CORE.flatMap((c) => [c.a, c.f.a, c.short, ...(c.vars || []).map((v) => v.a), ...(c.alts || []).map((v) => v.a)]), ...RISKS.map((r) => r.a), CLOSING.full, CLOSING.short];
const QA_BANNED = [[/탈중앙입니다/], [/위변조 불가/], [/개인정보(가)? (0|없)/, /개인정보가 없다고 말하지 않/], [/드러나지 않/], [/표준 호환/], [/실시간/], [/검증 완료/], [/운영 준비/], [/협의 중/], [/제휴/, /보증·제휴가 아닙니다/],
  [/허락받/], [/정상 재발급/], [/CI가 돈/], [/탐지율은/], [/고치면 어느 기관도/], [/승인과 폐기만/]];
QA_BANNED.forEach(([re, okNeg]) => [...QA_SPOKEN, ...QA.map((q) => q.a)].forEach((s) => must(!re.test(s) || (okNeg && okNeg.test(s)), `쓰지 않는 말 ${re} — "${s.slice(0, 30)}…"`)));
// B8(띄우지 않음)은 어느 보조 목록에도 두지 않는다 — 핵심(위 CORE 검사) · 전체 Q · 위험
[...QA.map((q, i) => [`Q${i + 1}`, q.b]), ...RISKS.map((r) => [r.id, r.b])].forEach(([id, b]) => must(b.every((x) => !/\bB8\b/.test(x)), `${id} 보조에 B8 을 두지 않는다(한계 줄이 지금 코드와 어긋남)`));
// 핵심과의 관계 — 한 Q 에 하나만:
//   core: 핵심 답이 이 질문에 바로 답한다(같은 문장이면 한 상수, 다르면 '핵심 답을 먼저' — 아래 QA_CORE_FIRST 의 넷만)
//   lead: 카드에 실린 다른 줄(꼬리 · 외우는 변형)이 바로 답한다 — 그 줄을 먼저(QA_LEAD_OK)
//   rel : 주제만 가깝다 — 핵심 답으로 대신하지 않고 이 문항의 문장으로 답한다(R n 도 가능)
const QA_CORE_FIRST = { 3: 'C8', 4: 'C1', 20: 'C2', 43: 'C5' };
const QA_LEAD_OK = { 27: 'C6 f', 54: 'C7 var:0' };
function leadLine(l) { // { id, k: 'f' | 'var' | 'alt', i } → 말할 줄과 이름
  const c = coreOf(l.id);
  if (l.k === 'f') return { label: `${c.id} 꼬리 줄('${c.f.k}')`, short: '꼬리', text: c.f.a, card: true };
  if (l.k === 'var') { const v = c.vars[l.i]; const who = v.who.split(' — ')[0]; return { label: `${c.id} ${who}용 변형`, short: `${who}용`, text: v.a, card: !!v.mem }; }
  throw new Error(`lead 종류 ${l.k} — 카드에 실린 줄(꼬리 · 외우는 변형)만`);
}
const relOf = (q) => q.core || (q.lead && q.lead.id) || q.rel || null;
QA.forEach((q, i) => {
  const n = i + 1;
  must([q.core, q.lead, q.rel].filter(Boolean).length <= 1, `Q${n} 은 core · lead · rel 중 하나만`);
  if (q.core) must(CORE.some((c) => c.id === q.core), `Q${n} 의 core ${q.core} 가 CORE 에 있다`);
  if (q.rel) must([...CORE, ...RISKS].some((x) => x.id === q.rel), `Q${n} 의 rel ${q.rel} 가 CORE · RISKS 에 있다`);
  if (q.lead) {
    const l = leadLine(q.lead);
    must(QA_LEAD_OK[n] === `${q.lead.id} ${q.lead.k}${q.lead.i != null ? `:${q.lead.i}` : ''}` && l.card, `Q${n} 의 lead 는 허용된 짝(${QA_LEAD_OK[n] || '없음'})이고 카드에 실린 줄`);
    if (!q.memo || !q.memo.startsWith(`${l.label}을 먼저`)) q.memo = `${l.label}을 먼저 말한다 — 이 문장은 되물을 때.${q.memo ? ` ${q.memo}` : ''}`;
  }
});
must(Object.keys(QA_LEAD_OK).every((n) => qa(+n).lead), '허용된 lead 짝은 모두 쓰인다');
// 핵심에 합쳐진 Q 중 답이 핵심 답과 다른 것 — 메모 첫머리에 'C n 핵심 답을 먼저' 표시. 허용된 짝(QA_CORE_FIRST)만 — 핵심 답이 다른 주제면 core 가 아니라 rel
const CORE_DIFF = QA.map((q, i) => ({ q, n: i + 1 })).filter(({ q }) => q.core && q.a !== coreOf(q.core).a).map(({ n }) => n);
QA.forEach((q, i) => { if (CORE_DIFF.includes(i + 1) && !new RegExp(`^${q.core} 핵심 답을 먼저`).test(q.memo || '')) q.memo = `${q.core} 핵심 답을 먼저 말한다 — 이 문장은 되물을 때.${q.memo ? ` ${q.memo}` : ''}`; });
must(CORE_DIFF.length === Object.keys(QA_CORE_FIRST).length && CORE_DIFF.every((n) => QA_CORE_FIRST[n] === qa(n).core && new RegExp(`^${qa(n).core} 핵심 답을 먼저`).test(qa(n).memo)),
  `'핵심 답을 먼저'는 핵심 답이 그 질문에 바로 답하는 짝만(${Object.entries(QA_CORE_FIRST).map(([n, c]) => `Q${n}→${c}`).join(' · ')}) — 지금 ${CORE_DIFF.map((n) => `Q${n}→${qa(n).core}`).join(' · ')}`);
must(QA.every((q) => !/★/.test(`${q.q}${q.a}${q.memo || ''}`) || /예전 ★/.test(q.memo || '')), "Q 문항에 ★ 표시가 남지 않는다(예전 ★ 를 말하는 '예전 ★' 만)");
const QA_CARD_PAGES = 2; // 무대용 카드(질의응답_카드.pdf) 쪽수 — HTML 이 .page 두 장으로 나누고, scripts/build_qa_card.py 가 렌더 뒤 넘침과 쪽수를 확인한다
const coreQs = (id) => QA.map((q, i) => ({ q, n: i + 1 })).filter(({ q }) => relOf(q) === id).map(({ n }) => n); // 그 핵심(또는 위험)과 이어진 Q 번호 — core · lead · rel

// 정오표 (report ch5 표 5-6 + 학습자료) — 대본 부록
const ERRATA = [
  ['개인정보 0건 · 0바이트, 불변성과 파기 의무 무충돌', '직접 식별정보(이름·소득·아이 정보)는 장부에 없음. 가명 주소·가명 번호·지급액·가맹점·시각은 가명정보로 남음. 파기 의무 대응은 미해결'],
  ['폐기는 비가역, 재발급으로만 복구', '폐기 표시 자체는 되돌릴 수 없지만, 그 효력은 은행의 잔액 재연결로 우회할 수 있음(고칠 예정)'],
  ['오프체인 검증을 건너뛰어도 체인에서 막힘', '지급·결제 때 장부 규칙이 다시 확인하는 것은 폐기·서명키 신뢰·발급기관 활성·가명 번호 중복 넷뿐, 그것도 은행이 넘긴 값 기준'],
  ['사람 간 이전 · 현금화 불가', '사람 간 이전 함수가 없음. 가게와 짠 현금화(카드깡)는 장부가 못 막아 AI 탐지와 담당자 정지로 대응'],
  ['개인정보 검사 15/15 통과', '이벤트 인자 형식 검사 15/15'],
  ['결제 약 11만 · 지급 약 20만 가스', `시험망 실측 결제 ${fmt(PAY_GAS)} · 지급 ${fmt(GRANT_GAS)} 가스(앞의 값은 로컬)`],
  ['등록 가스가 전체의 85%', `서구 ${SEOGU_SHOPS}곳 등록은 ${(SEOGU_REG_GAS / SUM.total_gas * 100).toFixed(1)}%(85%는 모의 가맹점 등록 포함)`],
  ['자동 테스트 124개', `${TESTS}개(pytest --collect-only, 실제 브라우저 시험 ${TESTS_E2E}개 포함 — 지갑 서명·세 화면 한 바퀴 등. 그중 Safari용 ${TESTS_E2E_WEBKIT}개는 WebKit 이 있을 때만이라 여기서 돈 것은 ${TESTS_E2E_RUN}개)`],
  ['합성 데이터 30개월', `가상의 한 달을 ${SEEDS}번 새로 만듦(시드 ${SEEDS}개, 각 1개월 독립)`],
  ['회피형 쪼개기 0/30 → 30/30', `정지 권고 ${EVA_OLD.split_recommended}→${EVA_NEW.split_recommended}, 확인 필요 이상 ${EVA_OLD.split_reviewed}→${EVA_NEW.split_reviewed}(합성 데이터 기준)`],
  ["영상 자막 '이름이나 개인정보는 기록되지 않습니다'", `이름·소득·아이 정보는 남지 않음. 가명 주소의 지급·결제 기록은 남고 서로 이어짐(${VIDEO_IS_FIXED ? "정정판 영상에서 '정정' 표시와 함께 고침" : '발표자가 말로 바로잡음'})`],
  ["영상 자막 '누가 지원받았는지는 체인에 남지 않았습니다'", `이름 대신 쓴 지갑 번호(가명 주소)의 기록은 남음(${VIDEO_IS_FIXED ? "정정판 영상에서 '정정' 표시와 함께 고침" : '발표자가 말로 바로잡음'})`],
  ["IF(이상치 모델) 조건이 정지 권고의 '안전장치'", `IF 조건을 빼도 합성 ${ABL_N}개 조건의 정지 권고가 같음 — IF 의 몫은 순위(docs/ai/ablation_if.json)`],
  ["'거절은 장부에 기록이 없다'(시험망 전체)", RF.ok ? `영상 회차의 거절만 기록이 없음 — ${RF_MMDD} 보강에서 장부 거절 ${RF.nRev}건을 status 0 기록으로 남김(B10)` : '영상 회차의 거절은 미리 돌린 결과라 기록 없음'],
  ["계산대에서 '지원 대상이라는 사실도 가지 않는다' · '지원 대상이 드러나지 않는다'", `단말에 이름·증명 내용은 가지 않음. 다만 지원금 전용 결제라 가게는 지원금 결제인 줄 앎 — 지역화폐와 한 지갑은 계획(${REF_NOT_RECEIVED}, PurposeVoucher.sol:246-248)`],
  ["'은행이 끝낸 자격을 되살린다'", '폐기 표시 자체는 못 끈다. 은행이 남은 지원금을 다른 증명에 옮겨 붙여(rebind) 그 효력을 우회한다'],
  ["정지 권고에는 '서로 다른 증거 2개'", "'이유 2개'는 같은 결제 묶음을 다른 각도로 센 경우가 많아 독립된 증거가 아님"],
  ["실데이터 적재: '매핑에 없는 컬럼은 읽지 않음'", '결과·보고서·화면으로 옮기지 않음(적재 중에는 메모리에 올라감)'],
];

// ---------------------------------------------------------------- 도우미
function text(slide, str, o) {
  const opt = Object.assign({ fontFace: KO, color: C.ink, fontSize: 14, isTextBox: true, margin: 0, valign: 'top' }, o);
  slide.addText(str, opt);
}
function rect(slide, x, y, w, h, fill, o) {
  slide.addShape('rect', Object.assign({ x, y, w, h, fill: { color: fill }, line: { color: fill, width: 0 } }, o || {}));
}
function card(slide, x, y, w, h, o) {
  const opts = Object.assign({ x, y, w, h, fill: { color: C.card }, line: { color: C.card, width: 0 }, rectRadius: RADIUS.card }, o || {});
  slide.addShape('roundRect', opts);
}
function whiteCard(slide, x, y, w, h) {
  slide.addShape('roundRect', {
    x, y, w, h, fill: { color: C.white }, line: { color: C.line, width: 0.75 }, rectRadius: RADIUS.white,
    shadow: { type: 'outer', color: '000000', blur: 4, offset: 1, angle: 90, opacity: 0.08 },
  });
}
function circleGlyph(slide, x, y, d, glyph, fill, color, size) {
  slide.addShape('ellipse', { x, y, w: d, h: d, fill: { color: fill }, line: { color: fill, width: 0 } });
  text(slide, glyph, { x, y, w: d, h: d, align: 'center', valign: 'middle', fontSize: size || 14, bold: true, color: color || C.white });
}
function chip(slide, x, y, w, h, label, fill, color, o) {
  slide.addShape('roundRect', { x, y, w, h, fill: { color: fill }, line: { color: fill, width: 0 }, rectRadius: IM_STYLE ? h / 2 : Math.min(0.08, h / 2) }); // iM: 알약 모양
  text(slide, label, Object.assign({ x, y, w, h, align: 'center', valign: 'middle', fontSize: 10.5, bold: true, color }, o || {}));
}
// 證 인장은 팀 정체성 색(accent) 그대로(iM_브랜딩.md '하지 않을 것') — dark: 어두운(ink) 장 위에서는 앱 머리 로고처럼 흰 바탕 칸 위에 얹는다(accent 는 흰 바탕 6.29:1, ink 위로는 2.62:1)
function seal(slide, x, y, size, dark) {
  const col = C.accent;
  slide.addShape('roundRect', { x, y, w: size, h: size, fill: dark ? { color: C.white } : { color: C.ink, transparency: 100 }, line: { color: col, width: 2 }, rectRadius: size * 0.16 });
  text(slide, '證', { x, y, w: size, h: size, align: 'center', valign: 'middle', fontSize: size * 40, bold: true, color: col, fontFace: 'Malgun Gothic' });
}
function footer(slide, label, dark) {
  const col = (dark || slide._dark) ? C.onDarkMuted : C.muted; // 어두운 장 10.1:1(예전 9AA6B1) · 리디자인 장은 darkSlide() 가 _dark 표시를 남긴다
  // 리디자인 장(_dark · _light)은 바닥글도 본문 격자(G.x ~ G.right)에 맞춘다(수정 2차 — 캡션 왼쪽 0.75 · 쪽 번호 오른쪽 12.58) · 숨김 보조·15분판은 예전 0.55 / 12.78
  const redesign = slide._dark || slide._light;
  text(slide, FOOTER, { x: redesign ? G.x : 0.55, y: 7.08, w: 9, h: 0.25, fontSize: 10, color: col });
  text(slide, String(label), { x: redesign ? G.right - 2.98 : 9.8, y: 7.08, w: 2.98, h: 0.25, fontSize: 10, color: col, align: 'right' });
  // iM 캐릭터 출처 줄은 화면에 넣지 않는다(팀장 결정 2026-10-16) — 출처·'보증·제휴 아님'은 발표자 노트(IM_NOTE)와 Q47 로 말한다
}
// o.subFs: 부제 크기를 장마다 줄일 때(기본 TS.sub)
function header(slide, kicker, title, sub, o) {
  if (IM_STYLE) {
    rect(slide, 0.55, 0.39, 0.05, 0.17, C.mint); // iM 민트 막대 — 13pt 글자 높이 안에
    text(slide, kicker, { x: 0.67, y: 0.35, w: 12.08, h: 0.30, fontSize: TS.kicker, bold: true, color: KICKER });
  } else text(slide, kicker, { x: 0.55, y: 0.35, w: 12.2, h: 0.30, fontSize: TS.kicker, bold: true, color: KICKER });
  text(slide, title, { x: 0.55, y: 0.62, w: 12.2, h: 0.62, fontSize: 28, bold: true, color: C.ink });
  if (sub) text(slide, sub, { x: 0.55, y: 1.27, w: 12.2, h: 0.36, fontSize: (o && o.subFs) || TS.sub, color: C.muted });
}
function arrowLine(slide, x, y, w, h, color, o) {
  slide.addShape('line', Object.assign({ x, y, w, h, line: { color: color || C.muted, width: 1.75, endArrowType: 'triangle' } }, o || {}));
}
function imgPath(name) { return path.join(SCREENS, name); }
// 화면 캡처의 한 부분(crop, 픽셀)을 상자(box, 인치) 안에 비율을 지켜 넣는다 — o.top: 위에 붙임 · o.left: 왼쪽에 붙임(기본은 가운데)
function cropImg(slide, file, pw, ph, crop, box, o) {
  const sc = Math.min(box.w / crop.w, box.h / crop.h);
  const dw = crop.w * sc, dh = crop.h * sc;
  const x = (o && o.left) ? box.x : box.x + (box.w - dw) / 2;
  const y = box.y + ((o && o.top) ? 0 : (box.h - dh) / 2);
  slide.addImage({ path: imgPath(file), x, y, w: pw * sc, h: ph * sc, sizing: { type: 'crop', x: crop.x * sc, y: crop.y * sc, w: dw, h: dh } });
  slide.addShape('rect', { x, y, w: dw, h: dh, fill: { color: C.ink, transparency: 100 }, line: { color: C.line, width: 0.75 } });
  return { x, y, w: dw, h: dh };
}
// 한 줄씩 끊는 글 — [굵은 머리, 본문] 또는 문자열
// o.psa: 문단 뒤 간격(pt, 모든 run) · o.bullet: 문자열 줄 앞 '· '를 떼고 가운뎃점 글머리로(빈 줄 '' 은 그대로)
// 문단 옵션은 한 문단의 run 마다 똑같이 붙인다(pptxgenjs 는 run 마다 문단 옵션을 쓴다) · 줄 끝에 '\n' 을 붙이지 않고 breakLine 으로 끊는다
function lines(arr, o) {
  const opt = o || {};
  const runs = [];
  const para = (ln) => {
    const p = {};
    if (opt.psa != null) p.paraSpaceAfter = opt.psa;
    if (opt.bullet && ln !== '') p.bullet = { characterCode: '00B7', indent: 12 };
    return p;
  };
  arr.forEach((ln, i) => {
    const last = i === arr.length - 1;
    const p = para(ln);
    if (Array.isArray(ln)) {
      // 글머리표는 [머리, 본문] 쌍의 첫 run 에만 — 둘째 run 에도 주면 pptxgenjs 가 새 문단을 열어 글머리표가 둘이 된다.
      const p2 = Object.assign({}, p);
      delete p2.bullet;
      runs.push({ text: ln[0], options: Object.assign({ bold: true, color: opt.headColor || C.ink }, p) });
      runs.push({ text: ln[1], options: Object.assign({ breakLine: !last, color: opt.color || C.ink }, p2) });
    } else {
      const t = (opt.bullet && typeof ln === 'string' && ln.startsWith('· ')) ? ln.slice(2) : ln;
      runs.push({ text: t, options: Object.assign({ breakLine: !last, color: opt.color || C.ink }, p) });
    }
  });
  return runs;
}
// 같은 글자에서 marks 의 낱말만 모양(굵게·색·크기)을 바꾼 run 배열 — 숫자·문구는 한 글자도 바꾸지 않는다.
// marks: [[needle, options], …] (모든 곳) · base: 나머지 run options · '\n'은 breakLine 으로(끝에 LF 를 남기지 않음)
function hl(str, marks, base) {
  const out = [];
  const push = (t, o) => String(t).split('\n').forEach((piece, k, arr) => {
    if (piece) out.push({ text: piece, options: Object.assign({}, base || {}, o) });
    if (k < arr.length - 1 && out.length) out[out.length - 1].options.breakLine = true;
  });
  const ms = (marks || []).filter((m) => m && m[0]);
  let rest = String(str);
  while (rest) {
    let best = null;
    ms.forEach(([n, o]) => { const i = rest.indexOf(n); if (i >= 0 && (!best || i < best.i)) best = { i, n, o }; });
    if (!best) { push(rest, {}); break; }
    if (best.i) push(rest.slice(0, best.i), {});
    push(best.n, best.o);
    rest = rest.slice(best.i + best.n.length);
  }
  return out;
}

// ---------------------------------------------------------------- 리디자인 컴포넌트 (어두운 본편 · 2026-10)
// 참고 덱(2025 KPR 공모전 수상작 '뮤지엄엘') 꼴: 거의 검정 바탕 · 강조색 하나(iM 민트) · 가운데 2줄 머리말 · 장마다 그림 하나 · 큰 숫자 ·
// 작은 출처 · 넉넉한 여백. 글자 크기는 TS.h1~caption, 자리는 G. 기존 도우미(text·rect·card…)는 그대로 두고 여기 것은 모두 새 이름이다.
// 장마다 darkSlide(s)(또는 lightSlide) 를 먼저 부르면 컴포넌트가 테마(T)를 읽고 바닥글(footer)도 어두운 색으로 그린다.
const THEME = {
  // accent 는 면·막대·테두리·강조 면(highlight) 색, accentText 는 글자에 쓰는 강조색 — 어두운 장은 둘이 같고(민트 8.3:1), 밝은 장은 민트 글자가 2.0:1 이라 진한 민트 006B5A(bgLight 5.81:1 · white 6.46:1 · card 5.49:1)
  dark: { bg: C.bgDark, surface: C.surface, surface2: C.surface2, hi: C.onDarkHi, body: C.onDark, muted: C.onDarkMuted, dim: C.onDarkDim, accent: C.accentDark, accentText: C.accentDark, accentInk: C.ink, red: C.redOnDark, line: C.lineDark, dotted: C.dottedDark, bar: C.barGray, chip: C.surface2, kwStyle: 'text', structure: C.im },
  // 밝은 장: 민트 글자는 밝은 바탕 2.0:1 이라 못 쓰므로 낱말 강조는 민트 면 + ink 글자(box) · 글자 강조(kicker · 큰 숫자 · 막대 값 · 괄호)는 accentText · 문제 글자는 accent(5.7:1). IM_STYLE=0 은 예전 accent(AE3527 · 5.66:1)
  light: { bg: C.bgLight, surface: C.white, surface2: C.card, hi: C.ink, body: C.ink, muted: C.muted, dim: C.muted, accent: C.accentDark, accentText: IM_STYLE ? '006B5A' : C.accent, accentInk: C.ink, red: C.accent, line: C.line, dotted: C.edge, bar: C.gray, chip: C.card, kwStyle: 'box', structure: C.im },
};
function T(s) { return s._light ? THEME.light : THEME.dark; }
function darkSlide(s) { s.background = { color: C.bgDark }; s._dark = true; s._light = false; return THEME.dark; }
function lightSlide(s) { s.background = { color: C.bgLight }; s._dark = false; s._light = true; return THEME.light; }
// 낱말 강조 run 옵션 — 어두운 장은 민트 글자, 밝은 장(또는 o.box)은 민트 면 + ink 글자
function kwOpt(s, o) { const t = T(s); return (t.kwStyle === 'box' || (o && o.box)) ? { highlight: t.accent, color: t.accentInk, bold: true } : { color: t.accent, bold: true }; }
// 작은 머리 라벨(가운데 · 민트 13pt · 자간) — 참고 덱의 'SUMMARY' · '< … >' 자리. 밝은 장은 accentText(진한 민트 — 민트 글자는 밝은 바탕 2.0:1)
function kicker2(s, label, o) {
  const t = T(s), oo = o || {};
  text(s, label, { x: oo.x != null ? oo.x : G.x, y: oo.y != null ? oo.y : G.kickerY, w: oo.w || G.w, h: 0.3, fontSize: TS.kickerDark, bold: true, color: oo.color || t.accentText, align: oo.align || 'center', valign: 'middle', charSpacing: 1 });
}
// 가는 규칙선(가로 전체) — 머리말 띠와 그림 띠 사이
function ruleLine(s, y, o) { const t = T(s); s.addShape('line', { x: 0, y: y != null ? y : G.ruleY, w: 13.33, h: 0, line: { color: (o && o.color) || t.line, width: 0.75 } }); }
// 점선 안내선(세로) 끝에 작은 ×  — 참고 덱의 머리말 위 장식
function dottedGuide(s, x, y1, y2, o) {
  const t = T(s);
  s.addShape('line', { x, y: y1, w: 0, h: y2 - y1, line: { color: t.dotted, width: 0.75, dashType: 'sysDot' } });
  if (!(o && o.noCross)) text(s, '×', { x: x - 0.15, y: y2 - 0.02, w: 0.3, h: 0.24, fontSize: 12, color: t.dim, align: 'center', valign: 'middle' });
}
// 2줄 가운데 머리말 — 첫 줄 보통(맥락, TS.h1) · 둘째 줄 굵게(주장, TS.h2 ≥ 30) · 둘째 줄의 keyword 만 민트. 줄마다 40자 이하(must).
// o: { kicker, keyword | [..], keyword1, align, x, w, y, fs1, fs2, box, rule(기본 true) } → 머리말 아래 y 를 돌려준다
function headline2(s, line1, line2, o) {
  const t = T(s), oo = o || {};
  const fs1 = oo.fs1 || TS.h1, fs2 = oo.fs2 || TS.h2;
  must(fs2 >= 30 && (!line1 || line1.length <= 40) && line2.length <= 40, `머리말 2줄 규칙(둘째 줄 ≥ 30pt · 줄마다 40자 이하): ${line1} / ${line2}`);
  const x = oo.x != null ? oo.x : G.x, w = oo.w || G.w, align = oo.align || 'center';
  let y = oo.y != null ? oo.y : G.h1Y;
  if (oo.kicker) kicker2(s, oo.kicker, { y: y - 0.36, x, w, align });
  const kw = kwOpt(s, oo);
  if (line1) {
    text(s, hl(line1, [].concat(oo.keyword1 || []).filter(Boolean).map((k) => [k, kw]), { color: t.muted }), { x, y, w, h: fs1 * 1.5 / 72, fontSize: fs1, align, valign: 'top' });
    y += fs1 * 1.5 / 72;
  }
  text(s, hl(line2, [].concat(oo.keyword || []).filter(Boolean).map((k) => [k, kw]), { color: t.hi, bold: true }), { x, y, w, h: fs2 * 1.5 / 72, fontSize: fs2, bold: true, align, valign: 'top' });
  y += fs2 * 1.5 / 72;
  if (oo.rule !== false) ruleLine(s, oo.ruleY != null ? oo.ruleY : Math.max(G.ruleY, y + 0.12));
  return y;
}
// 큰 숫자 타일 — value(민트 · TS.hero) + unit(TS.heroUnit, 흰) / label(TS.label) / o.sub(TS.caption). o.textHero: 숫자 대신 낱말(TS.heroText)
// o: { plate(기본 true), key(테두리 민트), align, color, fs, sub, textHero }
function heroNumber(s, x, y, w, h, value, unit, label, o) {
  const t = T(s), oo = o || {}, align = oo.align || 'center';
  if (oo.plate !== false) s.addShape('roundRect', { x, y, w, h, fill: { color: t.surface }, line: { color: oo.key ? t.accent : t.line, width: oo.key ? 1.25 : 0.75 }, rectRadius: 0.12 });
  const vfs = oo.fs || (oo.textHero ? TS.heroText : TS.hero);
  const runs = [{ text: String(value), options: { fontSize: vfs, bold: true, color: oo.color || t.accentText } }];
  if (unit) runs.push({ text: ` ${unit}`, options: { fontSize: oo.unitFs || TS.heroUnit, bold: true, color: t.hi } });
  // 값 줄 높이 — 낱말 두 줄(textHero)은 큰 숫자 한 줄과 같은 자리를 쓴다(타일 넷의 이름 줄이 맞게)
  const vh = (oo.textHero ? TS.hero : vfs) * 1.35 / 72;
  text(s, runs, { x: x + 0.12, y: y + 0.16, w: w - 0.24, h: vh, align, valign: 'middle', lineSpacingMultiple: 1.0 });
  const ly = y + 0.16 + vh + 0.04, lh = oo.labelH || 0.62; // 이름 줄은 두 줄까지(16pt)
  text(s, label, { x: x + 0.12, y: ly, w: w - 0.24, h: lh, fontSize: TS.label, color: t.body, align, valign: 'top', lineSpacingMultiple: 1.05 });
  if (oo.sub) text(s, oo.sub, { x: x + 0.12, y: ly + lh, w: w - 0.24, h: Math.max(0.3, y + h - (ly + lh) - 0.06), fontSize: TS.caption, color: t.dim, align, valign: 'top', lineSpacingMultiple: 1.05 });
}
// KPI 타일(작은 큰 숫자) — value(TS.kpi · 민트) / label(TS.label) / o.sub(TS.caption)
function kpiTile(s, x, y, w, h, value, label, o) {
  const oo = Object.assign({ fs: TS.kpi, unitFs: 18 }, o || {});
  heroNumber(s, x, y, w, h, value, oo.unit, label, oo);
}
// 막대 그래프(도형으로 그림 — 차트 개체보다 LibreOffice 렌더가 같다) — data [{ label, value, key }], key 막대만 민트 · 나머지 회색 · 값 라벨 위 · 이름 아래
// o: { title('< … >' 14pt), note(캡션 12.5pt), max, fmt(value→문자열), barW, dir: 'col'(기본) | 'bar'(가로) }
function statBars(s, x, y, w, h, data, o) {
  const t = T(s), oo = o || {};
  let top = y;
  if (oo.title) { const th = oo.titleH || 0.32; text(s, oo.title, { x, y: top, w, h: th, fontSize: 14, color: t.body, align: 'center', valign: 'middle', lineSpacingMultiple: 1.05 }); top += th + 0.06; }
  const noteH = oo.note ? 0.3 : 0;
  const max = oo.max || Math.max(...data.map((d) => d.value));
  const fmtV = oo.fmt || ((v) => String(v));
  const n = data.length;
  if (oo.dir === 'bar') { // 가로 막대 — 이름 왼쪽 · 값 오른쪽
    const rowH = (h - (top - y) - noteH) / n, lw = oo.labelW || 1.6, vw = 0.9, bw = w - lw - vw - 0.2;
    data.forEach((d, i) => {
      const ry = top + i * rowH, bh = Math.min(0.36, rowH * 0.6), by = ry + (rowH - bh) / 2;
      text(s, d.label, { x, y: ry, w: lw, h: rowH, fontSize: 14, color: d.key ? t.hi : t.muted, bold: !!d.key, align: 'right', valign: 'middle' });
      rect(s, x + lw + 0.1, by, Math.max(0.04, bw * d.value / max), bh, d.key ? t.accent : t.bar);
      text(s, fmtV(d.value), { x: x + lw + 0.1 + Math.max(0.04, bw * d.value / max) + 0.08, y: ry, w: vw, h: rowH, fontSize: d.key ? 18 : 16, bold: true, color: d.key ? t.accentText : t.body, valign: 'middle' });
    });
  } else {
    const valH = 0.36, labelH = 0.34;
    const plotY = top + valH, plotH = h - (top - y) - valH - labelH - noteH - 0.06;
    const slot = w / n, bw = Math.min(slot * 0.52, oo.barW || 1.2);
    s.addShape('line', { x, y: plotY + plotH, w, h: 0, line: { color: t.line, width: 0.75 } });
    data.forEach((d, i) => {
      const bx = x + slot * i + (slot - bw) / 2, bh = Math.max(0.04, plotH * d.value / max), by = plotY + plotH - bh;
      rect(s, bx, by, bw, bh, d.key ? t.accent : t.bar);
      text(s, fmtV(d.value), { x: bx - 0.45, y: by - valH, w: bw + 0.9, h: valH, fontSize: d.key ? 20 : 16, bold: true, color: d.key ? t.accentText : t.body, align: 'center', valign: 'bottom' });
      text(s, d.label, { x: bx - 0.45, y: plotY + plotH + 0.04, w: bw + 0.9, h: labelH, fontSize: 14, color: d.key ? t.hi : t.muted, bold: !!d.key, align: 'center', valign: 'top' });
    });
  }
  if (oo.note) text(s, oo.note, { x, y: y + h - noteH, w, h: noteH, fontSize: TS.caption, color: t.dim, align: 'center', valign: 'bottom' });
}
// 같은 크기 카드 3~4칸 — items [{ title, body(문자열 '\n' 또는 run 배열), key(민트 테두리 + 민트 제목 — 나머지 제목은 흰 굵게: 장마다 강조 하나), img: { file, pw, ph, crop } }]
// o: { x, w, gap, align, titleBox(제목을 민트 면으로), imgH }
function cards3(s, y, h, items, o) {
  const t = T(s), oo = o || {};
  const n = items.length, gap = oo.gap != null ? oo.gap : 0.25, x0 = oo.x != null ? oo.x : G.x, W = oo.w || G.w, cw = (W - gap * (n - 1)) / n;
  items.forEach((it, i) => {
    const x = x0 + i * (cw + gap);
    s.addShape('roundRect', { x, y, w: cw, h, fill: { color: it.key ? t.surface2 : t.surface }, line: { color: it.key ? t.accent : t.line, width: it.key ? 1.25 : 0.75 }, rectRadius: 0.12 });
    let ty = y + 0.18;
    if (it.img) { imagePanel(s, it.img.file, it.img.pw, it.img.ph, it.img.crop, { x: x + 0.2, y: ty, w: cw - 0.4, h: oo.imgH || 1.6 }); ty += (oo.imgH || 1.6) + 0.16; }
    if (it.title) {
      const run = oo.titleBox ? [{ text: ` ${it.title} `, options: { highlight: t.accent, color: t.accentInk, bold: true } }] : [{ text: it.title, options: { color: it.key ? t.accentText : t.hi, bold: true } }];
      text(s, run, { x: x + 0.2, y: ty, w: cw - 0.4, h: 0.4, fontSize: TS.cardTitle, align: oo.align || 'left', valign: 'middle' });
      ty += 0.46;
    }
    text(s, it.body, { x: x + 0.2, y: ty, w: cw - 0.4, h: y + h - ty - 0.14, fontSize: TS.cardBody, color: t.body, align: oo.align || 'left', valign: 'top', lineSpacingMultiple: 1.15 });
  });
  return cw;
}
// '[ … ]' 한 줄 구호 — 괄호는 민트(크게), 글은 흰 굵게, 아래 가는 민트 밑줄. 괄호는 글과 따로 그려 글 양끝에 붙인다(참고 덱 ≈0.25in — 한 run 으로 그리면 공백·자폭 때문에 0.5in 벌어졌다)
// 글 너비(lw)는 추정(한글 0.92em · 영숫자 0.55em · 그 밖 0.3em — Noto·맑은 고딕 모두 한글 자폭 ≈0.9em) — 괄호 자리와 밑줄이 같은 값을 쓴다
function bracketLine(s, y, str, o) {
  const t = T(s), oo = o || {};
  const fs = oo.fs || TS.bracket, bfs = fs + 10, x = oo.x != null ? oo.x : G.x, w = oo.w || G.w, h = bfs * 1.5 / 72;
  const em = [...str].reduce((a, ch) => a + (/[가-힣]/.test(ch) ? 0.92 : /[A-Za-z0-9]/.test(ch) ? 0.55 : 0.3), 0);
  const lw = oo.lineW || Math.min(w - 1, em * fs / 72), gap = 0.2, bw = 0.5;
  text(s, str, { x, y, w, h, fontSize: fs, bold: true, color: t.hi, align: 'center', valign: 'middle' });
  text(s, '[', { x: x + (w - lw) / 2 - gap - bw, y, w: bw, h, fontSize: bfs, color: t.accentText, align: 'right', valign: 'middle' });
  text(s, ']', { x: x + (w + lw) / 2 + gap, y, w: bw, h, fontSize: bfs, color: t.accentText, align: 'left', valign: 'middle' });
  if (oo.underline !== false) s.addShape('line', { x: x + (w - lw) / 2, y: y + h, w: lw, h: 0, line: { color: t.accent, width: 0.75 } });
}
// 단서·출처 한 덩어리(캡션 띠, ≥ 12pt · 흐린 글자) — lines: 문자열 | 문자열 배열(줄마다) | run 배열. o.marks: hl 표식(예: [['실제 성능 아님', { color: t.red, bold: true }]])
function captionLine(s, lines, o) {
  const t = T(s), oo = o || {};
  const arr = Array.isArray(lines) && typeof lines[0] === 'string' ? lines : [lines];
  const runs = [];
  arr.forEach((ln, i) => {
    const r = typeof ln === 'string' ? hl(ln, oo.marks || [], { color: t.dim }) : ln;
    if (i < arr.length - 1 && r.length) r[r.length - 1].options = Object.assign({}, r[r.length - 1].options, { breakLine: true });
    runs.push(...r);
  });
  const y = oo.y != null ? oo.y : G.captionY, h = oo.h || (G.captionBottom - y);
  text(s, runs, { x: oo.x != null ? oo.x : G.x, y, w: oo.w || G.w, h, fontSize: oo.fs || TS.caption, color: t.dim, align: oo.align || 'left', valign: oo.valign || 'bottom', lineSpacingMultiple: 1.08 });
}
// 어두운 장의 칩(알약) — o.tone: 'mint' | 'red' | 'muted'(기본) · 글자 TS.chip 굵게
function chipDark(s, x, y, w, h, label, o) {
  const t = T(s), oo = o || {};
  const col = oo.tone === 'mint' ? t.accent : oo.tone === 'red' ? t.red : t.body; // 테두리
  const tcol = oo.tone === 'mint' ? t.accentText : col; // 글자 — 밝은 장의 민트 칩은 진한 민트 글자
  s.addShape('roundRect', { x, y, w, h, fill: { color: t.chip }, line: { color: oo.tone ? col : t.line, width: 0.75 }, rectRadius: h / 2 });
  text(s, label, { x, y, w, h, fontSize: oo.fontSize || TS.chip, bold: true, color: tcol, align: 'center', valign: 'middle' });
}
// 그림판 — 판(surface) 위에 캡처의 한 부분을 비율대로, 가는 테두리 · o.caption(13pt 흐린 글자, 아래)
function imagePanel(s, file, pw, ph, crop, box, o) {
  const t = T(s), oo = o || {};
  const capH = oo.caption ? 0.34 : 0;
  const inner = { x: box.x + 0.08, y: box.y + 0.08, w: box.w - 0.16, h: box.h - 0.16 - capH };
  s.addShape('roundRect', { x: box.x, y: box.y, w: box.w, h: box.h, fill: { color: t.surface }, line: { color: t.line, width: 0.75 }, rectRadius: 0.1 });
  const sc = Math.min(inner.w / crop.w, inner.h / crop.h), dw = crop.w * sc, dh = crop.h * sc;
  const x = inner.x + (inner.w - dw) / 2, y = inner.y + (oo.top ? 0 : (inner.h - dh) / 2);
  s.addImage({ path: path.isAbsolute(file) ? file : imgPath(file), x, y, w: pw * sc, h: ph * sc, sizing: { type: 'crop', x: crop.x * sc, y: crop.y * sc, w: dw, h: dh } });
  s.addShape('rect', { x, y, w: dw, h: dh, fill: { color: C.ink, transparency: 100 }, line: { color: t.line, width: 0.75 } });
  if (oo.caption) text(s, oo.caption, { x: box.x + 0.1, y: box.y + box.h - capH - 0.02, w: box.w - 0.2, h: capH, fontSize: TS.chip, color: t.dim, align: 'center', valign: 'middle' });
  return { x, y, w: dw, h: dh };
}
// 어두운 장의 3단계 쉐브론(넓히는 길) — steps [{ head, body, key }] · key 단계는 iM 파랑 면(구조색) + 흰 글자(5.07:1), 나머지 surface2 + 가는 테두리
function stepChevrons(s, x, y, w, h, steps, o) {
  const t = T(s), oo = o || {}, n = steps.length, gap = -0.1, sw = (w - (n - 1) * gap) / n, notch = h / 2;
  steps.forEach((st, i) => {
    const sx = x + i * (sw + gap), tx = sx + (i === 0 ? 0.2 : notch + 0.06), tw = sx + sw - 0.3 - tx;
    s.addShape(i === 0 ? 'homePlate' : 'chevron', { x: sx, y, w: sw, h, fill: { color: st.key ? t.structure : t.surface2 }, line: st.key ? { color: C.bgDark, width: 1.5 } : { color: t.line, width: 0.75 } });
    text(s, [{ text: st.head, options: { bold: true, breakLine: true, fontSize: oo.headFs || 17 } }, { text: st.body, options: { fontSize: oo.bodyFs || TS.label } }],
      { x: tx, y, w: tw, h, color: st.key ? C.white : t.body, valign: 'middle', lineSpacingMultiple: 1.05 });
  });
}

// 비율로 키우고 줄이는 그림판 — 장면 그림을 15분판(크게)과 10분판(반쪽)에 같이 쓴다
function pad(s, ox, oy, k) {
  const X = (v) => ox + v * k, Y = (v) => oy + v * k, D = (v) => v * k;
  const F = (v) => Math.max(9, Math.round(v * k * 2) / 2);
  const g = {
    k,
    text(str, o) { text(s, str, Object.assign({}, o, { x: X(o.x), y: Y(o.y), w: D(o.w), h: D(o.h), fontSize: F(o.fontSize || 14) })); },
    shape(type, o) {
      const oo = Object.assign({}, o, { x: X(o.x), y: Y(o.y), w: D(o.w), h: D(o.h) });
      if (o.rectRadius != null) oo.rectRadius = D(o.rectRadius);
      s.addShape(type, oo);
    },
    box(x, y, w, h, fill, line, r) {
      g.shape(r ? 'roundRect' : 'rect', { x, y, w, h, fill: { color: fill }, line: { color: line || fill, width: line ? 1.25 : 0 }, rectRadius: r || undefined });
    },
    label(str, x, y, w, h, o) { g.text(str, Object.assign({ x, y, w, h, align: 'center', valign: 'middle' }, o || {})); },
    arrow(x, y, w, h, color, dash) {
      g.shape('line', { x, y, w, h, line: { color: color || C.muted, width: 1.75, endArrowType: 'triangle', dashType: dash ? 'dash' : 'solid' } });
    },
    // iM 캐릭터(role)를 상자 안에 — 파일이 없으면 fb = person 인자 [x, y, h, color] 로 예전 픽토그램
    figure(role, box, anchor, fb) {
      if (imPlace(s, role, { x: X(box.x), y: Y(box.y), w: D(box.w), h: D(box.h) }, anchor)) return;
      g.person(fb[0], fb[1], fb[2], fb[3]);
    },
    person(x, y, h, color) {
      const d = h * 0.38, bw = h * 0.62;
      g.shape('ellipse', { x: x + (bw - d) / 2, y, w: d, h: d, fill: { color }, line: { color, width: 0 } });
      g.shape('roundRect', { x, y: y + h * 0.43, w: bw, h: h * 0.57, fill: { color }, line: { color, width: 0 }, rectRadius: bw * 0.32 });
    },
    building(x, y, w, h, color, name, fs) {
      g.shape('triangle', { x, y, w, h: h * 0.32, fill: { color }, line: { color, width: 0 } });
      g.box(x + w * 0.06, y + h * 0.32, w * 0.88, h * 0.68, C.white, color);
      if (name) g.label(name, x + w * 0.06, y + h * 0.32, w * 0.88, h * 0.68, { fontSize: fs || 15, bold: true, color });
    },
    book(x, y, w, h, color, label, fs) {
      g.box(x, y, w, h, C.white, color, 0.04);
      g.box(x, y, w * 0.16, h, color);
      for (let i = 1; i <= 3; i++) g.shape('line', { x: x + w * 0.3, y: y + h * (0.22 * i + 0.06), w: w * 0.56, h: 0, line: { color: C.line, width: 1.25 } });
      if (label) g.label(label, x - 0.25, y + h + 0.03, w + 0.5, 0.32, { fontSize: fs || 11, color: C.muted });
    },
    shop(x, y, w, color) {
      const h = w * 0.78;
      g.box(x, y + h * 0.32, w, h * 0.68, C.white, color);
      g.box(x - w * 0.05, y, w * 1.1, h * 0.32, color);
    },
    bubble(str, x, y, w, h, o) {
      const oo = o || {};
      g.shape('wedgeRoundRectCallout', { x, y, w, h, fill: { color: oo.fill || C.white }, line: { color: oo.line || C.edge, width: 1 }, flipH: !!oo.flip });
      g.label(str, x + 0.08, y, w - 0.16, h * 0.92, { fontSize: oo.fontSize || 13, color: oo.color || C.ink, bold: !!oo.bold });
    },
  };
  return g;
}

// ---------------------------------------------------------------- 장면 그림 (5.9 × 4.4 기준)
// o(리디자인 10분판 2번): minFs — 글자 크기 바닥(pad 의 k 를 곱하기 전 값 · 본문 ≥ 16pt 규칙) · wide — 말풍선을 넓혀 큰 글자가 한 줄에 들어가게 · plate — 아래 판 색(밝은 장 바탕 F2F3F4 위에서는 흰 판)
function scenePaperwork(g, o) {
  const oo = o || {}, fs = (v) => Math.max(v, oo.minFs || 0);
  g.bubble('어떤 지원이 있는지부터 스스로 찾아야', 0.0, 0.0, oo.wide ? 4.3 : 3.7, 0.72, { fontSize: fs(14.5) });
  g.figure('guardian', { x: 0.0, y: 1.15, w: 1.21, h: 1.5 }, 'center', [0.15, 1.15, 1.5, C.ink]); // 보호자 — 우디
  g.shape('flowChartMultidocument', { x: 1.25, y: 0.95, w: 2.35, h: 2.3, fill: { color: C.white }, line: { color: C.ink, width: 1.5 } });
  g.text(lines(['소득 서류', '가족관계 서류', '…']), { x: 1.45, y: 1.35, w: 1.8, h: 1.3, fontSize: fs(15), bold: true, lineSpacingMultiple: 1.3 });
  g.text('필요한 것보다 훨씬 많이', { x: 1.05, y: 3.35, w: 3.0, h: 0.4, fontSize: fs(15), bold: true, color: C.accent });
  g.shape('rightArrow', { x: 3.72, y: 1.85, w: 0.55, h: 0.45, fill: { color: C.muted }, line: { color: C.muted, width: 0 } });
  g.box(4.35, 0.95, 1.55, 2.4, C.blueSoft, C.blue, 0.1);
  g.label('기관이 알고\n싶은 것', 4.4, 1.0, 1.45, 0.62, { fontSize: fs(15), color: C.muted, lineSpacingMultiple: 1.0 }); // 10분판 k 0.98 → 14.5pt
  g.label('이 가정은\n지원 대상', 4.4, 1.62, 1.45, 0.8, { fontSize: fs(15), bold: true, color: C.ink, lineSpacingMultiple: 1.1 });
  g.label('예', 4.4, 2.45, 1.45, 0.75, { fontSize: 28, bold: true, color: C.blue });
}
function sceneCounter(g, o) {
  const oo = o || {}, fs = (v) => Math.max(v, oo.minFs || 0), bw = oo.wide ? 2.75 : 2.45;
  g.bubble('아, 지원 대상이구나', 0.0, 0.0, bw, 0.72, { fontSize: fs(14.5) });
  g.bubble('아, 지원 대상이구나', 5.9 - bw, 0.0, bw, 0.72, { fontSize: fs(14.5), flip: true });
  // 뒤에 선 사람 둘·점원은 낙인 말풍선의 주인(익명) — iM 캐릭터에게 맡기지 않고 회색 픽토그램 그대로(iM_브랜딩.md 2절 ⑤)
  g.person(0.05, 1.2, 1.75, 'B9C2CB'); // 흰 바탕에서 모양이 보이게 한 단계씩 진하게(C.line → B9C2CB → 9FAAB4)
  g.person(0.75, 1.3, 1.65, '9FAAB4');
  g.figure('child', { x: 1.45, y: 2.0, w: 0.82, h: 1.0 }, 'right', [1.65, 1.95, 1.05, C.ink]); // 아이 — 단디 학생
  g.box(2.3, 2.02, 1.0, 0.6, C.accent, null, 0.06); // 급식카드
  g.label('급식카드', 2.3, 2.02, 1.0, 0.6, { fontSize: fs(14.5), bold: true, color: C.white });
  g.person(4.75, 1.15, 1.6, C.muted); // 점원
  g.box(0.0, 3.0, 5.9, 0.16, C.ink);
  g.box(3.45, 2.42, 0.85, 0.58, C.ink, null, 0.06); // 단말
  g.box(3.55, 2.5, 0.65, 0.25, '9FB3C8', null, 0.03);
  g.box(0.25, 3.16, 5.4, 1.15, oo.plate || C.card, oo.plate ? C.line : null);
  g.label('밥값 내기 = 지원 대상임을 밝히기', 0.25, 3.25, 5.4, 0.95, { fontSize: fs(18), bold: true, color: C.accent });
}
// compact: 10분판 반쪽 — 집 아래 역할 설명과 단서를 빼고 글자를 키운다(단서는 슬라이드 각주로)
function sceneLedgers(g, compact) {
  const B = [['대구시', '사업·발급기관 관리', 0.1], ['구청', '자격을 정하고 끝냄', 2.1], ['은행', '지원금 지급·결제', 4.1]];
  const L = compact ? 17 : 13; // 10분판 k 0.84 → 14.5pt
  B.forEach(([name, role, x]) => {
    g.building(x, 0.0, 1.7, 1.0, C.ink, name, compact ? 17 : undefined);
    if (!compact) g.label(role, x - 0.1, 1.04, 1.9, 0.32, { fontSize: 13, color: C.muted });
    g.book(x + 0.5, 1.5, 0.7, 0.62, C.blue);
  });
  // 구청 장부 → 통보 → 은행 장부 → 카드 정지 절차 → 계산대
  g.arrow(3.25, 1.81, 1.3, 0, C.accent, true);
  g.label('통보', 3.25, 2.12, 1.3, 0.34, { fontSize: L, bold: true, color: C.accent });
  g.arrow(4.95, 2.2, 0, 0.98, C.accent, true);
  g.label('카드 정지 절차', 2.65, 2.52, 2.05, 0.34, { fontSize: L, bold: true, color: C.accent, align: 'right' }); // 오른쪽 끝 4.70 — 점선 화살표(4.95)에서 0.25 띄움(글자는 1.2in 안팎이라 한 줄)
  g.box(4.1, 3.24, 1.7, 0.55, C.card, C.muted, 0.08);
  g.label('계산대', 4.1, 3.24, 1.7, 0.55, { fontSize: compact ? 17 : 14, bold: true });
  g.shape('ellipse', { x: 0.25, y: 2.55, w: 0.42, h: 0.42, fill: { color: C.accent }, line: { color: C.accent, width: 0 } });
  g.label('?', 0.25, 2.55, 0.42, 0.42, { fontSize: 16, bold: true, color: C.white });
  g.text('반영됐나?', { x: 0.8, y: 2.6, w: 2.2, h: 0.36, fontSize: compact ? 17 : 14, bold: true });
  g.shape('ellipse', { x: 0.25, y: 3.15, w: 0.42, h: 0.42, fill: { color: C.accent }, line: { color: C.accent, width: 0 } });
  g.label('?', 0.25, 3.15, 0.42, 0.42, { fontSize: 16, bold: true, color: C.white });
  g.text('나중에 바뀌지 않았나?', { x: 0.8, y: 3.2, w: 3.2, h: 0.36, fontSize: compact ? 17 : 14, bold: true });
  if (!compact) g.text('장부가 따로인 일반 구조 기준 — 현행 대구 급식카드의 기관 간 연동 방식은 확인 중', { x: 0.0, y: 3.95, w: 5.9, h: 0.45, fontSize: 11, color: C.muted, lineSpacingMultiple: 1.1 });
}
function sceneBackroom(g, compact) {
  // 카드깡
  if (compact) {
    g.shop(0.05, 0.25, 1.1, C.accent);
    g.arrow(1.3, 0.72, 0.6, 0, C.muted);
    // 카드깡으로 바꾼 현금은 '정상'이 아니라 초록을 쓰지 않는다(빨강·초록 짝도 없앰 — 색약)
    g.box(2.0, 0.45, 1.05, 0.58, C.white, C.ink, 0.05);
    g.label('현금', 2.0, 0.45, 1.05, 0.58, { fontSize: 16, bold: true, color: C.ink });
    g.box(0.0, 1.35, 1.25, 0.42, C.accent, null, 0.06);
    g.label('카드깡', 0.0, 1.35, 1.25, 0.42, { fontSize: 16, bold: true, color: C.white });
    g.text('밥 없이 결제만 찍고\n현금으로 바꿔 줌', { x: 0.0, y: 1.9, w: 3.0, h: 0.75, fontSize: 16, color: C.ink, lineSpacingMultiple: 1.1 });
  } else {
    g.shop(0.05, 0.05, 0.95, C.accent);
    g.arrow(1.1, 0.45, 0.55, 0, C.muted);
    g.box(1.75, 0.22, 0.9, 0.5, C.okSoft, C.ok, 0.05);
    g.label('현금', 1.75, 0.22, 0.9, 0.5, { fontSize: 13, bold: true, color: C.ok });
    g.box(0.0, 0.95, 1.0, 0.36, C.accent, null, 0.06);
    g.label('카드깡', 0.0, 0.95, 1.0, 0.36, { fontSize: 13, bold: true, color: C.white });
    g.text('밥 없이 결제만 찍고 현금으로', { x: 1.1, y: 0.97, w: 1.95, h: 0.6, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.05 });
    // 한도 쪼개기
    for (let i = 0; i < 3; i++) g.shape('flowChartDocument', { x: 0.05 + i * 0.34, y: 1.85 + i * 0.08, w: 0.62, h: 0.75, fill: { color: C.white }, line: { color: C.accent, width: 1.25 } });
    g.box(0.0, 2.85, 1.3, 0.36, C.accent, null, 0.06);
    g.label('한도 쪼개기', 0.0, 2.85, 1.3, 0.36, { fontSize: 13, bold: true, color: C.white });
    g.text('한도를 넘는 금액을 여러 번 나눠 결제', { x: 1.5, y: 2.0, w: 1.55, h: 0.8, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.05 });
  }
  // 담당자와 가게들 — 현행 제도 장면(운영사는 iM뱅크가 아님)이라 iM 캐릭터를 두지 않는다(iM_브랜딩.md 2절 ⑥)
  g.person(3.25, 0.05, 1.05, C.blue);
  g.text('담당자 한 명', { x: compact ? 2.85 : 2.95, y: 1.13, w: 1.4, h: 0.32, fontSize: compact ? 16 : 12.5, color: C.muted, align: 'center' }); // 10분판: 사람 그림 가운데에 맞춰 가게 격자와 띄움
  for (let r = 0; r < 3; r++) for (let c = 0; c < 4; c++) g.shop(4.25 + c * 0.42, 0.1 + r * 0.42, 0.3, '9FAAB4');
  g.text(`${DAEGU_SHOPS}곳`, { x: 3.2, y: 1.55, w: 2.7, h: 0.75, fontSize: 34, bold: true, color: C.accent, align: 'right' });
  g.text('대구 아동급식카드 가맹점', { x: 2.9, y: 2.3, w: 3.0, h: 0.34, fontSize: compact ? 16 : 12.5, color: C.muted, align: 'right' });
  if (!compact) {
    g.box(3.2, 2.75, 2.7, 0.5, C.soft, null, 0.06);
    g.label('결제가 끝난 뒤 기록에서만 드러남', 3.2, 2.75, 2.7, 0.5, { fontSize: 12.5, bold: true, color: C.accent });
    g.text(`출처: ${SHOP_SRC}`, { x: 0.0, y: 3.95, w: 5.9, h: 0.45, fontSize: 10.5, color: C.muted, lineSpacingMultiple: 1.1 });
  }
}

// ---------------------------------------------------------------- 본편 슬라이드
function newSlide(pres, bg) { const s = pres.addSlide(); s.background = { color: bg || C.bg }; return s; }
// 슬라이드 노트에 덧붙일 운영 메모(말하지 않음) — 화면에서 뺀 세부를 여기에 둔다
const NOTE_EXTRA = {
  // 리디자인(2026-10): 8번 화면에서 뺀 표준 지표 표(네 열)와 그 각주를 노트 맨 앞에 — 화면은 'B23' 을 가리킨다
  ai10: (ed) => `(화면에서 뺀 표 — 기본·숨김 열은 B23(${ed.N + 23}번), 새 수법 열은 B25(${ed.N + 25}번)에 전체) 표준 지표 · 합성 데이터 기준 · 가맹점-월 · 한 달 × ${SEEDS} · 운영 순서 · 양성 ${FRAUD_PER_MONTH}/${SCORED_PER_MONTH}곳 — ${AI10_TABLE_TEXT()}. 각주: PR AUC = AP(무작위 ${f2(PR_BASE_LO)}~${f2(PR_BASE_HI)}) · 분수 = 잡은 부정/전체(재현율) · 잘못 올린 정상/전체(오탐) · 검토 목록 = 확인 필요 이상. AI(이상치 모델 · IF = Isolation Forest)의 몫 — IF를 빼면 정지 권고는 ${ABL_N}개 조건 모두 그대로 · 순위 PR AUC는 숨긴 조건 ${f2(ABL_AP10[0])} → ${f2(ABL_AP10[1])}(B15). 유병률 ${FRAUD_PER_MONTH}/${SCORED_PER_MONTH}→1/${SCORED_PER_MONTH}곳이면 ${f2(lvl(AM_C10).ap)} → ${f2(PS10['level:ap'].mean)}(Q30) · AI 점수만 ${f2(AM_C10.auc.anomaly_pct.ap)} — 운영 순서가 낮은 이유는 Q27. 새 수법 열 — 블라인드 레드팀(패턴 설계자가 특징을 보지 않음 · 별도 AI 세션), 잡힌 둘은 부록에 드러난 축, 경계 사례를 빼면 ${korN(RT_N_STRICT)} 중 ${korN(RT_HIT_STRICT)}(B25). 숨기고 10분의 1의 정지 권고 ${ST10_REC}건은 모두 월말 몰아 쓰기 — 카드깡 ${ABL_BRK.current_suspend_by_pattern.card_cashing[0]}/${ABL_BRK.current_suspend_by_pattern.card_cashing[1]} · 쪼개기 ${ABL_BRK.current_suspend_by_pattern.split_payment[0]}/${ABL_BRK.current_suspend_by_pattern.split_payment[1]}(남은 돈을 다 쓰게 심은 탓). 왼쪽 막대는 fraud_eval.json 의 위장 시험(남긴 부정 규모 ${STRESS.map((r) => `${r.label} ${r.value}건`).join(' · ')}). (화면에서 뺀 단서) 기본(포화)은 기존 집계와 같다 — 심은 부정 ${FR_ALL}건 모두 정지 권고 · 정상 오권고 ${FALSE_RECS}/${fmt(NON_FRAUD_EVALS)}. KPI 둘째 타일의 작은 줄(숨김 10%의 ${ST10_REC}건은 모두 월말 몰아 쓰기)은 docs/ai/ablation_if.json — 그 ${ST10_REC}건은 모두 '월말 3일에 같은 수급자가 한도 금액을 반복 결제한 건수' 하나가 결정적 이유였다. 같은 파일: AI(IF) 조건을 빼도 ${ABL_N}개 조건의 정지 권고가 그대로이고 AI 몫은 순위(숨김 10% PR AUC ${f2(ABL_AP10[0])} → 빼면 ${f2(ABL_AP10[1])}) — Q6. 표의 숫자는 docs/ai/metrics.json · redteam.json(보고서 docs/ai/AI_평가.md). 기본 열은 포화(AUC 1.00)라 하한 확인일 뿐 변별력이 없고, '숨기고' 열은 정상 손님 ${CAMO_HH}가구를 붙이고 부정 규모를 줄인 조건이다. '별도 AI가 만든 새 수법' = 블라인드 레드팀 라운드 1 — 탐지기를 만들지 않은 같은 계열 모델의 별도 AI 세션이 특징을 보지 않고 만들어 먼저 커밋했다(사람 팀원 아님 — 물으면 그대로 말한다, Q28). 잡힌 둘은 부록에 드러난 축(${RT_AXES.join('·')})이고 ${RT_BORDER.join('·')}는 경계 사례라 빼면 ${korN(RT_N_STRICT)} 중 ${korN(RT_HIT_STRICT)}. 표의 레드팀 열은 합성 열과 같은 모집단 A(판정 대상). PR AUC 는 average precision이고 한 달 ${SCORED_PER_MONTH}곳 중 ${FRAUD_PER_MONTH}곳이라는 유병률 가정 위의 값(Q30). 회피형 쪼개기(아동 수 특징으로 검토 ${EVA_OLD.split_reviewed}→${EVA_NEW.split_reviewed})와 결제 차단 기각은 B17(${ed.N + 17}번), 전체 표는 B23(${ed.N + 23}번), 보정표·외부 벤치마크는 B24(${ed.N + 24}번), 블라인드 레드팀은 B25(${ed.N + 25}번).`,
  limits15: (ed) => `(자세히 — 말하지 않음) 보조 ${['B5', 'B6', 'B7', 'B18'].map((id) => `${id}(${ed.N + parseInt(id.slice(1), 10)}번)`).join(' · ')}. 금액은 월 ${fmt(MONTHLY)}원 · 1회 ${fmt(PER_PAY)}원(시연 설정값), 보호자 지갑 열쇠는 서버가 대신 보관(시연용).`,
  effects: (ed) => `(화면에서 뺀 단서) 목록에 오르는 정상 가게 월 ${REVIEWS_PER_MONTH}곳은 판정 대상 약 ${SCORED_PER_MONTH}곳 중, 가짜 데이터 기준. 은행 혼자 되돌리는 구멍은 고칠 예정(${ed.no('limits')}번).`,
  next: () => `(화면에서 뺀 단서) 시험용 블록체인에 다시 올리는 것은 수수료용 시험 코인을 받은 뒤이고, 그 전엔 팀 컴퓨터에서 시험한다(B11). AI 결과는 '담당자가 한 달에 살펴볼 가게 수'로 보고한다. 다른 구청은 대구시가 신뢰 목록에 발급기관으로 추가한다. D마일(대구체인 마일리지)은 흉내 낸 장부로만 만들었고 시연에는 연결하지 않았다.`,
  biz15: (ed) => `(화면에서 뺀 단서 — 말하지 않음) 수치는 docs/business/사업화_수치.json(출처 URL·원문은 docs/business/출처.md). 체인 비용은 ${BD.price_basis} 스냅샷이고 가스 변동 시 결제 1건 ${BD.pay_range}, 서구 연 ${BD.seogu_chain_range}. 운영료 ${FEE_PCT}는 부산 동백전 2022 재선정 조건(부산은행 '수익 안 내겠다' — 운영비 포함 총수입 기준율이지 이익률이 아님), 운영대행 범위 ${FEE_RANGE_PCT}·상한 ${FEE_HI_PCT}는 국회예산정책처(2025-11). 받는 곳은 ${BX_REV.replace(' — 배분율 합의 전', '')}(배분율 합의 전 — 예전 '운영사(팀 법인)' 그림을 바꿈). 현행 대구시-신한카드 계약 조건은 비공개라 '현행보다 싸다'고 하지 않는다. 가맹점 수수료 0원은 원화 정산 설계 전이라 목표. 아동 ${fmt(bizv('SEOGU-KIDS'))}명은 시연 월 ${fmt(MONTHLY)}원으로 역산한 값(지급 횟수 추정에만 사용). 사업 추가 ${BD.setup_one_program}은 체인 가스만(개발·연동 제외). 광주 ${GJ.budget}은 대구 수치가 아니다. 보조 B20(${ed.N + 20}번) 단위 경제성 · B21(${ed.N + 21}번) 시장 · B22(${ed.N + 22}번) 조달·규제.`,
};
// 리디자인(2026-10): 9번 칸에서 캡션 띠로 옮긴 단서의 배경과 세부(고칠 설계 C1·C2 · 가스 추정 근거 · 로컬 장부·메모리) — 화면은 캡션 띠가 B5·B6·B7·B18 을 가리킨다
NOTE_EXTRA.limits10 = (ed) => `(화면 캡션 띠의 배경 — 말하지 않음) ② 은행이 옮겨 붙이는 함수는 영상 ③의 재연결(rebind)과 같다 · ${RF.ok ? `시험망은 ${RF_MMDD}에 서구청 폐기 계정만 분리했고 ${RF_STILL}` : '장부 권한은 은행 계정 하나'} · 재연결 전 폐기 확인은 앱(서버)에만 있고 장부는 모른다 · 고칠 설계(design_bank_hole.json — 계약 코드는 그대로): 구청 승인 서명 C1 · 폐기 확인 C2 · 기관별 열쇠는 완료 조건 — 가스는 C1 서명 확인 몫이고 로컬 시험 사본 추정(결제 그대로 · 지급 +${BH_GRANT_PCT} · 재연결 +${BH_REBIND_PCT}) · 시험 ${BH_XFAIL}개는 strict xfail(계약을 고치면 통과로 바뀜). ③ 복지서비스 목록은 샘플이고 매칭 품질을 잰 수치는 없다(녹화·공개 서버는 규칙 기반 — Q19·B12). ④ 옛 시연 화면(/demo)은 지갑 열쇠를 서버 메모리에 둔다(시민 앱은 폰 브라우저 — B18) · ${RF.ok ? `시험망 정산은 ${RF_MMDD}에 1건` : '정산은 로컬만'} · 잔액 회수(소각)는 로컬 장부(tests/e2e/test_full_flow.py 16단계)에서만 돌렸고 시험망 미실행 · 소명은 은행 콘솔 접수 칸만 구현(절차는 기관 검증 전 — Q8·Q16) · 공개 시연 서버는 로컬 장부이고 기관 기록(발급 대장·폐기 사유·관리 조치)은 서버 메모리라 매일 ${PUB.resetHour}시(한국 시간)에 처음 상태로 돌아간다. ${NOTE_EXTRA.limits15(ed)}`;
// 리디자인(2026-10): 3번 화면에서 뺀 장면 그림의 글 — 그림은 15분판 장면 3·4(scene3 · scene4)에 그대로 있다
NOTE_EXTRA.scenes34 = () => `(화면에서 뺀 그림의 글 — 말하지 않음) 장면 3 그림: 대구시(사업·발급기관 관리) · 구청(자격을 정하고 끝냄) · 은행(지원금 지급·결제) 장부 셋 — 구청 장부 → '통보' → 은행 장부 → '카드 정지 절차' → 계산대, 물음 둘 '반영됐나?' · '나중에 바뀌지 않았나?'. 장면 4 그림: 가게 → 현금, '카드깡 — 밥 없이 결제만 찍고 현금으로 바꿔 줌', 담당자 한 명과 가게 격자, ${DAEGU_SHOPS}곳(${SHOP_SRC}). 단서 '${SCENES34_CAVEAT}'는 화면 캡션 줄에 그대로. 정부 집계 여섯 항목(가상의 이름 발급 · 허위 결제 ${GOV.fakeN}명 약 ${GOV.fakeEok}억 원 · 부적정 업종 ${GOV.improperEok}억 원(${GOV.improperPct}%) · 심야 ${GOV.night}억 원(${GOV.nightPct}%) · 미집행 소멸 ${GOV.unspentEok}억 원(${GOV.unspentPct}% — 아이가 못 쓴 혜택, 절감 아님) · ${GOV.govs}개 지자체)은 모두 화면에 있다(큰 숫자 넷 + 아래 두 줄). 정부 개선안 셋(등록 의무화 · 변동 알림 개선 · 결제제한 확대)은 business_extra.json gov_plan — 셋에 대한 저희 답은 Q44.`;
NOTE_EXTRA.effectsNext10 = (ed) => `${NOTE_EXTRA.effects(ed)} ${NOTE_EXTRA.next(ed)} ${NOTE_EXTRA.biz15(ed)}`;
// 리디자인(2026-10): 2번 — 예전 제목·결론 두 줄은 2줄 머리말로 합쳤다(그림·말풍선 글은 그대로)
NOTE_EXTRA.scenes12 = () => `(화면 문구 메모 — 말하지 않음) 예전 제목 '서류는 뭉치로, 계산대에서는 드러나고' 와 결론 두 줄 "확인받을 것은 '지원 대상이 맞다' 한 줄" · '자격과 돈이 카드 한 장에' 는 머리말 2줄("기관이 알고 싶은 건 '지원 대상이 맞다' 한 줄인데, / 카드 한 장에 자격과 돈이 붙어 있습니다")로 합쳤다. 그림 속 글(말풍선 · 서류 · 급식카드 · '밥값 내기 = 지원 대상임을 밝히기')은 그대로.`;
// 리디자인(2026-10): 4번 캡션 띠로 줄여 쓴 문장의 원문 — 화면 캡션은 같은 낱말로 줄인 것(① '후' 글만 줄임)
NOTE_EXTRA.after10 = (ed) => `(화면 캡션 띠의 원문 — 말하지 않음) ${AFTER10_SCREEN_FULL()} · 쓴 데이터와 AI: ${AFTER10_DATA_LINE()} · ${AFTER10_AI_LINE} · ${AFTER10_LEDGER_FULL(ed)}. ① '후' 칸의 원문: ${AFTER10_ONE_FULL()}(화면은 'AI가 지원과 보여 줄 ${N_SHOWN}가지를 골라 줌'으로 줄임). (화면에서 뺀 단서 — 말하지 않음) 썸네일 네 장은 합본 브랜치의 시민 앱(/app)·가맹점 단말(/pos)·기관 콘솔(/admin) 캡처(docs/screens/apps)로, 공개 시연 서버(render.yaml${DEMO_URL ? '' : ' — 배포 준비, 주소는 발표 전 입력'})와 같은 코드다. 시연 영상은 그 전 통합 화면(/demo)이다. 가맹점 공공데이터(${SHOP_DATE} 기준 ${DAEGU_SHOPS}곳)는 대표자명·전화·사업자번호를 받자마자 버리고 서구 ${SEOGU_SHOPS}곳만 허용 목록에 올렸다. 복지서비스 목록은 샘플(복지로 API 키를 넣으면 실데이터). AI 복지 매칭은 키가 있을 때만 쓰고 녹화와 공개 시연 서버(MATCHING_ENGINE=${PUB.matching})는 규칙 기반 — 매칭 품질을 평가한 수치는 없다(${ed.no('limits')}번 ③).`;
// 리디자인(2026-10): 5번 화면에서 캡션 띠로 내린 '기존 것과 다른 점' 네 칸과 단서의 원문(같은 문구) — 항목별 비교는 B3
NOTE_EXTRA.why10 = (ed) => `(화면 캡션 띠의 원문 — 말하지 않음) ${WHY10_SERVER_LINE}. ${WHY10_ENOUGH(ed)}. ${WHY10_ASSUME}(예전 화면의 '일반 구조 가정 — 현행 연동 방식은 확인 중'). 기존 것과 다른 점(A2 차별성 · 항목별 비교는 B3(${ed.N + 3}번)): ${WHY10_CELLS().map(([hd, body]) => `${hd} — ${body}`).join(' / ')}. 가게 수수료 ${CARD_FEE_PCT}는 금융위 영세가맹점 체크카드 우대수수료율(C-F01) + 급식 가맹점이 영세 구간이라는 가정 — 급식카드 고유 요율은 미확인. 현행이 자격 변동을 어떻게 주고받는지는 조사 전(Q12) — 변동 알림 개선은 정부안(business_extra.json gov_plan). 카드 셋의 그림 글: ① 구청·대구시·은행 장부 셋 ② 구청 → 은행 장부 → 결제 ③ 구청 칸 · 대구시 칸 · 은행 칸(한 장부).`;
NOTE_EXTRA.screens10 = (ed) => `${CLIP ? `(클립 — 말하지 않음) 슬라이드가 뜨면 왼쪽 클립을 눌러 재생한다(무음 ${CLIP_LEN} — 말 28초와 함께 끝남). 장면: ${CLIP.scenes.map((c) => `${mmss1(c.start_s)} ${c.caption}`).join(' / ')}. 지금 코드를 실제 브라우저로 눌러 녹화했다(scripts/record_live_clip.py) — 로컬 장부(CHAIN_MODE=local) · 합성 데이터 · 데모 주민 '박서연 (데모)' · 본인확인 모의, 장면 안은 실제 속도이고 장면 사이 기다림만 잘라 냈다. 마지막 장면의 거절은 장부(PurposeVoucher.payWithSig)의 ${CLIP.contract_rejection.api_error} 이다. 화면 속 가게 이름은 공공데이터 서구 일반음식점(거절 사유는 시민의 증명 폐기 — 가게 탓이 아님). 재생이 안 되면 오른쪽 콘솔 캡처와 B1(${ed.N + 1}번)으로 말한다. ` : ''}(화면에서 뺀 단서 — 말하지 않음) 캡처는 합본 브랜치의 /app · /admin · /pos 화면이다. 공개 시연 서버(render.yaml — 로컬 장부 · 규칙 기반 매칭 · 합성 데이터${DEMO_URL ? '' : ' · 배포 준비'})는 같은 코드이고, 데모 주민(${PUB.residents}명 — 자격 있음 ${RES_OK_TXT}, ${RES_NO_TXT})을 고를 때마다 빈 가구를 배정하고(주민마다 ${PUB.pool}가구), ${PUB.pendingH}시간 넘게 처리되지 않은 신청은 자동 반려하며, 모두에게 영향을 주는 조치는 확인을 받고 정지는 ${PUB.restoreMin}분 뒤 저절로 풀고 사업 종료·키 교체는 ${PUB.endResetMin}분 뒤 모두 처음 상태로 되돌리며, 매일 ${PUB.resetHour}시(한국 시간)에 처음 상태로 돌아간다(app/services/public_demo.py). 주소: ${DEMO_HOST ? `${DEMO_HOST} — QR(→ ${QR_PAYLOAD})은 마무리 장(${ed.no('closing')}번)과 B27 에만 둔다(이 장의 ${CLIP ? '오른쪽 아래 칸' : '가운데 아래 칸'}은 '마지막 장 QR' 안내)` : `아직 없음 — 이 장 ${CLIP ? '오른쪽 아래 칸' : '가운데 아래 칸'}은 '직접 시연은 질의응답 때 노트북으로'. 배포 뒤 DEMO_URL 로 다시 빌드하면 '마지막 장 QR' 안내로 바뀐다`}. 자동 테스트 ${TESTS}개(실제 브라우저 E2E ${TESTS_E2E}개 포함)는 이 브랜치 기준. 시민 앱 본인확인은 모의(데모 주민 선택)이고 지갑 열쇠는 폰 브라우저에 둔다(서버 코드가 정직하다는 전제). 장부 권한은 여전히 iM뱅크 계정 하나 — 감사 화면이 체인과 기관 기록을 대조해 사후에 찾는다. 기관 기록(발급 대장·폐기 사유·관리 조치)은 서버 메모리라 재시작·초기화하면 사라진다. 질의응답에서 "구체적으로 어떻게 운영되나"가 나오면 이 슬라이드를 먼저 띄우고, 직접 써 보겠다면 보조 B27(${ed.N + 27}번). (주인공 다리 — 물으면) 김보호는 영상 속 가상 가정이고, ${CLIP ? CLIP_RESIDENT : RES_OK[0].name}은 지금 제품의 데모 주민이다 — 둘 다 실존 인물이 아니다.`;
// 리디자인(2026-10): 10번 화면에서 뺀 '얼마 드나' 칸 · '얻는 것' 줄 · '아직' 칸의 글을 노트 맨 앞에 — 화면은 B20·B21 을 가리킨다
NOTE_EXTRA.biz10 = (ed) => `(화면에서 뺀 칸 — B20(${ed.N + 20}번) · B21(${ed.N + 21}번)에 식과 출처) 얼마 드나: 결제 1건 ${BD.pay_krw_spoken} · 지원금 10만 원당 ${BD.per_100k} · 서구 1년 ${BD.seogu_year_chain}(가스 따라 ${BD.seogu_chain_range}) · ${BX_L.assumption.team}인 인건비 ${BX_L.display}(가정). 얻는 것(가설·합의 전): 지자체 — 발급·사용처·잔액 통제가 장부에 · 가게 수수료 0원(목표) / 은행 — 집행·정산 수탁 · 가맹점·보호자 계좌 접점 / 시민 — 서류 대신 증명 · 낙인 완화. 아직: 대구 한 지갑만으론 인건비 대기 어려움(운영료 ${BE_PCT} 이상 필요) → 복제(②③)가 전제 · 서버·규제 검토 전. 얼마 되나 셋째 값(화면에서 뺌): 전국 지역화폐 ${FEE_PCT} ${BD.tam_local_0_1} · → 컨소시엄과 배분(가설). 광역시 1곳 등록 약 ${CITY_ADD_MANW}은 광주 가맹점 ${CITY_ADD_SHOPS}곳 기준(B21 — 이 수치만 화면 단서 줄에서 뺌, 2026-10)이고 수수료 없는 대구체인 이식이 전제(화면 '613원' 줄에 그대로 — 손익 전제 C1). (수익 구조 — 말하지 않음) ${BX_REV}. 근거: 대구로페이 발급·충전 창구가 iM뱅크·iM샵(한국경제 2025-07-29 · K-F16)이라는 것뿐 — 컨소시엄은 아직 없고, '운영대행' 계약의 당사자·형태·기간은 원문으로 확인하지 못했다(docs/presentation/data/business_extra.json). 물으면 '가설이고 참여부터 합의 전'이라고 말한다. ${BX_L.assumption.team}인 인건비 ${BX_L.display}: ${BX_L.source.org} '${BX_L.source.title}'(${BX_L.source.published}) ${BX_L.role} 월 ${fmt(BX_L.monthly_krw)}원 × ${BX_L.assumption.team} × ${BX_L.assumption.months} — 같은 단가로 둔 가정, 2026년 적용 값은 원문을 열지 못해 쓰지 않음. = 대구로페이 한 지갑 운영료 ${BD.drp_fee_0_1}의 ${(BE_SHARE * 100).toFixed(1)}% — 0.1%는 운영사 총수입(부산 선례)이라 서버·고객센터까지 대면 대구 한 지갑만으론 손익이 안 맞는다. 복제(②③)가 손익의 전제. 경쟁·대체재(조폐공사 '착' · 카드사 급식카드 · 정부 개선안)는 B21(${ed.N + 21}번)·Q42. ${NOTE_EXTRA.effects(ed)} ${NOTE_EXTRA.next(ed)} ${NOTE_EXTRA.biz15(ed)} 가맹점 수수료 ${MERCHANT_FEE_SAVED} 원은 서구 예산 × 체크카드 ${CARD_FEE_PCT}(영세 가맹점 가정)로 가맹점이 카드사에 내던 돈 — 지자체 절감으로 세지 않는다. 광역시 1곳 ${CITY_ADD_MANW}은 광주 가맹점 ${CITY_ADD_SHOPS}곳 기준(대구 수치 아님). iM뱅크 선례는 화면에 없고 물으면 출처 수치까지만 말한다 — ${IM_PRIOR}까지 급식카드 운영사(C-F10) · 대구행복페이 운영대행 계약 ${IM_PAY_YEARS[1]}-01~${IM_PAY_YEARS[2]}-12(발행은 2023년 중단, C-F23 주) · 대구로페이 전환 창구(K-F16). 단서 줄에서 뺀 것: 1회 ${fmt(PER_PAY)}원·월 ${fmt(MONTHLY)}원은 시연 설정 · 체인 단가는 ${PRICE_DATE} 스냅샷 · 광주 ${GJ.budget}은 대구 수치가 아님. 화면 네 칸에서 뺀 각주(보조 B20·B21·B22): 가게 0원 = 가맹점이 내던 카드 수수료 연 약 ${MERCHANT_FEE_SAVED} 원이 0원으로(서구 예산 × 영세 체크카드 요율 ${CARD_FEE_PCT} 가정 · 급식카드 고유 요율은 미확인 · 지자체 절감 아님 · 원화 정산 설계 전) · 가스 변동 시 서구 연 ${BD.seogu_chain_range} · 수입은 지자체 운영료뿐 — 가게 수수료·충전금 이자·낙전은 갖지 않음(충전금 잔액 ${PREPAID_PRIVATE_PCT}가 민간 대행사 계좌에 있던 문제 회피). 대본에서 뺀 문장: '은행은 집행과 정산을 맡아 가맹점과 보호자 접점을 얻는 가설입니다'(화면 '누가 내나' 칸의 '은행 컨소시엄(가설)' 줄에 있음). 단서 줄의 '운영 서버'는 실서비스 지갑·검증 서버 — 공개 시연 서버(Render 1대, 평소 ${PLAN_KO}) 비용은 B20(${ed.N + 20}번)이고 운영 서버 비용과 다르다.`;
NOTE_EXTRA.closing10 = (ed) => `(운영 메모 — 말하지 않음) 질의응답 5분 동안 이 장을 띄워 둔다. 600초를 넘기면 먼저 깎을 문장: '${CUT_FIRST}' — 같은 내용이 오른쪽 아래 카드에 있다. ${DEMO_URL ? `QR → ${QR_PAYLOAD} · 화면 주소 ${DEMO_HOST}(입구 — 시민 앱 · 담당자 · 단말 카드). 1인 팀이라 질의응답 중에는 승인하지 못한다 — 심사위원의 신청은 질의응답이 끝난 직후 발표자 노트북의 서구청 탭에서 승인하고(대기 신청은 ${PUB.pendingH}시간 뒤 자동 반려), 결제는 단말 탭의 결제 번호로 한다. 자격 있는 데모 주민은 ${RES_OK_TXT} — ${RES_NO_TXT}` : "공개 시연 주소가 아직 없다 — 카드는 '질의응답 동안 노트북으로 세 화면 시연'. 노트북의 같은 브랜치 로컬 서버(/app · /admin · /pos)를 미리 띄워 둔다. 배포 뒤 DEMO_URL(또는 docs/presentation/demo_url.txt)을 넣고 다시 빌드하면 QR 카드로 바뀐다"}. 직접 써 보기 순서는 보조 B27(${ed.N + 27}번).`;
// 캐릭터가 나오는 장의 노트에 붙는 메모(말하지 않음 — 대본·TIMING·질의응답에는 들어가지 않는다). 화면 출처 줄을 뺀 대신(2026-10-16) 모든 캐릭터 장에
const IM_NOTE = (ed) => `(iM 캐릭터 — 말하지 않음) 단디·똑디·우디는 팀장이 iM뱅크에서 받은 캐릭터 매뉴얼의 공식 그림을 설명용으로 쓴 것이다. iM뱅크의 보증·제휴·합의가 아니다(${ed.no('biz')}번 '모두 합의 전'과 같음). 물으면: "은행 역할을 알아보기 쉽게 iM뱅크 캐릭터를 빌렸고, 합의된 것은 없습니다."`;
function notes(s, ed, t) {
  const head = `[${t.sec}초] ${slideSay(ed, t)}`;
  const im = s._im ? IM_NOTE(ed) : ''; // 캐릭터를 실제로 그린 장 모두(화면 출처 줄이 없으므로)
  const extra = [NOTE_EXTRA[t.key] ? NOTE_EXTRA[t.key](ed) : '', im].filter(Boolean).join(' ');
  s.addNotes(extra ? `${head}\n\n${extra}` : head);
}

const DRAW = {};

DRAW.cover15 = (s) => {
  s.background = { color: C.ink };
  // 오른쪽 여백 — 옅은 '證' 인장
  s.addShape('roundRect', { x: 8.95, y: 1.25, w: 3.5, h: 3.5, fill: { color: C.ink, transparency: 100 }, line: { color: '2C3946', width: 4 }, rectRadius: 0.55 });
  text(s, '證', { x: 8.95, y: 1.25, w: 3.5, h: 3.5, align: 'center', valign: 'middle', fontSize: 170, bold: true, color: '26323E' });
  seal(s, 0.9, 0.9, 1.0);
  text(s, '2026 AI Blockchain Challenge in Daegu  ·  공모주제 ⑤ 블록체인 기반 신뢰 인프라', { x: 0.9, y: 2.35, w: 11.5, h: 0.32, fontSize: 13, color: 'B9C2CB' });
  text(s, '대구 증명지갑', { x: 0.9, y: 2.75, w: 11.5, h: 1.0, fontSize: 44, bold: true, color: C.white });
  text(s, '낙인 없는 복지 집행을 위한 신뢰 인프라', { x: 0.9, y: 3.8, w: 11.5, h: 0.55, fontSize: 22, color: 'DDE3E8' });
  text(s, '덜 보여주고, 더 받는다', { x: 0.9, y: 4.55, w: 11.5, h: 0.55, fontSize: 24, italic: true, color: 'F0C9C2' });
  rect(s, 0.9, 5.65, 0.06, 0.55, C.accent);
  text(s, [
    { text: '팀  ', options: { color: 'B9C2CB' } },
    { text: '김수민', options: { color: C.white, bold: true } },
  ], { x: 1.15, y: 5.65, w: 10, h: 0.55, fontSize: 16, valign: 'middle' });
};

// 표지 한 줄 서비스 정의 (B1 — README 첫 줄과 같은 뜻)
const SERVICE_LINE = '구청 증명은 보호자 지갑에, 지원금은 지정 가게에서만 쓰이는 돈으로 — 자격과 돈을 나눕니다';
// 리디자인(2026-10): 참고 덱 표지 꼴 — 거의 검정 바탕(darkSlide) · 이름 60pt · '[ 구호 ]' 괄호 한 줄(마무리 장과 북엔드) · 사연 상자는 surface 판.
// 글자 수·문구는 그대로(서비스 정의 한 줄 · 사연 · '시연용 가상 가정' 칩). 세 캐릭터 받침판(imGreet)·사연 상자 안 픽토그램은 손대지 않음
DRAW.cover10 = (s) => {
  const t = darkSlide(s);
  seal(s, 0.9, 0.6, 0.8, true); // 어두운 장 — 흰 칸 위 accent 인장(앱 로고와 같은 모양)
  text(s, '2026 AI Blockchain Challenge in Daegu  ·  공모주제 ⑤ 블록체인 기반 신뢰 인프라', { x: 0.9, y: 1.58, w: 8.6, h: 0.32, fontSize: 14, color: t.muted });
  text(s, '대구 증명지갑', { x: 0.9, y: 1.9, w: 8.6, h: 1.15, fontSize: 60, bold: true, color: t.hi }); // 60pt — 받침판(x 9.75~)과 겹치지 않는 5in 안
  text(s, '낙인 없는 복지 집행을 위한 신뢰 인프라', { x: 0.9, y: 3.08, w: 8.6, h: 0.42, fontSize: 20, color: t.muted });
  // 구호는 '[ … ]' 괄호 한 줄(민트 괄호 · 흰 글자 24pt) — 기울임 없음(맑은 고딕에는 기울임꼴이 없다)
  bracketLine(s, 3.52, '덜 보여주고, 더 받는다', { x: 0.9, w: 4.6 }); // 이름(0.9~≈5.5, 60pt) 폭에 가운데 — '[' 가 이름 왼쪽 끝 가까이(≈1.2) 놓인다(수정 2차)
  // 서비스 정의 한 줄 — 표지에서 무엇을 만들었는지 바로 보이게(민트 막대 + 18pt)
  rect(s, 0.9, 4.46, 0.06, 0.55, t.accent);
  text(s, SERVICE_LINE, { x: 1.15, y: 4.42, w: 11.3, h: 0.62, fontSize: 18, bold: true, color: t.hi, valign: 'middle', lineSpacingMultiple: 1.1 });
  // 사연 상자 — surface 판
  s.addShape('roundRect', { x: 0.9, y: 5.14, w: 11.55, h: 1.42, fill: { color: t.surface }, line: { color: t.line, width: 0.75 }, rectRadius: 0.12 });
  const g = pad(s, 1.2, 5.3, 1);
  // 사연 상자 안 인물은 픽토그램 그대로 — 따옴표 인용문('애 아빠가 …') 바로 옆이라 캐릭터를 두면 우디·단디가 그 말을 하는
  // 부모·자녀로 읽힌다(공식 설정은 친구 사이 · iM_브랜딩.md 2절). 우디·단디는 2번 장면부터, 표지는 오른쪽 위 세 캐릭터 인사(마무리와 짝)
  g.person(0.0, 0.05, 1.0, 'DDE3E8');
  g.person(0.7, 0.42, 0.62, 'B9C2CB');
  imGreet(s);
  text(s, '“', { x: 2.75, y: 5.14, w: 0.5, h: 0.7, fontSize: 40, bold: true, color: t.accent });
  text(s, STORY_LINES.join('\n'), { x: 3.2, y: 5.26, w: 9.0, h: 0.8, fontSize: 17, color: t.body, lineSpacingMultiple: 1.2 });
  chipDark(s, 3.2, 6.1, 5.6, 0.34, '시연용 가상 가정 · 김보호 님 · 시연 입력 문구(팀 작성)', { tone: 'red' }); // 정직 표기 — 이 장의 빨강 하나
  rect(s, 0.9, 6.7, 0.06, 0.38, t.accent);
  text(s, [
    { text: '팀  ', options: { color: t.muted } },
    { text: '김수민', options: { color: t.hi, bold: true } },
  ], { x: 1.15, y: 6.7, w: 6, h: 0.38, fontSize: 15, valign: 'middle' });
};

DRAW.family = (s) => {
  header(s, '오늘 따라갈 한 가정', '김보호 님 가정의 하루', '시연을 위해 만든 가상의 가정입니다');
  const g = pad(s, 0.9, 2.0, 1);
  g.figure('guardian', { x: 0.0, y: 0.0, w: 1.7, h: 2.0 }, 'left', [0.0, 0.0, 2.0, C.ink]);
  g.figure('child', { x: 1.75, y: 0.8, w: 0.95, h: 1.2 }, 'left', [1.4, 0.75, 1.25, C.muted]);
  chip(s, 0.5, 4.22, 3.25, 0.44, '시연용 가상 가정 · 김보호 님', C.soft, C.accent, { fontSize: 14 });
  whiteCard(s, 3.95, 1.95, 8.83, 2.75);
  text(s, '“', { x: 4.25, y: 2.0, w: 0.6, h: 0.9, fontSize: 54, bold: true, color: C.accent });
  text(s, STORY_LINES.join('\n'), { x: 4.85, y: 2.3, w: 7.7, h: 1.5, fontSize: 21, bold: true, color: C.ink, lineSpacingMultiple: 1.35 });
  text(s, '시연 입력 문구(팀 작성) — 지원 찾기 화면의 사연 칸', { x: 4.85, y: 4.0, w: 7.7, h: 0.36, fontSize: 14, color: C.muted });
  // 하루 띠
  const steps = [['① 신청 창구', C.ink], ['② 계산대', C.ink], ['③ 형편이 바뀐 날', C.ink], ['④ 계산대 뒤편', C.muted]];
  const x0 = 0.55, w = 3.15, gap = -0.13, y = 5.15, h = 0.85;
  steps.forEach(([lab, col], i) => {
    const x = x0 + i * (w + gap);
    s.addShape(i === 0 ? 'homePlate' : 'chevron', { x, y, w, h, fill: { color: col }, line: { color: C.white, width: 2 } });
    text(s, lab, { x: x + (i === 0 ? 0.2 : 0.45), y, w: w - 0.75, h, fontSize: 17, bold: true, color: C.white, align: 'center', valign: 'middle' });
  });
  // 묶음선 — ①~③ 보호자의 하루, ④ 담당자의 고민
  const by = y + h + 0.14;
  const bracket = (xa, xb, label, col) => {
    s.addShape('line', { x: xa, y: by, w: xb - xa, h: 0, line: { color: col, width: 1.5 } });
    s.addShape('line', { x: xa, y: by - 0.1, w: 0, h: 0.1, line: { color: col, width: 1.5 } });
    s.addShape('line', { x: xb, y: by - 0.1, w: 0, h: 0.1, line: { color: col, width: 1.5 } });
    text(s, label, { x: xa, y: by + 0.06, w: xb - xa, h: 0.36, fontSize: 15, bold: true, color: col, align: 'center' });
  };
  bracket(x0 + 0.1, x0 + 3 * (w + gap) - 0.05, '보호자의 하루', C.ink);
  bracket(x0 + 3 * (w + gap) + 0.25, x0 + 4 * (w + gap) + 0.03, '담당자의 고민', C.muted);
};

// 장면 슬라이드: 왼쪽 그림, 오른쪽 핵심 문장 (keyLine 은 줄을 직접 끊어 쉼표 뒤 공백이 줄머리에 오지 않게 한다)
function sceneLayout(s, kicker, title, drawFn, keyLine, points) {
  header(s, kicker, title);
  drawFn(pad(s, 0.55, 1.75, 1.15));
  const x = 7.55, w = 5.23;
  card(s, x, 1.8, w, 4.95);
  text(s, keyLine, { x: x + 0.35, y: 2.05, w: w - 0.6, h: 1.95, fontSize: 22, bold: true, color: C.accent, lineSpacingMultiple: 1.25 });
  rect(s, x + 0.35, 4.1, w - 0.7, 0.02, C.line);
  let y = 4.35;
  points.forEach((p) => {
    rect(s, x + 0.38, y + 0.13, 0.12, 0.12, C.accent);
    text(s, p, { x: x + 0.7, y, w: w - 1.0, h: 1.05, fontSize: 17, color: C.ink, lineSpacingMultiple: 1.2 });
    y += 1.15;
  });
}

DRAW.scene1 = (s) => sceneLayout(s, '장면 1 · 신청 창구', '확인할 건 한 줄인데, 서류는 뭉치로', scenePaperwork,
  "확인받을 것은\n'지원 대상이 맞다' 한 줄인데,\n소득과 가족 구성까지\n통째로 넘깁니다",
  ['몰라서 놓치는 지원도 생깁니다', '신청할 때마다 서류를 새로 뗍니다']);

DRAW.scene2 = (s) => sceneLayout(s, '장면 2 · 계산대', '카드를 내미는 순간 드러납니다', sceneCounter,
  '자격과 돈이 카드 한 장에\n붙어 있어, 밥값을 내면서\n지원 대상임을 밝히게 됩니다',
  ['가게 점원도, 뒤에 선 사람도 압니다', '밥값 내기와 "나는 지원 대상"이 한 동작입니다']);

DRAW.scene3 = (s) => sceneLayout(s, '장면 3 · 형편이 바뀐 날', '결정하는 곳과 돈을 내주는 곳이 다릅니다', sceneLedgers,
  '장부가 따로라면, 구청의 결정이\n계산대에 닿기까지\n따로 절차가 필요합니다',
  ['자격은 구청, 돈은 은행, 사업 관리는 대구시가 맡습니다', '언제 반영됐는지, 나중에 바뀌지 않았는지 다른 기관이 직접 보기 어렵습니다']);

DRAW.scene4 = (s) => sceneLayout(s, '장면 4 · 계산대 뒤편', '새는 밥값은 결제가 끝난 뒤에야 보입니다', sceneBackroom,
  `카드깡은 결제 뒤에야 드러나고\n가맹점 ${DAEGU_SHOPS}곳을\n사람이 다 볼 수 없습니다`,
  ['그 돈은 원래 아이들 밥값입니다', '한도를 넘는 금액을 쪼개 결제하기도 합니다']);

// 리디자인(2026-10): 본편의 밝은 장(11장 중 하나 — 장면 그림이 흰 바탕 전제) · 2줄 머리말이 예전 결론 두 줄("확인받을 것은 … 한 줄" · "자격과 돈이 카드 한 장에")을 흡수 ·
// 그림 둘은 그대로(글자 바닥 16pt — minFs 17 × k 0.95) · 대본이 세는 ①②는 그림 위 칩 · 가운데 점선 안내선. 단서·출처 없는 장이라 캡션 띠 없음
DRAW.scenes12 = (s) => {
  lightSlide(s);
  headline2(s, "기관이 알고 싶은 건 '지원 대상이 맞다' 한 줄인데,", '카드 한 장에 자격과 돈이 붙어 있습니다', { kicker: '장면 1·2 · 신청 창구와 계산대', keyword: '자격과 돈' });
  const k = 0.95, dw = 5.9 * k, lx = G.x, rx = G.right - dw, ly = 2.14, dy = 2.5;
  chipDark(s, lx, ly, 1.7, 0.32, '① 신청 창구');
  chipDark(s, rx, ly, 1.7, 0.32, '② 계산대');
  scenePaperwork(pad(s, lx, dy, k), { minFs: 17, wide: true });
  sceneCounter(pad(s, rx, dy, k), { minFs: 17, wide: true, plate: C.white });
  dottedGuide(s, 6.665, G.ruleY + 0.14, 6.6);
};

// 정부 집계 (3번 띠 · 국무조정실·보건복지부 2026-06-24, D-F05~D-F08) — '소멸'은 아이가 못 쓴 혜택이라 절감으로 세지 않는다
// 대본이 읽는 셋(가상 이름 발급 · 부적정 업종 · 심야 — Q44)은 흰 칸 셋(숫자 20pt · 이름 14pt)으로, 나머지 셋은 그 아래 두 줄(13pt)로 — 여섯 항목의 문구·숫자는 그대로
// 리디자인(2026-10): 어두운 장 — 2줄 머리말(장면 3·4 의 두 문장) + 큰 숫자 넷(가맹점 4,659곳 · 가상의 이름 · 부적정 업종 · 심야) + 단서·출처 한 덩어리.
// 장면 그림(통보 → 정지 절차 → 계산대 · 카드깡 → 현금)의 글은 머리말로 올렸고 그림 속 물음('반영됐나?' 등)은 노트(NOTE_EXTRA.scenes34)로. 여섯 항목의 문구·숫자는 그대로
const SCENES34_CAVEAT = '장부가 따로인 일반 구조 기준(현행 대구 급식카드의 기관 간 연동 방식은 확인 중)';
DRAW.scenes34 = (s) => {
  const t = darkSlide(s);
  headline2(s, '장부가 따로라면 구청의 결정은 통보·정지 절차를 거쳐야 계산대에 닿고,', '카드깡은 결제 뒤에야 보입니다',
    { kicker: '장면 3·4 · 형편이 바뀐 날과 계산대 뒤편', keyword: '결제 뒤에야' });
  // 문제의 크기 — 공공데이터(가맹점 수)와 정부 공식 수치(C1). 대본이 읽는 넷이 큰 숫자, 나머지 둘은 아래 한 줄
  text(s, `< 문제의 크기 — 대구 가맹점 공공데이터 · 전국 급식카드 정부 집계 ${GOV.ym} >`, { x: G.x, y: G.bodyY, w: G.w, h: 0.34, fontSize: 14, color: t.body, align: 'center', valign: 'middle' }); // 수정 3차: 2.28 → 2.2(4·5·8·10번과 같은 윗선)
  const tw = (G.w - 3 * 0.25) / 4, ty = G.bodyY + 0.48, th = 2.1; // 타일 2.68~4.78 — 아래 두 칸(5.02)은 그대로
  heroNumber(s, G.x, ty, tw, th, DAEGU_SHOPS, '곳', '대구 아동급식카드 가맹점', { sub: '담당자 한 명이 다 볼 수 없음' });
  heroNumber(s, G.x + (tw + 0.25), ty, tw, th, '가상의 이름으로', null, '카드 발급 가능', { textHero: true, sub: `허위 결제 ${GOV.fakeN}명 약 ${GOV.fakeEok}억 원` });
  heroNumber(s, G.x + 2 * (tw + 0.25), ty, tw, th, GOV.improperEok, '억 원', '부적정 업종 결제', { sub: `(${GOV.improperPct}%)` });
  heroNumber(s, G.x + 3 * (tw + 0.25), ty, tw, th, GOV.night, '억 원', '심야 결제', { sub: `(${GOV.nightPct}%)` });
  // 나머지 둘(미집행 소멸 · 지자체 수) — 같은 문구, 16pt 두 칸(왼쪽·오른쪽). 줄은 직접 끊는다(수정 2차 — '아님)' · '해석)' 한 낱말이 다음 줄에 홀로 남지 않게)
  text(s, `미집행 소멸 ${GOV.unspentEok}억 원\n(${GOV.unspentPct}% — 아이가 못 쓴 혜택, 절감 아님)`, { x: G.x, y: 5.02, w: G.w / 2 - 0.2, h: 0.95, fontSize: TS.label, color: t.body, valign: 'middle', lineSpacingMultiple: 1.1 });
  text(s, `급식카드 운영 ${GOV.govs}개 지자체 — 정부 개선안\n(등록 의무화 · 변동 알림 개선 · 결제제한 확대)으로\n시스템이 바뀔 시점(팀 해석)`, // 개선안 세 가지 = business_extra.json gov_plan.what
    { x: G.x + G.w / 2 + 0.2, y: 5.02, w: G.w / 2 - 0.2, h: 0.95, fontSize: TS.label, color: t.body, valign: 'middle', lineSpacingMultiple: 1.1 });
  s.addShape('line', { x: G.x + G.w / 2, y: 5.12, w: 0, h: 0.75, line: { color: t.line, width: 0.75 } });
  // 단서(같은 문구) + 출처 줄 — 캡션 띠
  captionLine(s, [SCENES34_CAVEAT, `가맹점 수: 공공데이터포털, ${SHOP_DATE} 기준 · 정부 집계: 국무조정실·보건복지부 ${GOV.date} 보도자료(docs/business/출처.md D-F05~D-F08)`], { y: 6.3, h: 0.66 });
};

// 같은 하루, 증명지갑으로 — 네 칸 전/후
// 썸네일은 모두 같은 높이가 되도록 자른다(가로:세로 ≤ 1.56). 06b 는 '받지 않은 정보: 급식 지원 대상 여부' 칸을 잘라 낸다 —
// 지원금 전용 결제라 가게는 지원금 결제인 줄 알기 때문(PurposeVoucher.payWithSig · receivable).
const BA_SHOTS = [
  { f: '03_enroll_credential.png', pw: 752, ph: 1094, crop: { x: 22, y: 22, w: 708, h: 800 } },
  { f: '06b_pay_after_revoke_pos.png', pw: 1244, ph: 664, crop: { x: 40, y: 150, w: 590, h: 465 } },
  { f: '06_reverify_operator.png', pw: 1244, ph: 1220, crop: { x: 54, y: 226, w: 820, h: 526 } },
  { f: '07_scan_monitor.png', pw: 1244, ph: 2668, crop: { x: 22, y: 22, w: 1200, h: 770 } },
];
function drawAfter(s, ed) {
  header(s, '같은 하루, 증명지갑으로', '네 순간이 이렇게 바뀝니다');
  const cols = [
    { h: '① 신청 창구', before: '서류 뭉치로 소득·가족까지', after: `증명 ${N_CLAIMS}가지 중\n${N_SHOWN}가지만 보여 주기` },
    { h: '② 계산대', before: '카드를 내밀면 지원 대상임이 드러남', after: '단말엔 금액과\n승인번호만' },
    { h: '③ 형편이 바뀐 날', before: '장부가 따로면 통보·정지 절차를 거쳐야', after: '구청이 장부에 "끝났다"\n→ 다음 결제부터 멈춤' },
    { h: '④ 계산대 뒤편', before: `담당자가 ${DAEGU_SHOPS}곳을 다 볼 수 없음`, after: 'AI가 가게 결제를 살펴\n이유와 함께 알림\n정지는 담당자' },
  ];
  const w = 2.93, gap = 0.167;
  cols.forEach((c, i) => {
    const x = 0.55 + i * (w + gap);
    chip(s, x, 1.45, w, 0.42, c.h, MOMENT_CHIP[0], MOMENT_CHIP[1], { fontSize: 15 });
    card(s, x, 1.97, w, 0.72, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
    text(s, [{ text: '전  ', options: { bold: true, color: C.accent } }, { text: c.before, options: { color: C.ink } }], { x: x + 0.15, y: 1.97, w: w - 0.3, h: 0.72, fontSize: 14, valign: 'middle', lineSpacingMultiple: 1.05 });
    s.addShape('downArrow', { x: x + w / 2 - 0.15, y: 2.75, w: 0.3, h: 0.25, fill: { color: C.im }, line: { color: C.im, width: 0 } });
    whiteCard(s, x, 3.06, w, 1.9);
    const sh = BA_SHOTS[i];
    cropImg(s, sh.f, sh.pw, sh.ph, sh.crop, { x: x + 0.1, y: 3.14, w: w - 0.2, h: 1.74 });
    text(s, [{ text: '후  ', options: { bold: true, color: C.blue } }, { text: c.after, options: { bold: true, color: C.blue } }], { x, y: 5.08, w, h: 1.15, fontSize: 15, lineSpacingMultiple: 1.1 });
  });
  card(s, 0.55, 6.33, 12.23, 0.55, { fill: { color: C.blueSoft }, line: { color: C.blueSoft, width: 0 } });
  text(s, [
    { text: '장부에는 이름·소득·아이 정보를 쓰지 않습니다', options: { bold: true, color: C.blue } },
    { text: `  —  이름 대신 쓰는 지갑 번호의 기록은 남습니다(${ed.no('limits')}번)`, options: { color: C.ink } },
  ], { x: 0.8, y: 6.33, w: 11.8, h: 0.55, fontSize: 15, valign: 'middle' });
}
DRAW.after15 = (s, ed) => drawAfter(s, ed);
// 10분판 — 썸네일은 사람별 화면 캡처(docs/screens/apps — 시민 앱 · 가맹점 단말 · 기관 콘솔, 합본 브랜치의 /app · /pos · /admin = 공개 시연 서버와 같은 코드).
// 캡션은 캡처에 실제로 보이는 것만, 14pt 한 줄. 자르기는 캡션이 말하는 부분만 크게(화면 속 글자가 약 8~20pt로 읽히게):
// ① '2. iM뱅크에 보낼 정보 4가지'와 첫 항목 · ② '결제 승인 8,000원'과 승인번호 줄 · ③ '발급 신청' 제목·설명·'처리할 일' 칸·필터 줄 · ④ 첫 정지 권고 가맹점 상세 — 이름 · '정지 권고' 칩 · 걸린 규칙 2행(이 가맹점 · 같은 업종 중앙값)
const BA_SHOTS10 = [
  { f: 'apps/app-apply-consent.png', pw: 390, ph: 844, crop: { x: 18, y: 458, w: 300, h: 147 }, cap: `시민 앱 — 정보 ${N_SHOWN}가지 동의` },
  { f: 'apps/pos-approved.png', pw: 1024, ph: 768, crop: { x: 320, y: 128, w: 384, h: 188 }, cap: '가맹점 단말 — 승인번호만' },
  { f: 'apps/admin-issuer.png', pw: 1440, ph: 900, crop: { x: 234, y: 62, w: 504, h: 242 }, cap: '서구청 — 발급 신청·폐기' }, // 설명 문장 끝(…반려합니다. x≈730)과 필터 줄 아래(y≈285)까지 — 글자가 잘리지 않게
  { f: 'apps/admin-operator-review.png', pw: 1440, ph: 900, crop: { x: 884, y: 373, w: 509, h: 274 }, cap: 'iM뱅크 — 정지 권고와 이유' }, // 분석 뒤 첫 '정지 권고' 가맹점 상세(scripts/capture_app_screens.py) — 머리(이름 · 정지 권고 칩 · 사건 번호) · 탭 · 걸린 규칙 표 2행(이 가맹점 vs 같은 업종 중앙값), 2행 아래 선(y=647)에서 자름. 화면에 'AI' 글자 없음(방법 줄은 '규칙 점수 + 이상치 순위')
];
// 리디자인(2026-10): 어두운 장 — 2줄 머리말('네 순간' 민트) + 카드 넷(① ~ ④: 제목 · 캡처 그림판(캡션은 캡처에 보이는 것) · '전' 흐린 글자 / '후' 흰 굵게 · ① 의 '4가지만' 은 민트 큰 글자).
// '위 네 화면은 지금 앱의 화면(합성 데이터) …' 와 '쓴 데이터와 AI' 띠(공공데이터 1종 + 정부 집계 · AI 2가지 · 규칙 기반)와 '장부에는 이름·소득·아이 정보를 쓰지 않습니다' 는 같은 문구로
// 캡션 띠(12.5pt)에 — 전체 문장은 노트(NOTE_EXTRA.after10) 맨 앞에도. ① 의 긴 '후' 글("AI가 사정 글을 읽고 받을 지원과 보여 줄 4가지를 골라 줌")은 줄여 썼고 원문은 노트
// 수정 1차(2026-10): 캡션 띠를 세 줄(~170자)로 — 괄호 세부(대표자·전화·사업자번호 버림 · ①② 번호 · '이름 대신 쓰는')는 노트(NOTE_EXTRA.after10 — 같은 문장이 이미 있음)에만. 낱말은 그대로(Q&A 가 가리키는 '쓴 데이터 · AI' · '공공데이터 1종 + 정부 집계' · 'AI 2가지' · '규칙 기반' · '정지는 담당자' · '샘플 8건')
const AFTER10_DATA_LINE = () => `공공데이터 1종 + 정부 집계 — 급식카드 가맹점 ${DAEGU_SHOPS}곳 → 서구 ${SEOGU_SHOPS}곳 허용 목록 · 정부 집계는 보정 비교(B24) · 복지 목록은 샘플 ${WELFARE_N}건`; // 12.5pt 한 줄(≤ 약 85자)
const AFTER10_AI_LINE = 'AI 2가지 — 미리 넣은 목록 안에서만 고름(영상·공개 서버는 규칙 기반) · 같은 업종과 비교해 권고만, 정지는 담당자'; // 모델 이름(Isolation Forest)은 B15 · Q6(8번 화면에는 없음 — 노트에만)
const AFTER10_SCREEN_LINE = () => '네 화면은 지금 앱의 화면(합성 데이터) · 시연 영상은 그 전 통합 화면'; // 화면(한 줄에 맞춤) — '공개 시연 서버와 같은 코드'는 7번 캡션 첫 줄과 노트(아래 FULL)에
const AFTER10_SCREEN_FULL = () => `위 네 화면은 지금 앱의 화면(합성 데이터) — 공개 시연 서버${DEMO_URL ? '' : '(배포 준비)'}와 같은 코드 · 시연 영상은 그 전 통합 화면`; // 노트(원문) — 배포 전에는 '(배포 준비)' — 서버가 돌고 있는 것처럼 읽히지 않게
const AFTER10_LEDGER_LINE = (ed) => `장부에는 이름·소득·아이 정보를 쓰지 않습니다 — 지갑 번호의 기록은 남습니다(${ed.no('limits')}번)`;
const AFTER10_LEDGER_FULL = (ed) => `장부에는 이름·소득·아이 정보를 쓰지 않습니다 — 이름 대신 쓰는 지갑 번호의 기록은 남습니다(${ed.no('limits')}번)`; // 노트(원문)
const AFTER10_ONE_FULL = () => `AI가 사정 글을 읽고 받을 지원과 보여 줄 ${N_SHOWN}가지를 골라 줌 · 증명 ${N_CLAIMS}가지 중 ${N_SHOWN}가지만`;
function drawAfter10(s, ed) {
  // 자르기 좌표는 원본 크기 기준 — 캡처를 다시 찍어 크기가 바뀌면 엉뚱한 곳을 자르므로 멈춘다
  must(BA_SHOTS10.every((sh) => { const z = pngSize(imgPath(sh.f)); return z.w === sh.pw && z.h === sh.ph; }), '4번 썸네일 원본 크기');
  const t = darkSlide(s);
  headline2(s, '같은 하루를 증명지갑으로 다시 보면,', '네 순간이 이렇게 바뀝니다', { kicker: '같은 하루, 증명지갑으로', keyword: '네 순간' });
  const cols = [
    { h: '① 신청 창구', before: '서류 뭉치로 소득·가족까지', after: [{ text: `AI가 지원과 보여 줄 ${N_SHOWN}가지를 골라 줌 · 증명 ${N_CLAIMS}가지 중 ` }, { text: `${N_SHOWN}가지만`, options: { color: t.accent, fontSize: 20 } }] },
    { h: '② 계산대', before: '카드를 내밀면 지원 대상임이 드러남', after: '단말엔 금액과 승인번호만' },
    { h: '③ 형편이 바뀐 날', before: '장부가 따로면 통보·정지 절차를 거쳐야', after: '구청이 장부에 "끝났다" → 다음 결제부터 멈춤' },
    { h: '④ 계산대 뒤편', before: `담당자가 ${DAEGU_SHOPS}곳을 다 볼 수 없음`, after: 'AI가 가게 결제를 살펴 이유와 함께 알림 · 정지는 담당자' },
  ];
  const gap = 0.25, cw = (G.w - 3 * gap) / 4, y = 2.2, h = 3.85, imgH = 1.42; // 카드 위 2.2(그림 띠 공통) · 아래 끝 6.05 · 본문 자리 1.7in(16pt 여섯 줄 — ① ④ 는 다섯 줄)
  cols.forEach((c, i) => {
    const x = G.x + i * (cw + gap);
    s.addShape('roundRect', { x, y, w: cw, h, fill: { color: t.surface }, line: { color: t.line, width: 0.75 }, rectRadius: 0.12 });
    text(s, c.h, { x: x + 0.2, y: y + 0.1, w: cw - 0.4, h: 0.4, fontSize: TS.cardTitle, bold: true, color: t.accent, valign: 'middle' });
    const sh = BA_SHOTS10[i];
    imagePanel(s, sh.f, sh.pw, sh.ph, sh.crop, { x: x + 0.16, y: y + 0.52, w: cw - 0.32, h: imgH }, { caption: sh.cap });
    const by = y + 0.52 + imgH + 0.1;
    const after = (Array.isArray(c.after) ? c.after : [{ text: c.after }]).map((r) => ({ text: r.text, options: Object.assign({ bold: true, color: t.hi }, r.options || {}) }));
    text(s, [
      { text: '전  ', options: { bold: true, color: t.dim } },
      { text: c.before, options: { color: t.dim, breakLine: true, paraSpaceAfter: 4 } },
      { text: '후  ', options: { bold: true, color: t.hi } }, // 흰 굵게 — 민트는 카드 제목 넷과 '4가지만' 에만(강조 하나)
      ...after,
    ], { x: x + 0.2, y: by, w: cw - 0.4, h: y + h - by - 0.1, fontSize: TS.cardBody, valign: 'top', lineSpacingMultiple: 1.1 });
  });
  // 캡션 띠(세 줄 · 자리는 G.captionY) — 이 장의 정직 표기 모두(합성 데이터 · 배포 준비 · 규칙 기반 · 지갑 번호 기록) + 쓴 데이터·AI(A1 — Q&A 가 "'쓴 데이터 · AI' 띠"로 가리킨다)
  captionLine(s, [
    `${AFTER10_SCREEN_LINE()} · ${AFTER10_LEDGER_LINE(ed)}`,
    `쓴 데이터 · AI  ${AFTER10_DATA_LINE()}`,
    AFTER10_AI_LINE,
  ], { marks: [['(합성 데이터)', { color: t.hi, bold: true }], ['쓴 데이터 · AI', { color: t.hi, bold: true }], ['장부에는 이름·소득·아이 정보를 쓰지 않습니다', { color: t.body, bold: true }]] });
}
DRAW.after10 = (s, ed) => drawAfter10(s, ed);

// 왜 블록체인인가
function drawWhy(s, ed) {
  header(s, '왜 블록체인인가', '대부분은 은행 서버로도 됩니다. 블록체인 몫은 두 가지');
  card(s, 0.55, 1.42, 12.23, 0.62, { fill: { color: C.gray }, line: { color: C.gray, width: 0 } });
  text(s, [
    { text: '은행 서버로도 되는 것   ', options: { bold: true, color: C.muted } },
    { text: '필요한 것만 보여 주기 · 단말에 금액만 · 중복 지급 막기 · 수상한 가게 찾기', options: { color: C.ink } },
  ], { x: 0.8, y: 1.42, w: 11.8, h: 0.62, fontSize: 16, valign: 'middle' });
  const y0 = 2.22, h = 3.55;
  // (1) 장부가 따로라면
  card(s, 0.55, y0, 3.55, h);
  text(s, '장부가 따로라면', { x: 0.8, y: y0 + 0.15, w: 3.1, h: 0.42, fontSize: 18, bold: true, color: C.muted });
  const g1 = pad(s, 0.85, y0 + 0.75, 1);
  [['구청', 0.0], ['대구시', 1.05], ['은행', 2.1]].forEach(([n, x]) => g1.book(x + 0.15, 0, 0.6, 0.55, C.muted, n, 14));
  text(s, lines(['통보·보고서로 맞춤', '다른 기관 기록은', '사본으로 확인']), { x: 0.8, y: y0 + 1.8, w: 3.15, h: 1.1, fontSize: 15, lineSpacingMultiple: 1.25 });
  text(s, '일반 구조 가정 — 현행 연동 방식은 확인 중', { x: 0.8, y: y0 + h - 0.5, w: 3.15, h: 0.4, fontSize: 12, color: C.muted });
  s.addShape('chevron', { x: 4.17, y: y0 + 1.4, w: 0.25, h: 0.45, fill: { color: C.line }, line: { color: C.line, width: 0 } });
  // (2) 은행 서버 하나라면
  card(s, 4.5, y0, 3.55, h);
  text(s, '은행 서버 하나라면', { x: 4.75, y: y0 + 0.15, w: 3.1, h: 0.42, fontSize: 18, bold: true, color: C.ink });
  const g2 = pad(s, 4.7, y0 + 0.75, 1);
  g2.label('구청', 0.0, 0.08, 0.7, 0.4, { fontSize: 14, bold: true });
  g2.arrow(0.7, 0.28, 0.45, 0, C.muted);
  g2.book(1.2, 0.0, 0.6, 0.55, C.ink, '은행 장부', 14);
  g2.arrow(1.85, 0.28, 0.45, 0, C.muted);
  g2.label('결제', 2.3, 0.08, 0.7, 0.4, { fontSize: 14, bold: true });
  text(s, lines(['은행이 쓰고,', '은행이 고칠 수 있음', '감사기관은 사본 요청']), { x: 4.75, y: y0 + 1.8, w: 3.15, h: 1.1, fontSize: 15, lineSpacingMultiple: 1.25 });
  s.addShape('chevron', { x: 8.12, y: y0 + 1.4, w: 0.25, h: 0.45, fill: { color: C.im }, line: { color: C.im, width: 0 } });
  // (3) 함께 보는 장부라면
  card(s, 8.45, y0, 4.33, h, { fill: { color: C.blueSoft }, line: { color: C.im, width: 1.5 } });
  text(s, '함께 보는 장부라면', { x: 8.7, y: y0 + 0.15, w: 3.9, h: 0.42, fontSize: 18, bold: true, color: C.blue });
  const g3 = pad(s, 8.7, y0 + 0.7, 1);
  g3.box(0.0, 0.0, 3.85, 0.55, C.white, C.im, 0.06);
  ['구청 칸', '대구시 칸', '은행 칸'].forEach((n, i) => { g3.label(n, 0.03 + i * 1.27, 0.0, 1.25, 0.55, { fontSize: 14, bold: true, color: C.blue }); if (i) g3.shape('line', { x: i * 1.28, y: 0.1, w: 0, h: 0.35, line: { color: C.line, width: 1 } }); });
  const pts = [
    ['①', '결제 때마다 장부가 구청의\n"끝났다" 표시를 직접 확인'],
    ['②', '남긴 기록은 은행도 몰래 못 고침\n감사기관이 원본을 읽음'],
  ];
  pts.forEach(([n, t], i) => {
    const y = y0 + 1.45 + i * 1.0;
    circleGlyph(s, 8.7, y + 0.05, 0.4, n, C.im, C.white, 14);
    text(s, t, { x: 9.2, y, w: 3.5, h: 0.85, fontSize: 15, bold: true, color: C.ink, lineSpacingMultiple: 1.15 });
  });
  // 아래: 충분한 경우 · 구멍 (대가는 말로 하고 보조 B2 에 둔다)
  card(s, 0.55, 5.95, 9.3, 0.9, { fill: { color: C.gray }, line: { color: C.gray, width: 0 } });
  text(s, '기관이 하나이거나 모두가 믿는 운영자가 있으면  →  은행 서버로 충분', { x: 0.8, y: 5.95, w: 8.9, h: 0.9, fontSize: 17, bold: true, color: C.ink, valign: 'middle' });
  card(s, 10.0, 5.95, 2.78, 0.9, { fill: { color: C.white }, line: { color: C.accent, width: 1.25 } });
  text(s, `은행 혼자 되돌리는\n구멍 → ${ed.no('limits')}번`, { x: 10.05, y: 5.95, w: 2.68, h: 0.9, fontSize: 15, bold: true, color: C.accent, align: 'center', valign: 'middle', lineSpacingMultiple: 1.1 });
}
DRAW.why15 = (s, ed) => drawWhy(s, ed);
// 10분판 — 아래 띠를 '기존 것과 다른 점'(현행 급식카드 · 지역화폐 앱 · 모바일 신분증 → 증명지갑)으로 (A2 차별성)
// 리디자인(2026-10): 어두운 장 — 2줄 머리말('둘' 민트) + '< 은행 서버로도 되는 것 … >' 한 줄 + 카드 셋(장부가 따로라면 · 은행 서버 하나라면 · 함께 보는 장부라면 = 민트 테두리, ①②) +
// 아래 한 줄(기관이 하나면 … 충분 · 대가 — 대본이 읽음) + 빨간 칩('은행 혼자 되돌리는 구멍 → 9번' — 대본이 예고). '기존 것과 다른 점' 네 칸(A2)과 '일반 구조 가정' 단서는 같은 문구로
// 캡션 띠에(전체 문장은 노트 NOTE_EXTRA.why10 · 항목별 비교는 B3). 가게 수수료 0.15%는 금융위 영세가맹점 체크카드 우대수수료율(C-F01) + 급식 가맹점이 영세 구간이라는 가정 — 급식카드 고유 요율은 미확인
const WHY10_SERVER_LINE = '은행 서버로도 되는 것 — 필요한 것만 보여 주기 · 단말에 금액만 · 중복 지급 막기 · 수상한 가게 찾기';
const WHY10_CELLS = () => [
  // 현행이 자격 변동을 어떻게 주고받는지는 조사 전(Q12) — 출처가 있는 것만: 변동 알림 개선은 정부안(business_extra.json gov_plan '자격변동 알림 연내 개선')
  ['현행 급식카드', `자격과 돈이 카드 한 장 · 변동 알림 개선은 정부안 · 가게 수수료 ${CARD_FEE_PCT}(영세 체크카드 기준 가정)`],
  ["지역화폐 앱 · '착'", '돈만 · 자격 확인 없음'], // 조폐공사 '착(chak)' — business_extra.json alternatives[0]
  ['모바일 신분증', "'누구인지'만 — 본인확인에 그대로 씀"],
  ['→ 증명지갑', '구청 서명 자격 증명 + 지정 가게 전용 지원금 + 자격 종료 확인을 장부 규칙으로'],
];
const WHY10_ASSUME = '① 은 일반 구조 가정 — 현행 연동 방식은 확인 중';
const WHY10_ENOUGH = (ed) => `기관이 하나면 은행 서버로 충분  ·  대가: 기록마다 수수료, 규칙 고치기 어려움(B2 · ${ed.N + 2}번)`;
function drawWhy10(s, ed) {
  const t = darkSlide(s);
  headline2(s, '대부분은 은행 서버로도 됩니다.', '블록체인 몫은 둘입니다', { kicker: '왜 블록체인인가', keyword: '둘' });
  text(s, `< ${WHY10_SERVER_LINE} >`, { x: G.x, y: 2.2, w: G.w, h: 0.32, fontSize: 14, color: t.body, align: 'center', valign: 'middle' });
  const y0 = 2.6, h = 2.72, gap = 0.3, cw = (G.w - 2 * gap) / 3, iy = y0 + 0.66, ih = 0.5, by = y0 + 1.36; // 카드 아래 끝 5.32 · 본문 자리 1.24in(16pt 네 줄 + 문단 간격)
  const cardAt = (i, title, key) => {
    const x = G.x + i * (cw + gap);
    s.addShape('roundRect', { x, y: y0, w: cw, h, fill: { color: key ? t.surface2 : t.surface }, line: { color: key ? t.accent : t.line, width: key ? 1.25 : 0.75 }, rectRadius: 0.12 });
    text(s, title, { x: x + 0.2, y: y0 + 0.14, w: cw - 0.4, h: 0.4, fontSize: TS.cardTitle, bold: true, color: key ? t.accent : t.body, valign: 'middle' });
    if (i) s.addShape('chevron', { x: x - gap / 2 - 0.06, y: y0 + h / 2 - 0.2, w: 0.12, h: 0.4, fill: { color: key ? t.accent : t.dotted }, line: { color: key ? t.accent : t.dotted, width: 0 } });
    return x;
  };
  // ① 장부가 따로라면 — 장부 셋(구청 · 대구시 · 은행)이 따로
  let x = cardAt(0, '장부가 따로라면');
  [['구청', 0], ['대구시', 1], ['은행', 2]].forEach(([n, i]) => {
    const bx = x + 0.2 + i * ((cw - 0.4 - 2 * 0.12) / 3 + 0.12), bw = (cw - 0.4 - 2 * 0.12) / 3;
    s.addShape('roundRect', { x: bx, y: iy, w: bw, h: ih, fill: { color: t.surface2 }, line: { color: t.line, width: 0.75 }, rectRadius: 0.06 });
    rect(s, bx, iy, 0.08, ih, t.dotted); // 책등
    text(s, n, { x: bx + 0.08, y: iy, w: bw - 0.08, h: ih, fontSize: TS.label, bold: true, color: t.body, align: 'center', valign: 'middle' });
  });
  text(s, lines(['통보·보고서로 맞춤', '다른 기관 기록은 사본으로 확인'], { color: t.body }), { x: x + 0.2, y: by, w: cw - 0.4, h: y0 + h - by - 0.12, fontSize: TS.cardBody, color: t.body, lineSpacingMultiple: 1.15 });
  // ② 은행 서버 하나라면 — 구청 → [은행 장부] → 결제
  x = cardAt(1, '은행 서버 하나라면');
  const a0 = x + 0.2, aw = cw - 0.4, lw2 = 0.62, arw = 0.4, bxw = aw - 2 * lw2 - 2 * arw;
  text(s, '구청', { x: a0, y: iy, w: lw2, h: ih, fontSize: TS.label, bold: true, color: t.body, align: 'center', valign: 'middle' });
  arrowLine(s, a0 + lw2 + 0.04, iy + ih / 2, arw - 0.08, 0, t.dotted);
  s.addShape('roundRect', { x: a0 + lw2 + arw, y: iy, w: bxw, h: ih, fill: { color: t.surface2 }, line: { color: t.line, width: 0.75 }, rectRadius: 0.06 });
  rect(s, a0 + lw2 + arw, iy, 0.08, ih, t.dotted);
  text(s, '은행 장부', { x: a0 + lw2 + arw + 0.08, y: iy, w: bxw - 0.08, h: ih, fontSize: TS.label, bold: true, color: t.body, align: 'center', valign: 'middle' });
  arrowLine(s, a0 + lw2 + arw + bxw + 0.04, iy + ih / 2, arw - 0.08, 0, t.dotted);
  text(s, '결제', { x: a0 + aw - lw2, y: iy, w: lw2, h: ih, fontSize: TS.label, bold: true, color: t.body, align: 'center', valign: 'middle' });
  text(s, lines(['은행이 쓰고, 은행이 고칠 수 있음', '감사기관은 사본 요청'], { color: t.body }), { x: x + 0.2, y: by, w: cw - 0.4, h: y0 + h - by - 0.12, fontSize: TS.cardBody, color: t.body, lineSpacingMultiple: 1.15 });
  // ③ 함께 보는 장부라면(키 카드) — 한 장부에 세 칸(구조색 iM 파랑 테두리) + ①②(대본이 읽는 둘)
  x = cardAt(2, '함께 보는 장부라면', true);
  s.addShape('roundRect', { x: x + 0.2, y: iy, w: cw - 0.4, h: ih, fill: { color: t.surface }, line: { color: t.structure, width: 1.25 }, rectRadius: 0.06 });
  ['구청 칸', '대구시 칸', '은행 칸'].forEach((n, i) => {
    const cx = x + 0.2 + i * ((cw - 0.4) / 3);
    text(s, n, { x: cx, y: iy, w: (cw - 0.4) / 3, h: ih, fontSize: TS.label, bold: true, color: t.hi, align: 'center', valign: 'middle' });
    if (i) s.addShape('line', { x: cx, y: iy + 0.1, w: 0, h: ih - 0.2, line: { color: t.structure, width: 1 } });
  });
  // 줄은 예전 화면과 같은 자리에서 끊는다('구청의 / "끝났다"' — 따옴표가 줄 끝에 홀로 남지 않게)
  const p1 = hl('결제 때마다 장부가 구청의\n"끝났다" 표시를 직접 확인', [], { bold: true, color: t.hi });
  p1[p1.length - 1].options = Object.assign({}, p1[p1.length - 1].options, { breakLine: true, paraSpaceAfter: 6 });
  text(s, [
    { text: '① ', options: { bold: true, color: t.accent } }, ...p1,
    { text: '② ', options: { bold: true, color: t.accent } }, ...hl('남긴 기록은 은행도 몰래 못 고침\n감사기관이 원본을 읽음', [], { bold: true, color: t.hi }),
  ], { x: x + 0.2, y: by, w: cw - 0.4, h: y0 + h - by - 0.12, fontSize: TS.cardBody, lineSpacingMultiple: 1.15 });
  // 아래 한 줄(대본: '기관이 하나면 은행 서버로 충분합니다') + 빨간 칩(대본: '은행 혼자 되돌리는 구멍은 9번에서')
  const ry = y0 + h + 0.16, rh = 0.56, chipW = 2.95; // 한 줄(맑은 고딕) — Noto 로 두 줄이 돼도 0.56in 안
  text(s, WHY10_ENOUGH(ed), { x: G.x, y: ry, w: G.w - chipW - 0.1, h: rh, fontSize: TS.label, color: t.body, valign: 'middle', lineSpacingMultiple: 1.05 });
  chipDark(s, G.right - chipW, ry + 0.09, chipW, 0.38, `은행 혼자 되돌리는 구멍 → ${ed.no('limits')}번`, { tone: 'red' });
  // 캡션 띠(세 줄 · 자리는 G.captionY) — 단서(일반 구조 가정 · 확인 중) + 기존 것과 다른 점(A2 · 같은 문구 · 네 칸은 ' | ' 로 나눔 · 항목별 비교는 B3)
  captionLine(s, [
    `${WHY10_ASSUME} · 기존 것과 다른 점(B3 · ${ed.N + 3}번)  ${WHY10_CELLS().map(([hd, body]) => `${hd}: ${body}`).join('  |  ')}`,
  ], { marks: [['확인 중', { color: t.red, bold: true }], ['기존 것과 다른 점', { color: t.hi, bold: true }]] }); // 머리 낱말은 흰 굵게(4·7·10번과 같은 규칙) — 이 장의 민트는 '둘'과 키 카드 ③
}
DRAW.why10 = (s, ed) => drawWhy10(s, ed);

// 시연 영상
let videoStatus = 'poster';
function videoNotes(ed, t) {
  const v = VIDEO_TALK[ed.minutes];
  const L = [`[${t.sec}초] 재생 전 약 ${Math.round(nchar(v.pre) / 3.5)}초 + 영상 ${VIDEO_DURATION}초 + 재생 후 약 ${Math.round(nchar(v.post) / 3.5)}초`, '',
    `[재생 전] ${v.pre}`, '', `[영상 ${mmss(VIDEO_DURATION)} 재생] 영상은 무음이다. 아래 구간에 맞춰 직접 말한다. 영상 속 자막은 읽지 않는다.`];
  for (const c of VIDEO_CUES) L.push(`${mmss1(c.a)}–${mmss1(c.b)}  ${c.name} — ${c.say}`);
  L.push('', `[재생 후] ${v.post}`, '',
    `(운영 메모, 말하지 않음) 영상 시작이 늦어 클릭 여유를 넘기면 [재생 후] 말은 생략한다 — 같은 내용이 이 슬라이드 띠('${DEPLOY_DATE} 공개 시험용 블록체인')와 Q11에 있고, 다음 슬라이드로 옮기면 그 슬라이드가 4글자/초를 넘긴다. 영상은 별도 회차다(${DEPLOY_DATE} ${VIDEO_RUN.time}, 블록 ${VIDEO_RUN.blocks} — 영상 프레임 기준). 대표 기록 ${SUM.tx_count}건 표(${EV_FIRST}~${EV_LAST})에는 없다. 영상 속 결제 가스 ${fmt(VIDEO_RUN.payGas)}, 표의 결제 ${fmt(PAY_GAS)}. 영상 속 해시의 Polygonscan 링크는 발표 전에 따로 준비한다. ③ 구간 기록은 새 지급이 아니라 '기존 지원금 연결(추가 지급 없음)'이다 — 이전 증명을 폐기하지 않은 채 옮겼고, 그 잔액은 ${RT.nR}번에서 구청이 폐기한 증명의 잔액을 ${RT.nA}번에서 은행 혼자 이은 것이다(Q43 메모 · docs/deck/rebind_trace.json). '정상 재발급'이라고 말하지 않는다. 녹화 모드의 정지 버튼은 1순위 정지 권고 가게를 자동으로 고른다. 영상이 재생되지 않으면 보조 B1(${ed.N + 1}번)으로 간다.${VIDEO_IS_FIXED ? ` 이 영상은 정정판(${path.basename(VIDEO_PATH)})이다 — 발표와 반대이던 자막·화면 ${VFIX_PLACES}곳을 '정정' 표시와 함께 편집에서 고쳤고 프레임·길이·거래는 원본과 같다(docs/presentation/video_fixes.json). 물으면 '편집에서 고친 문구'라고 그대로 말한다(Q39).` : ''}${RF.ok ? ` 아래 띠의 보강 회차(${RF.date}, 블록 ${RF.blocks})는 영상과 다른 회차다 — 같은 배포에서 서구청 관리 계정을 나누고(대구시·은행은 아직 한 계정), 폐기된 증명과 정지된 가게의 결제를 장부가 거절한 기록 ${RF.nRev}건(status 0)과 정산 1건을 남겼다. 해시는 B10(${ed.N + 10}번).` : ''}`);
  return L.join('\n');
}
// 리디자인(2026-10): 어두운 장 — 머리 라벨(시연 영상 · 어디서 · 몇 단계 · 길이, G.kickerY) + 한 줄 머리말('실제 화면' 민트 — 다른 장의 둘째 줄 자리 1.18 · 규칙선 G.ruleY 2.00) +
// 영상(7.31in — 그림 띠 2.16~6.27, 211초 동안 화면에 있다) + 오른쪽 '볼 것 넷' 네 판(16pt · 머리 민트) + 캡션 띠 세 줄(실제로 돌려 본 것 · 시험망 보강 · 자동 점검 — 같은 문구, 머리 낱말은 흰 굵게).
// 수정 2차(2026-10): 1차의 '머리말 0.76 · 규칙선 1.58 · 영상 8.05in' 은 5→6→7 넘길 때 머리가 0.42in 뛰어 격자(1.18 · 2.00)로 되돌렸다(영상 −9%). 영상·포스터 호출(addMedia · PDF_VARIANT 포스터)은 그대로
function drawVideo(s, ed, t0) {
  const t = darkSlide(s);
  kicker2(s, `시연 영상  ·  공개 시험용 블록체인(${ON_TESTNET ? 'Polygon Amoy 테스트넷' : '로컬 장부'}) ${N_STEPS}단계 · ${mmss(VIDEO_DURATION)}`); // 다른 장과 같은 자리(0.40)
  headline2(s, '', '같은 하루, 실제 화면', { y: G.h1Y + TS.h1 * 1.5 / 72, keyword: '실제 화면' }); // 한 줄뿐이라 둘째 줄 자리(1.18)에 — 규칙선은 G.ruleY
  const vy = 2.16, vh = 6.27 - vy, vw = vh * 16 / 9, vx = G.x; // 7.31 × 4.11 — 아래 끝 6.27 은 1차와 같다(캡션 띠 6.37~)
  const hasVideo = fs.existsSync(VIDEO_PATH);
  // 테두리는 영상 '뒤'에 둔다 — 예전에는 영상 위에 투명 도형을 얹어 테두리를 그려, 쇼 모드에서 영상 클릭이 그 도형에 막혔다(재생 버튼이 안 눌림)
  s.addShape('rect', { x: vx - 0.012, y: vy - 0.012, w: vw + 0.024, h: vh + 0.024, fill: { color: t.line }, line: { color: t.line, width: 0 } });
  const hasPoster = fs.existsSync(POSTER_PATH);
  const coverFile = hasPoster ? POSTER_PATH : imgPath('09_present_mode.png');
  if (PDF_VARIANT) {
    // PDF 인쇄본: 영상 대신 포스터 한 장 + 파일 안내 (영상을 PDF 에 넣으면 17MB 가 넘고 재생도 안 된다)
    s.addImage({ path: coverFile, x: vx, y: vy, w: vw, h: vh });
    chip(s, vx + 0.04, vy + vh - 0.34, vw - 0.08, 0.34, /* 포스터 맨 아래 검은 띠(아래 0.32in — 쪽 표시·자막 줄)를 통째로 덮는다: 반쯤 가려진 자막 글자가 남지 않게 */ `시연 영상 ${Math.floor(VIDEO_DURATION / 60)}분 ${Math.round(VIDEO_DURATION % 60)}초${VIDEO_IS_FIXED ? ` · 자막·화면 ${VFIX_PLACES}곳 정정판` : ''} — 발표 파일(PPTX)에서 재생`, C.ink, C.white, { fontSize: 14, bold: false }); // 본편 14pt
    videoStatus = `pdf-variant (poster only; cover:${path.relative(ROOT, coverFile)})`;
  } else if (hasVideo) {
    const cover = 'image/png;base64,' + fs.readFileSync(coverFile).toString('base64');
    s.addMedia({ type: 'video', path: VIDEO_PATH, cover, x: vx, y: vy, w: vw, h: vh });
    videoStatus = `video:${path.relative(ROOT, VIDEO_PATH)} cover:${path.relative(ROOT, coverFile)}`;
  } else {
    s.addImage({ path: coverFile, x: vx, y: vy, w: vw, h: vh });
    rect(s, vx, vy, vw, vh, C.ink, { fill: { color: C.ink, transparency: 35 } });
    const bw = 4.6, bh = 1.1, bx = vx + (vw - bw) / 2, by = vy + (vh - bh) / 2;
    s.addShape('roundRect', { x: bx, y: by, w: bw, h: bh, fill: { color: C.white }, line: { color: C.white, width: 0 }, rectRadius: 0.12 });
    text(s, '시연 영상 자리', { x: bx, y: by + 0.12, w: bw, h: 0.5, fontSize: 24, bold: true, align: 'center', color: C.ink });
    text(s, 'docs/presentation/시연영상_초안.mp4 가 생기면 다시 빌드', { x: bx, y: by + 0.62, w: bw, h: 0.35, fontSize: 11, align: 'center', color: C.muted });
    videoStatus = `poster-only (cover:${path.relative(ROOT, coverFile)}; 영상 파일 없음: ${path.relative(ROOT, VIDEO_PATH)})`;
  }
  // 볼 것 넷 — 영상 오른쪽 세로 칸(영상과 같은 높이) · 항목마다 판 하나(머리 민트 · 본문 흰 16pt) — 글자는 그대로
  const rx = vx + vw + 0.35, rw = G.right - rx;
  text(s, '< 볼 것 넷 >', { x: rx, y: vy, w: rw, h: 0.3, fontSize: 14, color: t.body, align: 'center', valign: 'middle' });
  const see = [['① 증명을 받을 땐', '장부에 아무것도 안 남음'], ['② 은행에 가는 건', `${N_CLAIMS}가지 중 ${N_SHOWN}가지`], ['③ 단말엔', '금액과 승인번호만'], ['④ 끝난 자격·정지된', '가게는 결제 거절']];
  const sy = vy + 0.4, sgap = 0.12, sh = (vh - 0.4 - 3 * sgap) / 4;
  see.forEach(([a, b], i) => {
    const y = sy + i * (sh + sgap);
    s.addShape('roundRect', { x: rx, y, w: rw, h: sh, fill: { color: t.surface }, line: { color: t.line, width: 0.75 }, rectRadius: 0.1 });
    text(s, [{ text: a, options: { bold: true, color: t.accent, breakLine: true } }, { text: b, options: { color: t.hi } }],
      { x: rx + 0.18, y, w: rw - 0.36, h: sh, fontSize: TS.label, valign: 'middle', lineSpacingMultiple: 1.1 });
  });
  // 캡션 띠 — 실제로 돌려 본 것(자동 점검이 무엇을 거절하는지, 표준 형식 교차 검증 — A2. 근거: tests/test_sdjwt.py · tests/test_contracts.py · tests/e2e · README 'SD-JWT 선택적 공개')
  // 둘째 줄: 시험망 보강 회차(docs/deck/testnet_reinforce.json) — 서구청 계정 분리 · 장부 거절 기록 2건 · 정산 1건(해시는 B10). 대구시·은행은 아직 한 계정
  const lead1 = '실제로 돌려 본 것', lead2 = RF.ok ? `${RF_MMDD} 시험망 보강` : '시험망 보강', lead3 = `자동 점검 ${TESTS}개`;
  captionLine(s, [
    `${lead1}  ${DEPLOY_DATE} 공개 시험용 블록체인 · 서구 ${SEOGU_SHOPS}곳 허용 목록 · 국제 표준 증명(SD-JWT · 외부 구현과 교차 검증)`, // tests/test_sdjwt_interop.py
    `${lead2}  ${RF.ok ? `${RF_LINE}(해시 B10) — ${RF_STILL}` : `${RF_LINE} — 서구청 계정 분리 · 장부 거절 기록 · 정산`}`,
    `${lead3}  위조·재사용·끝난 자격·정지된 가게 거절 · 실제 브라우저(Chromium) 시험 ${TESTS_E2E_RUN}개 — 세 화면 한 바퀴 포함`, // 15개 중 세 화면을 끝까지 누르는 것은 1개(test_full_flow, 같은 파일의 동의 두 번 누름 회귀 1개는 ③ 화면까지) — Q41 메모
  ], { y: vy + vh + 0.1, h: G.captionBottom - (vy + vh + 0.1), marks: [[lead1, { color: t.hi, bold: true }], [lead2, { color: t.hi, bold: true }], [lead3, { color: t.hi, bold: true }]] }); // 머리 낱말 흰 굵게(4·7·10번과 같은 규칙)
}
DRAW.video = (s, ed, t) => drawVideo(s, ed, t);

// AI 부정탐지 — 그림 조각 (수법 설명은 app/fraud.py simulate_month 의 주입 방식을 쉬운 말로)
const PLANTED = [
  { n: '카드깡', d: '밥때가 아닌데\n한도 결제가\n몇 분 새 몰림', bad: true },
  { n: '한도 쪼개기', d: '한 가구가 연달아\n2~3번 나눠 결제', bad: true },
  { n: '월말 몰아 쓰기', d: '남은 돈을 월말에\n한 가게에서 털어 씀', bad: true },
  { n: '학교 앞 분식집', d: '점심에\n손님이 몰림', bad: false },
  { n: '24시 편의점', d: '밤늦은 결제가\n많음', bad: false },
];
const PRINCIPLES = ['개인정보를 더 모으지 않음', '가정이 아니라 가게를 판정', '정지는 사람이 누름'];
function stressChart(s, x, y, w, h, o) {
  s.addChart('bar', [{ name: '정지 권고', labels: STRESS.map((r) => r.label), values: STRESS.map((r) => r.value) }], {
    x, y, w, h,
    barDir: 'col', barGapWidthPct: 60,
    chartColors: [C.im],
    showValue: true, dataLabelPosition: 'outEnd', dataLabelFontSize: (o && o.label) || 14, dataLabelFontFace: KO, dataLabelColor: C.ink, dataLabelFormatCode: '0"건"', dataLabelFontBold: true,
    showLegend: false, showTitle: false,
    catAxisLabelFontFace: KO, catAxisLabelFontSize: (o && o.cat) || 14, catAxisLabelColor: C.ink,
    valAxisLabelFontFace: KO, valAxisLabelFontSize: 11, valAxisLabelColor: C.muted,
    valAxisMinVal: 0, valAxisMaxVal: FR_ALL, valAxisMajorUnit: 30,
    valGridLine: { color: 'E3E7EA', size: 0.5 }, catGridLine: { style: 'none' },
    valAxisLineShow: false, catAxisLineShow: false,
  });
}
const CHART_TITLE = `정상 손님 속에 숨기고 부정 규모를 줄이면 — 정지 권고(${FR_ALL}건 중)`;
const CHART_AXIS = '막대 아래 % = 남긴 부정 규모(100% = 그대로)';
const pat = (k) => frac(ST10.by_pattern[k]); // [잡은 수, 심은 수]
const ST10_LINES = [
  [`10분의 1이면 ${FR_ALL}건 중 ${ST10_REC}건만`, true],
  [`카드깡 ${pat('card_cashing')[1]}건 중 ${pat('card_cashing')[0]}건 · 쪼개기 ${pat('split_payment')[1]}건 중 ${pat('split_payment')[0]}건`, false],
  [`남은 ${ST10_REC}건은 월말 몰아 쓰기 — 가구마다 남은 돈을 다 쓰게 심은 탓`, false],
];
const CIRCULAR = '문제 낸 사람이 답을 맞힌 시험 — 실제 성능 아님';

DRAW.ai1 = (s) => {
  header(s, 'AI 부정탐지 ①', '가게를 보는 AI, 가짜 한 달로 시험했습니다');
  card(s, 0.55, 1.42, 12.23, 0.6, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
  text(s, '장부 규칙은 지원금을 남에게 넘기기는 막지만, 가게와 짠 카드깡은 못 막음  →  그래서 AI', { x: 0.8, y: 1.42, w: 11.8, h: 0.6, fontSize: 17, bold: true, color: C.accent, valign: 'middle' });
  // 원칙 — 한 줄 칩
  text(s, '원칙', { x: 0.55, y: 2.16, w: 0.8, h: 0.46, fontSize: 15, bold: true, color: C.blue, valign: 'middle' });
  const pw = (12.78 - 1.35 - 2 * 0.15) / 3;
  PRINCIPLES.forEach((p, i) => chip(s, 1.35 + i * (pw + 0.15), 2.16, pw, 0.46, `${i + 1}  ${p}`, C.blueSoft, C.blue, { fontSize: 15 }));
  // 왜 가짜 데이터로?
  whiteCard(s, 0.55, 2.82, 12.23, 1.72);
  text(s, '왜 가짜 데이터로 시험했나', { x: 0.8, y: 2.9, w: 7.5, h: 0.4, fontSize: 17, bold: true, color: C.blue });
  text(s, lines(['① 실제 결제 데이터를 아직 못 받음', '② 실존 가게에 의심 딱지를 붙일 수 없음', '③ 채점하려면 정답이 필요함']), { x: 0.8, y: 3.33, w: 7.4, h: 1.15, fontSize: 16, lineSpacingMultiple: 1.2 });
  const g = pad(s, 8.65, 2.92, 0.85);
  g.building(0.2, 0.05, 1.4, 1.05, C.muted, '');
  g.shape('flowChartExtract', { x: 0.62, y: 0.52, w: 0.5, h: 0.45, fill: { color: C.accent }, line: { color: C.accent, width: 0 } });
  text(s, '불 낸 곳을 아는\n소방 훈련용 건물', { x: 10.35, y: 3.05, w: 2.3, h: 0.9, fontSize: 15, color: C.ink, valign: 'middle', lineSpacingMultiple: 1.15 });
  // 심은 것 · 함정
  const rw = 12.23, cw = (rw - 4 * 0.15) / 5, cy = 5.1;
  text(s, [{ text: '심은 부정 셋  ', options: { bold: true, color: C.accent } }, { text: '수법은 팀이 가정해 만든 것', options: { color: C.muted } }], { x: 0.55, y: 4.66, w: 3 * cw + 0.3, h: 0.38, fontSize: 15 });
  text(s, '정상인데 수상해 보이는 함정 둘', { x: 0.55 + 3 * (cw + 0.15), y: 4.66, w: 2 * cw + 0.15, h: 0.38, fontSize: 15, bold: true, color: C.ok, align: 'center' });
  PLANTED.forEach((p, i) => {
    const x = 0.55 + i * (cw + 0.15);
    const col = p.bad ? C.accent : C.ok, soft = p.bad ? C.soft : C.okSoft;
    card(s, x, cy, cw, 1.75, { fill: { color: soft }, line: { color: soft, width: 0 } });
    circleGlyph(s, x + 0.15, cy + 0.16, 0.36, p.bad ? '!' : '✓', col, C.white, 13);
    text(s, p.n, { x: x + 0.6, y: cy + 0.1, w: cw - 0.7, h: 0.5, fontSize: 15, bold: true, color: col, valign: 'middle', lineSpacingMultiple: 1.0 });
    text(s, p.d, { x: x + 0.15, y: cy + 0.68, w: cw - 0.2, h: 1.02, fontSize: 15.5, color: C.ink, lineSpacingMultiple: 1.12 });
  });
};

DRAW.ai2 = (s) => {
  header(s, 'AI 부정탐지 ②', '숨기면 어디까지 잡히나');
  const kp = [
    [`${FR_HIT} / ${FR_ALL}`, `심은 부정 ${FR_ALL}건\n→ ${FR_HIT}건 모두 정지 권고`, C.blue],
    [`${FALSE_RECS}번`, `정상 가게 ${fmt(NON_FRAUD_EVALS)}번 판정\n→ 잘못된 정지 권고 ${FALSE_RECS}번`, C.ok],
  ];
  kp.forEach(([big, lab, col], i) => {
    const x = 0.55 + i * 4.1;
    card(s, x, 1.42, 3.95, 1.36);
    text(s, big, { x: x + 0.25, y: 1.46, w: 3.5, h: 0.6, fontSize: 28, bold: true, color: col });
    text(s, lab, { x: x + 0.25, y: 2.04, w: 3.6, h: 0.7, fontSize: 14, color: C.ink, lineSpacingMultiple: 1.1 });
  });
  card(s, 8.75, 1.42, 4.03, 1.36, { fill: { color: C.paper }, line: { color: C.line, width: 0.75 } });
  text(s, `가상의 한 달을 ${SEEDS}번 새로 만듦\n(${SEEDS}개월이 아님)`, { x: 8.95, y: 1.42, w: 3.7, h: 1.36, fontSize: 16, bold: true, color: C.muted, valign: 'middle', lineSpacingMultiple: 1.2 });
  // 그래프
  whiteCard(s, 0.55, 2.92, 7.4, 3.33);
  text(s, CHART_TITLE, { x: 0.8, y: 2.98, w: 7.0, h: 0.36, fontSize: 14, bold: true });
  stressChart(s, 0.7, 3.32, 7.1, 2.55, { label: 15, cat: 15 });
  text(s, CHART_AXIS, { x: 0.8, y: 5.86, w: 7.0, h: 0.32, fontSize: 12, color: C.muted, align: 'center' });
  // 옆 풀이
  card(s, 8.15, 2.92, 4.63, 1.9, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
  text(s, ST10_LINES.map(([t, b], i) => ({ text: t, options: { bold: b, color: b ? C.accent : C.ink, breakLine: i < ST10_LINES.length - 1 } })),
    { x: 8.35, y: 2.92, w: 4.3, h: 1.9, fontSize: 14, valign: 'middle', lineSpacingMultiple: 1.2 });
  card(s, 8.15, 4.94, 4.63, 1.31);
  text(s, `담당자 검토 목록까지 넓히면\n10분의 1에서 ${ST10_ANY}건`, { x: 8.35, y: 4.94, w: 4.3, h: 1.31, fontSize: 16, bold: true, color: C.blue, valign: 'middle', lineSpacingMultiple: 1.25 });
  s.addShape('roundRect', { x: 0.55, y: 6.38, w: 12.23, h: 0.52, fill: { color: C.white }, line: { color: C.accent, width: 1.5 }, rectRadius: 0.08 });
  text(s, [
    { text: CIRCULAR, options: { bold: true, color: C.accent } },
    { text: '  ·  실제 데이터에선 담당자가 한 달에 볼 가게 수로 평가', options: { color: C.ink } },
  ], { x: 0.8, y: 6.38, w: 11.8, h: 0.52, fontSize: 15, valign: 'middle' });
};

// 결제 차단(장부 규칙)을 기각한 근거 — exp_children.json cap_policy, 한도 쪼개기 · 허용치 1.5배
const CAP15 = CHILD.cap_policy.find((r) => r.split_style === 'limit' && Math.abs(r.tolerance - 1.5) < 1e-9);
if (!CAP15) throw new Error('exp_children.json cap_policy 에 limit/1.5 가 없습니다');
const CAP_HIT_PCT = CAP15.legit_beneficiaries_hit_pct; // 26.0
const CAP_1IN = Math.round(100 / CAP_HIT_PCT); // 4집 중 1집
must(CAP_HIT_PCT >= 20 && CAP15.legit_payments_rejected_pct > 1, '결제 차단은 정상 가구 5집 중 1집 이상이 거절돼 기각');
// 8번 표(표준 지표 네 열)를 글로 — 리디자인에서 표는 화면에서 빼고 노트에 두며 화면은 'B23' 을 가리킨다(전체 표 · 95% 구간 · 혼동행렬)
const AI10_COLS = () => [AM_BASE, AM_C50, AM_C10, RT_BA];
const AI10_TABLE_TEXT = () => {
  const cols = AI10_COLS(), names = ['기본(포화)', '숨기고 절반', '숨기고 10분의 1', `따로 만든 새 수법 ${RT_N}종`];
  const negOf = (c, k) => op(c, k).fp + op(c, k).tn;
  return cols.map((c, i) => `${names[i]}: ROC AUC ${f2(lvl(c).roc)} · PR AUC(AP) ${f2(lvl(c).ap)}${i >= 2 ? `(95% 구간 ${f2(lvl(c).ap_ci[0])}–${f2(lvl(c).ap_ci[1])})` : ''} · 정지 권고 부정 ${op(c, 'suspend').tp}/${op(c, 'suspend').tp + op(c, 'suspend').fn} · 정상 ${op(c, 'suspend').fp}/${fmt(negOf(c, 'suspend'))} · 검토 목록 부정 ${op(c, 'review').tp}/${op(c, 'review').tp + op(c, 'review').fn} · 정상 ${op(c, 'review').fp}/${fmt(negOf(c, 'review'))}`).join(' / ');
};
// 리디자인(2026-10): 어두운 장 — 2줄 머리말 + 왼쪽 막대 그래프(숨기면 정지 권고가 어디까지 — 10% 막대만 민트) + 오른쪽 KPI 셋(대본이 읽는 0.77 · 28/120 · 60/120) +
// 쓴 데이터 한 줄 + 단서 덩어리(실제 성능 아님 · 담당자가 볼 목록으로만 · 합성 데이터 기준 · 외부 데이터는 방법만). 표준 지표 표 전체는 노트와 B23
DRAW.ai10 = (s) => {
  const t = darkSlide(s);
  headline2(s, '장부 규칙이 못 막는 카드깡 — 가게를 판정하고, 정지는 사람이 누릅니다', '가짜 한 달로 시험하고, 따로 만든 문제로 다시 쟀습니다',
    { kicker: 'AI 부정탐지', keyword: '따로 만든 문제' });
  // 원칙·방법 칩 셋(글자는 그대로 — 모델 이름은 B15·Q6)
  const chips = ['가게를 판정 · 개인정보 더 안 모음', '같은 업종보다 튀는 정도로 순위 · 이유가 붙은 것만 권고', '정지는 사람이'];
  const cws = [3.55, 5.58, 2.3], cgap = 0.2; // 합 11.83 = G.w — 칩 줄이 막대·타일·캡션과 같은 왼쪽(G.x)에서 시작해 G.right 에서 끝난다
  must(Math.abs(cws.reduce((a, b) => a + b, 0) + cgap * 2 - G.w) < 0.01, '8번 칩 너비 합 = 그림 띠 너비');
  let cx = G.x;
  chips.forEach((c, i) => { chipDark(s, cx, 2.2, cws[i], 0.38, c, { tone: i === 2 ? 'mint' : undefined }); cx += cws[i] + cgap; });
  // 왼쪽 — 숨기면 어디까지 잡히나(fraud_eval.json stress_camouflaged) · 10% 막대 = 대본이 읽는 28건
  // 막대 그래프는 타일보다 0.5in 높게(수정 2차 — 그림 높이 0.64→1.14in, 120건 막대가 옆 KPI 숫자보다 작지 않게) · KPI 타일 셋은 2.32 그대로
  const lx = G.x, lw = 5.0, by = 2.7, bh = 2.32, ch = bh + 0.5;
  statBars(s, lx, by, lw, ch, STRESS.map((r) => ({ label: r.label, value: r.value, key: r.label === '10%' })),
    { title: `< 정상 손님 속에 숨기고 부정 규모를 줄이면 >\n정지 권고(${FR_ALL}건 중)`, titleH: 0.56, max: FR_ALL, fmt: (v) => `${v}건`, note: '막대 아래 % = 남긴 부정 규모' });
  // 오른쪽 — KPI 셋(합성 데이터 · 가맹점-월 · 한 달 × 30 — 표의 세 칸)
  // 수정 3차: 타일은 막대 그래프보다 0.18in 더 높게(2.7~5.2 — 작은 줄 칸 0.84→1.02in · 넉 줄이 바닥에 닿지 않게) · '쓴 데이터' 줄(5.64)과 캡션 띠(6.38)는 그대로
  const rx = lx + lw + 0.45, rw = G.right - rx, kw = (rw - 2 * 0.2) / 3, ky = by, kh = bh + 0.18;
  const ci = lvl(AM_C10).ap_ci;
  // 첫 타일 작은 줄(수정 2차): 95% 구간 + 유병률 단서(0.77 → 0.61, Q30 — B23 에는 없는 값) + 'AI 점수만'(Q6 메모가 "8번 … 'AI 점수만 0.90'" 으로 가리키는 값 · Q27) — 1차에서 노트로만 갔던 둘을 화면에 되살림
  // 수정 3차: 줄은 직접 끊는다(낱말이 줄 사이에서 갈리지 않게 — 넉 줄, 가장 긴 줄 ≈1.56in < 1.75in Noto 기준) · 0.77 이 전제하는 유병률(4/110 — 기본 집계 · Q30)을 '4→1/110' 로 되살림
  const kpi1Sub = `95% 구간 ${f2(ci[0])}–${f2(ci[1])}\n유병률 ${FRAUD_PER_MONTH}→1/${SCORED_PER_MONTH}이면\n${f2(PS10['level:ap'].mean)}(Q30)\nAI 점수만 ${f2(AM_C10.auc.anomaly_pct.ap)}(Q27)`;
  must(/AI 점수만/.test(kpi1Sub) && /유병률/.test(kpi1Sub), '8번: Q6 메모가 가리키는 AI 점수만 값과 유병률 단서가 화면에 있다');
  kpiTile(s, rx, ky, kw, kh, f2(lvl(AM_C10).ap), 'PR AUC\n숨기고 10분의 1', { sub: kpi1Sub });
  kpiTile(s, rx + kw + 0.2, ky, kw, kh, `${op(AM_C10, 'suspend').tp}/${op(AM_C10, 'suspend').tp + op(AM_C10, 'suspend').fn}`, '정지 권고\n숨기고 10분의 1', { sub: '모두 월말 몰아 쓰기' });
  // 셋째 타일 작은 줄: 경계 사례 단서(잡힌 둘 중 하나는 경계 — 빼면 셋 중 하나 · B25)를 화면에 남긴다(수정 2차)
  // 수정 3차: 블라인드 단서('패턴 설계자가 특징을 보지 않음' → '특징 안 본')를 화면에 되살리고 줄을 직접 끊는다(세 줄 · '세션' 한 낱말이 홀로 남지 않게 · B25 에 원문)
  kpiTile(s, rx + 2 * (kw + 0.2), ky, kw, kh, `${op(RT_BA, 'review').tp}/${op(RT_BA, 'review').tp + op(RT_BA, 'review').fn}`, `검토 목록\n새 수법 ${RT_N}종`, { sub: `${korN(RT_N)} 중 ${korN(RT_HIT)}(경계 사례 빼면\n${korN(RT_N_STRICT)} 중 ${korN(RT_HIT_STRICT)})\n특징 안 본 별도 AI 세션` });
  must(op(AM_C10, 'suspend').tp === ST10_REC && op(RT_BA, 'review').tp === RT_HIT * 30 && op(RT_BA, 'review').tp + op(RT_BA, 'review').fn === FR_ALL, '8번 KPI: 28/120 · 60/120 — 대본과 같은 값');
  // 쓴 데이터 3겹 — 한 줄(A1 — 숫자는 docs/ai/*.json). 어디에 어떻게 썼는지(B24 · 다른 도메인 · 수법은 팀이 가정)는 아래 단서 덩어리에. 머리 낱말은 흰 굵게(4·7·10번과 같은 규칙)
  text(s, [
    { text: '쓴 데이터  ', options: { bold: true, color: t.hi } },
    { text: `공개 데이터 · 라벨 있는 공개 사기 데이터 ${X_FAMILIES}종(방법만 점검) · 가상 가게 ${N_SIM_SHOPS}곳의 한 달 × ${SEEDS}(부정 ${korN(AIM.patterns.length)}을 심음)`, options: {} },
  ], { x: G.x, y: by + ch + 0.12, w: G.w, h: 0.7, fontSize: TS.label, color: t.body, valign: 'top', lineSpacingMultiple: 1.12 }); // 5.64~ — 캡션 띠(6.38) 위
  // 단서 덩어리(두 줄 · 자리는 G.captionY) — 이 장의 정직 표기는 모두 여기(빨간 글자는 '실제 성능 아님' 하나). 수정 1차(2026-10): KPI 타일·'쓴 데이터' 줄과 겹치던 문구(월말 몰아 쓰기 · 한 달 × 30)는 뺐고,
  // 기본 조건의 AUC 는 metrics.json 에서 읽는다(must 로 포화 확인). 표 가리킴은 실제 자리대로 — 기본·숨김 열은 B23, 새 수법 열(0.90 · 0.52 · 9/120 · 60/120)은 B25, 숨김 10% 수법별 건수(카드깡·쪼개기)는 B16, 95% 구간·검토 정상 50/3,086 은 노트
  captionLine(s, [
    `${CIRCULAR} · 수법은 팀이 가정 · 자동 차단이 아니라 담당자가 볼 목록으로만 · 기본 조건은 포화(AUC ${f2(lvl(AM_BASE).roc)})라 하한 확인일 뿐`,
    `모두 합성 데이터 기준 · 공개 데이터(대구 가맹점 ${DAEGU_SHOPS}곳 · 정부 급식카드 조사)는 가짜 데이터가 현실과 어디서 다른지 보는 데(B24)`,
    `외부 사기 데이터 ${X_FAMILIES}종은 다른 도메인이라 우리 성능 아님(B24) · 전체 표 B23(기본·숨김)·B25(새 수법 ${RT_N}종) · 숨김 10% 수법별 B16 · 이상치 모델 몫 B15`,
  ], { marks: [['실제 성능 아님', { color: t.red, bold: true }]] });
  must(lvl(AM_BASE).roc >= 0.995 && lvl(AM_BASE).ap >= 0.995, '8번 캡션: 기본 조건이 포화(AUC ≈ 1.00)');
  must(AI10_COLS().every((c) => op(c, 'suspend').fp === 0), '8번 표: 네 열 모두 정상 가게 정지 권고 0');
  must(RT_BA.unscored.pos === 0, '8번 표: 레드팀 모집단 A — 판정 보류된 양성이 없다(보류 = 놓침이 없음)');
};
// 아직 부족한 점 — 칸마다 제목 + 한두 줄 + 고칠 방법 (세부는 대본·노트·보조 B5·B6·B7·B18)
const LIMITS15 = [
  { h: '장부에 남는 것', b: '이름·소득은 없음.\n지갑 번호별 지원 금액·결제한 가게·시각은 남음', fix: '기간마다 새 지갑 번호 · 법률 검토' },
  { h: '은행 혼자 되돌리기', b: '은행이 남은 지원금을 다른 증명에 옮겨 붙이면 구청이 끝낸 가정도 다시 결제됨.\n시험용 블록체인은 세 기관 열쇠가 하나', fix: '구청 승인 + 기관별 열쇠' },
  { h: 'AI 수치', b: '가짜 데이터, 우리가 낸 문제로 잰 값.\n실제 성능은 아직 모름', fix: '실제 결제 데이터 · 외부인이 낸 문제로 다시 시험' },
  { h: '시연용 · 아직 안 해 본 것', b: '자격 판정·금액은 시연용. 아이 혼자 결제는 설계 전.\n가게 정산·잔액 회수는 시험용 블록체인에서 안 해 봄', fix: '실제 기관 연계 · 장부를 새로 올린 뒤 실행' },
];
// 10분판(리디자인 2026-10) — 합본 브랜치의 사실(지갑 열쇠 보관 · 장부 권한 · 소명 접수 칸 · 공개 시연 서버). 근거: README '무엇이 실제이고 무엇이 모의인가' · ARCHITECTURE L1·L2·L3
// 칸의 글(b)은 대본·질의응답이 읽는 문장만(①~④ 번호는 Q&A 가 '9번 ②·④'로 가리킨다) · 나머지 단서(영상 ③ 재연결 함수 · 시험망 계정 분리 · 폐기 확인 앱에만 ·
// 복지 목록 샘플 · 옛 시연 화면 열쇠 · 시험망 정산 날짜 · 공개 서버 로컬 장부·메모리 초기화)는 같은 장 아래 캡션 띠(LIMITS10_CAPTION) — 화면에서 빠진 것은 없다
// w: 칸 너비(②·④ 는 고칠 방법·본문이 길어 넓게) · fixLines: '고칠 방법' 줄 수(16pt — 칸 아래 점선 위 높이, LibreOffice(Noto Sans CJK · 약 10% 넓음) 렌더 기준으로 센다)
const LIMITS10 = [
  { h: '① 장부에 남는 것', w: 2.3, b: '이름·소득은 없음.\n지갑 번호별 지원 금액·결제한 가게·시각은 남음', fix: '기간마다 새 지갑 번호 · 법률 검토', fixLines: 3 },
  // 고칠 설계(design_bank_hole.json — 계약 코드는 그대로): 구청 승인 서명 = C1 · 폐기 확인 = C2 · 기관별 열쇠는 완료 조건(B5 — 범위 밖의 멀티시그와 별개, C3 은 가게 등록 대구시라 여기 이름 붙이지 않는다)
  // 가스는 C1 서명 확인 몫이고 로컬 시험 사본 추정(결제 그대로 · 지급·재연결 +4~7%) — '추정'을 본편에도 남긴다. key: 5번 대본이 '9번'으로 예고하는 구멍이라 민트 테두리
  { h: '② 은행 혼자 되돌리기', w: 3.1, key: true, b: '은행이 남은 지원금을 다른 증명에 옮겨 붙이면 구청이 끝낸 가정도 다시 결제됨',
    fix: `구청 승인 서명(지급·재연결 가스 ${BH_GAS_SPAN} 추정) · 폐기 확인 · 기관별 열쇠 — 시험 ${BH_XFAIL}개로 고정`, fixLines: 4 },
  { h: '③ AI 수치', w: 2.3, b: '합성 데이터, 우리가 낸 문제로 잰 값 · 실제 성능은 아직 모름', fix: '대구로 반출본(가명·집계) · 외부인 문제로 재시험', fixLines: 4 },
  // 잔액 회수(사업 종료 뒤 소각)는 로컬 장부에서 돌렸고(tests/e2e/test_full_flow.py 16단계) 시험망에서는 미실행 — '미실행' 낱말은 MARKS10 강조. 정산 날짜(RF_MMDD)는 캡션 띠
  { h: '④ 시연용 · 아직', w: 3.5, b: `자격 판정·금액은 시연용 · 아이 혼자 결제는 설계 전 · ${RF.ok ? '시험망 정산 1건 · 잔액 회수(소각)는 로컬만, 시험망 미실행' : '정산·잔액 회수(소각)는 로컬만, 시험망 미실행'} · 소명은 콘솔 접수 칸(절차 검증 전)`, fix: '실제 기관 연계 · 기록 보존 · 장부를 새로 올려 실행', fixLines: 2 },
];
// 9번 캡션 띠(12.5pt · 한 덩어리가 두세 줄로 흐름) — 칸에서 뺀 단서 전부 + 보조 가리킴. '아직 한 계정'은 붙는 공백(U+00A0 — 줄 끝에서 갈리지 않게, 글자는 그대로)
// 수정 1차(2026-10): 줄마다 끊던 네 항목을 ' · ' 로 이어 한 덩어리로, 보조 가리킴은 번호만(보조 제목 넷은 B5~B18 머리에 있다)
const LIMITS10_CAPTION = (ed) => [[
  `② 영상 ③과 같은 재연결 함수 · ${RF.ok ? `시험망은 ${RF_MMDD}에 서구청 폐기 계정만 분리 — ${RF_STILL.replace('아직 한 계정', '아직 한 계정')}` : '장부 권한은 은행 계정 하나'} · 재연결 전 폐기 확인은 앱에만`,
  '③ 복지서비스 목록은 샘플, 매칭 품질은 평가 전',
  `④ 옛 시연 화면은 지갑 열쇠를 서버에 둠${RF.ok ? ` · 시험망 정산은 ${RF_MMDD}에 1건` : ''} · 공개 서버는 로컬 장부, 기관 기록은 메모리(매일 ${String(PUB.resetHour).padStart(2, '0')}시 초기화)`,
  `자세히 B5·B6·B7·B18(${ed.N + 5}·${ed.N + 6}·${ed.N + 7}·${ed.N + 18}번)`,
].join(' · ')];
// 15분판 — 예전 밝은 네 칸 그대로
function drawLimits(s, items, fs) {
  header(s, '아직 부족한 점', '숨기지 않고, 고칠 방법과 함께 말씀드립니다');
  const w = 6.04, h = 2.48, top = 1.45, gap = 0.14;
  items.forEach((it, i) => {
    const x = 0.55 + (i % 2) * (w + 0.15), y = top + Math.floor(i / 2) * (h + gap);
    card(s, x, y, w, h);
    circleGlyph(s, x + 0.25, y + 0.2, 0.44, String(i + 1), C.accent, C.white, 15);
    text(s, it.h, { x: x + 0.85, y: y + 0.18, w: w - 1.1, h: 0.48, fontSize: 19, bold: true, valign: 'middle' });
    text(s, it.b, { x: x + 0.3, y: y + 0.72, w: w - 0.5, h: h - 1.24, fontSize: fs, color: C.ink, lineSpacingMultiple: 1.12 });
    rect(s, x + 0.3, y + h - 0.5, w - 0.6, 0.015, C.line);
    text(s, [{ text: '고칠 방법  ', options: { bold: true, color: C.blue } }, { text: it.fix, options: { color: C.blue } }], { x: x + 0.3, y: y + h - 0.48, w: w - 0.55, h: 0.44, fontSize: 15, valign: 'middle', lineSpacingMultiple: 1.0 });
  });
}
// 10분판(리디자인) — 어두운 장: 2줄 머리말 + 카드 넷(cards3 · ②·④ 넓게) — 칸마다 '모자란 곳' 낱말만 redOnDark(이 장만 빨강 넷 — 주제가 '부족한 점'), 칸 아래 점선 위 '고칠 방법'(민트 머리 + 16pt)
function drawLimits10(s, ed) {
  const t = darkSlide(s);
  headline2(s, '아직 부족한 점 넷 — 숨기지 않고,', '고칠 방법과 함께 말씀드립니다', { kicker: '아직 부족한 점', keyword: '고칠 방법' });
  const MARKS10 = [['지갑 번호별 지원 금액·결제한 가게·시각은 남음'], ['다시 결제됨'], ['실제 성능은 아직 모름'], ['시연용', '미실행']];
  must(LIMITS10.every((it, i) => MARKS10[i].every((n) => it.b.includes(n))), '9번 강조 낱말이 칸 본문에 그대로 있다');
  must(LIMITS10.every((it) => /^[①②③④] /.test(it.h)) && /아이 혼자 결제는 설계 전/.test(LIMITS10[3].b) && /절차 검증 전/.test(LIMITS10[3].b) && /\+\d+~\d+%/.test(LIMITS10[1].fix), '9번: Q&A 가 가리키는 ①~④ 번호 · ④ 설계 전·절차 검증 전 · ② 가스 범위가 칸에 있다');
  const y = G.bodyY, h = 3.88, gap = 0.2, lineH = TS.cardBody * 1.12 * 1.2 / 72; // 칸 2.2~6.08(수정 3차: 윗선을 4·5·8·10번과 같은 2.2 로) — 캡션 띠(6.2~ · 아래 맞춤 두세 줄) 위
  must(Math.abs(LIMITS10.reduce((a, it) => a + it.w, 0) + gap * (LIMITS10.length - 1) - G.w) < 0.05, '9번 칸 너비 합 = 그림 띠 너비');
  // '고칠 방법' 칸 높이는 네 칸 공통(가장 긴 fixLines 기준 — 수정 2차: 점선이 칸마다 다른 높이에 있던 것을 한 수평선 ≈4.57 로). 수정 3차: 글은 위 맞춤 — 민트 머리 넷이 점선 바로 아래 한 높이에서 시작(남는 자리는 칸 바닥)
  const fhAll = 0.12 + Math.max(...LIMITS10.map((it) => it.fixLines)) * lineH;
  let x = G.x;
  LIMITS10.forEach((it, i) => {
    cards3(s, y, h, [{ title: it.h, key: !!it.key, body: hl(it.b, MARKS10[i].map((n) => [n, { color: t.red, bold: true }]), { color: t.body }) }], { x, w: it.w });
    // 고칠 방법 — 칸 아래 점선 위(공통 높이). 본문 칸(cards3)은 칸 끝까지 뻗지만 글은 점선 위에서 끝난다(본문 ≤ 5줄)
    const fh = fhAll, fy = y + h - 0.12 - fh;
    s.addShape('line', { x: x + 0.2, y: fy - 0.08, w: it.w - 0.4, h: 0, line: { color: t.dotted, width: 0.75, dashType: 'sysDot' } });
    text(s, [{ text: '고칠 방법  ', options: { bold: true, color: t.accent } }, { text: it.fix, options: { color: t.body } }], { x: x + 0.2, y: fy, w: it.w - 0.4, h: fh, fontSize: TS.cardBody, valign: 'top', lineSpacingMultiple: 1.12 }); // 위 맞춤 — fhAll 이 가장 긴 칸(fixLines 4) 높이라 칸 밖으로 나가지 않는다
    x += it.w + gap;
  });
  captionLine(s, LIMITS10_CAPTION(ed), { y: 6.2, h: 0.76 });
}
DRAW.limits15 = (s) => drawLimits(s, LIMITS15, 16.5);
DRAW.limits10 = (s, ed) => drawLimits10(s, ed);

// 하루가 이렇게 달라집니다
const EFFECTS = [
  { who: '보호자', icon: 'person', before: '서류 뭉치', after: `${N_CLAIMS}가지 중 ${N_SHOWN}가지만` },
  { who: '계산대', icon: 'counter', before: '카드로 드러남', after: '단말엔 금액과\n승인번호만' },
  { who: '구청 · 감사기관', who10: '구청·감사기관', icon: 'building', before: '장부가 따로면 통보', before10: '장부가 따로면 통보로', after: '구청 결정은\n다음 결제부터\n기록은 몰래 못 고침', after10: '구청 결정은 다음 결제부터\n남긴 기록은 몰래 못 고침' },
  { who: '담당자', icon: 'officer', before: '모든 가게', after: '이유가 붙은 몇 곳부터' },
];
const EFFECTS_CAVEAT = `가게는 지원금 결제인 줄 앎(한 지갑은 계획) · 은행 혼자 되돌리는 구멍은 고칠 예정 · 정상 가게 월 ${REVIEWS_PER_MONTH}곳은 가짜 데이터 기준`;
function effectIcon(g, kind) {
  if (kind === 'person') { g.figure('guardian', { x: 0, y: 0, w: 0.8, h: 0.9 }, 'left', [0.0, 0.0, 0.9, C.blue]); g.figure('child', { x: 0.82, y: 0.32, w: 0.5, h: 0.58 }, 'left', [0.62, 0.32, 0.58, C.muted]); }
  if (kind === 'counter') { g.box(0.0, 0.62, 1.25, 0.12, C.blue); g.box(0.42, 0.18, 0.55, 0.44, C.blue, null, 0.05); g.box(0.5, 0.25, 0.4, 0.17, 'B9C2CB', null, 0.02); }
  if (kind === 'building') g.building(0.05, 0.0, 1.15, 0.85, C.blue, '');
  // '담당자'는 iM뱅크 자리로 특정되지 않아 픽토그램 그대로(iM_브랜딩.md 2절 15분판)
  if (kind === 'officer') { g.person(0.0, 0.0, 0.9, C.blue); for (let c = 0; c < 2; c++) g.shop(0.68 + c * 0.32, 0.45, 0.24, 'B9C2CB'); }
}
DRAW.effects = (s) => {
  header(s, '하루가 이렇게 달라집니다', '같은 하루, 네 자리에서 달라지는 것');
  const w = 2.93, gap = 0.167;
  EFFECTS.forEach((e, i) => {
    const x = 0.55 + i * (w + gap), y = 1.5, h = 4.55;
    card(s, x, y, w, h);
    effectIcon(pad(s, x + 0.3, y + 0.3, 1.25), e.icon);
    text(s, e.who, { x: x + 0.3, y: y + 1.6, w: w - 0.5, h: 0.5, fontSize: 21, bold: true });
    text(s, e.before, { x: x + 0.3, y: y + 2.18, w: w - 0.5, h: 0.4, fontSize: 16, color: C.muted, strike: 'sngStrike' });
    s.addShape('downArrow', { x: x + 0.3, y: y + 2.66, w: 0.3, h: 0.32, fill: { color: C.im }, line: { color: C.im, width: 0 } });
    text(s, e.after, { x: x + 0.3, y: y + 3.08, w: w - 0.45, h: 1.4, fontSize: 18, bold: true, color: C.blue, lineSpacingMultiple: 1.15 });
  });
  card(s, 0.55, 6.2, 12.23, 0.66, { fill: { color: C.paper }, line: { color: C.line, width: 0.75 } });
  text(s, [{ text: '단서  ', options: { bold: true, color: C.accent } }, { text: EFFECTS_CAVEAT, options: { color: C.ink } }], { x: 0.8, y: 6.2, w: 11.8, h: 0.66, fontSize: 14, valign: 'middle' });
};

// 다음 단계와 넓히기
const NEXT_STEPS = [
  { h: '은행 혼자 되돌리는 구멍 막기', b: '구청 승인 + 기관별 열쇠로 장부를 새로 올리기' },
  { h: '실제 결제 데이터로 AI 다시 검증', b: "대구 배달·결제 앱 '대구로'의 결제 데이터로(대구디지털혁신진흥원 빅데이터활용센터)" },
  { h: '같은 가정의 결제가 이어지는 단서 줄이기', short: '이어지는 단서 줄이기', b: '기간마다 새 지갑 번호 · 법률 검토' },
];
const WIDEN = [
  { h: '다른 사업 · 지자체로', b: '증명 종류와 가게 목록만 바꿔서\n다른 구청도 증명을 낼 수 있게 대구시가 목록에 추가' },
  { h: '지역화폐 · 마일리지와 한 지갑', b: '가게에서도 지원금 결제인지 알아보기 어려워짐', tag: '계획' },
];
DRAW.next = (s) => {
  header(s, '다음 단계와 넓히기', '구멍을 막고, 실제 데이터로 다시 재고, 넓힙니다');
  text(s, '다음 단계 3', { x: 0.55, y: 1.45, w: 6, h: 0.42, fontSize: 18, bold: true, color: C.blue });
  NEXT_STEPS.forEach((it, i) => {
    const y = 1.95 + i * 1.32;
    card(s, 0.55, y, 7.3, 1.2);
    circleGlyph(s, 0.78, y + 0.22, 0.48, String(i + 1), C.im, C.white, 15);
    text(s, it.h, { x: 1.45, y: y + 0.1, w: 6.25, h: 0.44, fontSize: 18, bold: true });
    text(s, it.b, { x: 1.45, y: y + 0.54, w: 6.25, h: 0.62, fontSize: 15, color: C.ink, lineSpacingMultiple: 1.05 });
  });
  card(s, 0.55, 5.95, 7.3, 0.9, { fill: { color: C.paper }, line: { color: C.line, width: 0.75 } });
  text(s, [
    { text: '대구체인(대구시 블록체인)  ', options: { bold: true, color: C.ink } },
    { text: '접속 정보를 받으면 같은 코드로 옮길 준비 — 실제로 되는지는 확인 전', options: { color: C.ink } },
  ], { x: 0.8, y: 5.95, w: 6.9, h: 0.9, fontSize: 15, valign: 'middle', lineSpacingMultiple: 1.15 });
  text(s, '넓히기 2', { x: 8.1, y: 1.45, w: 4.6, h: 0.42, fontSize: 18, bold: true, color: C.ok });
  WIDEN.forEach((it, i) => {
    const y = 1.95 + i * 2.5, h = 2.4;
    card(s, 8.1, y, 4.68, h, { fill: { color: C.okSoft }, line: { color: C.okSoft, width: 0 } });
    text(s, it.h, { x: 8.35, y: y + 0.18, w: 4.2, h: 0.48, fontSize: 18, bold: true, color: C.ok });
    text(s, it.b, { x: 8.35, y: y + 0.75, w: 4.2, h: 1.1, fontSize: 16, color: C.ink, lineSpacingMultiple: 1.2 });
    if (i === 0) text(s, `사업 하나 더 얹는 체인 비용 ${BD.setup_one_program}(개발·연동 제외) → 다음 장`, { x: 8.35, y: y + h - 0.72, w: 4.2, h: 0.55, fontSize: 13, color: C.muted, lineSpacingMultiple: 1.1, valign: 'bottom' });
    if (it.tag) chip(s, 8.35, y + h - 0.6, 0.9, 0.4, it.tag, C.white, C.ok, { fontSize: 15 });
  });
};

// 수익화와 사업화 — 수치는 docs/business/사업화_수치.json. 숫자마다 「출처」(URL 있는 공개 수치) 또는 「가정」(출처 수치에 가정을 얹어 계산한 시나리오) 표시
const BIZ_TAG = { 출처: [C.gray, C.muted], 가정: [C.soft, C.accent] };
function bizTag(s, x, y, tag) { chip(s, x, y, 0.5, 0.24, tag, BIZ_TAG[tag][0], BIZ_TAG[tag][1], { fontSize: 9.5 }); }
// 세 칸의 내용 — big(굵은 한 줄) · small(근거 한 줄) · tag
const BIZ_COLS = () => [
  { h: '누가 내나', sub: '정성 — 누가 왜 사고, 누가 받나', color: C.ink, rows: [
    { big: '지원금 본체 — 지방비 그대로', small: '국비 0원 · 정부 합동 조사 2026-06', tag: '출처' },
    { big: '구축비 + 연 운영료 — 지자체', small: `운영대행 참조 ${FEE_RANGE_PCT}(출처) · 기본값 ${FEE_PCT}`, tag: '가정' },
    { big: '운영료 받는 곳 — 은행 컨소시엄(가설)', small: '저희는 기술 공급 — 참여·배분 합의 전', tag: '가정' },
    { big: '수수료·집행·정산 — 지역 은행', small: 'iM뱅크 역할 — 합의 전 사업 가설', tag: '가정' },
    { big: '시민 0원 · 가게 0원(목표)', small: '가맹점 0원은 원화 정산 설계 전 목표', tag: '가정' },
  ] },
  { h: '얼마 드나', sub: '단위 경제성 — 블록체인 기록 비용', color: C.blue, rows: [
    { big: `결제 1건 ${BD.pay_krw} · 지급 ${BD.grant_krw}`, small: `가스 실측 × ${PRICE_DATE} 단가 · POL ${POL_KRW}원`, tag: '가정' },
    { big: `지원금 10만 원당 ${BD.per_100k}`, small: `서구 2026 급식예산 ${BD.seogu_budget}(출처) 기준`, tag: '가정' },
    { big: `서구 1년 집행 시 ${BD.seogu_year_chain}`, small: `예산의 ${BD.seogu_chain_pct} · 가스 변동 ${BD.seogu_chain_range}`, tag: '가정' },
    { big: `사업 하나 더 얹기 — 체인 ${BD.setup_one_program}`, small: '배포+발급기관+가맹점 등록 · 개발·연동 제외', tag: '가정' },
  ] },
  { h: '얼마 되나', sub: '운영료 총수입(인건비 전)과 시장', color: C.ok, rows: [
    { big: `서구 급식만 — ${BD.seogu_fee_0_1}`, small: `${FEE_PCT}(부산 동백전 2022, 출처) — 사업 아님`, tag: '가정' },
    { big: `대구로페이 한 지갑 — ${BD.drp_fee_0_1}`, small: `2026 발행 계획 ${BD.drp_base}(출처) × ${FEE_PCT}`, tag: '가정' },
    { big: `전국 급식카드 — 연 ${BD.tam_meal}`, small: `충전액 ${eok(bizv('D-F06-CHARGE'))}(’24, 출처) × ${FEE_PCT.replace('%', '')}~${FEE_HI_PCT}`, tag: '가정' },
    { big: `전국 지역화폐 — 연 ${BD.tam_local_0_1}`, small: `2024 발행 ${jo(bizv('C-F12'))} 원(출처) × ${FEE_PCT}`, tag: '가정' },
  ] },
];
// 지역화폐 카드형 86원(인건비 포함 총 운영비)은 체인 변동비와 직접 비교가 안 되므로 본편에서 내리고 B20 비교표에만 둔다
DRAW.biz15 = (s, ed) => {
  header(s, '수익화와 사업화', '사업성 — 누가 내고, 얼마가 들어오나', '급식 하나로는 사업이 아니고, 한 지갑에 더 얹을 때 사업이 됩니다');
  const w = (12.23 - 2 * 0.15) / 3, y0 = 1.72, h = 4.28; // 본편 기준 글자 크기: 숫자 줄 14pt · 근거 줄 12pt (다섯 줄까지 0.66in 간격)
  BIZ_COLS().forEach((col, i) => {
    const x = 0.55 + i * (w + 0.15);
    card(s, x, y0, w, h);
    text(s, col.h, { x: x + 0.2, y: y0 + 0.12, w: w - 0.4, h: 0.4, fontSize: 18, bold: true, color: col.color, valign: 'middle' });
    text(s, col.sub, { x: x + 0.2, y: y0 + 0.5, w: w - 0.4, h: 0.3, fontSize: 12, color: C.muted });
    rect(s, x + 0.2, y0 + 0.84, w - 0.4, 0.015, C.line);
    col.rows.forEach((r, j) => {
      const ry = y0 + 0.92 + j * 0.66;
      text(s, r.big, { x: x + 0.2, y: ry, w: w - 0.74, h: 0.34, fontSize: 14, bold: true, color: C.ink, valign: 'middle' });
      bizTag(s, x + w - 0.7, ry + 0.05, r.tag);
      text(s, r.small, { x: x + 0.2, y: ry + 0.34, w: w - 0.35, h: 0.28, fontSize: 12, color: C.muted, valign: 'middle' });
    });
  });
  card(s, 0.55, 6.08, 12.23, 0.84, { fill: { color: C.paper }, line: { color: C.line, width: 0.75 } });
  text(s, [
    { text: '아직  ', options: { bold: true, color: C.accent } },
    { text: BIZ_CAVEAT, options: { color: C.ink, breakLine: true } },
    { text: '가정  ', options: { bold: true, color: C.accent } },
    { text: BIZ_ASSUMED(ed), options: { color: C.ink } },
  ], { x: 0.75, y: 6.08, w: 11.85, h: 0.84, fontSize: 12, valign: 'middle', lineSpacingMultiple: 1.12 });
};

// 10분판 반 장 — 사업화 네 칸(위 세 칸의 요약 + 아직)
const BIZ_MINI = () => [
  { h: '누가 내나', color: C.ink, b: ['지원금 본체 지방비', '운영료 지자체→은행(가설)', '저희는 기술 공급(합의 전)', '시민 0원 · 가게 0원(목표)'] },
  { h: '얼마 드나', color: C.blue, b: [`결제 1건 ${BD.pay_krw_spoken}`, `지원금 10만 원당 ${BD.per_100k}`, `서구 1년 ${BD.seogu_year_chain}`] },
  { h: '얼마 되나(인건비 전)', color: C.ok, b: [`급식만 ${BD.seogu_fee_0_1}(사업 아님)`, `대구로페이 한 지갑 ${BD.drp_fee_0_1}`, `전국 지역화폐 ${FEE_PCT} ${BD.tam_local_0_1}`] },
  { h: '아직', color: C.accent, b: ['인건비·정산 미산정', '은행·대구시와 합의 전', '선불·가상자산·개인정보', '규제는 법률 검토 전'] },
];
// 돈은 이렇게 돌고, 이렇게 넓힙니다 — 10분판 10번 (C1 · C2). 수치는 사업화_수치.json · business_extra.json
// 리디자인(2026-10): 어두운 장 — 2줄 머리말 + '누가 내나' 세 칸 + KPI 셋(대본이 읽는 연 368만 · 연 3억 · 83%) + 넓히는 길 쉐브론 셋 + 단서 덩어리.
// '얼마 드나'(결제 1건 · 10만 원당 · 서구 1년 · 가스 변동)와 '얻는 것' 줄, 광역시 1곳 등록비는 노트(NOTE_EXTRA.biz10)와 B20·B21 로 — 화면은 B20·B21 을 가리킨다
const BIZ10_WHO = () => [
  ['지자체', '지원금 본체 지방비 · 구축비 + 연 운영료'],
  ['은행 컨소시엄(가설)', '운영료 받는 곳 · 집행·정산 · 체인 수수료 · 가맹점·보호자 접점'],
  ['저희 · 시민 · 가게', '기술 공급(합의 전) · 시민 0원 · 가게 0원(목표)'],
];
DRAW.biz10 = (s, ed) => {
  const t = darkSlide(s);
  headline2(s, '급식 하나로는 사업이 아니고,', '한 지갑에 얹을 때 사업이 됩니다', { kicker: '사업화 · 넓히는 길', keyword: '한 지갑' });
  must(/^\d+만~\d+만 원$/.test(BD.seogu_chain_range), '10번 서구 1년 가스 범위 표기');
  // 누가 내나 — 왼쪽 한 판(세 줄: 민트 이름 + 본문) · 오른쪽 KPI 셋 이 한 띠
  const wy = 2.2, cy = wy + 0.32, ch = 1.78, lw = 5.55;
  text(s, '< 누가 내나 >', { x: G.x, y: wy, w: lw, h: 0.3, fontSize: 14, color: t.body, valign: 'middle' });
  s.addShape('roundRect', { x: G.x, y: cy, w: lw, h: ch, fill: { color: t.surface }, line: { color: t.line, width: 0.75 }, rectRadius: 0.12 });
  text(s, BIZ10_WHO().flatMap(([who, body], i, a) => [
    { text: `${who}  `, options: { bold: true, color: t.hi } }, // 흰 굵게 — 이 장의 민트는 키 타일 83% 와 613원 둘(강조 하나 규칙)
    { text: body, options: { color: t.body, breakLine: i < a.length - 1, paraSpaceAfter: 2 } },
  ]), { x: G.x + 0.2, y: cy + 0.06, w: lw - 0.4, h: ch - 0.12, fontSize: TS.cardBody, valign: 'middle', lineSpacingMultiple: 1.06 });
  // KPI 셋 — 대본: '급식만으론 연 368만 원이라 사업이 아니고, 대구로페이 한 지갑도 연 3억 원이라 3인 인건비만으로 그 83%'
  const kx = G.x + lw + 0.4, kw0 = G.right - kx, kw = (kw0 - 2 * 0.18) / 3;
  text(s, `< 얼마 되나 — 연 운영료 ${FEE_PCT} · 인건비 전 >`, { x: kx, y: wy, w: kw0, h: 0.3, fontSize: 14, color: t.body, valign: 'middle' });
  kpiTile(s, kx, cy, kw, ch, BD.seogu_fee_0_1.replace('연 ', ''), '급식만 — 사업 아님', { fs: 26, labelH: 0.58, color: t.hi }); // 흰 — 민트는 키 타일(83%)만
  kpiTile(s, kx + kw + 0.18, cy, kw, ch, BD.drp_fee_0_1.replace('연 ', ''), '대구로페이 한 지갑', { fs: 26, labelH: 0.58, color: t.hi });
  kpiTile(s, kx + 2 * (kw + 0.18), cy, kw, ch, BE_PCT, `${BX_L.assumption.team}인 인건비 ÷\n한 지갑 운영료`, { fs: 26, labelH: 0.58, sub: `${BX_L.display.replace('연 약 ', '연 ')}(가정) → 복제가 전제`, key: true }); // 팀 인원은 business_extra.json(수정 3차 — must 가 3 을 확인)
  must(BD.seogu_fee_0_1.startsWith('연 ') && BD.drp_fee_0_1.startsWith('연 '), "10번 KPI: 운영료 표기는 '연 …'");
  // 넓히는 길 — 연도는 docs/business/사업화_계획.md 5.3 단계표(2 = 2028)와 6절(2027 공모 → 2028)에 맞춘다. 글은 쉐브론 안 14자 한 줄씩
  const py = 4.74, ph = 0.92; // 수정 2차: 4.66 → 4.74 — '< 넓히는 길 >' 라벨(py − 0.34 = 4.40)이 위 판·타일 아래 끝(4.30)과 0.10in 떨어진다 · 613원 줄은 5.69~6.11(캡션 띠 6.38 위)
  text(s, '< 넓히는 길 >', { x: G.x, y: py - 0.34, w: G.w, h: 0.3, fontSize: 14, color: t.body, align: 'center', valign: 'middle' });
  stepChevrons(s, G.x, py, G.w, ph, [
    { head: '① 2027 서구 시범', body: '아동급식 1개\n발급기관 서구청' },
    { head: '② 2028 대구 전역', body: '대구로페이 한 지갑', key: true },
    { head: '③ 2029~ 타 광역시 복제', body: '증명·가게 목록만 바꿈' },
  ], { headFs: 16 });
  // '천 원이 안 됩니다'(대본)가 가리키는 값 — 민트 큰 글자 한 줄 + 손익 전제(수수료 없는 대구체인 이식 — C1 · Q&A 카드가 '10번'을 가리킴).
  // 수정 2차(2026-10): 1차에서 광역시 1곳 등록비와 함께 빠졌던 '대구체인 이식이 전제' 를 되살림(등록비 9.5만 원만 노트·B21) · ② 공모·협약은 아래 단서 줄
  const chainRuns = [
    { text: '사업 1개 추가 체인비 약 ', options: { color: t.body } },
    { text: BD.setup_one_program, options: { color: t.accent, bold: true, fontSize: 24 } },
    { text: ' · 수수료 없는 대구체인 이식이 전제', options: { color: t.body } },
  ];
  must(/대구체인 이식이 전제/.test(chainRuns.map((r) => r.text).join('')), '10번: 대구체인 이식 전제가 화면에 있다');
  text(s, chainRuns, { x: G.x, y: py + ph + 0.03, w: G.w, h: 0.42, fontSize: TS.label, align: 'center', valign: 'middle' });
  // 단서 덩어리(두세 줄 · 자리는 G.captionY) — 수익 구조 한 줄(가설 · 합의 전)과 이 장의 정직 표기 모두 여기(docs/business/사업화_계획.md 의 띠 규칙). 세부 수치·식·출처는 노트와 B20·B21·B22
  // 수정 1차(2026-10): 광역시 1곳 등록비(화면에 없는 수치의 단서)는 노트(NOTE_EXTRA.biz10)와 B21 로 · '아직 서버·규제·법률 검토 전'(예전 '아직' 칸의 표기)을 되살림 · 대구로페이 2026 은 '발행 계획'(C-F24-2026 의 이름대로)
  captionLine(s, [
    `수익 구조${BX_REV.replace(/^\(가설\) /, '(가설): ')} · ② 는 2027~ 공모 · 협약 3년`,
    `단서  출처 수치에 가정을 얹은 시나리오(운영료 ${FEE_PCT}는 부산 2022 조건 · 대구로페이는 2026 발행 계획 ${DRP_BASE_CHEON} 원 기준) · 모두 합의 전 · 아직 서버·규제·법률 검토 전 · 현행보다 싸다고 하지 않음 · ${BIZ_NOT_COUNTED} · 식·출처 B20·B21(${ed.N + 20}·${ed.N + 21}번)${DEMO_SERVER ? ' · 시연 서버 비용 B20' : ''} · 규제 B22`,
  ], { marks: [['(가설)', { color: t.red, bold: true }], ['단서', { color: t.red, bold: true }]] });
  must(/발행 계획/.test(biz('C-F24-2026').label), "10번 단서: 대구로페이 2026 은 '발행 계획'(사업화_수치.json C-F24-2026)");
};

// 사람마다 자기 화면 — 10분판 7번 (B2 완결성). 캡처는 합본 브랜치의 /app · /pos · /admin(docs/screens/apps) = 공개 시연 서버와 같은 코드.
// 캡션은 캡처에 실제로 보이는 것만 14pt 한 줄. QR 은 이 장에 두지 않는다(1.15in 로는 프로젝터에서 안 읽히고, 발표 중간에 폰을 꺼내게 함)
// — 마무리 장 하나에 크게 두고, 여기는 가게 단말 아래 카드로 가리킨다(주소가 없으면 '직접 시연은 질의응답 때 — 발표 노트북에서').
// 예외 절차는 README '질의응답용 2차 동선'(분실 재발급 · 소명 접수·정지 해제 · 정산 보류 · 감사 예외 X1~X5)에서
must(MONTHLY % 10000 === 0 && PER_PAY % 1000 === 0, '7번 금액 줄은 만 원 · 천 원 단위');
// 결제는 시민의 EIP-712 서명(contracts/PurposeVoucher.sol payWithSig)이고 가스는 은행(operator)이 대납한다(B4 '시민: 결제 의사에 서명만, 수수료 없음')
// — 부제에 붙이면 15pt 한 줄이 캐릭터(오른쪽 위)에 닿아 두 줄이 되므로 아래 카드 '역할마다' 줄에 둔다. 부제(로컬 장부 · 합성 데이터 · 본인확인 모의)는 정지 캡처판·클립판 공용
must(/function payWithSig\(/.test(read('contracts/PurposeVoucher.sol')) && /EIP712Domain\(/.test(read('contracts/PurposeVoucher.sol')), '7번 역할 줄: 결제는 EIP-712 서명(payWithSig)');
const SCREENS10_SUB = `구현 완료 · 공개 시연 서버${DEMO_URL ? '' : ' 배포 준비'}(로컬 장부 · 합성 데이터 · 본인확인 모의) · 시연 영상은 그 전 통합 화면`;
const SCREENS10_SIGN = '시민은 EIP-712 서명만(가스는 은행)';
function drawScreens10Static(s, ed) {
  header(s, '사람마다 자기 화면', '시민 앱 · 기관 콘솔(역할 4) · 가게 단말', SCREENS10_SUB);
  // 본편에서 iM뱅크가 실제 역할(시연의 집행기관)로 나오는 자리 — 똑디. 머리핀(오른쪽) 위에는 아무것도 겹치지 않는다
  if (imPlace(s, 'bank', { x: 11.72, y: 0.34, w: 1.06, h: 1.24 }, 'right')) text(s, 'iM뱅크 집행 담당\n(시연 역할)', { x: 9.6, y: 0.74, w: 2.05, h: 0.56, fontSize: 14, color: C.muted, align: 'right', lineSpacingMultiple: 1.0 });
  const top = 1.75, ty = top + 0.36;
  const cap = (r, t, o) => text(s, t, Object.assign({ x: r.x - 0.12, y: r.y + r.h + 0.04, w: r.w + 0.24, h: 0.3, fontSize: 14, color: C.ink, align: 'center', valign: 'middle' }, o || {}));
  // 시민 앱 (보호자 폰)
  text(s, '시민 앱 — 보호자 폰', { x: 0.55, y: top, w: 3.3, h: 0.32, fontSize: 14, bold: true, color: C.blue });
  const r1 = cropImg(s, 'apps/app-home.png', 390, 844, { x: 0, y: 0, w: 390, h: 700 }, { x: 0.55, y: ty, w: 1.58, h: 2.85 }, { top: true });
  cap(r1, '지원금·1회 한도');
  const r2 = cropImg(s, 'apps/app-apply-consent.png', 390, 844, { x: 0, y: 100, w: 390, h: 700 }, { x: 2.27, y: ty, w: 1.58, h: 2.85 }, { top: true });
  cap(r2, `정보 ${N_SHOWN}가지 동의`);
  text(s, `월 ${MONTHLY / 10000}만 원 · 1회 ${PER_PAY / 1000}천 원(시연 설정)`, { x: 0.55, y: r1.y + r1.h + 0.38, w: 3.3, h: 0.3, fontSize: 14, color: C.muted, align: 'center', valign: 'middle' });
  // 가게 단말 — 결제 대기(번호와 금액). 승인 화면은 4번 ②와 같아 두지 않는다
  text(s, '가게 단말', { x: 4.0, y: top, w: 3.5, h: 0.32, fontSize: 14, bold: true, color: C.blue });
  const r3 = cropImg(s, 'apps/pos-waiting.png', 1024, 768, { x: 172, y: 78, w: 680, h: 470 }, { x: 4.0, y: ty, w: 3.5, h: 1.85 }, { top: true });
  cap(r3, '결제 번호와 금액만 — 손님 정보 없음', { x: 4.0, w: 3.5 });
  // 직접 써 보기 — 주소가 있으면 마지막 장의 QR 을 가리키고(발급 승인은 1인 팀이라 질의응답 직후), 없으면 질의응답 때 노트북으로 보여 준다(마무리 대본과 같은 말)
  const ly = r3.y + r3.h + 0.46, lh = 1.36;
  card(s, 4.0, ly, 3.5, lh, { fill: { color: C.blueSoft }, line: { color: C.blueSoft, width: 0 } });
  text(s, DEMO_URL ? '직접 써 보기 → 마지막 장 QR' : '직접 시연은 질의응답 때', { x: 4.15, y: ly + 0.1, w: 3.2, h: 0.32, fontSize: 14, bold: true, color: C.blue, valign: 'middle' });
  text(s, DEMO_URL ? '폰으로 시민 앱에서 신청 · 발급 승인과 단말 결제는 질의응답 직후 발표자 노트북에서' : '발표 노트북에서 시민 앱·기관 콘솔·가게 단말을 같은 코드로 직접 보여 드림',
    { x: 4.15, y: ly + 0.46, w: 3.2, h: lh - 0.54, fontSize: 14, color: C.ink, valign: 'top', lineSpacingMultiple: 1.02 });
  // 기관 콘솔
  text(s, '기관 콘솔 — 서구청 · iM뱅크 · 대구시 · 감사', { x: 7.65, y: top, w: 5.13, h: 0.32, fontSize: 14, bold: true, color: C.blue });
  const r5 = cropImg(s, 'apps/admin-operator.png', 1440, 900, { x: 0, y: 0, w: 1440, h: 460 }, { x: 7.65, y: ty, w: 5.13, h: 1.66 }, { top: true });
  cap(r5, 'iM뱅크 — 정지 권고 · 소명 접수 · 정산 대기');
  const r6 = cropImg(s, 'apps/admin-auditor.png', 1440, 900, { x: 0, y: 0, w: 1440, h: 420 }, { x: 7.65, y: 4.22, w: 5.13, h: 1.5 }, { top: true });
  cap(r6, '감사(읽기 전용) — 체인과 기관 기록 대조 X1~X5');
  // 역할 · 예외 절차 ('아직' 줄은 '아직 부족한 점' ②·④와 같은 내용이라 두지 않는다)
  card(s, 0.55, 6.3, 12.23, 0.7, { fill: { color: C.paper }, line: { color: C.line, width: 0.75 } });
  text(s, [
    { text: '역할마다 로그인과 권한이 다름  ', options: { bold: true, color: C.blue } },
    { text: `구청 발급 · 은행 집행 · 대구시 사업 · 감사(읽기 전용, 조치 못 함) · ${SCREENS10_SIGN}`, options: { color: C.ink, breakLine: true } },
    { text: '예외 절차  ', options: { bold: true, color: C.blue } },
    { text: '분실 재발급 · 소명 → 정지 해제 · 정산 보류 · 감사가 사후 대조 (절차는 기관과 검증 전)', options: { color: C.ink } },
  ], { x: 0.75, y: 6.3, w: 11.85, h: 0.7, fontSize: 14, valign: 'middle', lineSpacingMultiple: 1.0 });
}
// 7번 — 지금 제품이 움직이는 클립(docs/presentation/media/live_clip.mp4, 25.7초 · 무음)이 정지 캡처(시민 앱 두 장 · 가게 단말)를 대신한다.
// 기관 콘솔 캡처 두 장(iM뱅크 '소명 접수' 칸 · 감사 대조)은 남긴다 — 핵심(C7)·Q 답이 이 칸을 가리킨다. PDF_VARIANT 는 클립 대신 포스터(1장면 1.57초)
// 클립은 눌러야 재생된다(PowerPoint) — 말은 28초 그대로, 클립과 함께 시작
// 리디자인(2026-10) — 어두운 장: 2줄 머리말(대본 첫 문장 '방금 영상은 옛 통합 화면 … 지금 코드') · 왼쪽 큰 클립 판(폰·콘솔 목업 16:9 그대로) ·
// 오른쪽 기관 콘솔 캡처 둘('콘솔 목업' 그림판 — 핵심 C7·Q 답이 iM뱅크 칸을 가리킨다) + 직접 써 보기 칩. 클립·포스터 경로와 addMedia 호출은 그대로(규칙 6).
// 예전 아래 카드 세 줄(한 바퀴 전부 · 역할마다 · 예외 절차)과 SCREENS10_SUB 는 캡션 띠 네 줄(12.5pt)로 — 화면에서 빠진 것은 없다
function drawScreens10Clip(s, ed) {
  const t = darkSlide(s);
  // 똑디(iM뱅크 집행 담당 · 시연 역할) — 오른쪽 위. 어두운 바탕이라 밝은 받침판 위(imGreet 와 같은 규칙 · 캐릭터 자체는 그대로 · 말풍선 없음)
  const pl = { x: 11.42, y: 0.34, w: 1.16, h: 1.34 };
  if (imAsset('bank')) {
    s.addShape('roundRect', { x: pl.x, y: pl.y, w: pl.w, h: pl.h, fill: { color: C.mintSoft }, line: { color: C.mintSoft, width: 0 }, rectRadius: 0.12 });
    imPlace(s, 'bank', { x: pl.x + 0.08, y: pl.y + 0.08, w: pl.w - 0.16, h: pl.h - 0.16 }, 'center');
    text(s, 'iM뱅크 집행 담당 · 시연 역할', { x: 9.4, y: 1.7, w: 3.18, h: 0.26, fontSize: TS.caption, color: t.dim, align: 'right', valign: 'middle' });
  }
  headline2(s, '방금 영상은 옛 통합 화면이고, 이건 지금 코드입니다', `실제로 누른 화면 ${CLIP_LEN}`,
    { kicker: '사람마다 자기 화면 — 시민 앱 · 기관 콘솔(역할 4) · 가게 단말', keyword: '실제로 누른' });
  // 왼쪽 — 클립 판(16:9, 그림 띠 높이 가득). 판 → 클립 순서로 그려 클릭이 클립에 가게 한다(테두리 도형을 클립 위에 얹지 않음)
  const by = 2.2, bb = 5.97, capH = 0.34, pad = 0.08;
  const ph = bb - by, ch = ph - 2 * pad - capH, cw = ch * 16 / 9, pw = cw + 2 * pad, px = G.x;
  s.addShape('roundRect', { x: px, y: by, w: pw, h: ph, fill: { color: t.surface }, line: { color: t.line, width: 0.75 }, rectRadius: 0.1 });
  const cx = px + pad, cy = by + pad;
  if (PDF_VARIANT) {
    s.addImage({ path: CLIP_POSTER, x: cx, y: cy, w: cw, h: ch });
    chip(s, cx + 0.12, cy + ch - 0.8, 4.9, 0.38, `실제 화면 녹화 ${CLIP_LEN} — 발표 파일(PPTX)에서 재생`, C.ink, C.white, { fontSize: 14, bold: false }); // 포스터 아래 띠(로컬 장부 · 합성 데이터 · 본인확인 모의)를 가리지 않게 그 위로
    clipStatus = `pdf-variant (poster: ${path.relative(ROOT, CLIP_POSTER)})`;
  } else {
    s.addMedia({ type: 'video', path: CLIP_MP4, cover: 'image/png;base64,' + fs.readFileSync(CLIP_POSTER).toString('base64'), x: cx, y: cy, w: cw, h: ch });
    clipStatus = `video: ${path.relative(ROOT, CLIP_MP4)} (${CLIP_LEN}, sha256 ${CLIP.video.sha256.slice(0, 12)}…)`;
  }
  // 클립 판의 얇은 캡션 줄(13pt 흐린 글자) — 데모 주민 이름은 녹화 스크립트에서 읽음(실존 인물 아님 — 노트)
  text(s, `로컬 장부 · 합성 데이터 · 본인확인 모의 · 데모 주민 ${CLIP_RESIDENT}`, { x: px + 0.1, y: by + ph - capH - 0.02, w: pw - 0.2, h: capH, fontSize: TS.chip, color: t.dim, align: 'center', valign: 'middle' });
  // 오른쪽 — 기관 콘솔 '목업' 그림판 둘(캡션이 말하는 칸만 잘라 크게) + 직접 써 보기 칩
  const rx = px + pw + 0.33, rw = G.right - rx;
  text(s, '< 기관 콘솔 — 서구청 · iM뱅크 · 대구시 · 감사 >', { x: rx, y: by, w: rw, h: 0.3, fontSize: 14, color: t.body, align: 'center', valign: 'middle' });
  // iM뱅크 — 수정 1차(2026-10): 네 칸을 다 넣으면 칸 이름이 약 4pt 라 읽히지 않아, 핵심 C7·Q 답이 가리키는 '소명 접수 대기' 칸과 '정지 권고 미결정' 칸 둘만(x 236~836) 1.3in 판에(≈115px/in — 칸 이름 ≈10pt · 숫자 ≈20pt).
  // 캡션은 보이는 칸만('정산 대기' 칸은 화면 밖 — 정산은 B18·B4). 칸 이름 줄(y≈352) 바로 아래에서 자른다
  imagePanel(s, 'apps/admin-operator.png', 1440, 900, { x: 236, y: 268, w: 600, h: 92 }, { x: rx, y: by + 0.36, w: rw, h: 1.3 }, { caption: 'iM뱅크 — 정지 권고 미결정 · 소명 접수 대기' });
  // 감사 — '감사 · 읽기 전용' 표시와 '체인 기록과 기관 기록이 맞지 않는 지급·재연결을 찾습니다' 부제(왼쪽 241 = 머리 띠 '콘솔' 글자 바로 뒤). 판 1.45in → ≈154px/in(예전 104)
  // 수정 3차: 아래를 150 까지(부제 글자가 134 에서 끝나 테두리에 닿아 보였다 — 134~155 는 빈 바탕, 다음 카드는 156 부터)
  imagePanel(s, 'apps/admin-auditor.png', 1440, 900, { x: 241, y: 4, w: 544, h: 146 }, { x: rx, y: by + 1.78, w: rw, h: 1.45 }, { caption: '감사(읽기 전용) — 체인과 기관 기록 대조' });
  // 직접 써 보기 — 주소가 있으면 마지막 장의 QR 을 가리키고(발급 승인은 1인 팀이라 질의응답 직후 발표자 노트북 — 캡션 첫 줄), 없으면 질의응답 때 노트북으로(마무리 대본과 같은 말)
  chipDark(s, rx, bb - 0.42, rw, 0.42, DEMO_URL ? '직접 써 보기 → 마지막 장 QR · 승인·결제는 질의응답 직후' : '직접 시연은 질의응답 때 — 발표 노트북에서 세 화면', { tone: 'mint' });
  // 캡션 띠 네 줄(12.5pt) — 구현 완료·공개 서버 줄 · 역할 줄 · 예외 절차 줄 · 한 바퀴 줄(실제 브라우저 시험 1개 = tests/e2e/test_full_flow.py 1~17단계).
  // 역할 줄은 대본("역할마다 권한이 다릅니다")이, 한 바퀴 줄은 Q&A("실제 브라우저 자동 시험이 끝까지 누릅니다" → §screens)가 가리켜 화면에 남긴다.
  // 첫 줄의 괄호(로컬 장부 · 합성 데이터 · 본인확인 모의)는 클립 판 캡션 줄에 있어 되풀이하지 않고, 대신 '승인·결제는 … 발표자 노트북에서'(예전 카드 문장 · Q41)를 둔다
  const lead = (w) => [w, { color: t.body, bold: true }];
  captionLine(s, [
    `구현 완료 · 공개 시연 서버${DEMO_URL ? '' : '(배포 준비)'}는 같은 코드 · 시연 영상은 그 전 통합 화면 · 금액은 시연 설정${DEMO_URL ? ' · 승인·결제는 질의응답 직후 발표자 노트북에서' : ''}`,
    `역할마다 로그인과 권한이 다름 — 구청 발급·폐기 · 은행 집행 · 대구시 사업 · 감사(읽기 전용, 조치 못 함) · ${SCREENS10_SIGN}`,
    '예외 절차 — 분실 재발급 · 소명 → 정지 해제 · 정산 보류 · 감사가 사후 대조(절차는 기관과 검증 전)',
    `한 바퀴 전부 — 신청 → 발급 → 동의 → 지급 → 결제 → 폐기 → 거절 → 분석 → 정지 → 정산 → 종료·소각 → 감사 대조(실제 브라우저 자동 시험 ${N_FULL_FLOW}개)`,
  ], { y: 6.2, h: 0.76, marks: [lead('구현 완료'), lead('역할마다 로그인과 권한이 다름'), lead('예외 절차'), lead('한 바퀴 전부')] });
}
let clipStatus = 'none (docs/presentation/media/live_clip.json 없음 — 정지 캡처판)';
DRAW.screens10 = (s, ed) => (CLIP ? drawScreens10Clip(s, ed) : drawScreens10Static(s, ed));

function drawClosing(s) {
  s.background = { color: C.ink };
  seal(s, 0.9, 0.9, 0.9, true); // 어두운 장 — 흰 칸 위 accent 인장
  imGreet(s); // 세 캐릭터 〈인사〉 — 공식 묶음 그림 그대로, 말풍선 없음 · 표지와 같은 자리
  text(s, '저희가 만들고 싶은 하루', { x: 0.9, y: 1.95, w: 8.4, h: 0.4, fontSize: 18, color: C.onDark });
  text(s, '아이가 끼니를 거르지 않으면서,\n그 사실이 계산대에서 드러나지 않는 하루.', { x: 0.9, y: 2.4, w: 8.55, h: 1.75, fontSize: 34, bold: true, color: C.white, lineSpacingMultiple: 1.25 });
  text(s, '급식 하나가 아니라 대구의 지원금을 한 지갑에 담을 때,\n이 하루는 사업이 됩니다.', { x: 0.9, y: 4.25, w: 8.4, h: 0.88, fontSize: 19, color: 'DDE3E8', lineSpacingMultiple: 1.1 });
  text(s, '덜 보여주고, 더 받는다.', { x: 0.9, y: 5.2, w: 8.4, h: 0.6, fontSize: 24, color: 'F0C9C2' }); // 기울임 없음(맑은 고딕은 기울임 글꼴이 없어 PowerPoint 가 억지로 눕힌다)
  rect(s, 0.9, 6.15, 0.06, 0.68, 'F0C9C2'); // accent 는 ink 위 2.62:1
  text(s, [{ text: '저장소  ', options: { fontFace: KO } }, { text: REPO, options: { fontFace: MONO } }], { x: 1.15, y: 6.12, w: 8.2, h: 0.34, fontSize: 14, color: C.onDark });
  text(s, '(비공개 — 요청 시 접근 권한 제공)  ·  팀 김수민 · 공모주제 ⑤ 블록체인 기반 신뢰 인프라', { x: 1.15, y: 6.48, w: 8.2, h: 0.34, fontSize: 14, color: C.onDark });
  // 질의응답 5분 동안 떠 있는 화면 — 세 캐릭터 받침판(위, 2.87in 까지)과 겹치지 않게 오른쪽 아래 흰 카드(아래 끝 고정, 높이는 내용대로)
  // 아래 끝: QR 카드 6.98in(QR 2.3in 를 받침판과 겹치지 않게 넣으려고 바닥글 7.08 바로 위까지) · 주소 없는 카드는 예전 6.92in
  const cx = 9.55, cw = 3.23, cb = DEMO_URL ? 6.98 : 6.92;
  if (DEMO_URL) {
    // 주소가 있으면 QR(→ /app)을 크게 — 1인 팀이라 발급 승인은 질의응답 직후(대본의 마무리 문장과 같은 말)
    // 아래 글 세 줄(승인 시점 · 고를 데모 주민 · 표기) — QR 2.3in(카드 아래 끝을 6.98 로 내려 받침판 위 여유 0.08in 를 지킨다 · 2~3m 에서 찍히는지 리허설 체크리스트)
    const qd = 2.3, al = addrLines(cw - 0.12, 14), ah = al.length * ADDR_LINE_H(14) + 0.04, nl = 0.74;
    const ch = 0.1 + 0.32 + 0.06 + qd + 0.06 + ah + 0.04 + nl + 0.1, cy = cb - ch;
    must(cy >= IM_GREET_PLATE.y + IM_GREET_PLATE.h + 0.08, '마무리 QR 카드가 캐릭터 받침판과 겹치지 않는다');
    s.addShape('roundRect', { x: cx, y: cy, w: cw, h: ch, fill: { color: C.white }, line: { color: C.white, width: 0 }, rectRadius: 0.14 });
    text(s, '폰으로 시민 앱 — 신청까지', { x: cx, y: cy + 0.1, w: cw, h: 0.32, fontSize: 15, bold: true, color: C.blue, align: 'center', valign: 'middle' });
    demoQr(s, cx + (cw - qd) / 2, cy + 0.48, qd);
    demoAddr(s, cx + 0.06, cy + 0.48 + qd + 0.06, cw - 0.12, ah, { align: 'center' });
    // '발급 승인은 질의응답 직후'(대본의 마무리 문장)만 ink, 나머지 둘은 muted
    text(s, [
      { text: `데모 주민은 ${RES_OK[0].name} 선택`, options: { color: C.muted, breakLine: true } },
      { text: '발급 승인은 질의응답 직후', options: { color: C.ink, breakLine: true } },
      { text: '로컬 장부 · 합성 데이터', options: { color: C.muted } },
    ], { x: cx + 0.08, y: cy + 0.48 + qd + 0.06 + ah + 0.04, w: cw - 0.16, h: nl, fontSize: 14, color: C.muted, align: 'center', valign: 'middle', lineSpacingMultiple: 1.0 });
  } else {
    // 주소가 없으면 자리 표시(점선 QR)를 그리지 않는다 — 질의응답 동안 노트북으로 세 화면을 보여 준다(대본의 마무리 문장과 같은 말)
    const ch = 2.5, cy = cb - ch;
    s.addShape('roundRect', { x: cx, y: cy, w: cw, h: ch, fill: { color: C.white }, line: { color: C.white, width: 0 }, rectRadius: 0.14 });
    text(s, lines(['질의응답 동안', '노트북으로 세 화면 시연']), { x: cx, y: cy + 0.12, w: cw, h: 0.56, fontSize: 14, bold: true, color: C.blue, align: 'center', valign: 'middle', lineSpacingMultiple: 1.0 });
    text(s, lines(['시민 앱 — 보호자 폰', '기관 콘솔 — 역할 4', '가게 단말']), { x: cx + 0.1, y: cy + 0.78, w: cw - 0.2, h: 0.96, fontSize: 16, bold: true, color: C.ink, align: 'center', valign: 'middle', lineSpacingMultiple: 1.05 });
    text(s, lines(['로컬 장부 · 합성 데이터', '본인확인 모의']), { x: cx + 0.08, y: cy + 1.84, w: cw - 0.16, h: 0.52, fontSize: 14, color: C.muted, align: 'center', valign: 'middle', lineSpacingMultiple: 1.0 });
  }
}
// 10분판 마무리(리디자인 2026-10) — 어두운 장: 왼쪽 칸(0.9~9.3) 가운데 맞춤 — 작은 머리 라벨 · 2줄 머리말(낱말 민트) · 사업 한 줄 · [ 덜 보여주고, 더 받는다 ] 북엔드(1번과 짝) ·
// 저장소·팀 줄은 캡션 띠. 오른쪽은 세 캐릭터 받침판(imGreet)과 QR 카드(흰 바탕 · QR 2.3in ≥ 2.0 — 크기 그대로). 질의응답 5분 동안 떠 있는 화면.
// 수정 2차(2026-10): 오른쪽 열은 받침판·QR 카드가 같은 양끝(9.35~12.58 = G.right, 바닥글 쪽 번호와 같은 오른쪽 끝) — 받침판만 3.23in 으로 넓히고 그림 크기는 그대로(표지는 2.7in 판 그대로)
const CLOSING_PLATE = { x: 9.35, y: IM_GREET_PLATE.y, w: 3.23, h: IM_GREET_PLATE.h };
must(Math.abs(CLOSING_PLATE.x + CLOSING_PLATE.w - G.right) < 0.01, '마무리 오른쪽 열의 오른쪽 끝 = G.right');
function drawClosing10(s, ed) {
  const t = darkSlide(s);
  seal(s, 0.9, 0.5, 0.72, true); // 어두운 장 — 흰 칸 위 accent 인장(앱 로고와 같은 모양)
  imGreet(s, CLOSING_PLATE); // 세 캐릭터 〈인사〉 — 공식 묶음 그림 그대로(2.46 × 2.01in · 가운데), 말풍선 없음
  const lx = 0.9, lw = 8.4;
  dottedGuide(s, lx + lw / 2, 0.42, 1.14); // 참고 덱의 점선 안내선 + × — 머리말 위
  kicker2(s, '저희가 만들고 싶은 하루', { x: lx, y: 1.3, w: lw });
  headline2(s, '아이가 끼니를 거르지 않으면서,', '그 사실이 계산대에서 드러나지 않는 하루', { x: lx, w: lw, y: 1.66, fs2: 34, keyword: '계산대에서 드러나지 않는', rule: false });
  text(s, '급식 하나가 아니라 대구의 지원금을 한 지갑에 담을 때,\n이 하루는 사업이 됩니다.', { x: lx, y: 3.08, w: lw, h: 0.85, fontSize: 18, color: t.body, align: 'center', lineSpacingMultiple: 1.2 });
  bracketLine(s, 4.42, '덜 보여주고, 더 받는다', { x: lx, w: lw });
  captionLine(s, [
    { text: '저장소  ', options: { color: t.dim } }, { text: REPO, options: { fontFace: MONO, color: t.body, breakLine: true } },
    { text: '(비공개 — 요청 시 접근 권한 제공)  ·  팀 김수민  ·  공모주제 ⑤ 블록체인 기반 신뢰 인프라', options: { color: t.dim } },
  ], { x: lx, w: lw, y: 6.3, h: 0.66 });
  // QR 카드 — 세 캐릭터 받침판(위, 2.87in 까지)과 겹치지 않게 오른쪽 아래 흰 카드(아래 끝 고정, 높이는 내용대로 · 양끝은 받침판과 같음). QR 은 흰 바탕 위 어두운 모듈(규칙 6)
  // 아래 끝: QR 카드 6.98in(QR 2.3in 를 받침판과 겹치지 않게 넣으려고 바닥글 7.08 바로 위까지) · 주소 없는 카드는 예전 6.92in
  const cx = CLOSING_PLATE.x, cw = CLOSING_PLATE.w, cb = DEMO_URL ? 6.98 : 6.92;
  if (DEMO_URL) {
    // 주소가 있으면 QR(→ /app)을 크게 — 1인 팀이라 발급 승인은 질의응답 직후(대본의 마무리 문장과 같은 말)
    const qd = 2.3, al = addrLines(cw - 0.12, 14), ah = al.length * ADDR_LINE_H(14) + 0.04, nl = 0.74;
    const ch = 0.1 + 0.32 + 0.06 + qd + 0.06 + ah + 0.04 + nl + 0.1, cy = cb - ch;
    must(cy >= CLOSING_PLATE.y + CLOSING_PLATE.h + 0.08, '마무리 QR 카드가 캐릭터 받침판과 겹치지 않는다');
    s.addShape('roundRect', { x: cx, y: cy, w: cw, h: ch, fill: { color: C.white }, line: { color: C.white, width: 0 }, rectRadius: 0.12 });
    text(s, '폰으로 시민 앱 — 신청까지', { x: cx, y: cy + 0.1, w: cw, h: 0.32, fontSize: 15, bold: true, color: C.ink, align: 'center', valign: 'middle' }); // ink(흰 카드 위 14.8:1) — 이 장의 강조색은 민트 하나(수정 3차: 옛 남색 C.blue 제거)
    demoQr(s, cx + (cw - qd) / 2, cy + 0.48, qd);
    demoAddr(s, cx + 0.06, cy + 0.48 + qd + 0.06, cw - 0.12, ah, { align: 'center' });
    // '발급 승인은 질의응답 직후'(대본의 마무리 문장)만 ink, 나머지 둘은 muted
    text(s, [
      { text: `데모 주민은 ${RES_OK[0].name} 선택`, options: { color: C.muted, breakLine: true } },
      { text: '발급 승인은 질의응답 직후', options: { color: C.ink, breakLine: true } },
      { text: '로컬 장부 · 합성 데이터', options: { color: C.muted } },
    ], { x: cx + 0.08, y: cy + 0.48 + qd + 0.06 + ah + 0.04, w: cw - 0.16, h: nl, fontSize: 14, color: C.muted, align: 'center', valign: 'middle', lineSpacingMultiple: 1.0 });
  } else {
    // 주소가 없으면 자리 표시(점선 QR)를 그리지 않는다 — 질의응답 동안 노트북으로 세 화면을 보여 준다(대본의 마무리 문장과 같은 말)
    const ch = 2.5, cy = cb - ch;
    s.addShape('roundRect', { x: cx, y: cy, w: cw, h: ch, fill: { color: C.white }, line: { color: C.white, width: 0 }, rectRadius: 0.12 });
    text(s, lines(['질의응답 동안', '노트북으로 세 화면 시연']), { x: cx, y: cy + 0.12, w: cw, h: 0.56, fontSize: 14, bold: true, color: C.blue, align: 'center', valign: 'middle', lineSpacingMultiple: 1.0 });
    text(s, lines(['시민 앱 — 보호자 폰', '기관 콘솔 — 역할 4', '가게 단말']), { x: cx + 0.1, y: cy + 0.78, w: cw - 0.2, h: 0.96, fontSize: 16, bold: true, color: C.ink, align: 'center', valign: 'middle', lineSpacingMultiple: 1.05 });
    text(s, lines(['로컬 장부 · 합성 데이터', '본인확인 모의']), { x: cx + 0.08, y: cy + 1.84, w: cw - 0.16, h: 0.52, fontSize: 14, color: C.muted, align: 'center', valign: 'middle', lineSpacingMultiple: 1.0 });
  }
}
DRAW.closing15 = (s) => drawClosing(s);
DRAW.closing10 = (s, ed) => drawClosing10(s, ed);

// ---------------------------------------------------------------- 숨김 보조 슬라이드 B1~B27 (두 판 공통)
// 머리 칸: ink 글자(본문보다 작지 않게) · 열 정렬(colOpts[ci].align) · 아래 파란 선(o.headRule === false 면 없음) · { t, o } 칸도 받음
// o.zebra: 짝수 ri 데이터 줄에 paper 면(칸 자체 fill 이 우선)
function smallTable(s, rows, o) {
  const cellOf = (c) => (typeof c === 'object' && c !== null && !Array.isArray(c) ? c : { t: c });
  const L = { type: 'solid', pt: 0.75, color: C.line };
  const hdr = (c, ci) => {
    const hc = cellOf(c);
    const ho = { bold: true, color: C.ink, fontSize: o.hfs || o.fs || 10.5, fontFace: KO, fill: { color: TABLE_HEAD }, valign: 'middle' };
    if (o.colOpts && o.colOpts[ci] && o.colOpts[ci].align) ho.align = o.colOpts[ci].align;
    if (o.headRule !== false) ho.border = [L, L, { type: 'solid', pt: 1.25, color: C.im }, L];
    return { text: String(hc.t), options: Object.assign(ho, hc.o || {}) };
  };
  // 머리 바로 아래 줄의 윗선도 같은 파란 선으로 — 겹치는 선을 PowerPoint 가 아래 칸 것으로 그려도 선이 보이게
  const rule1 = o.header !== false && o.headRule !== false ? { border: [{ type: 'solid', pt: 1.25, color: C.im }, L, L, L] } : {};
  const data = rows.map((r, ri) => r.map((c, ci) => {
    if (ri === 0 && o.header !== false) return hdr(c, ci);
    const cell = cellOf(c);
    return { text: String(cell.t), options: Object.assign({ fontSize: o.fs || 10.5, fontFace: KO, color: C.ink, valign: 'middle' }, ri === 1 ? rule1 : {}, (o.zebra && ri % 2 === 0) ? { fill: { color: C.paper } } : {}, (o.colOpts && o.colOpts[ci]) || {}, cell.o || {}) };
  }));
  s.addTable(data, Object.assign({ border: { type: 'solid', color: C.line, pt: 0.75 }, margin: [0.03, 0.07, 0.03, 0.07], autoPage: false }, o.table));
}
// ---- 숨김 보조의 리디자인 변형(2026-10) — 머리 띠만 본편(어두운 장)과 같은 bgDark 위에: 민트 막대 + 민트 kicker · 흰 제목 · '한 줄 답'은 낱말 하나(b.kw)만 민트.
// 몸통은 흰 바탕 그대로(표·긴 글이 많은 질의응답 백업이라 인쇄·110dpi 가독성이 우선 — styleguide §G). 몸통 내용·크기는 손대지 않고 모양만 맞춘다:
// 칩은 bChip(알약 · 13pt), 출처·단서 줄은 bSource(≥12pt · muted), 큰 숫자는 bKpi(흰 판 · 파랑 값 · key 는 민트 테두리). 본편 kit(T)는 _light 표시로 밝은 테마를 읽고 바닥글은 muted.
const BV = { band: 1.58, caption: 12 }; // 머리 띠 아래 끝(몸통은 1.68 부터 — 예전 자리 그대로) · 몸통 출처 줄의 바닥 크기
function bHeader(s, b, title, when) {
  s.background = { color: C.white }; s._light = true; s._dark = false;
  rect(s, 0, 0, 13.33, BV.band, C.bgDark);
  rect(s, 0.55, 0.37, 0.05, 0.17, C.accentDark); // 민트 막대 — 13pt 글자 높이 안에(본편 header 와 같은 자리)
  text(s, `보조 ${b.id} · 질의응답·멘토링용 (숨김)`, { x: 0.67, y: 0.33, w: 12.08, h: 0.30, fontSize: TS.kicker, bold: true, color: C.accentDark, charSpacing: 1 });
  text(s, title, { x: 0.55, y: 0.58, w: 12.2, h: 0.62, fontSize: TS.title, bold: true, color: C.onDarkHi });
  if (b.answer) {
    must(!b.kw || b.answer.includes(b.kw), `${b.id} 한 줄 답의 민트 낱말이 답 안에 있어야 한다: ${b.kw}`);
    text(s, [{ text: '한 줄 답  ', options: { color: C.onDarkDim } }, ...hl(b.answer, b.kw ? [[b.kw, { color: C.accentDark }]] : [], { color: C.onDark })],
      { x: 0.55, y: 1.12, w: 12.23, h: 0.42, fontSize: TS.bAnswer, bold: true, valign: 'middle' });
  } else text(s, `꺼낼 때: ${when}`, { x: 0.55, y: 1.2, w: 12.2, h: 0.3, fontSize: 12, color: C.onDarkDim });
}
// 몸통의 알약 칩 — tone 'mint'(민트 면 + ink 글자 7.4:1 · IM_STYLE=0 은 ink 면 + 흰 글자) · 'red'(옅은 빨강 면 + accent 글자) · 기본(회색 면 + ink 글자 · edge 테두리). TS.chip 13pt 굵게
function bChip(s, x, y, w, h, label, tone, o) {
  const [fill, col, ln] = tone === 'mint' ? (IM_STYLE ? [C.mint, C.ink, C.mint] : [C.ink, C.white, C.ink]) : tone === 'red' ? [C.soft, C.accent, C.accent] : [C.card, C.ink, C.edge];
  s.addShape('roundRect', { x, y, w, h, fill: { color: fill }, line: { color: ln, width: 0.75 }, rectRadius: h / 2 });
  text(s, label, Object.assign({ x, y, w, h, align: 'center', valign: 'middle', fontSize: TS.chip, bold: true, color: col }, o || {}));
}
// 출처·단서 줄 — 크기 바닥 BV.caption(12) · muted(흰 바탕 7.6:1). 자리(o.x·y·w·h)는 부르는 쪽이 예전 그대로 준다
function bSource(s, str, o) { text(s, str, Object.assign({ fontSize: BV.caption, color: C.muted, lineSpacingMultiple: 1.0 }, o || {})); }
// 밝은 몸통의 큰 숫자 타일 — 본편 heroNumber 와 같은 꼴(둥근 판 r 0.12 · 값 굵게 · 이름 줄). kit 의 민트 글자는 흰 판 위 2.0:1 이라 값은 파랑(해결 색 · 흰 바탕 7.5:1),
// o.key 타일만 민트 테두리(대본·한 줄 답이 읽는 값). o.fs 값 크기(기본 28) · o.labelFs 이름 줄(기본 14) · o.fill 판 색(기본 흰)
function bKpi(s, x, y, w, h, value, label, o) {
  const oo = o || {}, fs = oo.fs || 28, vh = fs * 1.35 / 72;
  s.addShape('roundRect', { x, y, w, h, fill: { color: oo.fill || C.white }, line: { color: oo.key ? C.accentDark : C.line, width: oo.key ? 1.5 : 0.75 }, rectRadius: 0.12 });
  text(s, String(value), { x: x + 0.2, y: y + 0.14, w: w - 0.4, h: vh, fontSize: fs, bold: true, color: oo.color || C.blue, valign: 'middle', lineSpacingMultiple: 1.0 });
  text(s, label, { x: x + 0.2, y: y + 0.14 + vh + 0.06, w: w - 0.4, h: y + h - (y + 0.14 + vh + 0.06) - 0.08, fontSize: oo.labelFs || 14, color: C.ink, valign: 'top', lineSpacingMultiple: 1.05 });
}
function box(s, x, y, w, h, title, body, o) {
  const oo = o || {};
  card(s, x, y, w, h, oo.fill ? { fill: { color: oo.fill }, line: { color: oo.line || oo.fill, width: oo.line ? 1 : 0 } } : undefined);
  let ty = y + 0.12;
  if (title) { text(s, title, { x: x + 0.2, y: ty, w: w - 0.4, h: 0.34, fontSize: oo.tfs || TS.bHead, bold: true, color: oo.tcolor || C.blue }); ty += 0.38; }
  text(s, body, Object.assign({ x: x + 0.2, y: ty, w: w - 0.4, h: y + h - ty - 0.08, fontSize: oo.fs || 11, color: C.ink, lineSpacingMultiple: oo.ls || 1.15 }, oo.psa != null ? { paraSpaceAfter: oo.psa } : {}));
}

const HIDDEN = [
  {
    id: 'B1', kw: '실제 시연 화면 다섯 장', answer: '영상 대신 실제 시연 화면 다섯 장으로 같은 순서를 보여 드립니다', title: '시연 화면 — 영상이 재생되지 않을 때', when: '발표 PC에서 영상이 재생되지 않을 때(시연 슬라이드 시간 안에서) · "실제 화면을 다시 보여 달라"',
    note: (ed) => `영상 구간 ③④⑦⑪ 내레이션을 이 순서로 말한다. 필요하면 같은 브랜치 로컬 서버 http://127.0.0.1:8700/demo?present=1 (옛 주소 /?present=1 도 이동 · 로컬 장부 12단계)로 직접 시연한다 — 이 컴퓨터에서만 열린다.${ed.no('screens') ? ` "구체적으로 어떻게 운영되나"에는 이 보조보다 본편 ${ed.no('screens')}번(사람마다 자기 화면)을 먼저 띄운다.` : ''} 화면 속 은행 이름은 시연 표기라서 말로는 '은행'이라고 부른다. ③ 화면(파일 06b_pay_after_revoke_pos.png)은 이름과 달리 시험망 ${PAY_NO}번 결제의 승인 화면이다. ③ 캡처는 승인 칸만 잘라 '받지 않은 정보: 급식 지원 대상 여부' 칸은 화면에 없다 — 지원금 전용 결제라 가게는 지원금 결제인 줄 알므로 말로도 덧붙이지 않는다.`,
    draw(s) {
      // 가시성: ②④ 는 캡션이 가리키는 줄만(6단계 확인 · 빨간 실패 줄) 약 2.1~2.4배로, ③⑤ 는 가게 이름·결과 띠만 잘라 크게 — 같은 파일, 같은 순서 ①~⑤
      const shots = [
        { f: '03_enroll_credential.png', pw: 752, ph: 1094, crop: { x: 0, y: 0, w: 752, h: 1094 }, cap: `① 지갑: ${N_CLAIMS}가지 중 ${N_SHOWN}가지만 체크해 제시`, box: { x: 0.55, y: 1.7, w: 3.25, h: 4.6 }, cw: 3.45 },
        { f: '03_enroll_operator.png', pw: 1244, ph: 1220, crop: { x: 54, y: 228, w: 1140, h: 422 }, /* 표 전체(오른쪽 '온체인/오프체인' 칸 · 오른쪽 테두리까지) — 폭 4.20 으로 ④와 오른쪽 끝을 맞춘다 */ cap: `② 은행: 6단계 확인 — 이 캡처는 시험망 ${RT.nG}번 첫 지급(영상 ③은 새 지급 없는 재연결)`, box: { x: 4.05, y: 1.7, w: 4.2, h: 2.05 } },
        { f: '06b_pay_after_revoke_pos.png', pw: 1244, ph: 664, crop: { x: 40, y: 40, w: 1164, h: 372 }, cap: `③ 가게 단말: 결제 승인 8,000원 · 오후 ${PAY_TIME.slice(0, 5)}\n(시험망 ${PAY_NO}번 결제)`, box: { x: 8.55, y: 1.7, w: 4.2, h: 2.05 } },
        { f: '06_reverify_operator.png', pw: 1244, ph: 1220, crop: { x: 54, y: 438, w: 760, h: 314 }, cap: '④ 자격 종료 뒤 같은 증명 →\n"발급기관이 폐기하지 않았는가"에서 검증 실패', box: { x: 4.05, y: 4.45, w: 4.2, h: 1.9 } },
        { f: '07c_pay_suspended_pos.png', pw: 1244, ph: 664, crop: { x: 40, y: 40, w: 1164, h: 372 }, cap: '⑤ 정지된 [모의] 편의점 C009 → 결제 거절', box: { x: 8.55, y: 4.45, w: 4.2, h: 1.9 } },
      ];
      shots.forEach((sh) => {
        const r = cropImg(s, sh.f, sh.pw, sh.ph, sh.crop, sh.box, { top: true, left: true });
        text(s, sh.cap, { x: sh.box.x, y: r.y + r.h + 0.05, w: sh.cw || sh.box.w, h: 0.6, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.0 });
      });
    },
  },
  {
    id: 'B2', kw: '사라지는 것은 둘', answer: '체인을 빼면 사라지는 것은 둘 — 기관 간 직접 확인, 몰래 못 고치는 기록', title: '왜 블록체인 ① — 빼면 무엇이 사라지나, 왜 못 고치나', when: '"은행 DB로 하면 안 되나요?" · "DB에 수정 금지를 걸면 되지 않나?" · 교수 피드백 (1)',
    note: '맺음말을 먼저 말한다: 블록체인을 빼면 사라지는 것은 두 가지(기관 간 공유와 결제 때 직접 확인, 아무도 몰래 못 고치는 기록)뿐이다. DB 감사 로그와의 차이는 관리자가 고칠 수 있느냐다.',
    draw(s) {
      const stays = { t: '남음', o: { color: C.muted } };
      const gone = { t: '사라짐', o: Object.assign({}, ANS_RED, { fontSize: 13 }) };
      const rows = [['효과', '무엇 덕', '체인을 빼면'],
        ['필요한 사실만 공개', '전자 증명(SD-JWT)', stays],
        ['단말에 금액만', '화면 설계', stays],
        ['신원 없이 중복 차단', '구청 가명 번호\n(DB에 칸을 두면 됨)', stays], // 괄호 앞에서 줄을 정해 '(DB' / '에 칸을…'으로 갈리지 않게
        ['부정 탐지', '은행 서버의 AI', stays],
        [{ t: '폐기·신뢰 목록의 기관 간 공유와 결제 때 직접 확인', o: { bold: true } }, '체인', gone],
        [{ t: '지급·결제·폐기 기록을 아무도 몰래 못 고치고 감사기관이 원본을 읽음', o: { bold: true } }, '체인', gone]];
      text(s, '효과별 출처', { x: 0.55, y: 1.7, w: 5, h: 0.3, fontSize: 13, bold: true, color: C.blue });
      smallTable(s, rows, { fs: 12, hfs: 12, table: { x: 0.55, y: 2.05, w: 5.45, colW: [2.7, 1.75, 1.0], /* 첫 열 2.7 그대로(굵은 두 줄이 셋으로 늘지 않게) · 가운데 열만 넓혀 '(DB에 칸을 두면 됨)'이 한 줄에 */ rowH: [0.5, 0.44, 0.44, 0.44, 0.44, 0.44, 0.44] } });
      box(s, 6.15, 1.7, 3.2, 3.8, '기록을 못 고치게 하는 원리', lines([
        ['전자서명 ', '— 누가 썼는지'],
        ['앞 블록의 지문(해시) ', '— 옛 기록을 고치면 뒤가 전부 어긋남'],
        ['여러 검증자의 합의 ', '— 사본을 갖고 같은 규칙으로'],
        ['Amoy에서 보증하는 쪽 ', '— 우리가 아니라 Polygon 검증자'],
        '',
        '한 기관이 노드를 다 돌리면 사실상 그 기관의 DB가 된다.',
        "DB 감사 로그와의 차이는 '관리자가 고칠 수 있나'다.",
      ]), { fs: 12, ls: 1.2 });
      box(s, 9.55, 1.7, 3.23, 3.8, '블록체인이 필요한지 가르는 네 질문', lines([
        '1. 여러 기관이 같은 상태를 쓰는가 (예)',
        '2. 서로 완전히 믿지 않는가 (가정 — 확인 필요)',
        '3. 모두가 믿는 제3자가 장부를 운영할 수 있는가 (가정 — 확인 필요)',
        '4. 운영자와 무관한 외부 검증이 필요한가 (예)',
        '',
        '대가: 기록마다 수수료 · 규칙을 고치기 어려움 · 지갑 번호별 결제 기록이 누구에게나 보임',
      ]), { fs: 12, ls: 1.25, tfs: 13 }); // 제목이 14pt 면 두 줄로 넘어가 13pt 그대로
      card(s, 0.55, 5.62, 12.23, 1.25, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
      text(s, lines([
        ['"대구시가 공동 DB를 운영하면?" ', '— 현행 업무 확인 전이라 단정하지 않는다. 체인이 더하는 것은 운영자(대구시 포함)도 몰래 못 고치는 기록과 감사기관의 원본 열람 두 가지다. 지금 설계는 대구시가 구청 관리 계정을 바꿀 수 있어(CredentialRegistry.sol:88-94) 이 차이도 약하다 → 기관별 멀티시그로 고친다.'],
        ['단서 ', '— 시험망 기록은 테스트넷이 유지되는 동안만 조회된다(예: Polygon Mumbai는 2024년 종료). 영구 보존은 운영 체인과 노드 구성 기준.'],
      ], { headColor: C.accent }), { x: 0.75, y: 5.66, w: 11.85, h: 1.18, fontSize: 12.5, lineSpacingMultiple: 1.1, valign: 'middle' });
    },
  },
  {
    id: 'B3', kw: '갈리는 곳은 둘', answer: 'DB와 갈리는 곳은 둘 — 다른 기관이 쓴 상태를 결제가 직접 읽음 · 기록을 몰래 못 고침', title: '왜 블록체인 ② — 중앙 DB와 장부 규칙, 항목별', when: '"구체적으로 무엇이 다른가" · 교수 멘토링 · 기술 심화 질문',
    note: '굵은 줄(폐기 반영)의 오른쪽 칸이 지금 버전의 가장 큰 약점이다. 먼저 말한다.',
    draw(s) {
      // '폐기 반영' 줄 = 메모의 '굵은 줄' — 머리 칸과 구멍 칸(오른쪽)만 옅은 빨강 면·빨강 굵게
      const sf = { fill: { color: C.soft } };
      const red = Object.assign({ color: C.accent, bold: true }, sf);
      const rows = [['기능', '중앙 DB라면', '이 프로젝트의 장부 규칙', '의미가 있으려면 · 지금 상태'],
        [{ t: '폐기 반영', o: red }, '통보 후 은행이 갱신', '결제·지급·재연결 때 구청 폐기 칸을 직접 조회', { t: '은행이 다른 번호로 재연결해 우회할 수 있음 — 지금은 가능', o: red }], // 빨강은 머리와 구멍 칸만 — 가운데 두 칸(장부 규칙은 이 프로젝트의 강점)은 빨강 면을 쓰지 않는다
        ['용도 제한\n1회 한도', 'DB로 같음', `허용 가게 목록, 1회 ${fmt(PER_PAY)}원 — 한도·종료일은 배포 뒤 누구도 못 바꾸고 누구나 확인(대신 고칠 수도 없음)`, '가게 목록은 지금 은행 단독'],
        ['사람 간 양도', '이전 기능을 안 두면 같음\n(밖에서 확인 불가)', '넘기기 함수 자체가 없음', '은행은 재연결로 잔액을 다른 주소로 옮길 수 있음(B5) · 가맹점과 짠 카드깡은 못 막음 → AI'],
        ['중복 수령', '가명 번호를 DB에 두면 같음', '같은 달 같은 번호의 두 번째 지급 거절을 누구나 확인', '번호는 은행이 입력 — 은행이 지어내면 못 막음'],
        ['사업 종료', '은행 처리 · 보고', '종료일 뒤 지급·결제 자동 거절, 장부상 소각은 누구나 실행', '원화 반납은 체인 밖, 시험망 미실행'],
        ['예산 대조', '보고서 대조', '지급·결제·소각 토큰 합계를 누구나 조회', '원화 대조는 체인 밖 · 장부 안 대조 3식(지급−결제−소각=유통 잔액 등)은 대구시 콘솔 · 발행 상한 없음'], // app/services/oversight.py integrity checks(supply · expired · receivable)
        ['감사 추적', '관리자가 로그 수정 가능', '서명된 기록', `기관별 열쇠여야 '누가'가 의미 있음 · ${RF.ok ? `거절 시도는 앱이 보내기 전에 거르지만, ${RF_MMDD} 보강에서 장부의 거절 ${RF.nRev}건을 기록으로 남김(B10)` : '거절 시도는 보내기 전에 걸러져 기록에 없음'} · 계약 소스 미검증·저장소 비공개라 외부인이 규칙을 바로 읽기 어려움`],
        ['기관 연동', '기관 쌍마다 API', '같은 장부에 각자 씀', '운영 주체가 3곳 이상일 때 의미'],
      ];
      smallTable(s, rows, { fs: 12.5, hfs: 12.5, colOpts: { 0: { bold: true } }, table: { x: 0.55, y: 1.75, w: 12.23, colW: [1.25, 2.25, 4.23, 4.5], rowH: 0.46 } });
    },
  },
  {
    id: 'B4', kw: '지금은 은행 몫이 큼', answer: '구청은 폐기, 대구시는 신뢰 목록, 은행은 지급·결제 — 지금은 은행 몫이 큼', title: '누가 어느 칸에 쓰나 — 기관별 권한 지도', when: '"누가 무엇을 쓰나" · "기관 간 견제는 어떻게?" · Q12(현행 업무 조사) · 교수 피드백 (1)(2)',
    note: () => `주의 셋을 숨기지 않는다. 특히 가맹점 목록 등록이 지금 은행 몫이라는 점(설계 C3 에서 대구시로 — B5), ${RF.ok ? `시험망은 ${RF_MMDD} 보강에서 서구청 관리 계정만 나눴고(키는 운영 키에서 유도) 대구시·은행은 아직 한 계정이라는 점` : '시험망은 세 역할이 한 계정이라는 점'}.`,
    draw(s) {
      // 가운데 장부
      card(s, 4.55, 2.45, 4.2, 2.35, { fill: { color: C.blueSoft }, line: { color: C.im, width: 1.25 } });
      text(s, '함께 보는 장부', { x: 4.75, y: 2.52, w: 3.8, h: 0.34, fontSize: 14, bold: true, color: C.blue, align: 'center' });
      // 장부 상자 둘 — 알약 칩이 아니라 상자로(본편 4번 장부 칸 상자처럼 iM 파랑 테두리)
      [[2.92, '신뢰·폐기 장부 (CredentialRegistry)'], [3.95, '지원금 장부 (PurposeVoucher)']].forEach(([by, lab]) => {
        s.addShape('roundRect', { x: 4.8, y: by, w: 3.7, h: 0.55, fill: { color: C.white }, line: IM_STYLE ? { color: C.im, width: 0.75 } : { color: C.white, width: 0 }, rectRadius: 0.08 });
        text(s, lab, { x: 4.8, y: by, w: 3.7, h: 0.55, align: 'center', valign: 'middle', fontSize: 12.5, bold: true, color: C.ink });
      });
      s.addShape('upArrow', { x: 6.5, y: 3.5, w: 0.3, h: 0.42, fill: { color: C.im }, line: { color: C.im, width: 0 } });
      text(s, '결제할 때마다 조회', { x: 6.85, y: 3.53, w: 1.8, h: 0.36, fontSize: BV.caption, color: C.blue, valign: 'middle' }); // 11.5 → 12(캡션 바닥)
      const roles = [
        { x: 0.55, y: 1.7, h: '대구시 (governor 열쇠)', b: '발급기관 등록·정지·해제 · 구청 관리 계정 교체' },
        { x: 0.55, y: 3.0, h: '서구청 (관리 계정)', b: '증명 폐기 · 서명키 교체·폐기' },
        { x: 9.0, y: 1.7, h: '은행 (operator 열쇠)', b: '지급 · 잔액 재연결 · 가맹점 등록·정지 · 정산 기록 · 수수료 대납' },
        { x: 9.0, y: 3.0, h: '시민', b: '결제 의사에 서명만, 수수료 없음' },
        { x: 0.55, y: 4.3, h: '가맹점', b: '열쇠 없음 — 정산 대기액만 쌓임' },
        { x: 9.0, y: 4.3, h: '감사기관', b: '특별 권한 없이 누구나처럼 읽음' },
      ];
      roles.forEach((r) => box(s, r.x, r.y, 3.78, 1.2, r.h, r.b, { fs: 13.5, tfs: 14 }));
      // 주의 셋은 한 줄에 하나씩(같은 문장 — 줄만 나눔)
      card(s, 0.55, 5.62, 12.23, 1.28, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
      text(s, lines([
        ['주의  ', `① 가맹점 목록의 원본은 대구시 공공데이터지만 장부에 올리는 일은 지금 은행이 함(${REF_WHITELIST}, 'operator')`],
        '② 대구시는 구청 관리 계정을 자기 주소로 바꿔 구청 권한을 가져올 수 있음',
        `③ ${RF.ok ? `시험망은 대구시·은행 역할이 한 계정(${RF.ctlBefore.slice(0, 6)}…${RF.ctlBefore.slice(-4)}) — 서구청 관리 계정만 ${RF_MMDD}에 ${RF.ctlAfter.slice(0, 6)}…${RF.ctlAfter.slice(-4)}로 분리(키는 운영 키에서 유도)` : '시험망은 세 역할을 한 계정(0xDd90…3761)이 맡음'}\n— 로컬은 주소 셋이지만 한 서버 안`, // '주소 / 셋'으로 갈리지 않게 줄을 정해 끊음(빈칸 하나 → 줄바꿈)
        ['조사 못 한 것  ', '현행 급식카드 업무의 기관 간 연동 방식 — 대구시·집행기관 확인이 첫 단계'],
      ], { headColor: C.accent }), { x: 0.75, y: 5.66, w: 11.85, h: 1.2, fontSize: 12, lineSpacingMultiple: 1.05, valign: 'middle' });
    },
  },
  {
    id: 'B5', kw: '은행 혼자 재연결로 폐기 우회', answer: `은행 혼자 재연결로 폐기 우회 — '실패해야 할' 시험 ${BH_XFAIL}개로 고정, 구청 승인 설계(합의 전)`, title: '지금 버전의 구멍 — 은행 혼자 되돌리기와 고칠 설계(팀 확정)', when: 'Q2 "은행이 되돌릴 수 있으면 의미가 있나" · Q43 "영상 ③이 그 구멍인가" · "탈중앙인가" · "폐기는 비가역이라 했는데" · 교수 피드백 (1)(2)',
    note: () => `고친 뒤의 문장('${BH.claim.after_fix}')은 지금 쓰지 않는다 — ${BH.claim.after_fix_condition} 설계와 가스 측정은 docs/presentation/design_bank_hole.json(${BH.meta.decided} 팀 내부 확정 — 구청·은행·대구시와 합의 전, 계약 코드는 아직 그대로). 시험: ${BH.meta.tests.map((t) => t.id).join(' · ')} — strict xfail 이라 지금은 '예상된 실패'로 기록되고, 계약을 고쳐 공격이 거절되면 통과(XPASS)가 실패로 잡혀 표시를 지우게 된다. 영상 ③(0:39.5–1:03.2)은 이 재연결 함수를 썼다 — ${RT.memo()} 말할 때는 Q43 답. 남는 위험: ${BH.changes[0].remaining_risks.slice(0, 2).join(' / ')}. 가스는 로컬 시험 사본(저장소 밖) 기준 추정이라 계약을 고칠 때 다시 잰다.`,
    draw(s) {
      const sc = BH.scenarios.find((x) => x.id === 'A');
      const seq = [['① 구청이 42번 증명을 폐기', '→ 결제 거절', C.ok], ['② 은행이 발급된 적 없는\n777번으로 잔액 재연결', '은행 열쇠 하나로 — 영상 ③과 같은 함수', C.accent], ['③ 새 지갑에서 결제가 다시 됨', '장부는 777번이 진짜 구청 발급분인지 모름', C.accent]];
      must(sc && sc.steps.length === 3 && /42번/.test(sc.steps[0]) && /777번/.test(sc.steps[1]), 'B5 시나리오 A 가 design_bank_hole.json 과 같다');
      seq.forEach(([h, b, col], i) => {
        const x = 0.55 + i * 2.75;
        // 문제 단계(빨강)는 테두리 2pt — 색을 못 가려도 구분되게
        card(s, x, 1.7, 2.55, 1.25, { fill: { color: col === C.ok ? C.okSoft : C.soft }, line: { color: col, width: col === C.ok ? 1 : 2 } });
        text(s, h, { x: x + 0.15, y: 1.78, w: 2.25, h: 0.62, fontSize: 12, bold: true, color: col, lineSpacingMultiple: 1.1 });
        text(s, b, { x: x + 0.15, y: 2.4, w: 2.25, h: 0.5, fontSize: 12, color: C.ink, lineSpacingMultiple: 1.05 });
        if (i < 2) s.addShape('chevron', { x: x + 2.58, y: 2.18, w: 0.15, h: 0.3, fill: { color: C.muted }, line: { color: C.muted, width: 0 } });
      });
      box(s, 0.55, 3.05, 8.05, 1.12, null, lines([
        ["'실패해야 하는' 시험 ", `${BH_XFAIL}개 — 폐기된 자격 되살리기 · 지어낸 가명 번호 ${BH_B.n}개로 ${fmt(BH_B.per)}원씩 ${fmt(BH_B.total)}원 발행 — 를 tests/test_contracts.py 에 strict xfail 로 고정(지금은 공격이 통과)`],
        ['원인 ', "장부에 발급대장이 없고 폐기 표시에 '왜'가 없다 — 지급·재연결은 공개 정보로 맞출 수 있는 값만 본다(PurposeVoucher.sol:148-201)"],
      ], { headColor: C.accent }), { fs: 12, ls: 1.08 });
      const rows = [['기관의 조치', '은행 조치 없이 결제가 멈추나', '은행 혼자 되돌릴 수 있나'],
        ['구청 증명 폐기', RF.ok ? `멈춤(시험망 거절 기록 ${RF_MMDD})` : '멈춤', { t: '가능', o: { color: C.accent, bold: true } }],
        ['구청 서명키 폐기', '멈춤', { t: '가능(구청이 새 키를 등록한 뒤)', o: { color: C.accent, bold: true } }],
        ['대구시 발급기관 정지', '멈춤', '불가(대구시는 스스로 해제 가능)'],
        ['가맹점 정지', '은행 자신의 조치', '—']];
      smallTable(s, rows, { fs: 12, hfs: 12, table: { x: 0.55, y: 4.27, w: 8.05, colW: [2.3, 2.75, 3.0], rowH: 0.36 } });
      text(s, [{ text: '시험망 사례(체인 추적): ', options: { bold: true, color: C.accent } },
        { text: `${RT.nA}번이 A — 구청이 ${RT.nR}번에서 폐기한 증명의 잔액 ${fmt(RT.a.balance)}원을 은행 혼자 새 증명에 다시 이음. ${RT.nB}번·영상 ③은 C — 이전 증명을 폐기하지 않은 채 옮김.`, options: { color: C.ink } }],
      { x: 0.55, y: 6.15, w: 8.05, h: 0.72, fontSize: 12, color: C.ink, lineSpacingMultiple: 1.05 });
      const c = (id) => BH.changes.find((x) => x.id === id);
      box(s, 8.8, 1.7, 3.98, 3.0, '팀 설계(기관 합의 전 · 계약 그대로)', lines([
        ['C1 ', '지급·재연결 = 은행 + 구청 EIP-712 승인 서명 둘 다'],
        ['C2 ', '재연결 전 이전 증명 폐기 확인(PreviousCredentialActive)'],
        ['C3 ', '가게 등록·복구는 대구시 · 은행은 정지만'],
        ['가스 ', `결제 그대로 · 지급 +${BH_GRANT_PCT} · 재연결 +${BH_REBIND_PCT}(로컬 시험 사본 추정)`],
        ['범위 밖 ', '발행 상한 · 멀티시그 · 관리 계정 교체 지연'],
      ], { headColor: C.blue }), { fs: 12.5, ls: 1.12 });
      box(s, 8.8, 4.82, 3.98, 2.05, '완료 기준 · 고친 뒤의 문장', lines([
        `C1~C3 재배포 + 역할별 열쇠 + 시험 ${BH_XFAIL}개 통과(표시 제거) 뒤에만`,
        `→ "${BH.claim.after_fix}"`,
        '두 기관(은행+구청) 담합은 그 뒤에도 남음',
      ]), { fs: 12.5, ls: 1.12, fill: C.blueSoft });
    },
  },
  {
    id: 'B6', kw: '왼쪽뿐', answer: '주장하는 문장은 왼쪽뿐 — 오른쪽은 그 이상 말하지 않는 이유', title: '지금 말할 수 있는 것과 아직 아닌 것', when: '교수 멘토링 시작 · "어디까지 주장하나" · 한계 슬라이드 뒤 추가 질문',
    note: '왼쪽 문장만 주장한다. 오른쪽은 그렇게 말하지 않는 이유다.',
    draw(s) {
      const rows = [['지금 말하는 문장', '그 이상 말하지 않는 이유'],
        ['구청의 폐기는 은행이 아무것도 안 해도 다음 결제를 멈춘다', "은행은 다른 번호로 재연결해 효력을 되살릴 수 있다 — 구청 승인 서명을 넣은 뒤에야 '은행이 못 되돌린다'고 말한다"],
        ['공개 장부에 남긴 기록은 은행도 몰래 못 고친다', `기관끼리 서로 견제하는 구조는 아직 아니다 — 지급·재연결·가게 등록이 은행 열쇠 하나에 있고, 시험망은 ${RF.ok ? `서구청 폐기 계정만 나뉘었다(${RF_MMDD})` : '세 역할이 한 계정이다'}. 그래서 '탈중앙'이라고 하지 않는다`],
        ['이름·소득·아이 정보는 장부에 없다', "가명 주소의 지급·결제 이력은 남고 서로 이어진다 — '개인정보가 없다',\n'누가 받는지 드러나지 않는다'고 하지 않는다"],
        ['사람끼리 넘기는 기능이 없다', "가게와 짠 현금화는 장부가 못 막는다 — '현금화 불가'라고 하지 않는다"],
        ['숨기지 않은 부정은 가짜 데이터에서 모두 찾았다', "순환 평가다 — '탐지율 100%'라고 하지 않는다"],
        ['사업 종료 뒤 지급·결제는 자동으로 막히고 장부상 소각은 누구나 실행한다', '원화 반납은 체인 밖이고 시험망에서 실행하지 않았다'],
      ];
      smallTable(s, rows, { fs: 13, hfs: 13, zebra: true, colOpts: { 0: { bold: true, color: C.blue } }, table: { x: 0.55, y: 1.7, w: 12.23, colW: [4.35, 7.88], rowH: 0.66 } });
      bSource(s, '근거: 학습자료 1.6 표 · report ch5 표 5-6', { x: 0.55, y: 6.58, w: 12.23, h: 0.3 }); // 11 → 12
    },
  },
  {
    id: 'B7', kw: '장부에 없음', answer: '이름·소득·아이 정보는 장부에 없음 — 가명 주소별 금액·가게·시각은 남음', title: '장부 안과 밖, 그리고 남는 가명정보', when: 'Q3 "공개 장부면 누가 어디서 먹었는지 보이지 않나" · 개인정보보호법 · 교수 피드백 (2)',
    note: "'개인정보가 없다'고 하지 않는다. '직접 식별정보는 없고 가명정보는 남는다'고 말한다.",
    draw(s) {
      box(s, 0.55, 1.7, 5.95, 1.9, '장부 밖', '증명 원문 · 이름·소득·아이 정보 · 구청 발급대장과 가명 번호 비밀키 · 원화 정산 · AI 점수 (시연은 지갑 열쇠를 서버 메모리에 둠)', { fs: 13, fill: C.okSoft, tcolor: C.ok });
      box(s, 6.7, 1.7, 6.08, 1.9, '장부 안', `발급기관 신뢰 목록·서명키 지문 · 폐기 표시 · 지급(가명 주소, 금액 = ${fmt(MONTHLY)}원 × 아동 수라 아동 수가 드러남, 상태 번호, 키 지문, 가명 번호) · 결제(가맹점 주소·금액·영수증 참조값·시각).\n첫 발급은 기록 0건`, { fs: 13, fill: C.blueSoft });
      box(s, 0.55, 3.7, 5.95, 2.0, '연결 위험', lines([
        '· 가맹점 ID는 공공데이터라 결제한 가게를 특정할 수 있음',
        '· 폐기 번호를 지급 기록과 맞추면 자격이 바뀐 주소가 보임',
        '· 재연결로 주소 A→B→C가 이어짐',
        '· 가게 주인은 자기 가게 결제 시각으로 가명 주소를 찾아 따라갈 수 있음',
      ]), { fs: 13, ls: 1.25, tcolor: C.accent, fill: C.soft });
      box(s, 6.7, 3.7, 6.08, 2.0, '바로잡음', lines([
        ["'개인정보 0바이트' → ", '직접 식별정보 0, 가명정보는 남음 — 파기 의무 대응은 미해결(법률 검토 필요)'],
        ["'개인정보 검사 15/15' → ", '이벤트 인자 형식 검사 15/15'],
      ], { headColor: C.accent }), { fs: 14, ls: 1.3 });
      box(s, 0.55, 5.8, 12.23, 1.1, '줄이는 방법', '기간·아동별 새 주소 · 가명 번호·상태 번호를 장부에서 빼고 구청 서명으로 대체 검토 · 허가형 체인 · 법률 검토(가명정보 분류, 파기 의무, 공개 체인의 국외 이전)', { fs: 13, ls: 1.05 });
    },
  },
  {
    id: 'B8', kw: '넷을 다시 확인', answer: '은행 서버가 6단계를 확인하고, 장부 규칙은 지급·결제 때 넷을 다시 확인', title: '검증 6단계와 장부 규칙이 거절하는 것', when: '교수 피드백 (2) "기술을 이해하나" · "체인이 정확히 무엇을 검증·강제하나" · "선택 공개가 어떻게 가능한가"',
    note: "영상 자막의 '다섯 번째 확인'은 ⑤ 폐기 여부다. 장부 두 단계는 읽기만 해서 수수료·기록이 없다.",
    draw(s) {
      const steps = [['발급기관 신뢰 목록', true], ['서명 · 유효기간', false], ['공개 항목이 서명된 원본에 있는가', false], ['제시한 사람이 주인인가 (보유자 키 · nonce · 받는 기관)', false], ['폐기 여부', true], ['요건 (급식 대상 · 대구 거주 · 가명 번호 · 아동 수)', false]];
      text(s, '은행이 증명을 받으면 확인하는 6단계', { x: 0.55, y: 1.72, w: 6.3, h: 0.3, fontSize: 13, bold: true, color: C.blue });
      steps.forEach(([t, on], i) => {
        const y = 2.05 + i * 0.44;
        card(s, 0.55, y, 6.3, 0.38);
        circleGlyph(s, 0.65, y + 0.04, 0.3, String(i + 1), on ? C.im : C.muted, C.white, 12);
        text(s, t, { x: 1.05, y, w: 4.6, h: 0.38, fontSize: 12.5, valign: 'middle' });
        // [장부] = 민트 알약(ink 글자 — 본편의 '여기를 보라' 강조색) · 은행 서버 = 회색 알약(ink 글자) — 13pt(예전 10.5)
        bChip(s, 5.62, y + 0.05, 1.15, 0.28, on ? '[장부]' : '은행 서버', on ? 'mint' : undefined);
      });
      card(s, 0.55, 4.72, 6.3, 1.04, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
      text(s, [{ text: '정정  ', options: { bold: true, color: C.accent, fontSize: 13 } }, // 정정 표시는 예전 상자 제목 크기(13pt) 그대로
        { text: '지급·결제 때 장부 규칙이 다시 확인하는 것은 넷뿐 — 폐기 · 서명키 신뢰 · 발급기관 활성 · 가명 번호 중복. 그것도 은행이 넘긴 값 기준. 서명·보유자·요건·금액은 은행 서버 검증에만 의존 ("오프체인 검증을 건너뛰어도 체인에서 막힌다"를 대체)', options: { color: C.ink } }],
      { x: 0.7, y: 4.76, w: 6.0, h: 0.96, fontSize: 11.5, lineSpacingMultiple: 1.05, valign: 'middle' });
      text(s, lines([
        ['SD-JWT ', '— 구청이 항목별 지문 목록에 서명해 일부만 보여도 서명이 유지됨. 표준 공저자 구현체(sd-jwt 0.10.4)와 양방향 교차 검증'],
        ['한계 ', '— 제시물끼리, 제시물과 가명 주소가 이어질 수 있음(같은 서명·키) · 지급 주소가 증명에 묶이지 않음 → KB-JWT에 지급 주소를 넣을 예정'],
        ['결제 ', '— 시민은 EIP-712 결제 의사에 서명만 하고, 은행이 제출하며 수수료를 냄'],
      ], { headColor: C.blue }), { x: 0.55, y: 5.84, w: 6.3, h: 1.04, fontSize: 11.5, lineSpacingMultiple: 1.05 });
      const errs = [['CredentialRevoked', '끝난 자격'], ['UntrustedIssuerKey', '폐기된 서명키(정지된 발급기관도)'], ['IssuerInactive', '정지된 발급기관(지급·재연결 때)'], ['AlreadyGranted', '같은 달 같은 가명 번호의 두 번째 지급'], ['MerchantNotAllowed', '목록 밖 · 정지된 가게'], ['ExceedsPerPaymentLimit', `1회 ${fmt(PER_PAY)}원 초과`], ['ProgramEnded', '사업 종료 뒤']];
      text(s, '장부 규칙의 거절 사유 — 이름과 뜻', { x: 7.1, y: 1.72, w: 5.68, h: 0.3, fontSize: 13, bold: true, color: C.accent });
      smallTable(s, errs.map(([a, b]) => [{ t: a, o: { fontFace: MONO, bold: true, color: C.accent, fontSize: 11 } }, b]), { header: false, fs: 12, table: { x: 7.1, y: 2.05, w: 5.68, colW: [2.45, 3.23], rowH: 0.4 } });
      text(s, [{ text: '종료 처리  ', options: { bold: true, color: C.ink } }, { text: '거절 사유가 아니라 함수 — 종료 뒤 남은 잔액은 burnExpired 로 누구나 장부상 소각(원화 반납은 체인 밖)', options: { color: C.ink } }], { x: 7.1, y: 4.95, w: 5.68, h: 0.55, fontSize: 11.5, lineSpacingMultiple: 1.1 });
      text(s, RF.ok ? `영상 자막 '다섯 번째 확인' = ⑤ 폐기 여부. 영상 회차의 거절은 미리 돌려 본 결과라 기록이 없지만, ${RF_MMDD} 보강에서 CredentialRevoked · MerchantNotAllowed 거절을 장부 기록(status 0)으로 남겼다(B10). 키 폐기·발급기관 정지·소각은 로컬 테스트로만 확인했다.` : "영상 자막 '다섯 번째 확인' = ⑤ 폐기 여부. 시험망에서 보인 것은 증명 폐기와 가맹점 정지다. 거절은 장부 규칙을 미리 돌려 본 결과라 규칙이 내지만, 장부에 보내지 않아 기록은 없다(Q11). 키 폐기·발급기관 정지·소각은 로컬 테스트로만 확인했다.", { x: 7.1, y: 5.55, w: 5.68, h: 1.32, fontSize: 11.5, color: C.ink, lineSpacingMultiple: 1.1 });
    },
  },
  {
    id: 'B9', kw: '기관마다 노드와 열쇠', answer: '공개 시험망은 누구나 확인하라고 고른 것 — 기관마다 노드와 열쇠가 있어야 DB와 다름', title: '공개 시험망(Amoy)과 대구체인 — 허가형이면 DB와 같은가', when: '"대구체인으로 가면 결국 시청 DB 아닌가" · "왜 Polygon인가" · 실현 가능성',
    note: '맺음말: 기관마다 자기 노드와 열쇠를 가져야 블록체인 의미가 남는다. 권한 분리를 먼저 하고, 대구체인 전환은 그 뒤에.',
    draw(s) {
      const rows = [['', 'Polygon Amoy (공개 시험망)', '대구체인 (허가형으로 가정)'],
        [{ t: '무엇', o: { bold: true } }, `공개 테스트넷(chain id ${SUM.chain_id}) · 누구나 Polygonscan으로 확인 · 시험 코인 무료`, '허가형 EVM으로 가정 · 접속 정보 대기'],
        [{ t: '좋은 점', o: { bold: true } }, '심사위원이 직접 확인할 수 있음', '연결성 노출 감소'],
        [{ t: '문제', o: { bold: true } }, '가명 주소 이력 공개 · 해외 노드 복제(국외 이전 해석 필요) · 실서비스용 아님', '한 기관이 노드를 다 돌리면 사실상 DB'],
        [{ t: '코드', o: { bold: true } }, '같은 Chain 클래스, RPC·chain id만 채움(docs/ADAPTERS.md)', 'EVM 호환은 가정 — 확인 전']];
      smallTable(s, rows, { fs: 14, hfs: 14, table: { x: 0.55, y: 1.75, w: 12.23, colW: [1.5, 6.0, 4.73], rowH: 0.7 } });
      box(s, 0.55, 5.4, 6.0, 1.45, '시연을 Amoy로 한 이유', '대구체인 접속 정보를 아직 못 받았고, 심사위원이 직접 확인할 수 있어서. 계약 소스 검증·공개는 아직 안 했다.', { fs: 14, ls: 1.1 });
      box(s, 6.75, 5.4, 6.03, 1.45, '맺음말', '기관마다 자기 노드와 열쇠를 가져야 블록체인 의미가 남는다 — 권한 분리를 먼저 하고, 대구체인 전환은 그 뒤에.', { fs: 14, ls: 1.1, fill: C.blueSoft });
    },
  },
  {
    id: 'B10', kw: RF.ok ? `시험망 ${SUM.tx_count}건 + 보강 ${RF.n}건` : `시험망 기록 ${SUM.tx_count}건`,
    answer: RF.ok ? `시험망 ${SUM.tx_count}건 + 보강 ${RF.n}건 — 서구청 계정 분리 · 장부 거절 ${RF.nRev}건 · 정산 1건` : `시험망 기록 ${SUM.tx_count}건은 누구나 조회 가능 — 영상은 별도 회차라 링크를 따로 준비`,
    title: RF.ok ? `시험망 기록 ${SUM.tx_count}건 + 보강 ${RF.n}건과 수수료` : `시험망 기록 ${SUM.tx_count}건과 수수료`,
    when: 'Q11 "정말 체인에 올렸나, 지금 보여 달라" · Q44 정부 지적 셋 · Q24 정산 · Q4 비용 · "재연결 두 번은 무엇인가" · "정지 1건은 누가 했나"',
    note: `질문이 오면 docs/deck/testnet_evidence.md 의 Polygonscan 링크를 연다(끝에 보강 회차 표). 영상 회차 해시 링크는 따로 준비한다(영상 프레임 기준 블록 ${VIDEO_RUN.blocks}). 공개 시험망 허용 목록에 모의 가맹점(정지된 곳 제외)이 결제 가능한 상태로 남아 있다(정지 예정). 기록을 다시 만들려면 CHAIN_MODE=rpc 시연 뒤 scripts/testnet_evidence.py. 표기 정정: '개인정보 검사 15/15' → '이벤트 인자 형식 검사 15/15'.${RF.ok ? ` 보강 회차(scripts/amoy_reinforce.py — docs/deck/testnet_reinforce.json): 키·서명 원문은 기록에 없다. 서구청 관리 계정 키는 운영 키에서 유도했다 — 장부 위 권한(주소)은 나뉘었지만 키 보관은 나뉘지 않았다. 거절 거래는 status 0 으로 블록에 남고 수수료(가스 ${fmt(RF.rev.gas_used)} · ${fmt(RF.sus.gas_used)})가 든다. 계약 소스를 공개하지 않아 Polygonscan 에는 거절 사유 이름 대신 Fail 과 원시 값(선택자 ${RF.rev.revert.selector} · ${RF.sus.revert.selector})이 보일 수 있다 — 열기 전에 말한다. 정지된 가게(${RF.j.merchants.suspended.address.slice(0, 10)}…)는 처음 배포한 서구 목록 밖, 시연 중 등록된 [모의] 가게다. 정상 가게 정산은 ${fmt(RF.stl.amount)}원(정산 대기액 0원이 됨).` : ''}`,
    draw(s) {
      const pick = RF.ok ? [0, 3, 6, 7, 8, 13] : [0, 2, 3, 6, 7, 8, 9, 12, 13];
      const rows = [['#', '기록', '가스', '트랜잭션 해시']];
      const tag = (i) => { const r = EV.rows[i]; if (!(r.counts || {}).MerchantUpdated || r.kind !== '가맹점 화이트리스트 반영') return ''; return i < FIRST_GRANT ? ' — 서구 실제' : ' — AI 시연용 모의'; };
      pick.forEach((i) => { const r = EV.rows[i]; rows.push([{ t: String(i + 1), o: { color: C.muted, align: 'center' } }, r.label + tag(i), { t: fmt(r.gas_used), o: { align: 'right' } }, { t: shortHash(r.hash), o: { fontFace: MONO, fontSize: 10.5, color: C.muted } }]); });
      text(s, `Polygon Amoy · ${DEPLOY_DATE} ${EV_FIRST}~${EV_LAST} KST · ${SUM.tx_count}건 중 대표 ${pick.length}건`, { x: 0.55, y: 1.7, w: 7.3, h: 0.3, fontSize: 12, bold: true, color: C.ok });
      const rh = RF.ok ? 0.3 : 0.36, ty = 2.03;
      smallTable(s, rows, { fs: 11, colOpts: { 0: { align: 'center' }, 2: { align: 'right' } }, table: { x: 0.55, y: ty, w: 7.3, colW: [0.4, 3.95, 1.2, 1.75], rowH: rh } });
      if (RF.ok) {
        // 보강 회차 — 같은 배포. 거절 2건(R6·R7)은 status 0 으로 블록에 남은 장부의 거절 — 설계대로 막은 것이라 B5·B18 처럼 '정상' 초록 굵은 글자(줄 면은 흰색 그대로)
        const ry = ty + rows.length * rh + 0.12;
        text(s, `보강 ${RF.date} ${RF.t0}~${RF.t1} KST · 같은 배포 · ${RF.n}건(성공 ${RF.nOk} · 거절 ${RF.nRev}) 중 5건`, { x: 0.55, y: ry, w: 7.3, h: 0.3, fontSize: 12, bold: true, color: C.blue });
        const R = (x, lab, res, col) => {
          const f = {};
          return [{ t: `R${RF.j.steps.indexOf(x) + 1}`, o: Object.assign({ color: C.muted, align: 'center' }, f) }, { t: lab, o: f }, { t: res, o: Object.assign({ color: col || C.ink, bold: !!col, fontSize: 10.5 }, f) }, { t: shortHash(x.hash), o: Object.assign({ fontFace: MONO, fontSize: 10.5, color: C.muted }, f) }];
        };
        const rrows = [['#', '기록', '결과', '트랜잭션 해시'],
          R(RF.setc, '서구청 관리 계정 교체(대구시 역할)', '성공'),
          R(RF.rvk, '새 서구청 계정이 증명 폐기', '성공'),
          R(RF.rev, '폐기된 증명으로 결제', `거절 · ${RF.rev.revert.error}`, C.ok),
          R(RF.sus, '정지된 [모의] 가게로 결제', `거절 · ${RF.sus.revert.error}`, C.ok),
          R(RF.stl, `정상 가게 정산 ${fmt(RF.stl.amount)}원`, '성공')];
        smallTable(s, rrows, { fs: 11, colOpts: { 0: { align: 'center' } }, table: { x: 0.55, y: ry + 0.32, w: 7.3, colW: [0.4, 2.75, 2.4, 1.75], rowH: 0.3 } }); // 끝 6.37 — 아래 계약 주소 줄(6.42)과 띄움
      }
      text(s, `CredentialRegistry ${SUM.registry} · PurposeVoucher ${SUM.voucher} · 체인에서 직접 읽음(docs/deck/testnet_evidence.js${RF.ok ? ' · testnet_reinforce.json' : ''})`, { x: 0.55, y: 6.42, w: 7.3, h: 0.5, fontSize: 10, color: C.muted, lineSpacingMultiple: 1.0 });
      // 오른쪽 상자 넷 — 제목 줄 대신 본문 앞 굵은 머리(상자마다 0.38in 절약, '위 표에 없음'까지 상자 안)
      const ibox = (y, h, head, body, headColor, fill) => {
        const L = lines([[`${head}  `, body]], { headColor });
        L[0].options.fontSize = 13; // 머리(정직 표기 포함)는 예전 상자 제목 크기 13pt — 본문은 11.5pt
        box(s, 8.05, y, 4.73, h, null, L, Object.assign({ fs: 11.5, ls: 1.05 }, fill ? { fill } : {}));
      };
      ibox(1.7, 1.35, '구성', `배포·초기 설정 ${SETUP_ROWS.length}건(배포 2, 서구청 등록 1, 서구 가맹점 ${SEOGU_SHOPS}곳 등록 ${SEOGU_REG_TX}) + 시연 중 ${SUM.tx_count - SETUP_ROWS.length}건. '정지' 1건(14번)은 은행이 AI 권고를 보고 누른 가맹점 정지. 재연결 2건(11·15번)은 서버 재시작 뒤 — ${RT.nA}번은 구청이 폐기한 증명의 잔액을 은행 혼자 이음(B5)`, C.blue);
      if (RF.ok) ibox(3.12, 1.25, '보강에서 나뉜 것 · 아직 아닌 것', `대구시 역할이 서구청 관리 계정을 바꾼 뒤, 운영 계정의 폐기 시도는 ${RF.chk.result}(eth_call). 서구청 키는 운영 키에서 유도 — 장부 권한만 분리. ${RF_STILL}(governor · operator)`, C.blue, C.blueSoft);
      const vy = RF.ok ? 4.44 : 3.12, vh = RF.ok ? 1.15 : 1.4;
      ibox(vy, vh, '영상은 별도 회차', `${VIDEO_RUN.time}, 블록 ${VIDEO_RUN.blocks}(영상 프레임 기준) — 잔액 재연결 · 결제(가스 ${fmt(VIDEO_RUN.payGas)}) · 자격 종료 · 모의 가맹점 등록 2 · 가맹점 정지. 위 표에 없음`, C.accent, C.soft);
      const gy = vy + vh + 0.07;
      ibox(gy, 6.81 - gy, '가스 실측(종류마다 1건)', `결제 ${fmt(PAY_GAS)} · 지급 ${fmt(GRANT_GAS)} · 폐기 ${fmt(REVOKE_GAS)} · 재연결 ${fmt(REBIND_GAS)} · 가맹점 정지 ${fmt(SUSPEND_GAS)}${RF.ok ? ` · 정산 ${fmt(RF.stl.gas_used)} · 거절 ${fmt(RF.sus.gas_used)}~${fmt(RF.rev.gas_used)}` : ''} · 서구 ${SEOGU_SHOPS}곳 등록 ${fmt(SEOGU_REG_GAS)}(전체의 ${(SEOGU_REG_GAS / SUM.total_gas * 100).toFixed(1)}%, 사업당 한 번)`, C.blue);
    },
  },
  {
    id: 'B11', kw: `약 ${man(PAY_GAS)} 가스`, answer: `결제 한 건 약 ${man(PAY_GAS)} 가스 — 수수료는 은행이 대신 내는 설계(합의 전), 원화 환산·비교는 B20`, title: '가스 실측과 재배포 조건 — 누가 내나', when: '"다시 올리면 얼마나 드나" · Q4 보조(가스 실측·재배포 조건만 — 원화 환산·현행 수수료 비교는 B20)',
    note: `가스는 기록 수수료의 단위다. 원화 환산과 현행 수수료 비교는 B20(단위 경제성)으로 넘긴다 — 여기서는 가스 실측과 재배포 조건만. POL 값은 B20 과 같은 ${PRICE_DATE} 단가(${GWEI} gwei) 기준.`,
    draw(s) {
      const kp = [
        // 줄은 정해서 끊는다(같은 글자) — 수와 단위, 괄호가 줄 끝에서 갈리지 않게
        [`약 ${POL(PAY_GAS).toFixed(4)} POL`, `≈ ${BD.pay_krw} · 결제 1건(${fmt(PAY_GAS)} 가스)\n— B20 과 같은 단가`],
        [`약 ${POL(SETUP_GAS).toFixed(2)} POL`, `≈ ${Math.round(chainKrw(SETUP_GAS))}원 · 배포·초기 설정 ${(SETUP_GAS / 1e6).toFixed(1)}M 가스\n(사업당 1회)`],
        [`약 ${POL(DAEGU_REG_GAS).toFixed(1)} POL`, `≈ ${fmt(Math.round(chainKrw(DAEGU_REG_GAS)))}원 · 대구 전체 ${DAEGU_SHOPS}곳 등록\n≈ ${(DAEGU_REG_GAS / 1e8).toFixed(2)}억 가스\n(서구 등록 가스에서 단순 외삽)`],
      ];
      // 큰 숫자 타일 셋(본편 heroNumber 꼴) — 첫 타일(결제 1건 = 한 줄 답이 읽는 값)만 민트 테두리 · 값 28pt(예전 24) · 이름 줄 14pt(예전 13)
      kp.forEach(([big, lab], i) => bKpi(s, 0.55 + i * 4.13, 1.7, 3.97, 1.5, big, lab, { key: i === 0 }));
      bSource(s, `계산식: 비용 = 가스 × ${GWEI} gwei(기본료 ${D1(GWEI - bizv('K-F06'))} + 우선순위 ${bizv('K-F06')}) × POL ${POL_KRW}원 — ${PRICE_DATE} 스냅샷, B20 과 같은 기준 · 원화 환산과 현행 수수료 비교는 B20`, { x: 0.55, y: 3.26, w: 12.23, h: 0.44 }); // 11 → 12(두 줄 자리 — 아래 상자 3.72 앞에서 끝)
      box(s, 0.55, 3.72, 6.0, 1.65, '누가 내나', '수수료는 시민이 아니라 집행 금융기관이 대신 낸다 → 운영비는 집행기관 몫. 대신 집행·대납·정산을 맡아 지자체 제휴와 고객 접점을 넓힐 수 있다고 본다(제안요약서의 사업 가설 — 금융기관과 합의 전). 운영료는 운영 은행 컨소시엄이 받고 저희는 기술 공급사로 나눔(배분율 합의 전) — B21.', { fs: 12.5 });
      box(s, 6.75, 3.72, 6.03, 1.65, '정정', `제안요약서의 '결제 약 11만 · 지급 약 20만 가스'는 로컬 값, '등록 가스 85%'는 모의 가맹점 포함 값이다. 시험망 실측은 결제 ${fmt(PAY_GAS)} · 지급 ${fmt(GRANT_GAS)}.`, { fs: 12.5, fill: C.soft, tcolor: C.accent });
      box(s, 0.55, 5.5, 12.23, 1.35, '시험망 재배포', `운영 지갑 ${OPERATOR_POL}, 배포 스크립트는 ${MIN_DEPLOY_POL} POL 미만이면 거부한다 → 시험용 코인을 확보하기 전에는 로컬 시험으로 검증한다(영상은 다시 찍지 않고 정정판으로 고침 — Q39). 원화 환산과 현행 수수료 비교는 B20(단위 경제성)에 있다.`, { fs: 12.5 });
    },
  },
  {
    id: 'B12', kw: '후보 안에서만', answer: 'AI는 미리 넣어 둔 후보 안에서만 고름 — 최종 자격은 담당 부서가 확인', title: 'AI ① 복지 매칭 — 어떻게 믿을 수 있나', when: 'Q9 "AI가 엉뚱한 복지를 알려 주면" · "사연을 외부 AI에 보내도 되나"',
    note: '최종 자격은 담당 부서가 확인한다. 사연은 매칭 요청에만 쓰이고 증명 항목·장부에는 들어가지 않는다.',
    draw(s) {
      // 01_match_wallet.png 828 × 2270 → 위쪽 1,448px
      cropImg(s, '01_match_wallet.png', 828, 2270, { x: 0, y: 0, w: 828, h: 1448 }, { x: 0.55, y: 1.7, w: 3.0, h: 4.75 }, { top: true, left: true }); // 아래 캡션과 왼쪽 끝을 맞춤
      bSource(s, '시민 지갑 · 지원 찾기 (규칙 기반 화면)', { x: 0.55, y: 6.5, w: 3.0, h: 0.45 }); // 오른쪽 상자(3.55~) 앞에서 끝 · 11.5 → 12(두 줄 자리)
      const flow = [
        ['규칙으로 후보를 좁힘', '지역 · 생애주기 · 가구 상황'],
        ['Claude가 후보 안에서만 고름', `${MATCH_MODEL}(app/matching.py) · 구조화 출력 — 쉬운 이유와 서비스마다 보여 줄 최소 사실`],
        ['목록 밖 서비스는 버림', '금액 · 선정 기준은 추측하지 않음'],
        ['요구 항목은 고정 목록으로 제한', '→ 결과가 지갑의 기본 공개 선택이 됨'],
        ['키가 없거나 실패하면 규칙 기반', "화면에 '규칙 기반' 표시 — 시연 녹화와 공개 시연 서버(키 없음)도 규칙 기반"],
        [`복지서비스 목록은 샘플 ${WELFARE_N}건(가상 요약 · 복지로 API 형식)`, 'API 키 적용 전'],
      ];
      flow.forEach(([h, b], i) => {
        const y = 1.7 + i * 0.66;
        // 그림이 2.72in 폭(0.55~3.27)이라 오른쪽 열을 3.55 에서 시작 — 홈통 0.28in(다른 보조 장과 비슷하게)
        card(s, 3.55, y, 9.23, 0.58);
        circleGlyph(s, 3.67, y + 0.1, 0.38, String(i + 1), C.im, C.white, 12);
        text(s, [{ text: h + '  ', options: { bold: true, fontSize: 14 } }, { text: b, options: { color: C.muted, fontSize: 13 } }], { x: 4.20, y, w: 8.45, h: 0.58, fontSize: 13, valign: 'middle', lineSpacingMultiple: 1.0 });
      });
      // 빨간 상자 — 실제 호출 기록이 없다는 것을 숨기지 않는다: 매칭 호출은 앱 원장(var/, gitignore)에 남고 저장소에는 없다(위 must — app/matching.py ledger=app_ledger_path)
      box(s, 3.55, 5.72, 9.23, 1.13, null, `최종 자격은 담당 부서가 확인한다. 사연은 매칭 요청에만 쓰이고 증명 항목·장부에는 들어가지 않는다. 키가 있으면 외부 AI로 보내므로 실서비스 전에 동의·위탁 검토가 필요하다. 매칭 호출은 앱 원장(var/, 저장소 밖)에 남고 저장소에는 실제 호출 기록이 없다 — Claude 경로는 모의 응답 시험(tests/test_matching.py)으로만 확인.\n근거: app/matching.py · README.md · 제안요약서 2쪽 기능①`, { fs: 12.5, ls: 1.05, fill: C.soft });
    },
  },
  {
    id: 'B13', kw: '모두 팀의 가정', answer: `가상 가게 ${N_SIM_SHOPS}곳의 한 달을 ${SEEDS}번 새로 만듦 — 설정은 모두 팀의 가정`, title: 'AI ② 가상의 한 달 — 합성 데이터를 만든 방법', when: '교수 피드백 (3) 합성 데이터 · "가짜 데이터를 어떻게 만들었나" · "30개월 데이터인가"',
    note: `'가맹점 ${N_SIM_SHOPS}곳'과 '부정 ${FR_ALL}건'은 숫자만 같다. 부정 ${FRAUD_PER_MONTH}곳 × ${SEEDS}번 = ${FR_ALL}건.`,
    draw(s) {
      const rows = [['항목', '설정 (모두 실측이 아닌 팀의 가정 — app/fraud.py)'],
        ['가맹점', `${N_SIM_SHOPS}곳 (음식점 ${N_REST} + 편의점 ${N_CONV}, 가상 동네 12)`],
        ['가구', `${N_HH}가구, 아동 1·2·3명 50:35:15`],
        ['금액', `월 ${fmt(MONTHLY)}원 × 아동 수, 1회 ${fmt(PER_PAY)}원(시연 설정값)`],
        ['단골', '음식점 3 + 편의점 1 (부정 가게는 단골에서 뺌)'],
        ['결제 횟수', '가구당 월 12~22회'],
        ['결제 시각', '음식점 11:36~13:30, 17:42~19:24 · 편의점 6개 시간대'],
        ['정상인데 비슷한 행동', '다자녀 연속 결제 60% · 편의점 추가 결제 10% · 디저트 4%'],
        ['평소 소비', '지원금의 50~90%'],
      ];
      smallTable(s, rows, { fs: 13, hfs: 13, colOpts: { 0: { bold: true } }, table: { x: 0.55, y: 1.7, w: 7.4, colW: [2.1, 5.3], rowH: 0.42 } });
      box(s, 8.15, 1.7, 4.63, 2.5, '숫자 읽는 법', lines([
        `한 달마다(시드마다) ${FRAUD_PER_MONTH}곳에 부정(카드깡 2 · 쪼개기 1 · 월말 1)`,
        `한 달을 ${SEEDS}번 새로 만듦 — 시드 ${SEEDS}, ${SEEDS}개월 아님`,
        `부정 ${FRAUD_PER_MONTH}곳 × ${SEEDS} = ${FR_ALL}건`,
        `정상 판정 약 ${Math.round(NON_FRAUD_EVALS / SEEDS)}곳 × ${SEEDS} = ${fmt(NON_FRAUD_EVALS)}번`,
        `'가맹점 ${N_SIM_SHOPS}곳'과 '부정 ${FR_ALL}건'은 숫자만 같음`,
      ]), { fs: 14, ls: 1.05, tfs: 14 });
      text(s, [{ text: '공식 집계와 비교(정상 결제만 · 합성 데이터 기준 · 공식은 전국)', options: { bold: true, color: C.blue, breakLine: true } },
        { text: `아동당 월 식수 환산 ${f2(calN('meals_per_child_month', 'default'))}끼 vs ${f2(calRow('meals_per_child_month').official.value)}끼 · 심야 결제(금액) ${pct1(calN('night_amount_share', 'default'))} vs ${pct1(calRow('night_amount_share').official.value)} · 미사용 ${pct1(calN('unspent_share', 'default'))} vs ${pct1(calRow('unspent_share').official.value)} — 범위·기간과 보정 프로필은 B24`, options: { color: C.ink } }],
        { x: 0.55, y: 5.6, w: 7.4, h: 1.3, fontSize: 14, lineSpacingMultiple: 1.0, valign: 'top' });
      // '지도학습보다 낮았다'를 '그래서 안 쓴다'의 근거로 읽히지 않게 — 라벨이 없어서 못 쓰는 것이고, 라벨이 생기면 지도 모델이 더 높다(B24 · B26)
      box(s, 8.15, 4.32, 4.63, 2.6, '왜 지도학습 분류기가 아닌가', `초기 사업엔 정답 라벨이 없다. 합성 정답으로 배우면 심은 패턴만 외운다 — B26 의 지도 모델은 교차검증 PR AUC ${f2(LH.lofo_pooled.sup_hgb.ap)}이지만 합성·근접 분포 안의 값이라 운영에 넣지 않았다. 외부 라벨 데이터에서는 지도학습이 우리 방법보다 높았으니(${f2(X_LR.ap)} vs ${f3(X_OURS.ap)}, B24) 담당자 확인 라벨이 쌓이면 지도 모델을 더한다.`, { fs: 14, ls: 1.05, tfs: 14, fill: C.blueSoft });
    },
  },
  {
    id: 'B14', kw: '수법은 팀의 가정', answer: '부정 셋(카드깡·쪼개기·월말)과 정상 함정 둘을 심음 — 수법은 팀의 가정', title: 'AI ② 심은 수법 3가지와 함정 2곳', when: '교수 피드백 (3) 부정 패턴 · "어떤 부정을 가정했나" · "정상 가게를 잘못 잡지 않나"',
    note: '수법은 팀이 가정해 만든 것이다. 실제 적발 사례에서 가져왔다는 근거는 없다고 먼저 말한다.',
    draw(s) {
      const pl = FS.benign_edge_levels;
      const pop = pl.popular_lunch || {}, night = pl.night_convenience || {};
      const rows = [['수법', '어디 · 얼마나', '모양'],
        [{ t: '카드깡', o: { bold: true, color: C.accent } }, '음식점 2곳 · 한 달 7~9번', '매번 4~6가구가 14:30 · 15:12 · 16:00 · 21:00 · 22:18 중 한 시각부터 약 8분 안에 9,000원씩'],
        [{ t: '한도 쪼개기', o: { bold: true, color: C.accent } }, '음식점 1곳 · 11~15가구', '식사 시간(12:06 · 12:30 · 18:18)에 2~3번 연달아(앞 두 번 9,000원)'],
        [{ t: '월말 몰아 쓰기', o: { bold: true, color: C.accent } }, '편의점 1곳 · 20~28가구', '마지막 이틀 중 하루에 30~90분 간격으로 한도 결제, 잔액이 1,000원 아래가 될 때까지'],
        [{ t: '함정: 학교 앞 인기 분식집', o: { bold: true, color: C.ok } }, '60가구 단골 추가', `${SEEDS}번 중 정지 권고 0 (정상 ${pop['정상'] || 0} · 참고 ${pop['참고'] || 0})`],
        [{ t: '함정: 24시 편의점', o: { bold: true, color: C.ok } }, '방문 45%가 심야', `${SEEDS}번 모두 '확인 필요'(${night['확인 필요'] || 0}/${SEEDS}), 정지 권고는 아님 — 다른 편의점의 심야 결제가 0%라 설계상 당연한 결과 · 보정 프로필에서는 ${Object.entries(aiCond('profile_official').benign_edge_levels.night_convenience).map(([k, v]) => `${k} ${v}`).join(' · ')}`],
      ];
      // 13pt — '모양' 열을 넓혀(7.23) 월말 줄이 한 줄에 들어가게
      smallTable(s, rows, { fs: 13, hfs: 13, table: { x: 0.55, y: 1.75, w: 12.23, colW: [2.45, 2.55, 7.23], rowH: [0.45, 0.72, 0.72, 0.72, 0.72, 0.8] } });
      card(s, 0.55, 5.98, 12.23, 0.88, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
      text(s, `주의: 수법은 팀이 가정해 만든 것이고, 실제 적발 사례에서 가져왔다는 근거는 없다. 코드 설명 문구 '평소의 3배'는 실제 코드와 다르다(점심 결제가 다른 음식점 중앙값의 약 ${BENIGN_RATIO.toFixed(0)}배 — calibration.json). 특징을 보지 않은 별도 AI 세션이 만든 새 수법 ${RT_N}종(블라인드 레드팀)은 B25.`, { x: 0.8, y: 5.98, w: 11.8, h: 0.88, fontSize: 13, color: C.accent, valign: 'middle', lineSpacingMultiple: 1.1 });
    },
  },
  {
    id: 'B15', kw: '규칙이 정함', answer: `정지 권고는 규칙이 정함(IF 조건을 빼도 ${ABL_N}개 조건 그대로) — 이상 점수는 순위`, title: 'AI ② 판정 방법 — 규칙이 정하고, 이상치 점수는 순위를 정한다', when: 'Q6 "그게 AI인가" · "Isolation Forest를 빼면?" · Q8 책임 · 교수 피드백 (3)',
    note: `IF 조건을 뺀 비교(docs/ai/ablation_if.json — scripts/eval_if_ablation.py, 탐지기는 그대로이고 '규칙만' 판은 비교용): 합성 ${ABL_S.conditions}·레드팀 ${ABL_R.conditions}조건 모두 정지 권고·검토 목록이 같다(합성 정지 권고 ${fmt(ABL_S.suspend_tp.current)}/${fmt(ABL_S.positives)} · 오권고 0). 규칙을 채운 가맹점은 모두 이미 IF 상위 ${IF_PCT} 안이었다(최저 백분위 ${ABL_S.rule_eligible_min_anomaly_pct}) — 그래서 IF 조건이 '안전장치'로 걸린 적은 합성 데이터에서 없다. IF 의 몫은 순위: 운영 순서 PR AUC 중앙값 ${f2(ABL_S.ap_median.current)} → IF 를 빼면 ${f2(ABL_S.ap_median.rule_only)}, 숨김 10% ${f2(ABL_AP10[0])} → ${f2(ABL_AP10[1])}(규칙 점수만 ${f2(AM_C10.auc.rule.ap)}과 다른 셈)(차이 구간이 0을 벗어난 조건 ${ABL_S.conditions_ap_diff_ci_excludes_0.length}/${ABL_S.conditions}). 다만 '참고'(IF 상위인데 이유 없음)는 검토 목록에 오르지 않아 그 순위가 지금 운영에 거의 쓰이지 않는다 — 숨김 10%에서 부정 ${ABL_NOTE_FRAUD}곳이 '참고'에 머문다. 모두 합성 데이터 기준(순환 평가). '이유 2개'는 독립된 증거가 아니다.\n개발 이력(물으면): 비율 특징만 쓰면 위장 때 35/120 → 건수 특징 추가 · 인기 분식집이 30번 중 12번 정지 권고 → 규모 보정과 증거 2개 · 정상 검토 월 7.5곳 → 참고 등급 분리 · 8,900원 쪼개기 → 아동 수 특징(B17).`,
    draw(s) {
      const B = (t) => ({ t, o: { bold: true } });
      const rows = [['단계', '내용'],
        [B('① 가맹점별 특징'), `${N_COUNT_FEATURES}개. 입력은 가명 주소·가맹점·금액·시각\n+ 업종 + 공개된 아동 수. 결제 ${MIN_TX}건 미만은 판정 안 함`],
        [B('② 같은 업종 안에서만 비교'), '비율은 중앙값에서 얼마나 튀는지(강건 z — 반 학생 키 줄 세우기), 건수는 규모 대비 기대 건수 초과'],
        [B("③ z ≥ 4이고 최소 기준을\n넘으면 '이유'"), '이유마다 사람이 읽을 수 있는 문장으로 화면에 붙임'],
        [B('④ 등급'), `정지 권고 = 이상 점수(Isolation Forest) 그 달 상위 ${IF_PCT}\n그리고 (이유 2개 이상 또는 결정적 이유 1개, z ≥ 8)\n확인 필요 = 이유 1개 이상 · 참고 = 이상 점수 상위 ${IF_PCT}만`],
      ];
      smallTable(s, rows, { fs: 12, hfs: 12, table: { x: 0.55, y: 1.7, w: 7.4, colW: [2.05, 5.35], rowH: [0.34, 0.6, 0.6, 0.52, 0.84] } });
      box(s, 0.55, 4.72, 7.4, 2.2, 'Isolation Forest(이상 점수)가 하는 일', `IF 조건을 빼 봐도 ${ABL_N}개 조건의 정지 권고가 한 건도 안 바뀜(합성 ${fmt(ABL_S.suspend_tp.current)}/${fmt(ABL_S.positives)} · 오권고 0) — IF 의 몫은 순위: 숨김 10% 운영 순서의 PR AUC ${f2(ABL_AP10[0])} → IF 를 빼면 ${f2(ABL_AP10[1])}(등급 + 규칙 점수 — 오른쪽 '규칙 점수만 ${f2(AM_C10.auc.rule.ap)}'과 다른 셈, ablation_if.json). 단 '참고' 등급은 검토 목록 밖이라 숨김 10%의 부정 ${ABL_NOTE_FRAUD}곳이 거기 머문다. 문턱(${MIN_TX}건, z 4·8, ${IF_PCT})은 팀의 정책 값.`, { fs: 14, tfs: 14, ls: 1.05 });
      box(s, 8.15, 1.7, 4.63, 2.98, '기본 결과 (합성 데이터 기준)', lines([
        `부정 ${FS.fraud_recommended} (카드깡 ${FS.by_pattern.card_cashing}, 쪼개기 ${FS.by_pattern.split_payment}, 월말 ${FS.by_pattern.month_end_drain})`,
        `정상 정지 권고 ${FALSE_RECS}/${fmt(NON_FRAUD_EVALS)} · 확인 필요 월 ${REVIEWS_PER_MONTH}곳\n(1곳은 심은 24시 편의점) · 참고 월 ${STRESS_ALL[0].normal_notes_per_month}곳`, // '(1' / '곳은'으로 갈라지지 않게 괄호 앞에서 줄바꿈
      ]), { fs: 14, tfs: 14, ls: 1.05 });
      // PR AUC 세 점수(예전 '규칙·AI·운영 순서' 한 줄)를 머리 붙은 작은 표로 — 같은 변수 · IF 상자의 "오른쪽 '규칙 점수만 …'"이 이 열 머리
      smallTable(s, [['PR AUC', '규칙 점수만', 'AI 점수만', '운영 순서'],
        ['숨기고 10분의 1', f2(AM_C10.auc.rule.ap), f2(AM_C10.auc.anomaly_pct.ap), f2(lvl(AM_C10).ap)],
        ['새 수법', f2(RT_HA.rule.ap), f2(RT_HA.anomaly_pct.ap), f2(RT_HA.level.ap)]],
      { fs: 11.5, hfs: 11.5, colOpts: { 1: { align: 'center' }, 2: { align: 'center' }, 3: { align: 'center' } },
        table: { x: 8.3, y: 3.3, w: 4.33, colW: [1.45, 0.96, 0.96, 0.96], rowH: [0.4, 0.28, 0.28] } });
      text(s, '(합성 데이터 기준, B23·B25)', { x: 8.3, y: 4.32, w: 4.33, h: 0.22, fontSize: 12, color: C.muted }); // 단서는 muted 면 12pt 이상
      box(s, 8.15, 4.8, 4.63, 2.12, '사람의 역할', "AI에는 장부 권한이 없고, 담당자가 '확인했음'을 눌러야 가맹점 정지가 기록된다.\n한계: 확인 메모가 고정 문구 · 정지 근거가 해제 때 지워짐 · 녹화 모드는 1순위 자동 선택 · 소명은 은행 콘솔 접수 칸만(절차는 기관 검증 전)", { fs: 14, tfs: 14, ls: 1.05, fill: C.soft, tcolor: C.accent }); // 소명 접수 칸은 구현(7번 띠 · 9번 ④ · Q8) — '절차 없음'이라 하지 않는다
    },
  },
  {
    id: 'B16', kw: `${FR_ALL}건 중 ${ST10_REC}건`, answer: `숨길수록 놓침 — 10%에서 정지 권고 ${FR_ALL}건 중 ${ST10_REC}건, 모두 월말 몰아 쓰기`, title: 'AI ② 위장 시험 전체 표 — 숨기면 어디까지', when: 'Q5 "120/120은 당연하지 않나" · 교수 피드백 (3) 위장 · "10%에서 28건은 무엇을 잡은 것인가"',
    note: `10%의 ${ST10_REC}건이 모두 월말인 것은 탐지기가 강해서가 아니라 가구마다 잔액을 다 쓰게 한 주입 방식 때문이다.`,
    draw(s) {
      const hdr = ['', ...STRESS_ALL.map((r) => `${Math.round(r.intensity * 100)}%`)];
      const row = (name, f) => [{ t: name, o: { bold: true } }, ...STRESS_ALL.map((r) => ({ t: f(r), o: { align: 'center' } }))];
      const rows = [hdr,
        row('정지 권고', (r) => r.fraud_recommended),
        row('확인 필요 이상', (r) => r.fraud_flagged_any),
        row('참고 포함', (r) => r.fraud_flagged_incl_note),
        row(' · 카드깡 정지 권고', (r) => r.by_pattern.card_cashing),
        row(' · 쪼개기 정지 권고', (r) => r.by_pattern.split_payment),
        row(' · 월말 정지 권고', (r) => r.by_pattern.month_end_drain),
        row('정상 정지 권고', (r) => String(r.false_recommendations)),
        row('정상 확인 필요(월)', (r) => `${r.normal_reviews_per_month}곳`),
        row('정상 참고(월)', (r) => `${r.normal_notes_per_month}곳`),
        row('ROC AUC (운영 순서)', (r) => f2(lvl(aiCond(`camo_${Math.round(r.intensity * 100)}`)).roc)),
        row('PR AUC(AP) (운영 순서)', (r) => f2(lvl(aiCond(`camo_${Math.round(r.intensity * 100)}`)).ap)),
      ];
      // 10% 열 = 한 줄 답이 읽는 칸(정지 권고 28/120 · 월말 28/30) — 머리는 빨강, 두 칸은 ANS_RED
      const k10 = STRESS_ALL.findIndex((r) => Math.round(r.intensity * 100) === 10) + 1;
      if (k10 > 0) {
        rows[0][k10] = { t: hdr[k10], o: { color: C.accent } };
        ['정지 권고', ' · 월말 정지 권고'].forEach((lab) => {
          const r = rows.find((rr) => rr[0].t === lab);
          r[k10] = { t: r[k10].t, o: Object.assign({ align: 'center' }, ANS_RED) };
        });
      }
      const cc = { align: 'center' };
      text(s, '위장 = 부정 가게마다 정상 가구 40곳을 단골로 붙이고 부정 규모를 줄임(카드깡은 몰림 횟수, 쪼개기·월말은 참여 가구 수)', { x: 0.55, y: 1.72, w: 12.23, h: 0.3, fontSize: 12.5, color: C.ink });
      smallTable(s, rows, { fs: 12, hfs: 12, colOpts: { 1: cc, 2: cc, 3: cc, 4: cc, 5: cc }, table: { x: 0.55, y: 2.08, w: 7.3, colW: [2.3, 1.0, 1.0, 1.0, 1.0, 1.0], rowH: 0.305 } });
      bSource(s, `출처: docs/fraud_eval.json(건수) · docs/ai/metrics.json(AUC · PR 무작위 ${f2(AM_C10.prevalence)}) · 시드 ${SEEDS}`, { x: 0.55, y: 5.8, w: 7.3, h: 0.26 }); // 10.5 → 12
      box(s, 8.05, 2.08, 4.73, 1.5, '수법별로 보면', `쪼개기가 먼저 무너짐(50%에서 ${stressAt(0.5).by_pattern.split_payment}, 30%에서 ${stressAt(0.3).by_pattern.split_payment}). 카드깡은 20%에서 ${stressAt(0.2).by_pattern.card_cashing}, 10%에서 ${ST10.by_pattern.card_cashing}(검토 목록 ${ST10.by_pattern_flagged_any.card_cashing}). 월말은 10%에서도 ${ST10.by_pattern.month_end_drain} — 주입 방식 때문`, { fs: 13, ls: 1.05 });
      box(s, 8.05, 3.66, 4.73, 2.30, '순환 평가인 이유', `같은 팀이 패턴과 특징을 만듦 · 기본 조건이 쉬움(부정 가게에 정상 손님 0, 정상 음식점 식사 시간 밖 결제 0%) · 문턱을 같은 시드로 맞춰 보류 시드가 없음 · ${FALSE_RECS}/${fmt(NON_FRAUD_EVALS)}의 95% 정확 구간 상한 ${(op(AM_BASE, 'suspend').fpr_ci_exact[1] * 100).toFixed(2)}%(합성 세계 안에서만). 블라인드 레드팀(B25): 특징을 보지 않은 별도 AI 세션이 만든 새 수법은 ${korN(RT_N)} 중 ${korN(RT_HIT)}만 검토 목록`, { fs: 12.5, ls: 1.08, fill: C.soft, tcolor: C.accent });
      box(s, 0.55, 6.08, 12.23, 0.8, null, lines([['의미하는 것 ', '놓치기 시작하는 경계선.   '], ['의미하지 않는 것 ', `실제 부정이 이렇게 섞인다는 뜻(40가구도 가정). '참고'까지 넓히면 ${ST10.fraud_flagged_incl_note}이지만 정상 가게도 월 약 ${(ST10.normal_reviews_per_month + ST10.normal_notes_per_month).toFixed(1)}곳을 봐야 함`]]), { fs: 12, ls: 1.05 });
    },
  },
  {
    id: 'B17', kw: `${EVA_OLD.split_reviewed} → 아동 수로 ${EVA_NEW.split_reviewed}`, answer: `8천 원대 쪼개기는 처음 ${EVA_OLD.split_reviewed} → 아동 수로 ${EVA_NEW.split_reviewed} 검토 · 결제 차단은 기각`, title: 'AI ② 피해 가는 수법과 결제 차단을 기각한 이유', when: 'Q7 "기준을 알면 피해 가지 않나" · "왜 장부 규칙으로 막지 않고 AI로 하나" · 교수 피드백 (3)',
    note: '이 수치는 합성 거래 모의 실험이고, 정상 행동 비율은 팀의 가정이다(특히 방문 시각을 독립으로 뽑은 가정에 크게 좌우됨).',
    draw(s) {
      text(s, `맹점: 건수 특징이 ${fmt(PER_PAY)}원 결제를 기준으로 세서, 8,000~8,900원으로 쪼개면 정지 권고·확인 필요가 ${SEEDS}번 중 0번이었다. 추가한 것: 같은 수급자의 15분 안 결제를 '한 자리'로 묶고, 아동 수보다 많은 한도 결제와 '아동 수 × ${fmt(PER_PAY)}원 × 1.2' 초과를 셈(아동 수는 지급 때 이미 공개되는 값).`, { x: 0.55, y: 1.7, w: 12.23, h: 0.78, fontSize: 12.5, color: C.ink, lineSpacingMultiple: 1.1 });
      const cond = [['evasive', '기본', '회피 · 위장 없음'], ['evasive', '위장·100%', '회피 · 위장 100%'], ['evasive', '위장·50%', '회피 · 위장 50%'], ['limit', '위장·100%', '한도 쪼개기 · 위장 100%'], ['limit', '위장·50%', '한도 쪼개기 · 위장 50%']];
      const rows = [['조건 (30번 중)', '정지 권고\n기존 → 아동 수', '검토 목록\n기존 → 아동 수']]; // 머리는 두 줄로 끊어(같은 글자) 13pt 표 위에서 읽히게
      text(s, '아동 수 특징을 더하기 전과 후', { x: 0.55, y: 2.55, w: 6.4, h: 0.34, fontSize: 14, bold: true, color: C.blue });
      cond.forEach(([st, c, lab]) => {
        const a = childRow(st, c, '기존'), b = childRow(st, c, '아동 수');
        rows.push([lab, `${num(a.split_recommended)} → ${num(b.split_recommended)}`, `${num(a.split_reviewed)} → ${num(b.split_reviewed)}`]);
      });
      rows[1][2] = { t: rows[1][2], o: ANS }; // 한 줄 답이 읽는 칸 — 회피 · 위장 없음의 검토 목록(0 → 30)
      smallTable(s, rows, { fs: 13, hfs: 12.5, colOpts: { 1: { align: 'center' }, 2: { align: 'center' } }, table: { x: 0.55, y: 2.92, w: 6.4, colW: [2.6, 1.9, 1.9], rowH: [0.55, 0.4, 0.4, 0.4, 0.4, 0.4] } });
      must(CHILD.detection.every((r) => r.false_recommendations === 0), '아동 수 실험 모든 조건에서 정상 가게 정지 권고 0');
      bSource(s, '모든 조건에서 정상 가게 정지 권고는 0. 출처: docs/exp_children.json', { x: 0.55, y: 5.52, w: 6.4, h: 0.26 }); // 11 → 12
      const cap = CHILD.cap_policy.filter((r) => r.split_style === 'limit');
      const crow = [['30분 합계 차단 허용치', '정상 결제 거절', '거절 겪는 가구', '막은 쪼개기 금액']];
      cap.forEach((r) => crow.push([`${r.tolerance.toFixed(1)}배`, `${r.legit_payments_rejected_pct}%`, `${r.legit_beneficiaries_hit_pct}%`, `${r.fraud_amount_blocked_pct.split_payment}%`]));
      text(s, '결제 차단(장부 규칙)을 기각한 이유', { x: 7.15, y: 2.55, w: 5.63, h: 0.34, fontSize: 14, bold: true, color: C.accent });
      // 정상 결제·가구가 겪는 거절(차단의 대가) 두 열은 빨강
      const rc = { align: 'center', color: C.accent };
      smallTable(s, crow, { fs: 12.5, hfs: 12, colOpts: { 1: rc, 2: rc, 3: { align: 'center' } }, table: { x: 7.15, y: 2.92, w: 5.63, colW: [1.6, 1.3, 1.33, 1.4], rowH: [0.55, 0.4, 0.4, 0.4] } });
      // 표 바로 아래(2.92 + 0.55 + 0.4×3 + 0.08) — 단서 문장은 빨강 run
      text(s, hl(`아동 수 × ${fmt(PER_PAY)}원 × 허용치로 30분 합계를 막는 경우. 카드깡 · 월말은 1% 미만만 막는다. 합성 거래 모의 실험이고, 정상 행동 비율은 팀의 가정이다.`, [['합성 거래 모의 실험이고, 정상 행동 비율은 팀의 가정이다.', { color: C.accent }]], { color: C.ink }), { x: 7.15, y: 4.75, w: 5.63, h: 0.7, fontSize: 12, lineSpacingMultiple: 1.1 });
      box(s, 0.55, 5.84, 12.23, 1.08, '남은 맹점', '아이 셋 가구와 짠 3회 결제는 아동 수 특징으로 구분하지 못하고, 다른 특징으로 잡히는지는 실험하지 않았다. 실데이터에 아동 구분 코드가 없으면 다시 0/30이 된다.', { fs: 13.5, ls: 1.05, fill: C.soft, tcolor: C.accent });
    },
  },
  {
    id: 'B18', kw: '본인확인·판정·금액은 시연용', answer: `실제는 장부 배포·선택 공개·서구 ${SEOGU_SHOPS}곳·사람별 화면 — 본인확인·판정·금액은 시연용`, title: '실제 · 모의 · 미구현, 그리고 아직 확인되지 않은 것', when: '"무엇이 진짜이고 무엇이 시연용인가" · "체인이 멈추면 아이가 밥을 못 먹나" · Q12 · 실현 가능성 · 교수 멘토링',
    note: '개선 4단계: 코드 변경 없이(제출본 태그·정오표·기관 문의·법률 검토) → 앱·평가 수정 → 장부 규칙 수정·재배포 → 실데이터. 완료 기준과 재배포 비용은 B5·B11.',
    draw(s) {
      const cols = [
        { h: '실제', col: C.ok, soft: C.okSoft, b: ['· 장부 계약 2종의 Polygon Amoy 배포·시연 기록', '· 전자 증명 선택 공개(표준 구현체와 교차 검증)', `· 공공데이터 ${DAEGU_SHOPS}곳 중 서구 ${SEOGU_SHOPS}곳을 허용 목록에(${SHOP_DATE} 기준, 휴·폐업 미반영)`, '· 수수료 대납 결제', ...(RF.ok ? [`· 시험망 보강 ${RF_MMDD}: 서구청 계정 분리 · 장부 거절 ${RF.nRev} · 정산 1`] : []), `· 자동 테스트 ${TESTS}개(계약 ${CONTRACT_TESTS} — 실패해야 할 시험 ${TESTS_XFAIL} 포함 · E2E ${TESTS_E2E})`, DEMO_HOST ? '· 사람별 화면 · 공개 시연 서버(로컬 장부)' : '· 사람별 화면(이 브랜치)', '· 감사 대조(감사 콘솔 예외 X1~X5)'] },
        // 배포 전에는 공개 시연 서버를 '실제'에 두지 않는다 — '로컬에서만' 칸에 '배포 준비(render.yaml)'로
        { h: '로컬에서만 · 모델은 실제', col: C.blue, soft: C.blueSoft, b: ['로컬에서만:', '· 사업 종료 소각', '· 서명키 폐기·발급기관 정지가 결제를 멈추는 장면', RF.ok ? '· 역할 3계정 분리(시험망은 서구청만)' : '· 역할 3계정 분리', ...(DEMO_HOST ? [] : ['· 공개 시연 서버 — 배포 준비(render.yaml) · 주소는 발표 전 입력']), '모델은 실제, 거래는 가짜:', '· AI 부정탐지'] },
        { h: '모의', col: C.ink, soft: C.card, b: ['· 본인확인(데모 주민 선택)', '· 구청 발급 판단(고정값, 실서비스는 사회보장정보시스템 판정 연계)', '· 지갑 열쇠 — 옛 시연 화면만 서버 메모리(시민 앱은 폰 브라우저)', '· 역할별 공용 비밀번호 · 단말 PIN', '· 복지서비스 목록(샘플)', `· 금액(월 ${fmt(MONTHLY)}원 · 1회 ${fmt(PER_PAY)}원)`, '· 복지 찾기(영상 · 공개 서버는 규칙 기반)'] },
        { h: '미구현', col: C.muted, soft: C.gray, b: ['· 아이가 혼자 결제하는 방식 (시연은 보호자 지갑 하나)', '· 마이데이터 연동(허가 영역)', '· 대구체인 실연동(접속 대기)', '· D마일 연동(모의 장부)', '· 오프라인 결제 대비 (체인이 멈추면 결제 안 됨)', '· 결제 취소·환불', '· 열쇠 교체·업그레이드', '· 외부 보안 감사', '· 기관 기록 보존(지금은 메모리)'] },
      ];
      // 칸 너비는 내용대로(실제가 가장 길다) · '로컬에서만 · 모델은 실제' 머리가 15pt 한 줄에 들어가게 둘째 칸 2.6
      const widths = [3.5, 2.6, 2.95, 2.85], gap = 0.11;
      const bars = [C.ok, C.im, C.ink, C.muted]; // 윗 막대 — 색만이 아닌 단서(칸마다 막대 명도가 다름)
      // 항목 = 진짜 매달린 글머리(· 를 떼고 bullet) · 소제목('로컬에서만:' 등)은 글머리 없이 굵은 칸 색
      // ' (' 가 있는 항목은 괄호 앞에서 같은 문단 안 줄바꿈(<a:br/>) — '(' 가 줄 끝에 홀로 남지 않게.
      // 글 상자에 align 을 주면 pptxgenjs 가 글머리 run 마다 문단을 새로 열지 않는다(같은 문단의 두 run)
      const colRuns = (c) => c.b.flatMap((ln, k) => {
        const brk = k < c.b.length - 1;
        if (ln.startsWith('· ')) {
          const r = lines([ln], { bullet: true, psa: 2 })[0];
          const cut = r.text.indexOf(' (');
          if (cut < 0) return [Object.assign(r, { options: Object.assign(r.options, { breakLine: brk }) })];
          return [{ text: r.text.slice(0, cut + 1), options: Object.assign({}, r.options, { breakLine: false }) },
            { text: r.text.slice(cut + 1), options: Object.assign({}, r.options, { softBreakBefore: true, breakLine: brk }) }];
        }
        return [{ text: ln, options: { bold: true, color: c.col, paraSpaceAfter: 2, breakLine: brk } }];
      });
      let x = 0.55;
      cols.forEach((c, i) => {
        const w = widths[i];
        card(s, x, 1.7, w, 3.85, { fill: { color: bars[i] }, line: { color: bars[i], width: 0 } });
        card(s, x, 1.78, w, 3.77, { fill: { color: c.soft }, line: { color: c.soft, width: 0 } }); // 막대 0.08 만 남기고 면을 덮음
        text(s, c.h, { x: x + 0.15, y: 1.86, w: w - 0.22, h: 0.36, fontSize: 15, bold: true, color: c.col === C.muted ? C.ink : c.col });
        text(s, colRuns(c), { x: x + 0.15, y: 2.26, w: w - 0.25, h: 3.22, fontSize: 12, color: C.ink, align: 'left', lineSpacingMultiple: 1.04 });
        x += w + gap;
      });
      box(s, 0.55, 5.63, 12.23, 1.27, '기타 단서', `'즉시' = 폐기 기록이 블록에 담긴 다음 결제부터(Amoy 블록 간격 ${RF.ok ? `약 ${RF.blockSec.toFixed(1)}초 — ${RF.date} 보강 회차 실측` : '약 1~2초'}) · 담당자 정지 근거가 해제 때 지워지고 확인 메모가 고정 문구 · 실데이터 적재기의 시각 형식 오인·취소 미처리 · 공개 시험망에 모의 가맹점이 결제 가능한 상태로 남음 · 개선 4단계: 코드 변경 없이 → 앱·평가 수정 → 장부 규칙 수정·재배포 → 실데이터`, { fs: 12, ls: 1.1, fill: C.soft, tcolor: C.accent });
    },
  },
  {
    id: 'B19', kw: '증명과 가게 목록만 바꿔', answer: '증명과 가게 목록만 바꿔 다른 사업으로 — 편의점 편중은 이번 해법 밖', title: '사업화와 넓히기, 그리고 이번에 다루지 않은 것', when: '"사업성은?" · "다른 곳에도 쓸 수 있나" · "편의점 편중은?" · "직접 실행해 볼 수 있나"',
    note: '지역화폐 연동은 계획이다. 공개 장부의 지급 기록은 별도 과제이고 D마일은 모의 장부로 시연에 연결하지 않았다.',
    draw(s) {
      const ext = [
        ['다른 사업 · 지자체', '증명 종류 · 가맹점 목록 교체, 다른 구청은 신뢰 목록에 발급기관으로 추가'],
        ['서민금융 연계', '같은 증명으로 심사 서류 대체, 비대면'],
        ['지역 금융기관', '집행 · 수수료 대납 · 정산을 맡아 지자체 제휴와 고객 접점 확대를 기대\n(제안요약서의 사업 가설)'], // 12.5pt 에서 '설)'만 넘어가지 않게 괄호 앞 줄바꿈
        ['지역화폐 · 마일리지와 한 지갑 (계획)', '가게 단말에서는 지원금 결제를 구분하기 어려워짐. 공개 장부의 지급 기록은 별도 과제, D마일은 모의 장부로 시연 미연결'],
        ['봉사 증명', '자원봉사센터를 발급기관으로, 할인가맹점 서구 136곳 등'],
      ];
      ext.forEach(([h, b], i) => {
        const y = 1.7 + i * 0.9;
        card(s, 0.55, y, 7.3, 0.82);
        // 머리 run 끝에 '\n' 대신 breakLine(PowerPoint 에서도 줄바꿈)
        text(s, [{ text: h, options: { bold: true, color: C.blue, fontSize: 13, breakLine: true } }, { text: b, options: { color: C.ink, fontSize: 12.5 } }], { x: 0.75, y, w: 7.0, h: 0.82, fontSize: 12.5, valign: 'middle', lineSpacingMultiple: 1.1 });
      });
      box(s, 8.05, 1.7, 4.73, 2.2, '이번 해법이 직접 다루지 않는 문제', `사용처 편중 — 대구 급식카드 가맹점 ${DAEGU_SHOPS}곳 중 편의점 ${CONV_SHOPS}곳(${CONV_PCT}%, ${SHOP_DATE} 기준). 허용 목록은 같은 공공데이터 목록이라 이 비율을 바꾸지 않는다. 목록 정책은 대구시 몫이다.`, { fs: 14, ls: 1.15, fill: C.soft, tcolor: C.accent });
      s.addShape('roundRect', { x: 8.05, y: 4.05, w: 4.73, h: 1.85, fill: { color: C.bgDark }, line: { color: C.bgDark, width: 0 }, rectRadius: 0.1 }); // 머리 띠와 같은 어두운 면
      text(s, [
        { text: '# 이 컴퓨터에서 — Python 3.9 이상 · 테스트 코인 불필요', options: { color: C.onDarkMuted, breakLine: true } },
        { text: 'python3 -m venv .venv', options: { color: C.white, breakLine: true } },
        { text: '.venv/bin/pip install -r requirements.txt', options: { color: C.white, breakLine: true } },
        { text: '.venv/bin/python -m app', options: { color: C.white, breakLine: true } },
        { text: '입구 http://127.0.0.1:8700 → /app · /admin · /pos', options: { color: C.white, breakLine: true } },
        { text: '  (/demo 는 이 컴퓨터에서만)', options: { color: C.onDarkMuted, breakLine: true } },
        { text: `공개 시연: ${DEMO_HOST || '배포 주소 발표 전 입력'} (B27)`, options: { color: C.accentDark } }, // 어두운 면 위 강조색(민트 · IM_STYLE=0 은 예전 F0C9C2)
      ], { x: 8.15, y: 4.1, w: 4.6, h: 1.75, fontSize: 11, fontFace: MONO, lineSpacingMultiple: 1.12, valign: 'middle' });
      text(s, [{ text: `저장소  ${REPO}`, options: { fontFace: MONO } }, { text: '  (비공개 — 요청 시 접근 권한 제공)', options: { fontFace: KO } }], { x: 0.55, y: 6.55, w: 12.23, h: 0.3, fontSize: BV.caption, color: C.ink }); // 고정폭 12pt(예전 11) — 한 줄에 들어가게 전체 너비 · 단서('비공개')라 ink
      bSource(s, '근거: 제안요약서 4쪽(사업화 확장) · README.md · 수익 수치는 B20·B21', { x: 8.05, y: 5.98, w: 4.73, h: 0.5 }); // 11 → 12(두 줄)
    },
  },
  // ---- 사업화 보조 B20~B22 — 수치는 docs/business/사업화_수치.json, 출처 URL·원문은 docs/business/출처.md
  {
    id: 'B20', kw: `결제 1건 ${BD.pay_krw}`, answer: `결제 1건 ${BD.pay_krw} · 10만 원당 ${PER_100K} — ${BIZ_NOT_COUNTED}`, title: '단위 경제성 — 가스 × 단가 × 시세, 그리고 빠진 것', when: 'Q4 "운영 비용은 얼마이고 누가 내나" · Q13 "카드 수수료보다 싼가" · "가스가 오르면"',
    note: `모든 원화 값은 ${BD.price_basis} 스냅샷이다. 현행 대구시-신한카드 계약 조건은 비공개(0원일 수 있음)라 '현행보다 싸다'고 말하지 않는다. 체인 비용은 변동비 일부이고 지자체 운영수수료는 인건비·서버·콜센터를 포함한 총액이라 자릿수 참고만. 시연 설정(1회 ${fmt(PER_PAY)}원·월 ${fmt(MONTHLY)}원) 기준 아동 1명·월 ${bizv('DEMO-PER-CHILD-MONTH')}원은 실제 단가(${fmt(bizv('D-F14'))}원)와 분리해 말한다. 아동 ${fmt(bizv('SEOGU-KIDS'))}명은 시연 월 ${fmt(MONTHLY)}원으로 역산한 값이라 지급 횟수 추정에만 쓴다(월 10만~30만 원이면 10만 원당 약 56~62원). 등록 ${bizv('CHAIN-SEOGU-REG-KRW').toFixed(0)}원은 가맹점만이고 배포·발급기관을 더하면 ${BD.setup_one_program}(본편 '사업 하나 더 얹기'). 본편 10번에서 옮긴 각주: 가게 0원 = 가맹점이 내던 카드 수수료 연 약 ${MERCHANT_FEE_SAVED} 원(서구 예산 × 영세 체크카드 ${CARD_FEE_PCT} 가정 — 지자체 절감 아님) · 가스 변동 시 서구 연 ${BD.seogu_chain_range}. 시연 서버 1대(Render)는 ${DEMO_SERVER ? `청구 화면 값 ${DEMO_SERVER.plan} 월 $${DEMO_SERVER.usd_month}(${DEMO_SERVER.checked})` : '청구 화면 값이 아직 없어(docs/presentation/demo_server.json) 금액을 말하지 않는다'} — 운영 서버(규모·이중화·보안 운영) 비용과 다르다.`,
    draw(s) {
      text(s, [
        { text: `비용 = 가스(테스트넷 실측) × ${GWEI} gwei × POL ${POL_KRW}원`, options: { bold: true, color: C.blue, fontSize: 13, breakLine: true } },
        { text: `기본료 ${D1(GWEI - bizv('K-F06'))} + 우선순위 ${bizv('K-F06')} gwei · Gas Station v2 · 업비트 종가 ${PRICE_DATE} (출처)`, options: { color: C.muted, fontSize: 10.5 } },
      ], { x: 0.55, y: 1.68, w: 6.1, h: 0.5, fontSize: 10.5, lineSpacingMultiple: 1.1 });
      const rows = [['항목 (건당)', '가스', '원']];
      // '결제 1건' 줄 = 한 줄 답이 읽는 값(5.3원) — 줄 전체 ANS
      [['결제 1건 (시험망 8번, 8,000원 결제)', 'REPO-GAS-PAY', 'CHAIN-PAY-KRW'], ['지급 1건', 'REPO-GAS-GRANT', 'CHAIN-GRANT-KRW'], ['증명 폐기 1건', 'REPO-GAS-REVOKE', 'CHAIN-REVOKE-KRW'], ['재발급 잔액 연결 1건', 'REPO-GAS-REBIND', 'CHAIN-REBIND-KRW'],
        [`가맹점 ${SEOGU_SHOPS}곳 등록 (사업당 1회)`, 'REPO-GAS-SEOGU-REG', 'CHAIN-SEOGU-REG-KRW'], [`가맹점 1곳 (÷ ${SEOGU_SHOPS})`, 'CHAIN-PER-SHOP-GAS', 'CHAIN-PER-SHOP-KRW'], ['장부 계약 배포 2건', 'REPO-GAS-DEPLOY', 'CHAIN-DEPLOY-KRW'], ['발급기관 1곳 등록', 'REPO-GAS-ISSUER', 'CHAIN-ISSUER-KRW']]
        .forEach(([n, g, k], i) => {
          const a = i === 0 ? ANS : {};
          rows.push([{ t: n, o: a }, { t: fmt(bizv(g)), o: Object.assign({ align: 'right' }, a) }, { t: bizv(k).toFixed(2), o: Object.assign({ align: 'right', bold: true }, a) }]);
        });
      rows.push([{ t: `사업 1개 신규 설정 (배포 + 발급기관 1 + 가맹점 ${SEOGU_SHOPS}곳)`, o: { bold: true } }, { t: '합계', o: { align: 'right', color: C.muted } }, { t: bizv('CHAIN-SETUP-ONE-PROGRAM').toFixed(0), o: { align: 'right', bold: true, color: C.accent } }]);
      const rr = { align: 'right' }; // 머리 '가스'·'원'도 숫자처럼 오른쪽
      smallTable(s, rows, { fs: 11.5, hfs: 11, colOpts: { 1: rr, 2: rr }, table: { x: 0.55, y: 2.26, w: 6.1, colW: [3.9, 1.2, 1.0], rowH: [0.3, 0.29, 0.29, 0.29, 0.29, 0.29, 0.29, 0.29, 0.29, 0.45] } });
      const p4 = { paraSpaceAfter: 4 }; // 변동 범위 문단 뒤 간격(두 run 모두)
      box(s, 0.55, 5.52, 6.1, 1.40, null, [ // 표 마지막 줄이 두 줄로 렌더돼 표가 선언보다 길다 — 0.07 내려 띄움
        { text: '변동 범위(결제 1건)  ', options: Object.assign({ bold: true, color: C.blue }, p4) },
        { text: `가스 단가 하한 ${bizv('K-F06')} gwei(기본료 0 가정)면 ${D1(bizv('CHAIN-PAY-LOW'))}원 · 공개 RPC 실측 ${D1(bizv('K-F09'))} gwei면 ${chainKrw(PAY_GAS * bizv('K-F09') / GWEI).toFixed(2)}원 · 2026-09 월평균 ${bizv('K-F11')} gwei(비공식 집계)면 ${D1(bizv('CHAIN-PAY-SEP'))}원 · Polygon 블로그는 우선순위 수수료 ${fmt(bizv('K-F08'))} gwei 스파이크 관측 · 모두 POL 시세(${POL_KRW}원)에 연동`, options: Object.assign({ color: C.ink, breakLine: true }, p4) },
        // 시연 서버 1대 — 오른쪽 '미산정' 상자가 넘쳐 이 상자의 빈 아래쪽으로 옮겼다(운영 서버 비용과 다름)
        { text: '시연 서버 1대  ', options: { bold: true, color: C.blue } },
        { text: DEMO_SERVER ? `Render ${DEMO_SERVER.plan} 월 $${DEMO_SERVER.usd_month}(${DEMO_SERVER.checked} 청구 화면) — 평소 ${PLAN_KO}, 발표 날만 유료 · 운영 서버 비용과 다름` : `Render — 평소 ${PLAN_KO}, 발표 날만 Starter(render.yaml) · 월 금액은 청구 화면 값 발표 전 입력 · 운영 서버 비용과 다름`, options: { color: C.ink } },
      ], { fs: 11, ls: 1.0 });
      const sy = lines([
        `결제 ${fmt(bizv('SEOGU-MEALS-HI'))}건 × ${BD.pay_krw} = ${manw(bizv('SEOGU-CHAIN-PAY'))} + 지급 ${fmt(bizv('SEOGU-KIDS'))}명 × 12회 × ${BD.grant_krw} = ${manw(bizv('SEOGU-CHAIN-GRANT'))} + 등록 ${bizv('CHAIN-SEOGU-REG-KRW').toFixed(0)}원(가맹점만; 배포·발급기관 포함 시 ${BD.setup_one_program})`,
        `= ${BD.seogu_year_chain} = 예산의 ${bizv('SEOGU-CHAIN-PCT')}%(≈${BD.seogu_chain_pct}) = 지급 10만 원당 ${PER_100K}`,
        `결제 하한(평균 ${fmt(bizv('NAT-AVG-PAY'))}원) ${fmt(bizv('SEOGU-MEALS-LO'))}건이면 ${manw(bizv('SEOGU-CHAIN-TOTAL-LO'))} 원 ·\n가스 ${bizv('K-F06')}~${bizv('K-F11')} gwei면 ${BD.seogu_chain_range}`, // '21' / '만~'으로 갈라지지 않게 '가스' 앞 줄바꿈
        `가정: 예산 전액 카드형 1식 결제(상한) · 아동 ${fmt(bizv('SEOGU-KIDS'))}명 = 예산 ÷ (시연 월 ${fmt(MONTHLY)}원 × 12, 지급 횟수 추정에만) · 메인넷 가스량 = 테스트넷 실측`,
      ]);
      // 결과 줄(= … = 지급 10만 원당 59원)은 13pt 굵은 파랑 — 마지막 ' = ' 앞에서 두 줄로(같은 글자, 숫자가 줄 끝에서 갈라지지 않게)
      const res = sy[1].text, kr = res.lastIndexOf(' = ');
      const big = { fontSize: 13, bold: true, color: C.blue };
      sy.splice(1, 1, { text: res.slice(0, kr), options: Object.assign({}, sy[1].options, big, { breakLine: true }) }, { text: res.slice(kr + 1), options: Object.assign({}, sy[1].options, big) });
      box(s, 6.85, 1.68, 5.93, 2.12, `서구 1년 — 2026 본예산 ${BD.seogu_budget} · 1식 ${fmt(bizv('D-F14'))}원 (출처)`, sy, { fs: 10.5, tfs: 12, ls: 1.0 });
      // 줄은 명시적으로 끊어(같은 글자) 숫자와 단위가 갈라지지 않게
      const rows2 = [['비교 (부담 주체 표기)', '현행', '증명지갑'],
        ['가맹점 수수료 1건', `체크카드 ${bizv('C-F01')}% × 평균\n${fmt(bizv('NAT-AVG-PAY'))}원 = ${bizv('PAY-CARD-FEE-AVG')}원 (가맹점)`, { t: `0원(가맹점)\n체인 ${BD.pay_krw}은 은행`, o: { bold: true } }],
        ['지자체 운영수수료\n10만 원당', `지역화폐 카드형 ${CARD86} · 모바일 ${M_C14[2]}\n· 지류 ${M_C14[1]}원 (총 운영비)`, { t: `체인 ${PER_100K}\n(변동비 일부)`, o: { bold: true } }],
        ['가맹점 카드수수료\n10만 원당', `${MERCHANT_FEE_LO[1]}~${MERCHANT_FEE_LO[2]}원 (QR이면 0)`, { t: '0원 목표\n(원화 정산 설계 전)', o: { bold: true } }],
        ['현행 급식카드 운영비\n(대구시)', '비공개 — 0원일 수 있음', { t: "'현행 대비 절감'\n주장 안 함", o: { color: C.accent } }]];
      smallTable(s, rows2, { fs: 10.5, hfs: 10.5, colOpts: { 0: { bold: true } }, table: { x: 6.85, y: 3.88, w: 5.93, colW: [1.7, 2.4, 1.83], rowH: [0.3, 0.41, 0.41, 0.41, 0.41] } });
      box(s, 6.85, 6.20, 5.93, 0.72, null, [ // 오른쪽 표 아래 끝(≈6.07)과 띄움
        { text: '미산정(출처 없음)  ', options: { bold: true, color: C.accent } },
        { text: `운영 지갑·검증 서버(규모·이중화·보안 운영) · 고객센터 · 인건비(3인 가정치 ${BX_L.display}뿐 — B21) · 토큰→원화 정산 송금(펌뱅킹 — 건당 체인비보다 클 수 있어 일·주 합산 정산 설계) · POL 매입·보유 · 신한카드 계약 조건`, options: { color: C.ink } },
      ], { fs: 10.5, ls: 1.0, fill: C.soft });
    },
  },
  {
    id: 'B21', kw: '복제가 전제', answer: `급식만으론 수백만 원 · 대구로페이 한 지갑도 인건비가 ${BE_PCT} — 복제가 전제`, title: '시장 · 경쟁·대체재 · 수익 구조 — 그리고 곱셈 구조', when: 'Q4 "사업성은?" · Q42 "착·카드사·정부 개선안이 있는데" · Q48 "1인 팀 운영은" · "시장이 얼마나 큰가" · "다른 곳에도 쓸 수 있나"',
    note: `운영료율 ${FEE_PCT}는 부산 동백전 2022 재선정 조건(3년 3조6,400억의 0.1%) — 부산은행이 '수익을 내지 않겠다'며 받은 조건이라 운영비(서버·콜센터·인건비) 포함 총수입 기준율이지 이익률이 아니다. 운영대행 범위 ${FEE_RANGE_PCT}·상한 ${FEE_HI_PCT}는 국회예산정책처 2025-11(0%는 가맹점 수수료로 회수 — 택하지 않음). 수익 구조는 ${BX_REV}(예전 '운영사(팀 법인)가 받는' 그림을 바꿈 — business_extra.json). 3인 인건비 ${BX_L.display}(가정)는 대구로페이 한 지갑 운영료의 ${(BE_SHARE * 100).toFixed(1)}% — 0.1%가 운영사 총수입(서버·콜센터·인건비 포함)이라 대구 한 지갑만으론 손익이 안 맞고, 복제(②③)가 전제다. 컨소시엄은 아직 없다(참여·배분 모두 합의 전). 경쟁·대체재 표의 수치는 WebFetch 로 확인한 원문(${BX.checked}) — '착' 지자체 수는 2023년 기사. 표 문구는 줄임(business_extra.json 의 slide 칸) — 원문 칸: ${BX.alternatives.map((a) => `${a.name}: ${a.what} / ${a.vs} → ${a.relation}`).join(' · ')}. 2,207.4억은 보도자료 본문 기준 ’24년(참고2 표 제목은 ’25.1~8 취합). 844.9억의 분모는 자치단체 제출 발행액 18.2조라 17.6조(행안부 자료)와 자료 기준이 다르다. 광주 ${GJ.budget}·${GJ.kids}명·${GJ.shops}곳은 광역시 1곳의 참조 규모이지 대구 수치가 아니다(대구 전체 아동급식 예산·아동 수는 공개 자료에 없음). ${B21_DROPPED()} 대구로페이 체인비는 건당 ${fmt(bizv('ASSUME-DRP-AVG-PAY'))}원·충전 ${fmt(bizv('C-F24-USERS'))}명 × 12회 가정의 상한이고 운영대행 수수료율은 미확인. 매출 = (지자체 수 × 사업 수) × 지급액 × 운영료율 — 운영료율은 내려가는 추세라 앞항(지자체 × 사업)을 늘리는 것이 본질.`,
    draw(s) {
      // 표는 12pt(숨김 보조 기준) — 경쟁·대체재(Q42 근거)를 위에, 시장을 아래에. 줄인 문구는 business_extra.json 의 slide 칸(뜻은 원문 칸과 같음),
      // 시장 표에서 뺀 '비고' 열은 노트(B21_DROPPED)로 옮겼다
      const alt = [['경쟁·대체재', '지금 하는 일', '증명지갑과 다른 점 → 관계']]; // 출처 확인 날짜(BX.checked)는 노트
      BX.alternatives.forEach((a) => alt.push([{ t: a.slide.name.replace(/ ?\((?=\d)/, '\n('), o: { bold: true } }, a.slide.what, a.slide.vs])); // '(2026-06)' 같은 날짜 괄호는 앞에서 줄바꿈 — '(2026-' / '06)'으로 갈라지지 않게
      smallTable(s, alt, { fs: 12, hfs: 12, table: { x: 0.55, y: 1.68, w: 7.75, colW: [1.85, 2.5, 3.4], rowH: [0.3, 0.5, 0.5, 0.5] } });
      const rows = [['시장', '분모 (출처)', `운영료 ${FEE_PCT} (계산)`],
        [{ t: '전국 급식카드', o: { bold: true } }, `충전액 ${eok(bizv('D-F06-CHARGE'))} (’24, 국무조정실·복지부)`, `${eok(bizv('TAM-MEAL-0_1'))} (${FEE_HI_PCT}면 ${eok(bizv('TAM-MEAL-1_1'))})`],
        [{ t: '지역사랑상품권', o: { bold: true } }, `2024 발행 ${jo(bizv('C-F12'))} (국회예산정책처)`, eok(bizv('TAM-LOCAL-0_1'), 0)],
        [{ t: '광역시 1곳 급식', o: { bold: true } }, `광주 2026 ${GJ.budget} · ${GJ.shops}곳 — 대구 수치 아님`, `${manw(bizv('GJ-FEE-0_1'))} 원`],
        [{ t: '대구로페이 한 지갑', o: { bold: true, color: C.blue } }, `2026 계획 ${BD.drp_base} (2025 실적 ${eok(bizv('C-F24-2025'), 0)})`, { t: `${eok(bizv('DRP-FEE-0_1'))} — 3인 인건비가 ${BE_PCT}`, o: { bold: true, color: C.blue } }]];
      // '서구 급식만' 행(${manw(bizv('SEOGU-FEE-0_1'))} — 사업 아님)은 B20·본편 10번·오른쪽 단계 상자에 있어 표에서 뺐다
      smallTable(s, rows, { fs: 12, hfs: 12, table: { x: 0.55, y: 3.78, w: 7.75, colW: [1.75, 3.75, 2.25], rowH: [0.3, 0.5, 0.36, 0.5, 0.5] } });
      const anc = lines([
        `부산 동백전 ${bizs('C-F18')} (2020 KT → 2021 → 2022 재선정, 3년) — 0.1% = 부산은행 '수익 안 내겠다' 조건(운영비 포함 총수입 기준율)`,
        `서울 협약업체 ${bizs('C-F13-SEOUL')}% · 국회예산정책처 범위 ${FEE_RANGE_PCT}(0%면 가맹점 수수료로 회수 — 택하지 않음)`,
        `카드형 10만 원당 ${CARD86}원 (0.086%) · 청주 정액 연 ${eok(parseInt(grab(/청주 정액 ([\d,]+)원/, bizs('C-F17'), '청주 정액')[1].replace(/,/g, ''), 10))}`,
        `인천e음 ${bizv('C-F19')}원 (가맹점 카드수수료로 수익 — 저희는 택하지 않음) · 하락 추세`,
      ], { psa: 3 });
      // 셋째 줄은 '청주' 앞에서 같은 문단 안 줄바꿈 — '4.7' / '억'으로 갈라지지 않게
      const c3 = anc[2], kc = c3.text.indexOf(' 청주 ');
      anc.splice(2, 1, { text: c3.text.slice(0, kc), options: Object.assign({}, c3.options, { breakLine: false }) }, { text: c3.text.slice(kc + 1), options: Object.assign({}, c3.options, { softBreakBefore: true }) });
      box(s, 8.5, 1.68, 4.28, 2.5, '운영료 앵커 — 지자체가 실제 낸 가격', anc, { fs: 11.5, ls: 1.0 });
      // 단계 상자 — 제목을 첫 문단(굵은 파랑)으로 넣고, 단계 문장을 ' → '에서 ①②③ 줄로 나눈다(같은 글자 · ③의 '— 컨소시엄(가설) 배분 전'은 ③ 아래 줄)
      const stg = `단계(운영료 ${FEE_PCT}): ① 2027 서구 급식 ${manw(bizv('SEOGU-FEE-0_1'))} → ② 2028 대구 전체·대구로페이 약 ${SOM2}(광주 규모 참조) → ③ 2029~ 광역시 1곳 +${manw(bizv('GJ-FEE-0_1'))} 원 — 컨소시엄(가설) 배분 전`.split(' → ');
      const k3 = stg[2].lastIndexOf(' — ');
      const stLines = [stg[0], stg[1], stg[2].slice(0, k3), stg[2].slice(k3 + 1),
        `사업 1개 ${BD.setup_one_program} · 가맹점 1곳 ${BD.per_shop}`, `발급기관 1곳 ${bizv('CHAIN-ISSUER-KRW')}원`, `광역시 1곳(${GJ.shops}곳) 약 ${(bizv('CHAIN-GWANGJU-REG-KRW') / 1e4).toFixed(1)}만 원 — 개발·연동 미산정`]; // 이름과 값이 한 줄에(줄 끝 ' ·' 없이 — 줄바꿈이 구분)
      box(s, 8.5, 4.26, 4.28, 1.74, null, [{ text: '단계와 복제 고정비 (체인, 1회)', options: { bold: true, color: C.blue, fontSize: 14, paraSpaceAfter: 3, breakLine: true } },
        ...stLines.map((t, i) => ({ text: t, options: { color: C.ink, breakLine: i < stLines.length - 1 } }))], { fs: 10.5, ls: 1.05, fill: C.blueSoft });
      // 띠 — 세 줄로 끊고 '→ 복제가 전제'를 굵은 빨강으로(예전 ' · ' 이음 자리가 줄바꿈)
      card(s, 0.55, 6.12, 12.23, 0.8, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
      text(s, [
        { text: '수익 구조  ', options: { bold: true, color: C.accent } },
        { text: `${BX_REV}`, options: { color: C.ink, breakLine: true } },
        { text: `3인 인건비 ${BX_L.display}(가정) = 한 지갑 운영료의 ${BE_PCT} `, options: { color: C.ink } },
        { text: '→ 복제가 전제', options: { bold: true, color: C.accent, breakLine: true } },
        { text: `매출 = (지자체 수 × 사업 수) × 지급액 × 운영료율 — 앞항을 늘리는 것이 본질 · ${PRICE_DATE} 단가 스냅샷 · 합의된 제휴 없음 · 광주는 참조 규모`, options: { color: C.ink } },
      ], { x: 0.75, y: 6.12, w: 11.85, h: 0.8, fontSize: 11, valign: 'middle', lineSpacingMultiple: 1.08 });
    },
  },
  {
    id: 'B22', kw: '법률 검토 전', answer: '제안·협의 → 정보화 발주 → 운영대행 3년 협약 → 복제 — 선불·가상자산·개인정보는 법률 검토 전', title: '조달과 규제 — 어떻게 들어가고, 무엇이 결론을 바꾸나', when: 'Q14 "선불전자지급수단 아닌가" · "누가 발주하나" · "은행이 코인을 들고 있어도 되나" · "조례를 바꿔야 하나"',
    note: '합의된 것은 없다 — iM뱅크·대구시·구청·대구테크노파크 어느 곳과도 제휴·수주·접속 정보가 합의되지 않았고, 대구 급식카드는 2022-11부터 신한카드가 운영 중이며 계약 주기는 비공개다. 조문 호·목 번호는 법률 검토 때 확인한다(가상자산법 제외 목록의 목 번호는 미확인).',
    draw(s) {
      const rows = [['조달 사례 (발주 규모의 자릿수 · 출처)', '규모', '비고'],
        ['대구 비대면 급식플랫폼 (2022~23)', eok(bizv('D-F21')), '과기정통부·NIA 공모 · 재원 미기재'],
        ['대구체인 메인넷 구축 (2023)', `시비 ${eok(bizv('K-F21'), 0)}`, '루트랩·소셜인프라테크'],
        ['대구 블록체인·AI 융합 사업 (2026)', eok(bizv('K-F20'), 0), '국비·시비 각 24억'],
        ['부산 동백전 운영대행 (2021 낙찰)', DONGBAEK_BID, `2022 재선정은 발행액의 ${FEE_PCT}`],
        ['서울페이 판매대행 (2026~28)', '비예산', '판매액 비례 수수료 · 3년'],
        [{ t: '증명지갑 구축비 제안가', o: { bold: true, color: C.accent } }, { t: '없음', o: { bold: true, color: C.accent } }, '출처 없는 수치는 넣지 않음']];
      // 11pt — '규모' 열을 0.9 로 넓혀 '시비 21억'이 한 줄에
      smallTable(s, rows, { fs: 11, hfs: 11, table: { x: 0.55, y: 1.68, w: 6.3, colW: [2.8, 0.9, 2.6], rowH: 0.36 } });
      const plan = [['2026-Q4 → 2027', '2026-Q4 제안·협의 → 2027 서구 시범 — 아동급식 1개 사업, 발급기관 서구청', '2027 지자체 정보화 발주 또는 차기 블록체인·AI 사업 내 실증'], ['2027 공모 → 2028', '대구 전역 + 대구로페이 한 지갑', `운영대행 공모(3년 협약 관행) — 대구로(배달앱) 협약 종료 ${grab(/(\d{4}-\d{2}-\d{2}) 종료/, biz('C-F11').label, '대구로 협약 종료일')[1]}(출처)는 다른 계약, 대구로페이 운영대행 계약 주기는 미확인`], ['2029 ~', '타 광역시 복제', '발급기관 추가·가맹점 목록 교체·어댑터 프로필']];
      // 카드 높이는 내용대로(넘치던 둘째 카드) · 머리 run 끝 '\n' 대신 breakLine · 본문은 단서('미확인')가 있어 muted 대신 ink
      const ph = [0.70, 0.92, 0.50], py = [1.68, 2.44, 3.42];
      plan.forEach(([t, h, b], i) => {
        const y = py[i];
        card(s, 7.05, y, 5.73, ph[i]);
        text(s, t, { x: 7.2, y, w: 1.15, h: ph[i], fontSize: 11, bold: true, color: C.blue, valign: 'middle' });
        text(s, [{ text: h, options: { bold: true, breakLine: true } }, { text: b, options: { color: C.ink } }], { x: 8.4, y, w: 4.28, h: ph[i], fontSize: 10.5, valign: 'middle', lineSpacingMultiple: 1.05 });
      });
      // 필요한 합의 — 10.5pt 세 줄이 들어가게 0.68 높이, 글은 상자 가운데
      card(s, 7.05, 3.98, 5.73, 0.68, { fill: { color: C.soft }, line: { color: C.soft, width: 0 } });
      // 줄은 ' · ' 뒤에서 끊음(같은 글자) — '제5' / '항)'으로 갈라지지 않게
      text(s, [{ text: '필요한 합의(모두 합의 전)  ', options: { bold: true, color: C.accent } }, { text: '대구시 교육청소년과·반도체소프트웨어과 ·', options: { color: C.ink, breakLine: true } },
        { text: '서구청 아동보육과 · 대구테크노파크(대구체인) · iM뱅크 ·', options: { color: C.ink, breakLine: true } }, { text: '조례(아동복지법 제35조 제5항)', options: { color: C.ink } }], { x: 7.2, y: 3.98, w: 5.45, h: 0.68, fontSize: 10.5, valign: 'middle', lineSpacingMultiple: 1.0 });
      const reg = [['법 (모두 법률 검토 전)', '쟁점 조문', '무엇이 쟁점인가 → 결론에 따라 바뀌는 것'],
        ['전자금융거래법', '제2조 14호 · 제28조 2항·3항 · 소액 선불 면제(시행령)', "'선불'인지 — 은행이면 3항(면제 여부), 지자체·수탁사면 2항 등록·충전금 별도관리"],
        ['가상자산이용자보호법', '제2조 1호(제외 목록) · 시행령 제2조(용도 제한 증표)', '용도 제한 토큰이 제외되는지 + 은행의 가스용 POL 보유 → 허가형 대구체인 이식의 근거'],
        ['개인정보보호법', '제2조 1호 · 제21조(파기) · 제22조의2(14세 미만)', '가명 지갑번호 결합 용이성 · 온체인 불변성 vs 파기 의무 · 아동 법정대리인 동의'],
        ['아동복지법 · 조례', `제35조 3항·5항 — 단가 매년 인상(2026 ${fmt(bizv('D-F14'))}원)`, "한도는 조례 연동 값이어야 함 · 지원 '방법' 변경에 조례 개정이 필요한지"],
        ['지역사랑상품권법', '발행 · 운영대행 위탁 조항(조문 번호는 검토 때 확인) · 환전', '한 지갑 = 운영대행 — 팀 법인 단독 운영대행 불가 시 은행 컨소시엄 전제(수입 배분이 바뀜)']];
      // 10.5pt — 조문 열이 한 줄에 들어가게 열 너비를 다시 나눔(머리 '법 (모두 법률 검토 전)'도 한 줄)
      smallTable(s, reg, { fs: 10.5, hfs: 10.5, colOpts: { 0: { bold: true } }, table: { x: 0.55, y: 4.74, w: 12.23, colW: [1.7, 4.45, 6.08], rowH: 0.29 } });
      text(s, hl(`수익 귀속 원칙: 운영료만 — 가맹점 수수료·충전금 이자·낙전 수입 없음(지역화폐 충전금 ${bizv('C-F21')}%(출처)가 민간 대행사 계좌에 있던 문제 회피) · 정산·소각은 시험망 미실행이라 설계 목표`, [['정산·소각은 시험망 미실행이라 설계 목표', { color: C.accent }]], { color: C.ink }), { x: 0.55, y: 6.6, w: 12.23, h: 0.3, fontSize: 10.5 });
    },
  },
  {
    id: 'B23', kw: `PR AUC ${f2(lvl(AM_C10).ap)}`, answer: `숨기고 10분의 1: ROC AUC ${f2(lvl(AM_C10).roc)} · PR AUC ${f2(lvl(AM_C10).ap)}(무작위 ${f2(AM_C10.prevalence)}) — 합성 데이터 기준`,
    title: 'AI ③ 표준 지표 — 혼동행렬 · ROC/PR AUC · 95% CI',
    when: 'Q5 "120/120은 당연하지 않나" · Q6 "AI 모델을 빼면" · Q27 "규칙이 성능을 깎나" · Q30 "유병률" · "AUC·혼동행렬은?" · 팀장·교수 피드백(수치 결과)',
    note: () => `숫자는 모두 docs/ai/metrics.json(scripts/eval_metrics.py, 시드 ${AIM.seeds}, 부트스트랩 ${AIM.ci.bootstrap.n}회)에서 읽는다. 기본 조건 AUC ${f2(lvl(AM_BASE).roc)}은 포화라 머리기사로 쓰지 않는다 — 변별력은 위장·회피 조건과 블라인드 레드팀(B25)에 있다. 운영 순서(c) = 등급 + 0.999 × IF 백분위(화면 목록 순서). 정지 권고는 (c) ≥ 3 = 'IF 상위 ${IF_PCT} 그리고 이유 2개 이상(또는 결정적 1개)'이라 AI 점수 곡선 위의 점이 아니다. 숨긴 조건에서 AI 점수만의 PR AUC(${f2(AM_C10.auc.anomaly_pct.ap)})가 운영 순서(${f2(lvl(AM_C10).ap)})보다 높은 것은, 운영 순서가 이유가 붙은 정상 가게(24시 편의점 등)를 먼저 올리기 때문이다 — 정지 권고만 앞에 두고 나머지를 AI 순위로 놓으면 ${f2(DIAG10.ap)}(사후 진단, 운영 규칙 아님 — Q27). 전체 표는 docs/ai/AI_평가.md 4절.\n(화면에서 뺀 단서) 구간: 시드-월 부트스트랩 ${fmt(AIM.ci.bootstrap.n)}회 · 비율이 0이나 1인 칸은 정확 구간 — 기본 오권고율 [0, ${op(AM_BASE, 'suspend').fpr_ci_exact[1].toFixed(4)}] → 대구 ${fmt(DAEGU.merchants)}곳이면 월 최대 약 ${Math.round(DAEGU_SUS_UP)}곳(Q8). 유병률: PR AUC·정밀도는 '한 달 ${SCORED_PER_MONTH}곳 중 ${FRAUD_PER_MONTH}곳' 가정 위의 값 — 1곳이면 위장 10% PR AUC ${f2(PS10['level:ap'].mean)}, 검토 정밀도 ${f2(op(AM_C10, 'review').precision)}→${f2(PS10_AN['precision_at_0.0090'].point)}(해석적, Q30). 그림은 덱 전용(scripts/deck_figures.py — 같은 시드로 다시 돌린 곡선, 범례 값은 metrics.json, ○ = 정지 권고). 혼동행렬 그림은 표의 숫자와 같아 덱에서 뺐다(보고서 docs/ai/fig/confusion_suspend.png · confusion_review.png).`,
    draw(s) {
      const ids = ['base', 'camo_50', 'camo_10', 'evasive_base', 'evasive_camo_100_nochild', 'profile_official_camo_50'];
      const SHORT = { base: '기본(포화)', camo_50: '위장 50%', camo_10: '위장 10%\n(숨기고 10분의 1)', evasive_base: '회피형 쪼개기', evasive_camo_100_nochild: '회피형·위장 100%\n아동 수 미사용', profile_official_camo_50: '보정 프로필\n위장 50%' };
      const p2 = (x) => (x == null ? '—' : f2(x));
      const cm = (o) => `${o.tp}·${o.fp}·${o.fn}·${fmt(o.tn)}\n${p2(o.precision)}·${p2(o.recall)}·${p2(o.f1)}`;
      // 머리는 낱말 단위로 끊음(같은 글자) — 'PR / AUC(AP)'로 갈라지지 않게
      const rows = [['조건 · 시드 30\n(가맹점-월)', 'ROC AUC\n[95% CI]', 'PR AUC\n(AP)\n[95% CI]', '정지 권고\nTP·FP·FN·TN\n정밀·재현·F1', '검토 목록\nTP·FP·FN·TN\n정밀·재현·F1']];
      ids.forEach((id) => {
        const c = aiCond(id), L = lvl(c);
        // 한 줄 답이 읽는 줄(숨기고 10분의 1) — 칸 전체 blueSoft 면, 이름은 굵게, 값은 파랑(굵게 하면 CI·혼동행렬이 칸을 넘쳐 숫자가 갈라짐)
        const hi = id === 'camo_10' ? { fill: { color: C.blueSoft } } : null;
        const v = (t) => (hi ? { t, o: Object.assign({ color: C.blue }, hi) } : t);
        rows.push([{ t: SHORT[id], o: Object.assign({ bold: true, color: id === 'base' ? C.muted : C.ink }, hi || {}) }, v(`${f2(L.roc)}\n[${f2(L.roc_ci[0])}, ${f2(L.roc_ci[1])}]`), v(`${f2(L.ap)}\n[${f2(L.ap_ci[0])}, ${f2(L.ap_ci[1])}]`),
          v(cm(op(c, 'suspend'))), v(cm(op(c, 'review')))]);
      });
      const cc = { align: 'center' };
      smallTable(s, rows, { fs: 12, hfs: 12, colOpts: { 1: cc, 2: cc, 3: cc, 4: cc }, table: { x: 0.55, y: 1.72, w: 7.5, colW: [1.8, 1.2, 1.2, 1.65, 1.65], rowH: [0.7, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5] } });
      const sc = (k) => f2(AM_C10.auc[k].ap);
      box(s, 0.55, 5.68, 7.5, 1.24, null, lines([
        ['점수  ', `위장 10% PR AUC — AI 점수만 ${sc('anomaly_pct')} · 규칙 점수만 ${sc('rule')} ·`],
        `운영 순서 ${sc('level')}(Q27)`, // 같은 문장을 두 줄로(숫자가 줄 끝에서 갈라지지 않게)
        ['기준  ', `무작위 PR AUC = 유병률 ${f2(AM_C10.prevalence)} · CI = 시드-월 부트스트랩 ${fmt(AIM.ci.bootstrap.n)}회 · 모두 합성 데이터 기준`],
      ]), { fs: 14, ls: 1.05 });
      // 덱 전용 그림(scripts/deck_figures.py) — 놓일 크기 그대로 그려 글자가 14pt 상당. 범례 값은 metrics.json 과 같은지 위에서 검사
      s.addImage({ path: B23_FIG_PNG, x: 8.25, y: 1.72, w: B23_FIG.size_in[0], h: B23_FIG.size_in[1] });
    },
  },
  {
    id: 'B24', kw: '방법 점검(다른 도메인)', answer: `가짜 데이터는 공식 집계와 나란히 비교 · 외부 공개 사기 데이터 ${X_FAMILIES}종은 방법 점검(다른 도메인)`,
    title: 'AI ④ 데이터 근거 — 공식 집계 보정표 · 외부 공개 사기 데이터',
    when: 'Q25 "외부(캐글 등) 데이터로 검증했나" · Q26 "합성 데이터가 현실과 얼마나 다른가" · 팀장 피드백',
    note: () => `외부 벤치마크는 다른 도메인(거래 단위 카드 사기·송금)이라 우리 성능이 아니고, 공유하는 것은 '강건 z + Isolation Forest 로 순위'라는 단계뿐이다. creditcard 만 실거래(PCA 익명화)이고 Sparkov·PaySim 은 생성기 합성이다. Kaggle 자격 증명은 쓰지 않았고 받은 경로 ${ACQ_N}곳을 다시 받아 sha256 이 모두 같은지 확인했다(docs/ai/external_acquisition.json). BAF(계좌 개설)는 비상업 라이선스(CC BY-NC-SA)라 결과도 개수 집계도 이 덱에 싣지 않고 보고서에만 있다(덱의 '${X_FAMILIES}종'은 BAF 제외 — 보고서는 ${X_FAMILIES_ALL}종). 받은 경로 ${ACQ_N}곳은 ${ACQ_KINDS}. 보정표의 공식 범위는 행마다 다르다 — 건수·집행액은 전국 2025.1~8월(D-F07), 식수 환산은 그것을 대구 2026 단가(D-F14)로 나눈 값, 심야는 전국 2025 조사(D-F08), 미사용은 '24년/'25.1~8월 표기가 섞인 보도자료(D-F06), 편의점 비중만 대구 공공데이터(2022-11-01). 합성 '전체' 열에는 평가용으로 심은 부정이 많이 섞여 있어 정상 결제만으로 비교한다.${(AIC.reference_public || {}).status === 'ok' ? ` 참고(화면에서 뺌): 음식점 점심(11~14시) 매출 비중 서울 상권 ${pct1(AIC.reference_public.highlights_amount['일반음식점'].lunch_11_14.seoul)} · 가짜 ${pct1(AIC.reference_public.highlights_amount['일반음식점'].lunch_11_14.synthetic.default)} — 다른 도시·일반 소비자라 목표 아님.` : ''} 외부 표의 Sparkov 가맹점-월은 ROC 도 금액만보다 낮다(빨간 칸).`,
    draw(s) {
      const cc = { align: 'center' };
      // 왼쪽 — 보정표 (calibration.json, 정상 결제만). 공식 범위는 행마다 다르다(전국 집계 · 대구 단가로 나눈 값 · 대구 공공데이터)
      text(s, [{ text: '공식 집계와 가짜 데이터  ', options: { bold: true, color: C.blue } }, { text: '정상 결제만 · 시드 30 평균 · 합성 데이터 기준', options: { color: C.muted } }], { x: 0.55, y: 1.7, w: 6.0, h: 0.32, fontSize: 14 });
      const scope = (r) => {
        const sc = r.official_scope || '';
        if (sc.startsWith('대구')) return '대구 공공 22.11';
        if (/'24년/.test(sc)) return "전국 '24·'25 혼재";
        if (/2025\.1~8월/.test(sc)) return /단가/.test(sc) ? '전국 25.1~8월\n÷ 대구 단가' : '전국 25.1~8월';
        if (/2025년/.test(sc)) return '전국 2025 조사';
        throw new Error(`calibration.json ${r.stat} 의 공식 범위를 줄여 쓸 규칙이 없습니다: ${sc}`);
      };
      const calLine = (k, lab, fm) => { const r = calRow(k); const v = (prof) => (r.synthetic[prof].normal ? r.synthetic[prof].normal.mean : r.synthetic[prof].all.mean); return [lab, fm(v('default')), fm(v('official_2025')), fm(r.official.value), scope(r)]; };
      const cr = [['통계', '가짜\n기본', '보정\n프로필', '공식', '공식 범위'],
        calLine('meals_per_child_month', '아동당 월 식수 환산', (x) => f2(x)),
        calLine('tx_per_child_month', '아동당 월 결제 건수 *', (x) => f2(x)),
        calLine('amount_per_child_month', '아동당 월 집행액(원)', (x) => fmt(Math.round(x))),
        calLine('night_amount_share', '심야 결제(금액)', pct1),
        calLine('unspent_share', '미사용(미집행)', pct1),
        calLine('conv_merchant_share', '편의점 가맹점 비중', pct1)];
      smallTable(s, cr, { fs: 12, hfs: 12, colOpts: { 0: { bold: true }, 1: cc, 2: cc, 3: { align: 'center', bold: true } }, table: { x: 0.55, y: 2.06, w: 6.0, colW: [1.82, 0.86, 0.86, 0.92, 1.54], rowH: [0.5, 0.52, 0.34, 0.34, 0.34, 0.34, 0.34] } });
      const po = op(aiCond('profile_official'), 'suspend');
      box(s, 0.55, 4.96, 6.0, 1.96, null, lines([
        ['요약 ', `공식 쪽으로 옮겨감 ${CAL_SUM['공식 쪽으로 옮겨감'] || 0} · 멀어짐 ${CAL_SUM['공식 값에서 멀어짐'] || 0} · 출처 없음 ${CAL_SUM['출처 없음'] || 0} — 심야는 보정해도 ${pct1(calN('night_amount_share', 'official_2025'))}로 공식 ${pct1(calRow('night_amount_share').official.value)}보다 낮음`],
        ['못 맞춤 ', `1회 ${fmt(PER_PAY)}원 한도라 건수를 맞추면 집행액·미사용은 멀어짐 · * 공식 1건 ≈ ${calRow('per_tx_meals').official.value.toFixed(1)}식(단위 다름)`],
        ['탐지 ', `보정 프로필에서도 정지 권고 ${po.tp}/${po.tp + po.fn} · 오권고 ${po.fp} — 분포를 옮겨도 무너지지 않는다는 확인일 뿐`],
      ]), { fs: 14, ls: 1.0, psa: 6, fill: C.soft });
      // 오른쪽 — 외부 공개 사기 데이터 (external.json comparison)
      text(s, [{ text: '외부 공개 사기 데이터  ', options: { bold: true, color: C.blue } }, { text: '다른 도메인 — 우리 성능 아님', options: { color: C.accent, bold: true } }], { x: 6.75, y: 1.7, w: 6.03, h: 0.32, fontSize: 14 });
      const XN = { creditcard: 'creditcard', sparkov: 'Sparkov 카드', paysim: 'PaySim 송금', sparkov_mm: 'Sparkov\n가맹점-월 *' };
      const NAT = (x) => (x.nature || '').startsWith('실거래') ? '실거래' : '합성';
      const xr = [['데이터\n(시험 집합)', '성격', '우리 방법\nROC·PR', '지도(라벨)\nROC·PR', '금액만\nROC·PR', 'PR\n무작위']];
      ['creditcard', 'sparkov', 'paysim', 'sparkov_mm'].forEach((ds) => {
        const x = X_CMP(ds);
        const bad = x.beats_trivial_pr === false;
        xr.push([XN[ds], NAT(x), `${f2(x.ours.roc)}·${f3(x.ours.ap)}`, `${f2(x.supervised.roc)}·${f3(x.supervised.ap)}`,
          { t: x.trivial ? `${f2(x.trivial.roc)}·${f3(x.trivial.ap)}` : '—', o: bad ? { color: C.accent, bold: true } : {} }, x.pr_baseline.toFixed(4)]);
      });
      smallTable(s, xr, { fs: 12, hfs: 12, colOpts: { 0: { bold: true }, 1: cc, 2: cc, 3: cc, 4: cc, 5: cc }, table: { x: 6.75, y: 2.06, w: 6.03, colW: [1.35, 0.6, 1.06, 1.06, 1.18, 0.78], rowH: [0.5, 0.34, 0.34, 0.34, 0.5] } });
      const mmx = X_CMP('sparkov_mm');
      box(s, 6.75, 4.18, 6.03, 2.74, null, lines([
        ['읽는 법 ', '라벨 없는 방법의 PR AUC 는 모두 지도학습보다 낮음 → 담당자 확인 결과(라벨)가 쌓이면 지도 모델을 더함'],
        ['빨간 칸 ', 'Sparkov 두 평가는 금액만 본 기준선보다도 PR AUC 가 낮음 — 우리 입력과 가장 닮은 데이터에서 짐'],
        ['* 가맹점-월 ', `탐지기를 그대로 적용 · 양성은 도난 카드가 쓰인 가맹점(공모 아님) · 정지 권고 ${mmx.suspend_all_months.flagged}건 중 정답 ${mmx.suspend_all_months.tp}`],
        ['출처 ', `${ACQ_WHERE} — 인증 없음, ${ACQ_N}곳 다시 받아 sha256 일치 · ${X_NODECK.join('·')} 는 비상업 라이선스라 보고서에만`],
      ]), { fs: 14, ls: 1.0, psa: 6, fill: C.blueSoft });
    },
  },
  {
    id: 'B25', kw: `${RT_N}종 중 ${RT_HIT}종만`, answer: `특징을 보지 않은 별도 AI 세션의 새 수법 ${RT_N}종 중 ${RT_HIT}종만 검토 목록 — 둘 다 부록에 드러난 축`,
    title: 'AI ⑤ 블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음',
    when: 'Q5 · Q7 "기준을 알면 피해 가지 않나" · Q28 "같은 계열 AI면 블라인드인가" · Q29 "놓친 수법은 어떻게 잡나"',
    note: () => `레드팀 작성자는 탐지기를 만들지 않은 같은 계열 모델(Claude)의 별도 AI 세션이다(사람 팀원 아님). 규약: 부록 A 와 지시문(docs/ai/redteam_prompt.md — 결제 건수 힌트 포함, 한계로 적음)만 받고 FEATURES·detect·덱 B15~B17 을 보지 않는다고 선언 → 패턴 파일 선커밋(${AIR.git.pattern_commit.commit.slice(0, 7)}) → 탐지기 수정 없이 평가 → 결과를 본 뒤 사후 분석(docs/ai/redteam_postmortem.md)과 변형 판정. 블라인드는 선언과 git 순서로만 지켰다. 표의 AUC 는 합성 조건과 같은 모집단 A(판정 대상) — 보류된 양성이 없어 B(전체)로 재면 ROC 가 조금 오른다.`,
    draw(s) {
      const cc = { align: 'center' };
      const H = ['redteam_base', 'redteam_camo_100', 'redteam_camo_50'].map((id) => AIR.headline[id]);
      const rr = [['새 수법 (가맹점-월 30)\n합성 데이터 기준', '기본\n검토 · 정지', '위장 100%\n검토 · 정지', '위장 50%\n검토 · 정지']];
      // 놓친 둘(카드 맡기기 · 카드 대여) 줄은 칸 전체 soft 면 + 이름 굵은 빨강
      Object.keys(AIR.patterns).forEach((k) => {
        const miss = RT_H.missed_unexposed.includes(k);
        const mo = miss ? { fill: { color: C.soft } } : null;
        rr.push([{ t: (RT_NAME[k] || k) + (RT_H.borderline.includes(k) ? ' (경계)' : ''), o: miss ? Object.assign({ bold: true, color: C.accent }, mo) : {} },
          ...H.map((h) => ({ t: `${kn2(h.per_pattern_review[k])} · ${kn2(h.per_pattern_suspend[k])}`, o: mo || {} }))]);
      });
      rr.push([{ t: '전체', o: { bold: true } }, ...H.map((h) => `${kn2(h.review_recall)} · ${kn2(h.suspend_recall)}`)]);
      // 모집단 표기 — 'A' 대신 '판정 대상'(결제 MIN_TX 건 이상 가맹점-월)이라 적고, 아래 글에 그 수와 전체(120곳 × 30)로 잰 수를 둔다(redteam.json headline · conditions)
      rr.push([{ t: 'ROC · PR (운영 순서 · 판정 대상)', o: { bold: true } }, ...H.map((h) => `${f2(h.auc_population_scored.level.roc)} · ${f2(h.auc_population_scored.level.ap)}`)]);
      rr.push([{ t: 'PR 규칙 · AI (판정 대상)', o: { bold: true } }, ...H.map((h) => `${f2(h.auc_population_scored.rule.ap)} · ${f2(h.auc_population_scored.anomaly_pct.ap)}`)]);
      rr.push([{ t: `대비: 기존 ${AIM.patterns.length}종 ROC · PR (판정 대상)`, o: { color: C.muted } }, ...['base', 'camo_100', 'camo_50'].map((id) => ({ t: `${f2(lvl(aiCond(id)).roc)} · ${f2(lvl(aiCond(id)).ap)}`, o: { color: C.muted } }))]);
      smallTable(s, rr, { fs: 12, hfs: 12, colOpts: { 1: cc, 2: cc, 3: cc }, table: { x: 0.55, y: 1.74, w: 6.9, colW: [2.4, 1.5, 1.5, 1.5], rowH: [0.56, 0.37, 0.37, 0.37, 0.37, 0.37, 0.5, 0.5, 0.5] } }); // 아래 끝 5.65 — 마지막 세 줄은 머리가 두 줄
      const rtS = RT_H.suspend_scored, rtAll = op(RT_B, 'suspend');
      must(rtS.tn + rtS.fp + rtS.tp + rtS.fn === RT_H.n_scored && rtS.tn + rtS.fp === RT_H.n_scored - RT_N * SEEDS && RT_BA.unscored.pos === 0, 'B25: 판정 대상 = n_scored, 정상 = n_scored − 새 수법 4종 × 30');
      must(rtAll.tn + rtAll.fp + rtAll.tp + rtAll.fn === N_SIM_SHOPS * SEEDS && rtAll.tp === rtS.tp && rtAll.fn === rtS.fn, 'B25: 전체 모집단 = 가상 가게 120곳 × 30 — 양성은 모두 판정 대상 안');
      text(s, `정상 가게 정지 권고는 ${AIR.conditions.length}개 조건 모두 ${AIR.conditions.reduce((a, c) => a + op(c, 'suspend').fp, 0)}건 — 모르는 수법 앞에서 조용해질 뿐 거짓 경보는 늘지 않음. 대비 행은 같은 시드·설정의 기존 ${AIM.patterns.length}종(순환 평가). 판정 대상 = 결제 ${MIN_TX}건 이상 가맹점-월 ${fmt(RT_H.n_scored)}(정상 ${fmt(rtS.tn)} · 보류 양성 0) — 전체 ${N_SIM_SHOPS}곳 × ${SEEDS}로 재면 정상 ${fmt(rtAll.tn)}.`, { x: 0.55, y: 5.8, w: 6.9, h: 1.12, fontSize: 13, color: C.ink, lineSpacingMultiple: 1.05 }); // 표 아래 끝(5.65)과 0.15 띄움 · 13pt 네 줄 ≈ 0.9in
      must(['card_custody', 'card_lending'].every((k) => RT_H.missed_unexposed.includes(k)), 'B25: 놓친 둘은 카드 맡기기 · 카드 대여');
      box(s, 7.65, 1.74, 5.13, 2.62, '무엇을 놓쳤나 (사후 분석 — 탐지기는 고치지 않음)', lines([
        ['놓친 둘 ', `— 매일 같은 시각·같은 금액의 기계적 반복(${RT_NAME.card_custody}), 평소 동네에서 먼 결제(${RT_NAME.card_lending})를 보는 특징이 없음(가맹점 단위 특징만 씀)`],
        ['잡힌 둘 ', `— ${RT_AXES.join('·')}: 부록 A 에 이미 드러난 축. ${RT_BORDER.join('·')}는 평가자 판정 경계라 빼면 ${korN(RT_N_STRICT)} 중 ${korN(RT_HIT_STRICT)}`],
      ]), { fs: 14, tfs: 14, ls: 1.05, psa: 6, fill: C.soft, tcolor: C.accent });
      box(s, 7.65, 4.48, 5.13, 2.44, '대책 — 라운드 2 후보(미구현)', lines([
        `같은 지갑·같은 가게 결제의 시각·금액 규칙성(${RT_NAME.card_custody})`,
        `평소 결제 동네 대비 거리 — 가명 이력만, 개인정보 검토 뒤(${RT_NAME.card_lending})`,
        '고쳐도 라운드 1 결과는 그대로 두고, 사람 외부인의 새 수법으로 건수 힌트 없이 다시 블라인드',
      ], { bullet: true, psa: 6 }), { fs: 14, tfs: 14, ls: 1.05, fill: C.blueSoft });
    },
  },
  {
    id: 'B26', kw: '합성·근접 분포에서만', answer: `Claude 생성기 ${L_GEN}개로 지도학습 — 놓친 둘은 합성·근접 분포에서만 검토 목록에`,
    title: 'AI ⑥ Claude API로 만든 라벨 데이터로 지도학습',
    when: 'Q31 "AI를 학습시켰나요?" · Q29 "놓친 수법은 어떻게 잡나" · Q25 "지도학습이 더 높지 않나" · 팀장 요청(API 크레딧으로 학습)',
    note: () => {
      const o = (k) => L_OPS[k];
      const rec = (x) => `${(100 * x.tp / (x.tp + x.fn)).toFixed(1)}%`; // 혼동행렬에서 바로 — 반올림을 두 번 하지 않게
      const fpr = (x) => `${(100 * x.fp / (x.fp + x.tn)).toFixed(2)}%`;
      const vac = (op) => kn2(L_VAC[op].vacant);
      const nap = L_NAP.conditions.redteam_base.sup_hgb;
      const pi = L_PI[0];
      const ciN = (x) => `${f3(x.ap)} [${f2(x.ap_ci[0])}–${f2(x.ap_ci[1])}]`;
      const so = LH.supervised_only;
      const soTop = (id) => Object.entries(so[id].top_reason || {}).slice(0, 2).map(([k, v]) => `${k} ${v}`).join(', ');
      const px = LH.proximity;
      return `숫자는 모두 docs/ai/llm/train_eval.json(scripts/train_supervised.py — 이 단계 API ${LT.api_calls}회)과 generation.json·usage_ledger.jsonl 에서 읽는다. 합성 데이터 기준이고, 학습 데이터의 생성기는 Claude 가 탐지기 특징을 보지 않고 쓴 시나리오다. Claude 를 미세조정한 것이 아니다 — Claude(요청 모델 ${LG.models.requested.codegen}. 분류 체계 첫 응답(시나리오 ${LG.taxonomy.counts.first_response}개와 closest_holdout 판단)은 요청 모델이 거절해 서버측 폴백으로 ${L_TF.served_model}가 썼고, 생성기 ${L_GEN}개 중 ${Object.entries(LG.models.served.passed_generators_by_final_model).filter(([m]) => m !== LG.models.requested.codegen).map(([m, n]) => `${n}개는 ${m}`).join('·')})는 부록 A 와 평가 전용 수법 ${L_HOLD}종의 행동 명세(레드팀 R1 은 시각·금액·빈도·거리까지 담은 설명 — 조건 1에는 '카드 대여' 예시도 있었다)를 보고 생성기 코드 ${L_GEN}개(${L_FAM}계열)를 썼다. API ${L_CALLS}회 $${L_COST.toFixed(2)}는 원장 기준 보수적 추정(팀 단가표 · 캐시 읽기 0.1배 · 폴백은 시도별 단가 합, 예산 $${L_BUDGET})이고, 헬퍼 도입 전 키 확인 ${L_OUT.calls}회(≈$${L_OUT.cost_usd_approx})는 원장 밖이다. 생성기는 격리 하위 프로세스(네트워크 분리·권한 낮춤·시간 제한)에서만 실행했다. 우리 쪽 지도 모델(로지스틱 회귀 · 그래디언트 부스팅, 하이퍼파라미터 고정 — 사전 등록 증빙은 없음)을 그 라벨로 학습했다. 데이터: 생성기 ${L_GEN} × 시드 ${LT.args.seeds} × 위장 없음/있음 = ${fmt(L_TRAIN.months)}달, 판정 대상 가맹점-월 ${fmt(L_TRAIN.rows_scored)}건 중 양성 ${fmt(L_TRAIN.pos)}(${pctL(L_TRAIN.prevalence_scored)}). 시드는 평가 전용(1~30)과 겹치지 않고, 생성기마다 마지막 ${LT.args.calib_seeds}개 시드는 문턱 보정에만 썼다. 주 모델(부스팅)은 평가 전용 데이터를 보기 전 규칙(교차검증 PR AUC)으로 정했다 — 로지스틱 회귀(화면에서 뺌)는 교차검증 ${ciN(LH.lofo_pooled.sup_lr)} · 레드팀 ${L_RT.map((id) => f3(LH.eval_only[id].auc.sup_lr.ap)).join('·')}이고, 기본 조건 학교 앞 인기 분식집 ${LT.normal_fpr.ops.op_sup_lr_review.benign_edge_flagged.popular_lunch[1]}건을 확인 필요 문턱에서 ${LT.normal_fpr.ops.op_sup_lr_review.benign_edge_flagged.popular_lunch[0]}건 표시(부스팅 ${LT.normal_fpr.ops.op_sup_hgb_review.benign_edge_flagged.popular_lunch[0]}건). 탐지기(app/fraud.py)는 바꾸지 않았다.\n교차검증의 합산 PR AUC 는 계열 하나씩 뺀 서로 다른 8개 모델의 점수를 모은 값이고 괄호는 달 단위 부트스트랩 CI 다(계열 간 변동은 담지 않음). 계열별 PR AUC: 부스팅 ${L_RANGE('sup_hgb')}(계열 단위 t-구간 ${f2(L_FAMS.sup_hgb.t_ci95[0])}–${f2(L_FAMS.sup_hgb.t_ci95[1])}) · 기존 ${L_RANGE('level_score')} · 하이브리드 ${L_RANGE('hyb_hgb')}. 교차검증 운영점(양성 ${fmt(o('op_sup_hgb_high').tp + o('op_sup_hgb_high').fn)}건 · 재현율 · 정상 오탐률): 기존 검토 ${rec(o('op_existing_review'))} · ${fpr(o('op_existing_review'))} / 지도 고확신 ${rec(o('op_sup_hgb_high'))} · ${fpr(o('op_sup_hgb_high'))}(정밀도 ${f2(o('op_sup_hgb_high').precision)}) / 지도 확인 필요 ${rec(o('op_sup_hgb_review'))} · ${fpr(o('op_sup_hgb_review'))} / 하이브리드 대기열 ${rec(o('op_hyb_hgb_review'))} · ${fpr(o('op_hyb_hgb_review'))}. 기본 조건 정상 ${fmt(L_FPR_B.op_existing_review[1])}곳 표시: 기존 검토 ${L_FPR_B.op_existing_review[0]} · 지도 확인 필요 ${L_FPR_B.op_sup_hgb_review[0]} · 하이브리드 ${L_FPR_B.op_hyb_hgb_review[0]}.\n하이브리드: 정지 권고(기존 규칙 그대로) > 확인 필요(규칙 이유 있음) > 지도 표시(규칙 이유 없음, 지도 확률만) > 참고 순으로 줄 세운다 — 지도 확률은 같은 등급 안의 순서만 정해, 이유 없는 고확률 가게가 이유 있는 가게를 앞지르지 않는다(그래서 하이브리드 PR AUC 가 지도 모델보다 낮다). 지도 표시에는 가림 기여도 상위 특징을 이유로 붙인다 — 레드팀 기본 조건 지도 표시 ${so.redteam_base.n}건(부정 ${so.redteam_base.by_group.fraud} · 정상 ${so.redteam_base.by_group.normal}), 이유 1위 ${soTop('redteam_base')}. 구조상 지도 모델은 정지 권고를 만들 수 없다(하이브리드의 정지 권고 수는 결과가 아니라 설계상 기존과 같음 — 정상 가게 정지 권고 ${L_FPR_B.op_existing_suspend[0]}).\n근접성(화면 오른쪽): 생성기 ${L_GEN}개 중 ${L_NEAR.length}개가 R1 수법을 가장 가깝다고 스스로 적었다(맡기기·대여 ${L_NEAR_ML}개). 그 ${L_NEAR.length}개를 모두 빼고 다시 학습하면 맡기기·대여 검토(하이브리드, 30건 중, 기본·위장 100%·50%) ${L_RT.map((id) => L_CL(L_R1, id)).join(' / ')}(같은 수를 무작위로 뺀 대조 평균 ${L_RT.map((id) => L_CLR(L_RND, id)).join(' / ')}), 규모 특징까지 빼면 ${L_RT.map((id) => L_CL(L_R1NV, id)).join(' / ')}(무작위 대조 + 규모 특징 제외 평균 ${L_RT.map((id) => L_CLR(L_RNDNV, id)).join(' / ')}). 즉 '0 → 30'은 근처 시나리오와 덧붙인 결제의 규모 흔적이 함께 만든 결과다. 자동 근접 점검(지도 입력 공간에서 생성기 양성 중심이 R1 양성 구름 반경 안이고 정상보다 가까운지)은 ${px.n_generators}개 중 ${px.auto_near_r1.length}개를 R1 근처로 판정(자기 보고에 없던 ${px.auto_near_r1_not_self_reported.length}개 포함) — 자기 보고와 합친 ${L_R1D.n_excluded}개를 빼고 규모 특징도 빼면 ${L_RT.map((id) => L_CL(L_R1D, id)).join(' / ')}. 업종 내 z 특징만으로 재면 맡기기·대여 양성의 중심이 정상 가게 구름 안이다(그래서 비지도 탐지기가 놓쳤고, 지도 모델은 규모 원값으로 잡았다). 심야 보호자 대리 사용 하나만 빼는 점검: 시나리오 ${L_NAP.n_excluded}개 제외 시 기본 조건 PR AUC ${f3(nap.full.ap)} → ${f3(nap.ablated.ap)}.\n(화면에서 뺀 단서) 규모 지름길: 중요도 1위 ${LT.features.labels[pi.feature]}(뒤섞으면 PR AUC ${f3(pi.mean)} 감소) · 부정 없이 손님만 40가구 많은 정상 자리 ${L_VAC.op_sup_hgb_review.vacant[1]}곳 표시 — 기존 검토 ${vac('op_existing_review')} · 지도 고확신 ${vac('op_sup_hgb_high')} · 지도 확인 필요 ${vac('op_sup_hgb_review')}. 그 바쁜 정상 자리(같은 시드 달의 vacant 행만, 같은 달 묶음으로 부트스트랩)를 음성으로 섞어 다시 재면 레드팀 PR AUC 기존 ${L_RT.map((id) => f3(LH.mixed_with_busy_normal[id].level_score.ap)).join('·')} · 부스팅 ${L_RT.map((id) => f3(LH.mixed_with_busy_normal[id].sup_hgb.ap)).join('·')} · 규모 특징 뺀 부스팅 ${L_RT.map((id) => f3(LH.mixed_with_busy_normal[id].nv_sup_hgb.ap)).join('·')}. 규모와 상관된 특징(원값 건수·IF 점수)이 남아 있어 규모의 영향을 다 지운 것은 아니다. '평소 동네' 특징이 없어 카드 대여는 대여 자체가 아니라 덧붙은 결제의 흔적으로 잡힌 것으로 본다. 생성기 근거 문장은 사람이 확인하지 않았다. HIGH_FPR(고확신 문턱)의 기준 수는 평가 전용 기본 조건의 음성 수에서 왔다. 다음 생성은 평가 전용 수법을 이름·계열만 주는 프롬프트 판 2로 한다.`;
    },
    draw(s) {
      const cc = { align: 'center' };
      const ci = (a) => `${f3(a.ap)} [${f2(a.ap_ci[0])}–${f2(a.ap_ci[1])}]`;
      const rt = (get) => L_RT.map((id) => f3(get(id)));
      // 왼쪽 위 — PR AUC 표(교차검증 = 학습 데이터 안, 계열 하나를 통째로 뺌 · 레드팀 R1 = 학습·문턱에 쓰지 않은 평가 전용)
      text(s, [{ text: 'PR AUC  ', options: { bold: true, color: C.blue } }, { text: '합성 데이터 기준 · 레드팀은 학습·문턱에 안 쓴 평가 전용', options: { color: C.muted } }], { x: 0.55, y: 1.7, w: 7.3, h: 0.32, fontSize: 14 });
      const rb = f3(aiCond('redteam_base', AIR).ap_random_baseline);
      must(L_RT.every((id) => f3(aiCond(id, AIR).ap_random_baseline) === rb), 'B26: 레드팀 세 조건의 무작위 PR AUC 가 같다');
      // 로지스틱 회귀는 화면에서 뺐다(노트에 숫자) — 주 모델은 미리 정한 규칙대로 부스팅
      const pr = [['점수', `교차검증 ${L_FAM}계열 합산\n[달 단위 부트스트랩 CI]`, '레드팀 R1\n기본', '레드팀 R1\n위장 100%', '레드팀 R1\n위장 50%'],
        ['기존 운영 점수(비지도)', ci(LH.lofo_pooled.level_score), ...rt((id) => LH.eval_only[id].auc.level_score.ap)],
        [{ t: '지도 부스팅(주 모델)', o: { bold: true } }, { t: ci(LH.lofo_pooled.sup_hgb), o: { bold: true } }, ...rt((id) => LH.eval_only[id].auc.sup_hgb.ap).map((t) => ({ t, o: { bold: true } }))],
        ['하이브리드(이유 먼저)', ci(LH.lofo_pooled.hyb_hgb), ...rt((id) => LH.eval_only[id].auc.hyb_hgb.ap)],
        ['부스팅 − 규모 특징 3개', ci(LH.no_volume.lofo_pooled.sup_hgb), ...rt((id) => L_NV(id).ap)],
        [{ t: '결제 건수만(지름길)', o: { color: C.accent } }, { t: ci(LT.lofo.pooled.auc.n_tx), o: { color: C.accent } }, ...rt((id) => LH.volume_only_auc[id].ap).map((t) => ({ t, o: { color: C.accent } }))]];
      smallTable(s, pr, { fs: 12, hfs: 12, colOpts: { 1: cc, 2: cc, 3: cc, 4: cc }, table: { x: 0.55, y: 2.04, w: 7.3, colW: [2.1, 2.0, 1.06, 1.07, 1.07], rowH: [0.5, 0.29, 0.29, 0.29, 0.29, 0.29] } });
      // 왼쪽 아래 — 레드팀 R1 에서 기존 검토 목록이 놓친 둘(카드 맡기기·카드 대여): 전체 학습 → 근처 생성기 제외 → + 규모 특징 제외, 무작위 대조
      const nfp = L_RT.map((id) => `${L_EV(id).normal_fp.op_existing_review} → ${L_EV(id).normal_fp.op_hyb_hgb_review}`);
      const nNeg = L_EV('redteam_base').neg;
      const full = { per_pattern_review: Object.fromEntries(L_RT.map((id) => [id, { op_hyb_hgb_review: Object.fromEntries(L_ML.map((k) => [k, L_REV(id, 'op_hyb_hgb_review', k)])) }])) };
      const muted = (arr) => arr.map((t) => ({ t, o: { color: C.muted } }));
      const rr = [['맡기기 · 대여 검토 (각 30건 중)\n기존 검토 목록은 모두 0 · 0', '기본', '위장 100%', '위장 50%'],
        [{ t: `하이브리드 — 생성기 ${L_GEN}개 전부`, o: { bold: true } }, ...L_RT.map((id) => ({ t: L_CL(full, id), o: { bold: true } }))],
        [`R1 근처라고 적은 ${L_NEAR.length}개 빼고 학습`, ...L_RT.map((id) => L_CL(L_R1, id))],
        [{ t: '+ 규모 특징 3개도 빼면', o: { color: C.accent, bold: true } }, ...L_RT.map((id) => ({ t: L_CL(L_R1NV, id), o: { color: C.accent, bold: true } }))],
        [{ t: `대조: 무작위 ${L_NEAR.length}개 + 규모 제외(평균)`, o: { color: C.muted } }, ...muted(L_RT.map((id) => L_CLR(L_RNDNV, id)))],
        [`정상 표시 ${fmt(nNeg)}곳 중 (기존 → 하이브리드)`, ...nfp]];
      smallTable(s, rr, { fs: 12, hfs: 12, colOpts: { 1: cc, 2: cc, 3: cc }, table: { x: 0.55, y: 4.18, w: 7.3, colW: [3.4, 1.3, 1.3, 1.3], rowH: [0.5, 0.29, 0.29, 0.29, 0.29, 0.29] } }); // 위 표 아래 끝(≈4.08) · 아래 각주(6.32)와 각각 0.1 띄움
      text(s, `무작위 PR AUC: 교차검증 ${f3(LH.lofo_ap_random_baseline)} · 레드팀 ${rb} · 계열별 PR AUC: 기존 ${L_RANGE('level_score')} · 부스팅 ${L_RANGE('sup_hgb')} · 하이브리드 = 이유 있는 '확인 필요' 먼저, 그다음 지도 표시(이유 없음) · 구조상 지도 모델은 정지 권고를 만들 수 없음`, { x: 0.55, y: 6.3, w: 7.3, h: 0.64, fontSize: BV.caption, color: C.ink, lineSpacingMultiple: 1.0 }); // 11.5 → 12
      // 오른쪽 — 만든 것 · 한계
      box(s, 8.05, 1.72, 4.73, 2.1, '만든 것', lines([
        `Claude가 탐지기 특징을 보지 않고\n부정 생성기 ${L_GEN}개(${L_FAM}계열) 작성\n— API ${L_CALLS}회 $${L_COST.toFixed(2)}(원장 추정)`, // 줄을 정해 끊어 수와 단위('48개')가 갈리지 않게(같은 글자)
        `→ 가맹점-월 ${fmt(L_TRAIN.rows_scored)}건(부정 ${fmt(L_TRAIN.pos)}) 라벨로\n우리 지도 모델 학습`,
        `Claude 미세조정 아님 · 학습·평가 API ${LT.api_calls}회`,
      ]), { fs: 14, tfs: 14, ls: 1.0, fill: C.blueSoft });
      box(s, 8.05, 3.9, 4.73, 3.02, '한계 — 그래서 운영 탐지기엔 넣지 않음', lines([
        ['근접성 ', `— 생성기 쪽 Claude가 평가 전용 ${L_HOLD}종의 행동 명세(시각·금액·빈도·거리)를 봄.\n${L_GEN}개 중 ${L_NEAR.length}개가 R1 근처\n→ 처음 보는 수법 시험 아님`],
        ['규모 지름길 ', `— 부정을 정상 위에 '더하는' 시뮬레이터.\n중요도 1위 ${LT.features.labels[L_PI[0].feature]} · 부정 없는 바쁜 정상 자리\n${L_VAC.op_sup_hgb_review.vacant[1]}곳 중 ${L_VAC.op_sup_hgb_review.vacant[0]}곳 표시`],
        ['같은 세계 ', "— 같은 정상 시뮬레이터 · 문턱도 합성에서 · '평소 동네' 특징 없음 · 사전 등록 없음 → 실데이터 라벨로 다시"],
      ]), { fs: 13.5, tfs: 14, ls: 1.0, fill: C.soft, tcolor: C.accent });
    },
  },
  // ---- B27 신설 — 직접 써 보기(공개 시연 서버). 순서는 README '시연 순서 — 시민 앱 · 관리자 콘솔 · 가맹점 단말', 규칙은 app/services/public_demo.py
  {
    id: 'B27', kw: '폰으로 QR → 시민 앱', answer: DEMO_URL ? '폰으로 QR → 시민 앱 · 발급 승인과 가게 단말은 질의응답 직후 발표자 노트북' : '배포 뒤엔 폰으로 QR → 시민 앱 — 그 전엔 발표자 노트북에서 세 화면', title: DEMO_URL ? '직접 써 보기 — 공개 시연 서버' : '직접 써 보기 — 공개 시연 서버(배포 준비)',
    when: '"지금 써 볼 수 있나" · Q32~Q37 · Q16 라이브 요청 · 질의응답 중 심사위원이 QR로 들어왔을 때',
    note: (ed) => `한 줄 답을 먼저 말한다. ${DEMO_URL ? `QR → ${QR_PAYLOAD}, 화면 주소 ${DEMO_HOST}(입구 — 시민 앱 · 담당자 · 단말 카드). ` : '배포 주소가 아직 없다(이 장의 점선 자리 — 본편에는 자리 표시를 두지 않음) — DEMO_URL 을 넣고 다시 빌드하기 전에는 노트북의 같은 브랜치 로컬 서버로 보여 준다. '}자격 있는 데모 주민은 ${RES_OK_TXT} — ${RES_NO_TXT}라 고르기 전에 말한다. 시민 앱만으로는 흐름이 끝나지 않는다 — 발급 승인(서구청 콘솔)과 결제(가게 단말)는 발표자 노트북의 탭에서 한다(미리 로그인: 관리자 ${PUB.adminH}시간 · 단말 ${PUB.posH}시간). 1인 팀이라 심사위원의 신청은 질의응답이 끝난 직후 승인하고, 대기 신청은 ${PUB.pendingH}시간 뒤 자동 반려된다. 사업 종료·유출 대응 키 교체·과거 키 폐기는 모든 방문자의 증명·지급을 멈추므로 질의응답 중에는 누르지 않는다(${PUB.endResetMin}분 뒤 모든 방문자의 세계가 처음 상태로 — World.reset). 발급기관·가맹점 정지는 ${PUB.restoreMin}분 뒤 저절로 풀린다. 비밀번호·PIN 은 화면에 띄우지 않는다. 본인확인은 모의, 장부는 서버 안 로컬 장부(조회 사이트에 없음 — Q36), 데이터는 합성. 분실 시연은 처음 폰의 본인 확인 화면에 보이는 번호(${RESIDENT_CODE_HINT})를 새 폰의 '다른 폰에서 이어 하기'에 넣는다 — 주민 카드를 다시 고르면 새 가구가 배정돼 옮길 지원금이 없다(app/web/app/app.js · app/services/issuance.py NO_PREVIOUS).`,
    draw(s, ed) {
      const hh = String(PUB.resetHour).padStart(2, '0');
      const steps = [
        ['시민 앱 · 폰', `지갑 만들기 → 데모 주민 고르기(모의 본인확인 — ${PUB.residents}명) → 아동급식 자격 확인 신청 · ${RES_OK_NAMES}${josaEun(RES_OK_NAMES)} 자격 있음, ${RES_NO_NAMES}${josaEun(RES_NO_NAMES)} 거절 사례`],
        ['서구청 콘솔 · 발표자', '처리할 일 → 발급 신청 열기 → 발급 승인(자동 승인 없음) → 증명이 지갑에'],
        ['시민 앱 · 폰', `iM뱅크에 보낼 정보 ${N_SHOWN}가지 · 보내지 않는 ${N_CLAIMS - N_SHOWN}가지를 보고 동의 → 지원금(아동 1명 ${fmt(MONTHLY)}원 — 시연 설정)`],
        ['가게 단말 · 발표자', '금액 → 결제 요청 → 단말의 결제 번호를 시민 앱에 입력 → 승인 · 단말엔 번호와 금액만'],
        ['서구청 콘솔 · 발표자', '발급 대장에서 폐기 → 다음 결제는 장부 규칙이 거절(시민 앱엔 막힘 띠와 이의 안내)'],
      ];
      steps.forEach(([who, body], i) => {
        const y = 1.78 + i * 0.9;
        card(s, 0.55, y, 7.65, 0.8);
        circleGlyph(s, 0.68, y + 0.2, 0.4, String(i + 1), C.im, C.white, 14);
        text(s, who, { x: 1.2, y, w: 1.75, h: 0.8, fontSize: 13, bold: true, color: C.blue, valign: 'middle', lineSpacingMultiple: 1.0 });
        text(s, body, { x: 3.0, y, w: 5.05, h: 0.8, fontSize: 13, color: C.ink, valign: 'middle', lineSpacingMultiple: 1.04 });
      });
      text(s, '1인 팀 — 심사위원의 신청은 질의응답 직후 승인 · 사업 종료·키 교체는 모두에게 영향이라 누르지 않음', { x: 0.55, y: 6.32, w: 7.65, h: 0.55, fontSize: 12.5, color: C.muted, valign: 'middle', lineSpacingMultiple: 1.05 });
      // 오른쪽 — QR(→ /app) · 주소 · 공개 시연 규칙
      const rx = 8.45, rw = 4.33, qd = 2.25; // QR 2.25in(4.33 까지) — 강당 뒤에서도 찍히게
      text(s, '폰 카메라로 → 시민 앱', { x: rx, y: 1.72, w: rw, h: 0.32, fontSize: 14, bold: true, color: C.ink, align: 'center', valign: 'middle' }); // 11번 QR 카드 제목과 같은 ink(수정 3차)
      demoQr(s, rx + (rw - qd) / 2, 2.08, qd);
      demoAddr(s, rx, 2.08 + qd + 0.05, rw, 0.32, { align: 'center' });
      box(s, rx, 4.8, rw, 2.1, '공개 시연 규칙', lines([
        `· 주민을 고를 때마다 빈 가구 배정(주민당 ${PUB.pool})`,
        `· ${PUB.pendingH}시간 넘은 대기 신청은 자동 반려`,
        `· 정지는 ${PUB.restoreMin}분 뒤 자동 해제(확인 받음)`,
        `· 종료·키 교체는 ${PUB.endResetMin}분 뒤 모두 처음 상태`,
        `· 매일 ${hh}시 처음 상태 · /demo 닫힘`,
        '· 로컬 장부 · 규칙 기반 매칭 · 합성 데이터',
        '· 비밀번호 · 단말 PIN 은 화면에 안 씀',
      ]), { fs: 12, tfs: 14, ls: 1.0, fill: C.blueSoft });
    },
  },
];
must(HIDDEN.length === 27 && HIDDEN.every((b, i) => b.id === `B${i + 1}`), '숨김 보조 슬라이드는 B1~B27');
const B_RANGE = `B1~B${HIDDEN.length}`;

// ---------------------------------------------------------------- 덱 만들기
function buildDeck(ed) {
  const pres = new pptxgen();
  pres.layout = 'LAYOUT_WIDE'; // 13.33 × 7.5
  pres.lang = 'ko-KR';
  pres.title = `대구 증명지갑 — ${ed.minutes}분 발표`;
  pres.author = '김수민';
  for (const t of ed.slides) {
    const dark = /^cover|^closing/.test(t.key);
    const s = newSlide(pres);
    DRAW[t.key](s, ed, t);
    if (t.n > 1) footer(s, `${t.n} / ${ed.N}`, dark);
    if (t.key === 'video') s.addNotes(videoNotes(ed, t));
    else notes(s, ed, t);
  }
  HIDDEN.forEach((b, i) => {
    const s = newSlide(pres);
    s.hidden = !SHOW_HIDDEN;
    bHeader(s, b, b.title, b.when);
    b.draw(s, ed);
    footer(s, `보조 ${b.id} · ${ed.N + i + 1}`);
    s.addNotes(`[보조 ${b.id} — 숨김, 질의응답·멘토링용] 꺼낼 때: ${b.when}\n\n${typeof b.note === 'function' ? b.note(ed) : b.note}`);
  });
  if (process.env.KIT_SAMPLE) kitSample(pres); // 리디자인 컴포넌트 견본 두 장(QA 렌더용 — 저장소 덱에는 넣지 않는다)
  return pres;
}
// 리디자인 컴포넌트 견본 — KIT_SAMPLE=1 일 때만 덱 끝에 붙는 두 장(어두운 장 · 밝은 장). 본편에 아직 안 쓴 cards3 · bracketLine · imagePanel · dottedGuide · 밝은 변형의 렌더 확인용
function kitSample(pres) {
  const d = newSlide(pres); d.hidden = !SHOW_HIDDEN;
  darkSlide(d);
  dottedGuide(d, 6.665, 0.0, 0.34);
  headline2(d, '컴포넌트 견본 — 어두운 장', '세 칸 카드와 [ 구호 ] 와 그림판', { kicker: 'KIT SAMPLE', keyword: '세 칸 카드' });
  cards3(d, 2.3, 2.5, [
    { title: '시민 앱', body: '지갑을 만들고\n구청 자격 확인 신청', img: { file: 'apps/app-home.png', pw: 390, ph: 844, crop: { x: 0, y: 0, w: 390, h: 420 } } },
    { title: '기관 콘솔', body: '발급 신청 검토 · 폐기', key: true },
    { title: '가게 단말', body: '번호와 금액만' },
  ], { imgH: 1.2 });
  bracketLine(d, 5.05, '덜 보여주고, 더 받는다');
  captionLine(d, ['견본 — 숫자 없음 · 저장소 덱에 넣지 않음'], { align: 'right' });
  footer(d, 'KIT', true);
  const l = newSlide(pres); l.hidden = !SHOW_HIDDEN;
  lightSlide(l);
  headline2(l, '컴포넌트 견본 — 밝은 장', '낱말 강조는 민트 면 위 ink 글자', { kicker: 'KIT SAMPLE · LIGHT', keyword: '민트 면' });
  const tw = (G.w - 0.5) / 3;
  kpiTile(l, G.x, 2.4, tw, 1.7, '0.77', 'PR AUC · 견본', { sub: '밝은 장 KPI' });
  heroNumber(l, G.x + tw + 0.25, 2.4, tw, 1.7, '4,659', '곳', '큰 숫자 · 견본', { sub: '밝은 장 hero' });
  statBars(l, G.x + 2 * (tw + 0.25), 2.4, tw, 1.7, [{ label: 'A', value: 3 }, { label: 'B', value: 7, key: true }], { fmt: (v) => `${v}건` });
  stepChevrons(l, G.x, 4.5, G.w, 0.9, [{ head: '①', body: '하나' }, { head: '②', body: '둘', key: true }, { head: '③', body: '셋' }]);
  chipDark(l, G.x, 5.6, 2.2, 0.38, '칩 · 기본'); chipDark(l, G.x + 2.4, 5.6, 2.2, 0.38, '칩 · 민트', { tone: 'mint' }); chipDark(l, G.x + 4.8, 5.6, 2.2, 0.38, '칩 · 빨강', { tone: 'red' });
  captionLine(l, ['견본 — 숫자 없음 · 저장소 덱에 넣지 않음'], { marks: [['견본', { color: THEME.light.red, bold: true }]] });
  footer(l, 'KIT · LIGHT');
}

// ---------------------------------------------------------------- 대본 파일
// 보조 참조 — 'B7' → B7(덱 번호), '§screens' → 본편 번호(사람마다 자기 화면). 그 밖의 글은 그대로 둔다
const MAIN_NAME = { closing: DEMO_URL ? '마무리 · 직접 써 보기 QR' : '마무리 · 세 화면 시연 안내', screens: '사람마다 자기 화면', after: '같은 하루, 증명지갑으로', why: '왜 블록체인인가', limits: '아직 부족한 점', video: '시연 영상', biz: '사업화' };
function refs(ed, str) {
  return String(str)
    .replace(/§([a-z]+)(\()?/g, (m, key, paren) => { const n = ed.no(key); if (!n) return m; const name = MAIN_NAME[key] || key; return paren ? `본편 ${n}번 '${name}'(` : `본편 ${n}번(${name})`; })
    .replace(/\bB(\d{1,2})\b/g, (m, n) => (parseInt(n, 10) >= 1 && parseInt(n, 10) <= HIDDEN.length ? `B${n} → **${ed.N + parseInt(n, 10)}번**` : m));
}
const bRef = (ed, id) => refs(ed, id);
function videoSplit(ed, t) {
  const v = VIDEO_TALK[ed.minutes];
  const pre = Math.round(nchar(v.pre) / 3.5), post = Math.round(nchar(v.post) / 3.5);
  return { pre, post, chars: nchar(v.pre + v.post), spare: t.sec - VIDEO_DURATION - pre - post };
}
function buildScript(ed) {
  const L = [];
  const isFinal = ed.minutes === 10;
  const vt = ed.slides.find((t) => t.key === 'video');
  L.push(`# 발표대본 — 대구 증명지갑 (${ed.minutes}분판${isFinal ? ' · 발표 10분 + 질의응답 5분 — 최종본' : ' · 발표만 15분 — 저장소에 두지 않는 판'})`);
  L.push('');
  if (isFinal) {
    L.push("- 확정된 형식: **발표 10분 + 질의응답 5분**. 이 판이 최종본이고, 질의응답 5분은 D(발표력·질의응답 10점)뿐 아니라 A~C의 심도를 보여 줄 두 번째 기회입니다. 맨 끝의 '질의응답 5분 구성'(핵심 12 · 위험 5 · 시나리오 3, 무대용 `질의응답_카드.pdf`)이 본편만큼 중요합니다.");
    L.push('- 심사 배점표(A 데이터·기술 40 · B 완성도 30 · C 사업화 20 · D 발표력·질의응답 10)로 점검한 결과와 수정 계획은 `심사기준_점검.md`에 있습니다. 아래 타이밍 표의 \'답하는 심사 항목\' 열이 그 대응입니다.');
  } else {
    L.push('- 언제 쓰나: 발표만 15분일 때. 이 판은 심사 배점표 기준 수정(10분판) 전 상태이고 저장소에 산출물을 두지 않습니다 — `DECK_MINUTES=15` 로 필요할 때 만듭니다.');
  }
  L.push(`- 덱: \`docs/presentation/대구증명지갑_발표_${ed.minutes}분.pptx\` (본편 ${ed.N}장 + 숨김 보조 ${HIDDEN.length}장 = ${ed.N + HIDDEN.length}장). 인쇄본: \`대구증명지갑_발표_${ed.minutes}분.pdf\`(숨김 슬라이드 빠짐).`);
  L.push(`- 말하기 속도: 1초에 ${RATE_LIMIT}글자(공백 제외) 이하가 상한, 리허설 목표는 ${RATE_TARGET} 이하. 슬라이드 노트에도 같은 대본이 "[N초]"로 들어 있습니다. 합계 ${ed.total}초.`);
  L.push(`- 본편 화면과 대본은 쉬운 말로 씁니다. 기술(검증 6단계, 장부 규칙, 가스 표, AI 판정 규칙, 위장 실험, 한계 상세, 사업화 수치)은 숨김 보조 슬라이드 ${B_RANGE}에 있고 질의응답·멘토링에서 꺼냅니다.`);
  if (isFinal) {
    L.push(`- 사람별 화면(시민 앱 /app · 기관 콘솔 /admin · 가게 단말 /pos)은 이 브랜치(합본 — PR #5 + PR #6)에 있고, 본편 ${ed.no('after')}번 캡처${CLIP ? `와 ${ed.no('screens')}번의 클립(지금 코드를 실제 브라우저로 누른 ${CLIP_LEN} — \`media/live_clip.mp4\`, 로컬 장부 · 합성 데이터)` : `·${ed.no('screens')}번 캡처`}가 그 화면입니다. 같은 코드를 공개 시연 서버(render.yaml — ${PUB_LINE} · 규칙 기반 매칭)로 ${DEMO_URL ? '띄웠습니다' : '띄울 준비를 했습니다(배포 전)'}. 시연 영상은 그 전 통합 화면이고 다시 찍지 않습니다${VIDEO_IS_FIXED ? ` — 발표와 반대이던 자막·화면 ${VFIX_PLACES}곳은 정정판(\`${path.basename(VIDEO_PATH)}\`)에서 '정정' 표시와 함께 고쳤습니다` : ''}.`);
    if (RF.ok) L.push(`- 시험망 보강(${RF.date}, 같은 배포 · 거래 ${RF.n}건): ${RF_LINE} — ${RF_STILL}. 해시는 보조 B10(${ed.N + 10}번)과 \`docs/deck/testnet_evidence.md\` 끝 표.`);
    L.push(DEMO_URL
      ? `- 공개 시연 주소: \`${DEMO_URL}\` — ${ed.no('closing')}번·보조 B27(${ed.N + 27}번)에 주소와 QR(→ \`${QR_PAYLOAD}\`)이 있고, ${ed.no('screens')}번은 '마지막 장 QR'을 가리킵니다. 1인 팀이라 심사위원의 신청은 질의응답 직후 승인합니다.`
      : `- 공개 시연 주소: **아직 없음(배포 주소: 발표 전 입력)** — 지금 판의 ${ed.no('screens')}번·${ed.no('closing')}번은 '질의응답 때 노트북으로 세 화면 시연'이라 적혀 있고 본편에는 자리 표시가 없습니다(점선 QR 자리는 숨김 B27 에만). 팀장이 Render 에 배포한 뒤 \`docs/presentation/demo_url.txt\` 첫 줄에 주소를 적고(또는 \`DEMO_URL=https://<이름>.onrender.com\`) 다시 만들면 ${ed.no('closing')}번·B27 에 주소와 QR, ${ed.no('screens')}번에 '마지막 장 QR' 안내가 들어가고, ${ed.no('screens')}번·${ed.no('closing')}번 대본과 Q16·Q32 답이 '공개 서버' 쪽 문장으로 바뀝니다(글자 수는 같은 배분).`);
  }
  L.push('');
  L.push('## 타이밍');
  L.push('');
  L.push(`| # | 제목 | 초 | 누적 | 글자 | 글자/초 |${isFinal ? ' 답하는 심사 항목 |' : ''}`);
  L.push(`|---|---|---|---|---|---|${isFinal ? '---|' : ''}`);
  let acc = 0;
  for (const t of ed.slides) {
    acc += t.sec;
    const r = rateOf(ed, t);
    L.push(`| ${t.n} | ${t.title} | ${t.sec} | ${mmss(acc)} | ${r.c} | ${r.r.toFixed(2)}${t.key === 'video' ? ` (영상 밖 ${r.avail.toFixed(1)}초)` : ''} |${isFinal ? ` ${t.rubric || ''} |` : ''}`);
  }
  L.push(`| 합계 | | ${ed.total} | ${mmss(ed.total)} | | |${isFinal ? ' |' : ''}`);
  L.push('');
  const startOf = (key) => mmss(ed.slides.slice(0, ed.no(key) - 1).reduce((a, t) => a + t.sec, 0));
  const maxRate = Math.max(...ed.slides.filter((t) => t.key !== 'video').map((t) => rateOf(ed, t).r));
  L.push(`'왜 블록체인'은 ${startOf('why')}에${ed.no('screens') ? `, '사람마다 자기 화면'은 ${startOf('screens')}에` : ''}, 사업화는 ${startOf(isFinal ? 'biz' : 'biz')}에 시작합니다. 글자/초 최대 ${maxRate.toFixed(2)}(영상 밖 기준, 상한 ${RATE_LIMIT} · 목표 ${RATE_TARGET}). ${ed.total}초를 넘기면 먼저 깎을 문장은 ${ed.no('closing')}번의 "${CUT_FIRST}"(화면 오른쪽 아래 카드에 같은 내용)입니다 — 예전 첫 후보였던 ${ed.no('biz')}번 은행 가설 문장은 이미 뺐습니다(${ed.no('biz')}번 55→${ed.slides[ed.no('biz') - 1].sec}초, ${ed.no('closing')}번 21→${ed.slides[ed.no('closing') - 1].sec}초).`);
  L.push('');
  L.push('## 슬라이드별 대본');
  L.push('');
  for (const t of ed.slides) {
    L.push(`### ${t.n}. ${t.title} — ${t.sec}초${isFinal && t.rubric ? ` (${t.rubric})` : ''}`);
    L.push('');
    if (t.key === 'video') {
      const v = VIDEO_TALK[ed.minutes], sp = videoSplit(ed, t);
      L.push(`> [재생 전] ${v.pre}`);
      L.push('>');
      L.push(`> [영상 ${mmss(VIDEO_DURATION)} 재생 — 전체 재생(정지·트리밍 없음), 아래 '시연 영상 구간' 표 그대로]`);
      L.push('>');
      L.push(v.post ? `> [재생 후] ${v.post}` : '> [재생 후] 말은 없습니다 — 영상 마지막 구간(마무리) 뒤 바로 다음 장으로 넘깁니다.');
      L.push('');
      L.push(`시간 배분(1초 3.5글자로 셈): 재생 전 ${nchar(v.pre)}자 약 ${sp.pre}초 + 영상 ${VIDEO_DURATION}초${v.post ? ` + 재생 후 ${nchar(v.post)}자 약 ${sp.post}초` : ''} = ${(VIDEO_DURATION + sp.pre + sp.post).toFixed(1)}초. 남는 약 ${sp.spare.toFixed(1)}초가 재생 버튼·영상 시작 지연 여유입니다. ${v.post
        ? `리허설에서 클릭부터 재생까지 걸리는 시간을 재고, 여유보다 길면 재생 후 말("${v.post}")은 **생략**합니다 — 같은 내용이 이 슬라이드의 띠('${DEPLOY_DATE} 공개 시험용 블록체인')와 Q11에 있고, 다음 슬라이드 앞으로 옮기면`
        : `리허설에서 클릭부터 재생까지 걸리는 시간을 재고, 여유보다 길면 재생 전 말을 영상이 도는 첫 구간에 겹쳐 말합니다. '기록은 누구나 조회할 수 있다'는 말은 이 슬라이드의 띠('${DEPLOY_DATE} 공개 시험용 블록체인')와 Q11이 맡고, 다음 슬라이드 앞으로 옮기면`} ${ed.no('screens') ? `그 슬라이드(${ed.no('screens')}번, ${rateOf(ed, ed.slides[ed.no('screens') - 1]).c}자/${ed.slides[ed.no('screens') - 1].sec}초)가 4글자/초를 넘깁니다` : '뒤 슬라이드 시간이 깎입니다'}.`);
    } else {
      L.push(`> ${SAY[t.key]}`);
    }
    L.push('');
  }
  L.push(`## 시연 영상 구간 (슬라이드 ${ed.no('video')} · ${vt.sec}초)`);
  L.push('');
  L.push(VIDEO_IS_FIXED
    ? `- 영상(\`${path.basename(VIDEO_PATH)}\`, ${mmss(VIDEO_DURATION)}, 무음, ${N_STEPS}단계)은 다시 녹화하지 않은 원본(\`시연영상_초안.mp4\`)에서 발표와 반대이던 자막·화면 ${VFIX_PLACES}곳을 '정정' 표시와 함께 덮어 고친 정정판입니다(프레임·길이·거래는 원본과 같음 — \`video_fixes.json\`). 영상 속 자막은 읽지 않고 아래 '말할 것'만 말합니다. 고친 구간은 '자막·화면 정정' 열에 '정정판에서 고침'으로 적었고, 나머지 열은 말로 보충합니다.`
    : `- 영상(\`${path.basename(VIDEO_PATH)}\`, ${mmss(VIDEO_DURATION)}, 무음, ${N_STEPS}단계)은 다시 녹화하지 않습니다(테스트넷 운영 지갑 잔액 부족). 영상 속 자막은 바꿀 수 없으니 읽지 않고, 아래 '말할 것'만 말합니다.`);
  L.push(`- 시각 출처: ${TIMELINE && TIMELINE.steps ? `\`docs/presentation/${TIMELINE.name}\`(단계별 시작 시각)` : '대략치 — timeline.json 이 생기면 다시 빌드'}. 첫 구간은 재생 직후 첫 화면부터입니다.`);
  L.push("- 오류 이름, '비트', 'n번째 확인' 같은 말은 쓰지 않습니다. 과장된 자막·카운터는 '자막·화면 정정' 열처럼 사실만 말해 바로잡되, 말에서 '자막과 달리'라는 표현은 쓰지 않습니다(시연이 틀렸다는 인상을 주지 않기 위해).");
  L.push('');
  L.push(`| 구간 | 길이 | 단계 | 말할 것 | 글자/초 | 자막·화면 정정(발표자 메모) | ${VIDEO_IS_FIXED ? '녹화 자막(원본 — 고친 곳은 정정판에서 덮임)' : '영상 자막(원문)'} |`);
  L.push('|---|---|---|---|---|---|---|');
  for (const c of VIDEO_CUES) L.push(`| ${mmss1(c.a)}–${mmss1(c.b)} | ${c.len.toFixed(1)}초 | ${c.name} | ${c.say} | ${(nchar(c.say) / c.len).toFixed(2)} | ${c.fix} | ${c.cap || ''} |`);
  L.push('');
  L.push(`운영 메모(말하지 않음): 영상은 별도 회차입니다(${DEPLOY_DATE} ${VIDEO_RUN.time}, 블록 ${VIDEO_RUN.blocks} — 영상 프레임 기준). 대표 기록 ${SUM.tx_count}건 표(${EV_FIRST}~${EV_LAST} KST)에는 없습니다. 영상 속 결제 가스는 ${fmt(VIDEO_RUN.payGas)}, 표의 결제는 ${fmt(PAY_GAS)}입니다. ③ 구간 기록은 새 지급이 아니라 '재발급된 증명에 기존 지원금 연결(추가 지급 없음)'입니다 — 같은 가명 번호가 이미 받았기 때문입니다. 다만 '정상 재발급'이라고 말하지 않습니다 — ${RT.memo()} 녹화 모드의 정지 버튼은 1순위 정지 권고 가게를 자동으로 고릅니다.`);
  L.push('');
  L.push(`## 숨김 보조 슬라이드 (${B_RANGE})`);
  L.push('');
  L.push(`- 모두 숨김이라 쇼 모드에서 차례로 넘어가지 않습니다. PowerPoint 쇼 모드에서 **덱 번호를 누르고 Enter**를 치면 바로 갑니다(이 판: B n = ${ed.N} + n번). 본편으로 돌아갈 때도 같은 방법입니다(예: ${ed.no('screens') ? `'사람마다 자기 화면'은 ${ed.no('screens')} + Enter` : `'왜 블록체인'은 ${ed.no('why')} + Enter`}).`);
  L.push("- 보조 슬라이드는 기술 용어를 씁니다. 처음 나올 때 괄호로 풀이되어 있습니다. 화면 맨 위 18pt '한 줄 답'을 먼저 말하고, 아래는 근거 자료로 씁니다.");
  L.push('');
  L.push(`| B | 덱 번호 | 제목 | 화면 맨 위 '한 줄 답' | 꺼낼 질문·상황 |`);
  L.push('|---|---|---|---|---|');
  HIDDEN.forEach((b, i) => L.push(`| ${b.id} | ${ed.N + i + 1} | ${b.title} | ${b.answer || ''} | ${b.when} |`));
  L.push('');
  L.push('## 발표 전 체크리스트');
  L.push('');
  L.push(`- [ ] 영상 재생 테스트: 발표용 PC에서 ${ed.no('video')}번 슬라이드의 영상이 재생되는지(H.264, 무음). 안 되면 보조 B1(${ed.N + 1}번) 또는 로컬 서버로 대체.`);
  L.push(`- [ ] 리모컨 말고 마우스: ${ed.no('video')}번 영상${CLIP ? `과 ${ed.no('screens')}번 클립` : ''}은 자동 재생 타이밍이 없어 화면의 영상을 마우스로 눌러야 재생된다 — 리모컨 '다음'을 누르면 장이 넘어간다. 발표 PC 의 PowerPoint 에서 이 파일을 열 때 복구 메시지가 없는지도 본다(겹치던 도형 번호는 빌드가 고침).`);
  { const sp = videoSplit(ed, vt), v = VIDEO_TALK[ed.minutes];
    L.push(`- [ ] 클릭→재생 지연 측정: ${vt.n}번 시연 슬라이드의 클릭 여유는 약 ${sp.spare.toFixed(1)}초(배정 ${vt.sec}초 − 영상 ${VIDEO_DURATION}초 − 재생 전 약 ${sp.pre}초${v.post ? ` − 재생 후 약 ${sp.post}초` : ' — 재생 후 말은 없다'}). 지연이 이보다 길면 ${v.post ? `재생 후 말("${v.post}")은 생략한다 — 같은 내용이 ${vt.n}번 띠와 Q11에 있다` : `재생 전 말을 영상 첫 구간에 겹쳐 말한다('기록은 누구나 조회할 수 있다'는 ${vt.n}번 띠와 Q11이 맡는다)`}. 다음 슬라이드로 옮기지 않는다(${ed.no('screens') ? `${ed.no('screens')}번이 4글자/초를 넘김` : '뒤 슬라이드 시간이 깎임'}).`); }
  if (CLIP) L.push(`- [ ] ${ed.no('screens')}번 클립 재생 테스트: 발표용 PC에서 클립(\`media/live_clip.mp4\`, ${CLIP_LEN}, 무음 H.264)이 눌러서 재생되는지 — 말은 28초 그대로 클립과 함께 시작한다. 안 되면 오른쪽 콘솔 캡처로 말하고 넘어간다.`);
  L.push('- [ ] 로컬 서버 백업(같은 브랜치): `.venv/bin/python -m app` 을 미리 띄워 둔다 — 입구 `http://127.0.0.1:8700` → `/app` · `/admin` · `/pos`(사람별 화면), 영상 대체는 `/demo?present=1`(녹화 모드, → 키로 진행 — 로컬 장부 12단계 · 옛 주소 `/?present=1` 도 이동). `/demo` 는 이 컴퓨터에서만 열린다.');
  if (isFinal) {
    const hh = String(PUB.resetHour).padStart(2, '0');
    L.push(`- [ ] **공개 시연 서버(Render)** — 주소 ${DEMO_HOST ? `\`${DEMO_HOST}\`` : `아직 없음 → 배포 뒤 \`docs/presentation/demo_url.txt\` 에 주소를 적고 다시 빌드(${ed.no('closing')}번·B27 의 QR, ${ed.no('screens')}번 안내, 대본 두 갈래 문장)`}. ⓪ Render 서비스 이름은 20자 이하(예: daegu-wallet) — 주소가 ${ed.no('closing')}번 카드 한 줄에 들어가게(길면 '.onrender.com' 앞에서 두 줄, 그래도 넘치면 빌드가 멈춤). ① 발표 전날 대시보드 [Compute]에서 Free → Starter 이상으로 올리고, Blueprint 의 Auto Sync 가 꺼져 있는지 확인(render.yaml 이 바뀐 커밋이 올라오면 동기화가 인스턴스 종류를 render.yaml 의 \`plan: ${PUB.plan}\` 값으로 되돌림 — 발표 날엔 render.yaml 을 고치지 않는다). ② 30분 전 \`/healthz\` 와 \`/app\` 을 열어 깨우고, 배포 확인 — \`/api/citizen/program\` 응답에 \`public_demo\` 항목이 있는지 본다(app/services/enrollment.py program_view — 단말 ${POS_CLIENT_LOCK[2] / 60}분 잠금 · 가구 번호 자격 폐기(Q54) · 대기 신청 안내와 같은 코드부터 생긴 항목. /healthz 는 {ok:true} 뿐이라 코드 판을 알려 주지 않는다). 없으면 공개 서버가 그 전 코드라 ${POS_CLIENT_LOCK[2] / 60}분 잠금과 Q54 흐름은 공개 서버에서 말하지 않고 로컬 서버로 보인다. 있으면 배포 뒤 한 번은 Q54 흐름을 직접 눌러 본다 — 신청 → 승인 → 서구청 콘솔에서 자격 사유 폐기 → 재신청 상세에 '대상 아님 — 폐기 사유' · [발급 승인] 꺼짐 · [판정과 다르게 승인]이 메모 5자 이상을 요구 → 감사 콘솔에 '판정과 다르게 승인'. 그 뒤 대구시 콘솔의 [시연 초기화]로 처음 상태를 만든다. ③ 발표자 노트북에 서구청 · iM뱅크 · 대구시 · 가게 단말 탭을 ②(초기화) **뒤에** 로그인(관리자 ${PUB.adminH}시간 · 단말 ${PUB.posH}시간). iM뱅크 탭에서 [지난 30일 결제 분석]을 한 번 돌려 둔다(처음 한 번은 모의 가맹점 등록 때문에 수십 초 — app/services/oversight.py scan). 그 뒤에는 [시연 초기화]·로그아웃을 누르지 않는다 — 초기화는 누른 사람 말고 다른 로그인을 모두 끊고(public_demo.py reset keep_admin), 회장 와이파이는 서버에 IP 하나로 보여 심사위원의 PIN·비밀번호 오입력이 발표자의 재로그인까지 잠글 수 있다(관리자 ${ADMIN_LOCK[1]}초 ${ADMIN_LOCK[0]}회 → ${ADMIN_LOCK[2]}초 · 단말은 클라이언트별 ${POS_CLIENT_LOCK[0]}회/${POS_CLIENT_LOCK[1] / 60}분 → ${POS_CLIENT_LOCK[2] / 60}분 잠금 — sessions.py). 폰은 ① 화면('서구청이 확인하고 있습니다')에 둔 채 승인한다 — 그 화면만 승인 1.5초 뒤 ②로 넘어간다(app/web/app/app.js). 1인 팀이라 심사위원의 신청은 질의응답 직후 승인한다 — 대기 신청은 ${PUB.pendingH}시간 뒤 자동 반려. 자격 있는 데모 주민은 ${RES_OK_TXT} — ${RES_NO_TXT}. 분실 시연은 처음 폰 화면의 시연 주민 번호(${RESIDENT_CODE_HINT})를 새 폰의 '다른 폰에서 이어 하기'에 넣는다 — 데모 주민 카드를 다시 고르면 새 가구가 된다. ④ 프로젝터에 띄운 ${ed.no('closing')}번 QR(데모 주민 줄을 넣으며 2.1in 로 줄임)을 2~3m 거리에서 폰으로 찍어 \`/app\` 이 열리는지 본다. ⑤ 매일 ${hh}시(한국 시간) 자동 초기화가 발표·질의응답 시각과 겹치지 않는지. ⑥ 발표가 끝나면 Free 로 되돌린다. ⑦ 안 열리면 위 로컬 서버(같은 브랜치) → 그것도 안 되면 ${ed.no('screens')}번 캡처와 B18(${ed.N + 18}번)(Q16 · Q40).`);
  }
  L.push(`- [ ] 영상 회차 해시의 Polygonscan 링크 준비(B10) — 영상 속 기록은 ${SUM.tx_count}건 표${RF.ok ? `(와 보강 ${RF.n}건 표)` : ''}에 없다. \`docs/deck/testnet_evidence.md\` 의 링크도 열어 둔다(Q11).`);
  L.push(`- [ ] 저장소 공개 여부 — 지금은 비공개라 마무리(${ed.N}번)·B19에 "(비공개 — 요청 시 접근 권한 제공)"이 붙어 있다. 공개하거나 심사용 권한을 주면 build_deck.js 에서 문구를 고친다.`);
  L.push('- [ ] Polygonscan 계약 소스 검증 여부 — 안 했으면 Q11에서 조회 화면을 열기 전에 "함수 이름이 풀리지 않은 원시 값이 보일 수 있다"고 먼저 말한다(B3 감사 추적 행).');
  L.push(`- [ ] 숨김 슬라이드 번호 메모: 이 판은 B n = ${ed.N} + n번 (예: B5 = ${ed.N + 5}번, B20 = ${ed.N + 20}번). 본편이 ${ed.N}장이 되어 번호가 바뀌었으니 예전 메모(10 + n)는 버린다. 아래 질의응답 표에 번호가 있다.`);
  L.push(`- [ ] 말하기 속도: 위 타이밍 표의 글자/초가 모두 ${RATE_LIMIT} 이하이고 리허설에서 ${RATE_TARGET} 이하를 목표로 — 슬라이드별 초를 잰다. ${ed.total}초를 넘기면 먼저 깎을 문장은 ${ed.no('closing')}번의 직접 써 보기 문장("${CUT_FIRST}", 화면 오른쪽 아래 카드에 같은 내용).`);
  L.push('- [ ] 발표 화면 비율 16:9 (13.33 × 7.5 in). 4:3 프로젝터면 PDF로 대체하고 영상은 별도 창에서 재생.');
  L.push('- [ ] 글꼴: Malgun Gothic 이 없는 PC면 PDF 사용.');
  if (isFinal) {
    L.push(`- [ ] 표기 확인: ${ed.no('after')}번·${ed.no('screens')}번 캡처${CLIP ? `와 ${ed.no('screens')}번 클립(로컬 장부)은` : '는'} 이 브랜치의 사람별 화면(공개 시연 서버${DEMO_URL ? '' : '(배포 준비)'}와 같은 코드 · 합성 데이터)이고 시연 영상은 그 전 통합 화면이다. 자동 점검 ${TESTS}개(실제 브라우저 시험 ${TESTS_E2E}개 포함 — 지갑 서명·세 화면 한 바퀴 등, Safari용 ${TESTS_E2E_WEBKIT}개는 WebKit 있을 때만이라 여기서 돈 것은 ${TESTS_E2E_RUN}개 · 세 화면을 끝까지 누르는 것은 그중 1개)는 이 브랜치 기준 — README 의 예전 값(255개 · E2E 14개)은 인용하지 않는다. 공개 시연 서버는 로컬 장부라 그 거래는 Polygonscan 에 없다(Q36).`);
    L.push(`- [ ] 질의응답 5분이 평가 시간이다. 아래 핵심 ${CORE.length}문항(${CORE[0].id}~${CORE[CORE.length - 1].id})의 답과 꼬리 줄을 30초 안에 말하는 연습을 하고 위험 ${RISKS.length}문항(특히 R2)도 30초로 잰다(전체 ${QA.length}문항은 참고). 시나리오 ${SCEN_RUN.length}개를 스톱워치로 한 번씩 돌린다. 보조 슬라이드는 묻는 사람이 원할 때만 띄운다. 무대용 \`질의응답_카드.pdf\`(A4 ${QA_CARD_PAGES}쪽)는 단면 · 실제 크기 100%(페이지 맞춤 끔)로 ${QA_CARD_PAGES}장 뽑아(또는 A3 가로 한 장에 ${QA_CARD_PAGES}쪽 모아 100%) 노트북 옆에 나란히 둔다 — 여백이 5mm 라 '페이지 맞춤'이면 글자가 10pt 아래로 줄거나 가장자리가 잘린다.`);
    L.push('- [ ] 질의응답 운영: 질문을 끝까지 듣고 한 문장으로 되짚은 뒤 결론 → 숫자 하나 → 한계 순서로 30초(두 질문이면 묻는 순서대로) · 심사위원에 iM뱅크·대구시 소속이 있다고 전제하고 은행 선례는 출처 수치까지만(Q18·Q49 메모) · 사업 쪽 문항(C1 · C4 · C10 · Q49~Q51 · Q56)과 실현 가능성 문항(Q52~Q55)을 따로 30초씩 잰다.');
    L.push(`- [ ] 시계: 발표자 노트북 구석(또는 폰 스톱워치)에 경과 시간을 두고 세 지점에서 맞춘다 — '왜 블록체인' ${startOf('why')}${ed.no('screens') ? ` · '사람마다 자기 화면' ${startOf('screens')}` : ''} · 사업화 ${startOf('biz')}. 늦으면 ${ed.no('closing')}번의 깎을 문장부터. 질의응답이 시작되면 스톱워치를 0으로 다시 맞춘다 — 카드의 ${mmss(QA_T.shortAfter)} · ${mmss(QA_T.oneLine)} · 시계 줄(${QA_CLOCK.map(mmss).join(' · ')})은 질의응답 기준이다.`);
    L.push(`- [ ] 발표자 도구: 슬라이드 노트의 대본은 이 파일과 같은 문장("[N초]" 표시)이라 발표자 보기를 쓰면 노트 글꼴 크기를 미리 맞춘다. 발표자 보기가 없으면 이 대본을 인쇄해 ${ed.N}장 번호 순서로 둔다 — 보조 B 번호(${ed.N} + n)도 같은 종이에.`);
    L.push(`- [ ] 내레이션 리허설: ${ed.no('video')}번 영상은 무음이라 '시연 영상 구간' 표의 시각에 맞춰 말하는 연습을 영상을 켜 두고 3회 — 긴 구간 ③(${VIDEO_CUES[3] ? VIDEO_CUES[3].len.toFixed(1) : '?'}초)·⑨·⑩에서 앞서 가지 않는지 본다. ${CLIP ? `${ed.no('screens')}번 클립(${CLIP_LEN})도 대본과 같이 두 번.` : ''}`);
  }
  L.push('');
  // ---- 질의응답 5분 구성 — CORE · RISKS · SCEN_RUN · CLOSING · QA_RULES(같은 데이터로 질의응답_카드.md · .html 도 만든다 — buildQaCard)
  L.push(`## 질의응답 5분 구성 (핵심 ${CORE.length}문항 · 위험 ${RISKS.length}문항 · 시나리오 ${SCEN_RUN.length}개 — 전체 ${QA.length}문항은 맨 아래 참고)`);
  L.push('');
  L.push(`- 무대용 카드: \`질의응답_카드.pdf\`(A4 ${QA_CARD_PAGES}쪽 — 1쪽 운영 원칙(${QA_CARD_PAGE1_RULES.join(' · ')}) + 핵심 ${CORE.length}문항, 2쪽 위험 ${RISKS.length}문항 · 외우는 변형 ${korN(QA_MEM_VARS.length)} · 시계 줄 · 마무리 · ${mmss(QA_T.shortAfter)} 뒤 짧은 답 · ${QA_CARD_PAGE2_RULES.join(' · ')} · 보조 번호표). 원본 \`질의응답_카드.md\`·\`.html\` 은 이 대본과 같은 데이터에서 생성기가 만든다.`);
  L.push(`- 글자 수 = 대괄호 안·공백을 뺀 글자(nchar), 초 = 글자 ÷ ${RATE_TARGET}. 숫자·영문이 많은 답은 실제로 1~2초 더 걸린다. 보조 화면 B n = ${ed.N} + n번(쇼 모드에서 번호 + Enter) — 화면 칸의 굵은 번호가 이 판의 덱 번호다.`);
  L.push('- 숫자는 모두 저장소 파일에서 읽는다(생성기 상수). AI 수치는 합성 데이터 기준(실제 성능 아님), 은행 역할·컨소시엄·수익은 가설·합의 전, 본인확인은 모의, 원화 정산은 미구현이다.');
  L.push('');
  L.push('### 운영 원칙');
  L.push('');
  QA_RULES.forEach((r) => L.push(`- **${r.k}.** ${r.t}`));
  L.push('');
  L.push(`### 5분 시나리오 ${SCEN_RUN.length}개`);
  L.push('');
  L.push(`- 시간 모델: 질문 듣기 ${QA_T.ask}초(머리말 포함) · 되짚기 ${QA_T.echo}초 · 답(글자 ÷ ${RATE_TARGET}) · 되물음 듣기 ${QA_T.follow}초 + 꼬리 줄 · 다음 심사위원으로 넘김 ${QA_T.hand}초 · 보조 화면 ${QA_T.slide}초. 기본은 질문 4~5개 + 되물음 1~2개다. 시각은 질의응답 기준(스톱워치를 질의응답 시작에 0으로).`);
  L.push(`- 답이 시작하는 시각(질문 + 되짚기 뒤)으로 고른다: ${mmss(QA_T.shortAfter)} 전이면 말할 답, ${mmss(QA_T.shortAfter)}~${mmss(QA_T.oneLine)}이면 '${mmss(QA_T.shortAfter)} 뒤 짧은 답'(핵심 세부 참고 · 위험 R 은 첫 문장 + 마지막 문장), ${mmss(QA_T.oneLine)} 뒤면 짧은 답의 첫 문장과 단서 문장만(위험 R 은 첫 문장만 · 되물음·화면 없이). 질문이 끝나고 ${QA_T.fullClose}초 이상 남으면 마무리 한 문장, ${QA_T.shortClose}~${QA_T.fullClose}초면 짧은 마무리, ${QA_T.shortClose}초 미만이면 '감사합니다'만 한다.`);
  L.push(`- 시계 줄(카드 2쪽): ${QA_CLOCK_LINE} — 세 시나리오에서 그 문항이 가장 늦게 끝난 시각을 10초 올림한 값.`);
  L.push(`- 질문이 ${QA_T.askStress}초씩이면(머리말이 긴 심사위원): ${SCEN_STRESS.map((sc) => `${sc.id} ${scenLine(sc)} — ${mmss(sc.end)} 끝 → ${sc.close.kind}(~${mmss(sc.finish)})`).join(' / ')}. 5:00 뒤에 시작하는 긴 답은 없고(있으면 빌드가 멈춤), ${mmss(QA_T.oneLine)} 뒤 답은 한 줄이라 5:00 을 넘는 몫은 대부분 심사위원의 질문 시간이다.`);
  L.push('');
  SCEN_RUN.forEach((sc) => {
    L.push(`#### ${sc.id}. ${sc.name}`);
    L.push('');
    L.push('| 시각 | 문항 | 묻는 사람 | 말할 것 | 되물음 → 꼬리 줄 | 보조 화면 |');
    L.push('|---|---|---|---|---|---|');
    sc.rows.forEach((r) => L.push(`| ${mmss(r.start)}–${mmss(r.end)} | ${r.c.id} ${r.c.title} | ${r.who} | ${r.mode} ${Math.round(r.ansSec)}초 | ${r.fol ? `"${r.fol.q}" ${Math.round(r.folSec)}초` : '—'} | ${r.slide ? refs(ed, r.slide) : '—'} |`));
    L.push(`| ${mmss(sc.end)}–${mmss(sc.finish)} | 남는 ${Math.round(sc.left)}초 | — | ${sc.close.kind} ${Math.round(QA_SEC(sc.close.text))}초 | — | ${ed.no('closing')}번(QR)에 둔 채 |`);
    L.push('');
  });
  L.push(`### 핵심 ${CORE.length}문항 (확률 × 중요도 순 — 예전 상위 8문항 ★1~★8 을 대신함)`);
  L.push('');
  L.push(`- 외울 것은 '말할 답'과 '꼬리 질문 한 줄'뿐이다(변형 중 외울 것: ${CORE.flatMap((c) => (c.vars || []).filter((v) => v.mem).map((v) => `${c.id} ${v.who.split(' — ')[0]}용`)).join(' · ')}). '관련 Q'의 굵은 번호는 같은 문장을 읽는 문항, 그냥 번호는 핵심 답을 먼저 말하고 그 문장은 되물을 때 쓰는 문항, 'Q n(꼬리 먼저)'·'Q n(공공용 먼저)'는 카드의 그 줄을 먼저 말하는 문항, '(참고)'는 주제만 가까워 그 문항의 문장으로 답하는 문항이다.`);
  L.push('');
  L.push('| 순위 | 예상 질문 | 말할 답 | 꼬리 질문 한 줄 | 띄울 화면 | 관련 Q |');
  L.push('|---|---|---|---|---|---|');
  CORE.forEach((c) => {
    const rel = coreQs(c.id).map((n) => { const q = qa(n); if (q.core) return q.a === c.a ? `**Q${n}**` : `Q${n}`; if (q.lead) return `Q${n}(${leadLine(q.lead).short} 먼저)`; return `(참고) Q${n}`; });
    L.push(`| ${c.id} | **${c.title}** (${c.who}) — ${c.q} | ${c.a} (${nchar(c.a)}자 · ${Math.round(QA_SEC(c.a))}초) | "${c.f.q}" → ${c.f.a} (${nchar(c.f.a)}자) | ${c.b.map((id) => refs(ed, id)).join(' · ')} | ${[...new Set([...rel, ...c.see.map((n) => `(참고) Q${n}`)])].join(' · ') || '—'} |`);
  });
  L.push('');
  L.push(`#### 핵심 문항 세부 — 심사위원별 변형 · 다른 되물음 · ${mmss(QA_T.shortAfter)} 뒤 짧은 답 · 메모`);
  L.push('');
  CORE.forEach((c) => {
    L.push(`**${c.id}. ${c.title}** (${c.rubric} · 주로 ${c.who})`);
    L.push('');
    (c.vars || []).forEach((v) => {
      L.push(`- 변형 — ${v.who}${v.mem ? ' · 외움(카드 2쪽)' : ' · 연습만 — 떠오르지 않으면 기본 답'} (${nchar(v.a)}자 · ${Math.round(QA_SEC(v.a))}초):`);
      L.push(`  > ${v.a}`);
    });
    if ((c.alts || []).length) L.push(`- 다른 되물음(연습만 — 떠오르지 않으면 기본 답과 꼬리 줄로): ${c.alts.map((v) => `(${v.who}) "${v.q}" → ${v.a} (${nchar(v.a)}자)`).join(' / ')}`);
    L.push(`- ${mmss(QA_T.shortAfter)} 뒤 짧은 답: "${c.short}" (${nchar(c.short)}자) · ${mmss(QA_T.oneLine)} 뒤 한 줄(굵은 문장): ${oneLiner(c.short) === c.short ? '짧은 답 그대로(단서 문장이 있어 줄이지 않음)' : `"${oneLiner(c.short)}"`}`);
    L.push(`- 메모: ${refs(ed, c.memo)}`);
    L.push('');
  });
  L.push(`### 위험 문항 ${RISKS.length}개 — 정직한 답이 '아직 · 모릅니다 · 가설'인 것`);
  L.push('');
  L.push(`- '아직'을 먼저 말하고, 무엇을 확인할지(계획)로 끝낸다. 변명하지 않는다. ${mmss(QA_T.shortAfter)} 뒤에 시작하면 첫 문장 + 마지막 문장(카드에서 굵게), ${mmss(QA_T.oneLine)} 뒤면 첫 문장만.`);
  L.push('');
  L.push(`| | 예상 질문 | 말할 답 | ${mmss(QA_T.shortAfter)} 뒤(첫·끝 문장) | 하지 말 말 | 화면 · 관련 Q |`);
  L.push('|---|---|---|---|---|---|');
  RISKS.forEach((r) => L.push(`| ${r.id} | **${r.title}** (${r.who}) — ${r.q} | ${r.a} (${nchar(r.a)}자 · ${Math.round(QA_SEC(r.a))}초) | ${riskShort(r)} (${nchar(riskShort(r))}자) | ${r.dont.join(' · ')} | ${[...r.b.map((id) => refs(ed, id)), ...r.see.map((n) => `Q${n}`)].join(' · ')}${r.memo ? ` — ${r.memo}` : ''} |`));
  L.push('');
  L.push('### 마무리 한 문장');
  L.push('');
  L.push(`> ${CLOSING.full}`);
  L.push('');
  L.push(`- ${nchar(CLOSING.full)}자 · 약 ${Math.round(QA_SEC(CLOSING.full))}초 · 1번 태그라인과 같은 끝말. 사회자가 '마지막 한마디'를 청하거나 질문이 끝나고 ${QA_T.fullClose}초 이상 남았을 때.`);
  L.push(`- 짧은 마무리(${QA_T.shortClose}~${QA_T.fullClose}초 남을 때 · ${nchar(CLOSING.short)}자 · 약 ${Math.round(QA_SEC(CLOSING.short))}초): "${CLOSING.short}" — ${QA_T.shortClose}초 미만이면 '감사합니다.'만.`);
  L.push(`- 직접 시연 제안은 질문이 끊기고 ${QA_T.demoMin}초 이상 남았고 노트북 탭(로컬 서버 /app · /admin · /pos)을 미리 열어 둔 때만: "${CLOSING.demo}"(Q32 — 로컬 장부 · 합성 데이터). 그보다 적게 남으면 "${CLOSING.demoLater}"`);
  L.push('');
  L.push(`### 전체 문항 (참고 — Q1~Q${QA.length}, 번호 순서)`);
  L.push('');
  L.push(`- Q1~Q14 번호는 예전 대본과 같고, Q15~Q24는 기존 서비스와의 차이 · 예외 절차 · 디지털 소외 · 왜 바꾸나 · 매칭 품질 · 실데이터 · 담당자 업무 · 현행 시스템 연결 · 팀과 개발 과정 · 가게 정산, Q25~Q30은 AI 검토(외부 데이터 · 합성 대 현실 · 운영 순서 · 블라인드의 한계 · 놓친 수법 · 유병률), Q31은 지도학습, Q32~Q41은 공개 시연 서버(직접 써 보기 · 동시 사용 · 서버 비용 · 초기화 · 조회 사이트 · 보안 · 규칙 기반 매칭 · 영상과 화면 · 장애 대비 · 테스트 수), Q42~Q48은 발표 기준 점검 보완(경쟁·대체재 · 영상 ③과 은행 단독 구멍 · 정부 지적 셋 · 탐지까지 시간 · 가게 도입과 결제 시간 · 캐릭터 사용 · 1인 팀 운영), Q49~Q51은 사업 쪽 보강(은행 이득 · 은행이 거절하면 · 대구체인 이식), Q52~Q54는 실현 가능성 보강(2027 시범의 현실성 · 체인이 멈추면 · 구청이 잘못 폐기하면), Q55~Q56은 지속·금융 연계(인계 자료 · 은행 서비스와 어떻게 잇나), Q57은 다음 3개월과 바라는 것(핵심 C9)입니다.`);
  L.push(`- 제목 끝 괄호의 C n · R n 은 그 문항과 이어진 핵심·위험 문항이다. 'C n'(핵심)은 핵심 답이 바로 답이 되는 것 — 같은 문장(${QA.map((q, i) => ({ q, n: i + 1 })).filter(({ q, n }) => q.core && !CORE_DIFF.includes(n)).map(({ q, n }) => `Q${n}=${q.core}`).join(' · ')})은 한 상수를 읽고, 다른 문장(${CORE_DIFF.map((n) => `Q${n}`).join('·')})은 핵심 답을 먼저 말한 뒤 그 문항의 문장을 되물을 때 쓴다. '→ C n …'(${QA.map((q, i) => ({ q, n: i + 1 })).filter(({ q }) => q.lead).map(({ n }) => `Q${n}`).join('·')})은 카드에 실린 그 줄(꼬리 · 외우는 변형)을 먼저 말한다. '관련 C n · R n'(${QA.map((q, i) => ({ q, n: i + 1 })).filter(({ q }) => q.rel).map(({ n }) => `Q${n}`).join('·')})은 주제만 가까워 핵심 답으로 대신하지 않고 그 문항의 문장으로 답한다. 먼저 말할 줄은 각 메모 첫머리에 적었다. 답 끝의 [대괄호]는 띄울 화면 번호라 말하지 않고, 글자 수에도 넣지 않는다.`);
  L.push('');
  QA.forEach((q, i) => {
    const tag = [q.rubric, q.core, q.lead && `→ ${leadLine(q.lead).label}`, q.rel && `관련 ${q.rel}`].filter(Boolean);
    L.push(`**Q${i + 1}. ${q.q}**${tag.length ? ` (${tag.join(' · ')})` : ''}`);
    L.push('');
    L.push(`> ${q.a}`);
    L.push('');
    L.push(`보조: ${q.b.map((id) => refs(ed, id)).join(' · ')} · 답 ${nchar(q.a)}자${q.memo ? ` · ${q.memo}` : ''}`);
    L.push('');
  });
  L.push('## 부록 — 정오표 (예전 문서·화면의 표현과 바꿀 표현)');
  L.push('');
  L.push('report ch5 표 5-6과 학습자료에서 옮겼습니다. 발표와 질의응답에서는 오른쪽 표현만 씁니다.');
  L.push('');
  L.push('| 예전 표현 | 바꿀 표현 |');
  L.push('|---|---|');
  ERRATA.forEach(([a, b]) => L.push(`| ${a} | ${b} |`));
  L.push('');
  return L.join('\n');
}
function buildIndex() {
  const ed = EDITION[10];
  const L = [];
  L.push('# 발표대본 — 색인');
  L.push('');
  L.push('최종(본선) 발표 형식이 **발표 10분 + 질의응답 5분**으로 확정되어 10분판 하나만 둡니다. 심사 배점표(A 40 · B 30 · C 20 · D 10)에 맞춘 수정 계획은 `심사기준_점검.md`에 있습니다.');
  L.push('');
  L.push('| 판 | 대본 | 덱 | 본편 | 숨김 보조 |');
  L.push('|---|---|---|---|---|');
  L.push(`| 10분판(최종) — 발표 10분 + 질의응답 5분 | [\`발표대본_10분.md\`](발표대본_10분.md) | \`대구증명지갑_발표_10분.pptx\` · \`.pdf\` | ${ed.N}장 · ${ed.total}초 | ${B_RANGE} (덱 ${ed.N + 1}~${ed.N + HIDDEN.length}번) |`);
  L.push('');
  L.push(`대본 끝에 질의응답 5분 구성(운영 원칙 · 5분 시나리오 ${SCEN_RUN.length}개 · 핵심 ${CORE.length}문항 · 위험 ${RISKS.length}문항 · 마무리 한 문장, 30초 답과 꺼낼 보조 슬라이드 번호 — 전체 ${QA.length}문항은 참고)과 정오표가 있습니다. 질의응답 5분이 곧 평가 시간입니다. 무대용 카드는 [\`질의응답_카드.pdf\`](질의응답_카드.pdf)(A4 ${QA_CARD_PAGES}쪽 — 원본 [\`질의응답_카드.md\`](질의응답_카드.md))입니다.`);
  L.push('');
  L.push('대본과 덱은 `node docs/presentation/build_deck.js` 가 함께 만듭니다. 발표만 15분일 때 쓰던 15분판은 `DECK_MINUTES=15 node docs/presentation/build_deck.js` 로 다시 만들 수 있고(이번 수정 전 구성), 저장소에는 두지 않습니다. 자세한 내용은 `README.md`.');
  L.push('');
  return L.join('\n');
}

// ---------------------------------------------------------------- 무대용 질의응답 카드 (질의응답_카드.md · .html → scripts/build_qa_card.py 가 A4 PDF 로)
// 대본의 '질의응답 5분 구성'과 같은 데이터(QA_RULES · CORE · RISKS · SCEN_RUN · CLOSING · HIDDEN)를 읽는다. 1쪽: 운영 원칙(시간 · 답의 틀 · 누가 물으면 · 보조 화면) + 핵심 12 · 2쪽: 위험 5 · 외우는 변형 · 시계 줄 · 마무리 · 4:00 뒤 짧은 답 · 원칙 다섯 · 보조 번호표
const QA_CARD_CMD = 'node docs/presentation/build_deck.js && .venv/bin/python scripts/build_qa_card.py';
const QA_CARD_PAGE1_RULES = ['시간', '답의 틀', '누가 물으면', '보조 화면'];
const QA_CARD_PAGE2_RULES = ['되짚기', '함정 질문', '쓰지 않는 말', '시연·조회', '캐릭터'];
must([...QA_CARD_PAGE1_RULES, ...QA_CARD_PAGE2_RULES].every((k) => QA_RULES.some((r) => r.k === k && r.card)), '카드에 싣는 운영 원칙은 모두 짧은 판(card)이 있다');
must(CORE.every((c) => (c.vars || []).every((v) => !v.mem || v.ptr)), '외우는 변형은 모두 카드 1쪽에서 가리킬 말(ptr)이 있다');
// 화면 칸 — '§biz' → '10번' · 'B21' → 'B21→32'(뒤의 덱 번호를 굵게 — 누르는 번호). 앞의 (설명)·뒤의 '칸' 표시는 카드에서 뺀다
function cardScreens(ed, list) {
  return list.map((id) => String(id).replace(/^\([^)]*\)\s*/, '').replace(/\s*'[^']*'\s*칸?$/, '')
    .replace(/§([a-z]+)(\([^)]*\))?/g, (m, k) => `${ed.no(k)}번`).replace(/\bB(\d{1,2})\b/g, (m, n) => `B${n}→${ed.N + parseInt(n, 10)}`));
}
// 보조 번호표의 짧은 이름 — 제목 앞부분이 칸(약 11자)을 넘는 것만. 잘림(…) 없이 보이게 11자 이하(build_qa_card.py 가 렌더 뒤 잘림도 잰다)
const B_CARD = { B6: '말할 수 있는 것', B8: '검증 6단계', B9: '시험망·대구체인', B10: '시험망 기록·주소', B11: '가스 실측·재배포', B13: 'AI ② 합성 한 달', B14: 'AI ② 심은 수법', B16: 'AI ② 위장 시험',
  B17: 'AI ② 회피 수법', B18: '실제·모의·미구현', B21: '시장·경쟁·수익', B25: 'AI ⑤ 블라인드', B26: 'AI ⑥ 지도학습' };
const cardBTitle = (b) => B_CARD[b.id] || b.title.split(' — ')[0].split(', 그리고')[0];
must(Object.keys(B_CARD).every((id) => HIDDEN.some((b) => b.id === id)) && HIDDEN.every((b) => [...cardBTitle(b)].length <= 11), `보조 번호표 이름은 11자 이하 — ${HIDDEN.filter((b) => [...cardBTitle(b)].length > 11).map((b) => `${b.id} ${cardBTitle(b)}`).join(' · ')}`);
const scenStep = (r) => `${r.c.id}${r.lvl === 2 ? ' 한 줄' : r.lvl === 1 ? (/^R/.test(r.c.id) ? ' 첫·끝 문장' : ' 짧은 답') : /용 답$/.test(r.mode) ? ` ${r.mode.replace(' 답', '')}` : ''}${r.fol ? ' +꼬리' : ''}${r.slide ? `(${r.slide}→${BNO(r.slide)})` : ''}`;
const scenLine = (sc) => sc.rows.map(scenStep).join(' → ');
const QA_CARD_VARS = CORE.flatMap((c) => (c.vars || []).map((v) => ({ id: c.id, who: v.who.split(' — ')[0], q: v.who.split(' — ')[1] || '', a: v.a, mem: !!v.mem, ptr: v.ptr || '' })))
  .sort((x, y) => (y.mem - x.mem)); // 외우는 변형을 먼저
function buildQaCard(ed) {
  const esc = (x) => String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const rule = (k) => QA_RULES.find((r) => r.k === k);
  const scen = SCEN_RUN.map((sc) => ({ id: sc.id, who: (sc.name.match(/\(([^)]*)\)/) || [0, sc.name])[1], line: scenLine(sc), end: `${mmss(sc.end)} 질문 끝 → ${sc.close.kind}(~${mmss(sc.finish)})` }));
  const meta = `10분판 본편 ${ed.N}장 · 보조 B n = ${ed.N} + n번 · 초 = 글자 ÷ ${RATE_TARGET} · AI 수치는 합성 데이터 기준 · 은행 역할·컨소시엄·수익은 가설·합의 전`;
  const dontCard = (r) => r.dont.slice(0, 3);
  const closeTiers = [
    [`${QA_T.fullClose}초↑ 남으면`, CLOSING.full],
    [`${QA_T.shortClose}~${QA_T.fullClose}초`, CLOSING.short],
    [`${QA_T.shortClose}초 미만`, '감사합니다.'],
  ];
  // ---- md (원본 — 같은 내용을 글로. 카드 PDF 에서 줄인 것(하지 말 말 넷째부터 · 시나리오 줄)도 여기엔 다 있다)
  const M = [];
  M.push('# 질의응답 카드 — 대구 증명지갑 (5분 · 무대용)');
  M.push('');
  M.push(`> 생성 파일 — 손으로 고치지 않는다. \`${QA_CARD_CMD}\` 로 이 파일·\`질의응답_카드.html\`·\`질의응답_카드.pdf\`(A4 ${QA_CARD_PAGES}쪽, Playwright Chromium — 쪽마다 넘침·10pt 미만 글자·번호표 잘림·쪽수를 확인)를 다시 만든다. 내용은 build_deck.js 의 QA_RULES · CORE · RISKS · SCEN · CLOSING 이고, 대본 \`발표대본_10분.md\` 의 '질의응답 5분 구성'과 같은 데이터다.`);
  M.push(`> ${meta}. 비밀번호·PIN 은 이 카드에 없다(발표자에게 받음). 인쇄는 단면 · 실제 크기 100%(페이지 맞춤 끔).`);
  M.push('');
  M.push(`## 1쪽 — 운영 원칙 + 핵심 ${CORE.length}문항`);
  M.push('');
  QA_CARD_PAGE1_RULES.forEach((k) => M.push(`- **${k}.** ${rule(k).card}`));
  M.push('');
  M.push('| | 질문 키워드 | 말할 답(첫 문장 = 결론) | 꼬리 → 한 줄 | 화면(B n→덱 번호) |');
  M.push('|---|---|---|---|---|');
  CORE.forEach((c) => M.push(`| ${c.id} | ${c.kw}${(c.vars || []).filter((v) => v.mem).map((v) => ` (${v.ptr} → 2쪽)`).join('')} | ${c.a} | ${c.f.k} → ${c.f.a} | ${cardScreens(ed, c.b).join(' · ')} |`));
  M.push('');
  M.push(`## 2쪽 — 위험 ${RISKS.length}문항 · 심사위원별 변형 · 시계 · 마무리 · ${mmss(QA_T.shortAfter)} 뒤 짧은 답 · 보조 번호표`);
  M.push('');
  M.push(`- 위험 문항은 ${mmss(QA_T.shortAfter)} 뒤에 시작하면 첫 문장 + 마지막 문장(PDF 에서 굵게), ${mmss(QA_T.oneLine)} 뒤면 첫 문장만. 핵심 문항은 ${mmss(QA_T.oneLine)} 뒤면 짧은 답의 첫 문장 + 단서 문장(아래 '→' 뒤).`);
  M.push('');
  M.push(`| | 질문 | 말할 답 | ${mmss(QA_T.shortAfter)} 뒤(첫·끝 문장) | 하지 말 말 | 화면 |`);
  M.push('|---|---|---|---|---|---|');
  RISKS.forEach((r) => M.push(`| ${r.id} | ${r.title} (${r.who}) | ${r.a} | ${riskShort(r)} | ${r.dont.join(' · ')} | ${cardScreens(ed, r.b).join(' · ')} |`));
  M.push('');
  M.push('### 심사위원별 변형 (PDF 카드에는 외우는 것만 싣는다)');
  M.push('');
  QA_CARD_VARS.forEach((v) => M.push(`- **${v.id} ${v.who}용**${v.mem ? `(외움 · 1쪽 '${v.ptr} → 2쪽')` : '(읽기)'} — ${v.q}: ${v.a}`));
  M.push('');
  M.push(`### 시계 · 5분 시나리오 (질문 ${QA_T.ask}초 · 되짚기 ${QA_T.echo}초 · 넘김 ${QA_T.hand}초 모델 — 시각은 질의응답 기준)`);
  M.push('');
  M.push(`- **${QA_CLOCK_LINE}** (PDF 에는 이 줄만)`);
  scen.forEach((x) => M.push(`- **${x.id}** ${x.who} — ${x.line} · ${x.end}`));
  M.push(`- 질문이 ${QA_T.askStress}초씩이면: ${SCEN_STRESS.map((sc) => `${sc.id} ${mmss(sc.end)} 질문 끝 → ${sc.close.kind}(~${mmss(sc.finish)})`).join(' · ')}`);
  M.push('');
  M.push('### 마무리');
  M.push('');
  closeTiers.forEach(([k, v]) => M.push(`- **${k}**(약 ${Math.max(1, Math.round(QA_SEC(v)))}초): ${v}`));
  M.push(`- **시연 제안**(질문이 끊기고 ${QA_T.demoMin}초 이상 · 탭을 미리 연 때만): ${CLOSING.demo} — 아니면 "${CLOSING.demoLater}"`);
  M.push('');
  M.push(`### ${mmss(QA_T.shortAfter)} 뒤 짧은 답 (${mmss(QA_T.oneLine)} 뒤엔 → 뒤의 한 줄만 — 첫 문장 + 단서 문장)`);
  M.push('');
  CORE.forEach((c) => M.push(`- ${c.id} ${c.short}${oneLiner(c.short) !== c.short ? ` → ${oneLiner(c.short)}` : ' → (같음)'}`));
  M.push('');
  QA_CARD_PAGE2_RULES.forEach((k) => M.push(`- **${k}.** ${rule(k).card}`));
  M.push('');
  M.push(`### 보조 슬라이드 번호표 (B n → 덱 번호 = ${ed.N} + n · 쇼 모드에서 번호 + Enter)`);
  M.push('');
  M.push('| B | 덱 | 내용 |');
  M.push('|---|---|---|');
  HIDDEN.forEach((b, i) => M.push(`| ${b.id} | ${ed.N + i + 1} | ${cardBTitle(b)}${b.id === 'B8' ? ' (띄우지 않음)' : ''} |`));
  M.push('');
  // ---- html (A4 두 장 — .page 마다 297mm, 넘치면 build_qa_card.py 가 멈춘다)
  const H = [];
  const scrHtml = (list) => cardScreens(ed, list).slice(0, 3).map((x) => `<span>${esc(x).replace(/(\d+)(번)?$/, '<b>$1</b>$2')}</span>`).join('');
  const lead = (a, last) => { const x = sentencesOf(a); return x.map((y, i) => ((i === 0 || (last && i === x.length - 1)) ? `<b>${esc(y)}</b>` : esc(y))).join(' '); }; // 첫 문장(결론) 굵게 · 위험은 끝 문장도
  const leadShort = (a) => sentencesOf(a).map((y, i) => ((i === 0 || QA_CAVEAT.test(y)) ? `<b>${esc(y)}</b>` : esc(y))).join(' '); // 4:30 뒤 한 줄(oneLiner)과 같은 문장을 굵게
  const ptrHtml = (c) => (c.vars || []).filter((v) => v.mem).map((v) => `<span class="ptr">${esc(v.ptr)} → 2쪽</span>`).join('');
  H.push('<!doctype html>');
  H.push('<html lang="ko"><head><meta charset="utf-8">');
  H.push(`<meta name="qa-card-pages" content="${QA_CARD_PAGES}">`);
  H.push('<title>질의응답 카드 — 대구 증명지갑</title>');
  H.push(`<style>
  @page { size: A4; margin: 0; }
  :root { --ink:#15202b; --muted:#4f5a64; --line:#c3ccd3; --hair:#e3e8ec; --blue:#1d5fc4; --bluesoft:#eaf1fc; --red:#a8321f; --redsoft:#f8ecea; }
  * { box-sizing: border-box; }
  html, body { margin: 0; background: #fff; }
  body { font-family: "Noto Sans CJK KR", "Malgun Gothic", sans-serif; color: var(--ink); font-size: 10pt; line-height: 1.13; word-break: keep-all; overflow-wrap: anywhere;
         letter-spacing: -.02em; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .page { width: 210mm; height: 297mm; padding: 5mm 5.5mm 5mm; overflow: hidden; break-after: page; }
  .page:last-child { break-after: auto; }
  .top { display: flex; justify-content: space-between; align-items: baseline; border-bottom: 1.4pt solid var(--ink); padding-bottom: .6mm; margin-bottom: 1.2mm; }
  .top h1 { font-size: 13pt; margin: 0; }
  .top h1 b { color: var(--blue); }
  .top .meta { color: var(--muted); }
  h2 { font-size: 10.5pt; margin: 1.6mm 0 .7mm; padding-left: 1.4mm; border-left: 1.1mm solid var(--blue); line-height: 1.12; }
  h2.red { border-left-color: var(--red); }
  .rules { margin: 0 0 .4mm; }
  .rules div { padding-left: 2.4mm; text-indent: -2.4mm; margin: 0 0 .25mm; }
  .rules div::before { content: "· "; color: var(--blue); font-weight: 700; }
  table { border-collapse: collapse; width: 100%; }
  td { vertical-align: top; padding: .45mm .8mm .5mm; border-bottom: .6pt solid var(--line); }
  tr:first-child td { border-top: .6pt solid var(--line); }
  td.id { width: 7.6mm; font-weight: 700; color: var(--blue); padding-left: .3mm; }
  td.scr { width: 15.5mm; color: var(--ink); white-space: nowrap; padding-right: 0; }
  td.scr span { display: block; }
  td.scr b { font-weight: 700; }
  td b { font-weight: 700; }
  .kw { font-weight: 700; background: var(--bluesoft); padding: 0 .8mm; border-radius: .8mm; margin-right: .8mm; }
  .ptr { color: var(--red); font-weight: 700; margin-right: .8mm; }
  .fol, .dont { margin-top: .3mm; padding-left: 3.2mm; text-indent: -3.2mm; }
  .fol::before { content: "↳ "; color: var(--blue); font-weight: 700; }
  .risk td.id { color: var(--red); }
  .risk .kw { background: var(--redsoft); }
  .dont { color: var(--muted); }
  .dont::before { content: "✕ "; color: var(--red); font-weight: 700; }
  .var div { padding-left: 3.2mm; text-indent: -3.2mm; margin: 0 0 .35mm; }
  .var b { color: var(--blue); }
  .short > div > div { padding-left: 7.6mm; text-indent: -7.6mm; margin: 0 0 .25mm; }
  .short i { font-style: normal; color: var(--blue); font-weight: 700; display: inline-block; width: 7.6mm; text-indent: 0; }
  .close { border: .8pt solid var(--blue); border-radius: 1.2mm; padding: .9mm 1.6mm; background: var(--bluesoft); }
  .close p { margin: 0 0 .4mm; padding-left: 3.2mm; text-indent: -3.2mm; }
  .close p:last-child { margin: 0; }
  .two { display: grid; grid-template-columns: 1fr 1fr; gap: 0 3.5mm; }
  .bt { display: grid; grid-template-columns: repeat(4, 1fr); gap: 0 2.4mm; }
  .bt div { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; border-bottom: .5pt solid var(--hair); padding: .1mm 0; }
  .bt b { display: inline-block; width: 7.6mm; color: var(--blue); }
  .bt i { font-style: normal; display: inline-block; width: 5.6mm; font-weight: 700; }
  .bt .off { color: var(--red); }
</style></head><body>`);
  // 1쪽 — 운영 원칙 + 핵심 12
  H.push('<section class="page">');
  H.push(`<div class="top"><h1>질의응답 5분 카드 · <b>대구 증명지갑</b></h1><div class="meta">1/${QA_CARD_PAGES} · 보조 B n = ${ed.N} + n번 · AI 수치는 합성 데이터 기준 · 은행 몫은 가설·합의 전</div></div>`);
  H.push(`<div class="rules">${QA_CARD_PAGE1_RULES.map((k) => `<div><b>${esc(k)}</b> ${esc(rule(k).card)}</div>`).join('')}</div>`);
  H.push(`<h2>핵심 ${CORE.length}문항 — 굵은 첫 문장 = 결론 · ↳ 꼬리 질문 한 줄 · 화면 B n→<b>굵은 덱 번호</b> + Enter</h2>`);
  H.push('<table class="core">');
  CORE.forEach((c) => H.push(`<tr><td class="id">${c.id}</td><td><span class="kw">${esc(c.kw)}</span>${ptrHtml(c)}${lead(c.a)}<div class="fol"><b>${esc(c.f.k)}</b> ${esc(c.f.a)}</div></td><td class="scr">${scrHtml(c.b)}</td></tr>`));
  H.push('</table>');
  H.push('</section>');
  // 2쪽 — 위험 5 · 변형 · 시계 · 마무리 · 짧은 답 · 원칙 · 보조 번호표
  H.push('<section class="page">');
  H.push(`<div class="top"><h1>위험 · 변형 · 시계 · 마무리 · 보조 번호</h1><div class="meta">2/${QA_CARD_PAGES} · 비밀번호·PIN 은 발표자에게 받음</div></div>`);
  H.push(`<h2 class="red">위험 ${RISKS.length}문항 — '아직'을 먼저, 계획으로 끝낸다 · ${mmss(QA_T.shortAfter)} 뒤엔 굵은 두 문장, ${mmss(QA_T.oneLine)} 뒤엔 첫 문장만 · ✕ 하지 말 말</h2>`);
  H.push('<table class="risk">');
  RISKS.forEach((r) => H.push(`<tr><td class="id">${r.id}</td><td><span class="kw">${esc(r.title)}</span>${lead(r.a, true)}<div class="dont">${esc(dontCard(r).join(' · '))}</div></td><td class="scr">${scrHtml(r.b)}</td></tr>`));
  H.push('</table>');
  H.push('<h2>외우는 변형 — 1쪽의 빨간 표시가 가리키는 답(그 질문이면 기본 답 대신)</h2>');
  H.push(`<div class="var">${QA_CARD_VARS.filter((v) => v.mem).map((v) => `<div><b>${v.id} ${esc(v.ptr)}</b>(${esc(v.q)}) ${lead(v.a)}</div>`).join('')}</div>`);
  H.push(`<h2>${esc(QA_CLOCK_LINE)} · 마무리</h2>`); // 시계 줄을 머리글로(시각은 1쪽 '시간'대로 질의응답 기준)
  H.push(`<div class="close">${closeTiers.map(([k, v]) => `<p><b>${esc(k)}</b> ${esc(v)}</p>`).join('')}<p><b>${QA_T.demoMin}초↑ · 탭을 미리 연 때만</b> ${esc(CLOSING.demo)} — 아니면 "${esc(CLOSING.demoLater)}"</p></div>`);
  H.push(`<h2>${mmss(QA_T.shortAfter)} 뒤 짧은 답(${mmss(QA_T.oneLine)} 뒤엔 굵은 문장만) · 되짚기 · 함정 · 쓰지 않는 말 · 시연 · 캐릭터</h2>`);
  const half = Math.ceil(CORE.length / 2);
  H.push(`<div class="two short"><div>${CORE.slice(0, half).map((c) => `<div><i>${c.id}</i>${leadShort(c.short)}</div>`).join('')}</div><div>${CORE.slice(half).map((c) => `<div><i>${c.id}</i>${leadShort(c.short)}</div>`).join('')}</div></div>`);
  H.push(`<div class="rules">${QA_CARD_PAGE2_RULES.map((k) => `<div><b>${esc(k)}</b> ${esc(rule(k).card)}</div>`).join('')}</div>`);
  H.push(`<h2>보조 슬라이드 — B n → 덱 번호(${ed.N} + n) · 번호 + Enter · 복귀 ${ed.no('closing')} + Enter</h2>`);
  H.push(`<div class="bt">${HIDDEN.map((b, i) => `<div${b.id === 'B8' ? ' class="off"' : ''}><b>${b.id}</b><i>${ed.N + i + 1}</i>${esc(b.id === 'B8' ? '띄우지 않음' : cardBTitle(b))}</div>`).join('')}</div>`);
  H.push('</section>');
  H.push('</body></html>');
  const md = M.join('\n'), html = H.join('\n');
  must(!/(비밀번호|PIN)\s*[:=]\s*\S|DAEGU_[A-Z_]*KEY|sk-ant-|0x[0-9a-fA-F]{64}/.test(md + html), '질의응답 카드에 비밀번호·PIN·키 값이 없다');
  return { md, html };
}

// ---------------------------------------------------------------- 실행
function outPath(m) {
  if (process.env.OUT_PPTX) {
    const p = path.resolve(process.cwd(), process.env.OUT_PPTX);
    if (EDITIONS.length === 1) return p;
    const ext = path.extname(p);
    return p.slice(0, p.length - ext.length) + `_${m}분` + ext;
  }
  return path.join(OUT_DIR, `대구증명지갑_발표_${m}분.pptx`);
}
function checkRates(ed) {
  const warn = [];
  for (const t of ed.slides) {
    const r = rateOf(ed, t);
    if (r.r > RATE_LIMIT) warn.push(`${ed.minutes}분판 ${t.n}번 ${t.title}: ${r.r.toFixed(2)}글자/초 (상한 ${RATE_LIMIT} 초과)`);
    else if (r.r > RATE_TARGET && ed.minutes === 10 && t.key !== 'closing10') warn.push(`${ed.minutes}분판 ${t.n}번 ${t.title}: ${r.r.toFixed(2)}글자/초 (리허설 목표 ${RATE_TARGET} 초과 — 빌드는 통과)`);
  }
  for (const c of VIDEO_CUES) {
    const r = nchar(c.say) / c.len;
    if (r > RATE_LIMIT) warn.push(`영상 ${c.name}: ${r.toFixed(2)}글자/초 (상한 ${RATE_LIMIT} 초과)`);
    else if (r > RATE_TARGET && ed.minutes === 10) warn.push(`영상 ${c.name}: ${r.toFixed(2)}글자/초 (리허설 목표 ${RATE_TARGET} 초과 — 빌드는 통과)`);
  }
  QA.forEach((q, i) => { if (nchar(q.a) > 120) warn.push(`Q${i + 1} 답 ${nchar(q.a)}자(120자 초과)`); });
  CORE.forEach((c) => [c.a, ...(c.vars || []).map((v) => v.a)].forEach((a) => { if (nchar(a) > 120) warn.push(`핵심 ${c.id} 답 ${nchar(a)}자(120자 초과)`); else if (nchar(a) > 110 && a === c.a) warn.push(`핵심 ${c.id} 답 ${nchar(a)}자(목표 110자 초과 — 빌드는 통과)`); }));
  RISKS.forEach((r) => { if (nchar(r.a) > 120) warn.push(`위험 ${r.id} 답 ${nchar(r.a)}자(120자 초과)`); });
  const vt = ed.slides.find((t) => t.key === 'video');
  if (vt && videoSplit(ed, vt).spare < 0) warn.push(`${ed.minutes}분판 시연 슬라이드 배정 ${vt.sec}초가 영상 + 재생 전후 말보다 짧다`);
  return warn;
}

// pptxgenjs 는 영상(addMedia)의 도형 번호(cNvPr id)를 같은 장의 글상자와 겹치게 매긴다(6·7번) — 쓰고 난 뒤 겹치는 번호만 새 번호로 바꾼다.
// 이 번호를 가리키는 것(애니메이션 타이밍·연결선)은 이 덱에 없어 번호만 바뀐다. PowerPoint 가 복구 메시지를 띄울 여지를 없앤다
async function fixDuplicateShapeIds(file) {
  const JSZip = require(path.join(ROOT, 'tools', 'deck', 'node_modules', 'jszip'));
  const zip = await JSZip.loadAsync(fs.readFileSync(file));
  let fixed = 0;
  for (const name of Object.keys(zip.files).filter((n) => /^ppt\/slides\/slide\d+\.xml$/.test(n))) {
    const xml = await zip.file(name).async('string');
    const ids = [...xml.matchAll(/<p:cNvPr id="(\d+)"/g)].map((m) => Number(m[1]));
    if (new Set(ids).size === ids.length) continue;
    must(!/<p:timing|stCxn|endCxn|spid=/.test(xml), `${name}: 도형 번호를 가리키는 요소가 있어 번호를 바꾸지 않는다`);
    let next = Math.max(...ids) + 1;
    const seen = new Set();
    zip.file(name, xml.replace(/<p:cNvPr id="(\d+)"/g, (m, id) => {
      if (!seen.has(id)) { seen.add(id); return m; }
      fixed += 1;
      return `<p:cNvPr id="${next++}"`;
    }));
  }
  if (fixed) fs.writeFileSync(file, await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE', compressionOptions: { level: 6 } }));
  return fixed;
}

(async () => {
  checkImAssets();
  const warns = new Set();
  for (const m of EDITIONS) {
    const ed = EDITION[m];
    const pres = buildDeck(ed);
    const out = outPath(m);
    await pres.writeFile({ fileName: out });
    const reId = await fixDuplicateShapeIds(out);
    if (reId) console.log(`shape ids: 겹친 도형 번호 ${reId}개를 새 번호로(영상 장)`);
    console.log(`wrote ${path.relative(ROOT, out) || out}  (${m}분판: 본편 ${ed.N}장 · ${ed.total}초 + 숨김 보조 ${HIDDEN.length}장${SHOW_HIDDEN ? ' — SHOW_HIDDEN' : ''}; B n = ${ed.N} + n)`);
    if (!PDF_VARIANT) {
      fs.writeFileSync(path.join(OUT_DIR, `발표대본_${m}분.md`), buildScript(ed), 'utf8');
      console.log(`wrote docs/presentation/발표대본_${m}분.md`);
    }
    checkRates(ed).forEach((w) => warns.add(w));
  }
  if (!PDF_VARIANT && EDITIONS.includes(10)) {
    fs.writeFileSync(path.join(OUT_DIR, '발표대본.md'), buildIndex(), 'utf8');
    console.log('wrote docs/presentation/발표대본.md (색인)');
    const card = buildQaCard(EDITION[10]);
    fs.writeFileSync(path.join(OUT_DIR, '질의응답_카드.md'), card.md, 'utf8');
    fs.writeFileSync(path.join(OUT_DIR, '질의응답_카드.html'), card.html, 'utf8');
    console.log(`wrote docs/presentation/질의응답_카드.md · .html (PDF: .venv/bin/python scripts/build_qa_card.py)`);
  }
  console.log(`video: ${videoStatus}`);
  console.log(`clip(7번): ${clipStatus}`);
  console.log(`timeline: ${TIMELINE ? TIMELINE.name : 'none'} (${VIDEO_DURATION}s, ${N_STEPS}단계)`);
  for (const m of EDITIONS) console.log(`timing total ${m}분판: ${EDITION[m].slides.reduce((a, t) => a + t.sec, 0)}s`);
  console.log(DEMO_URL ? `demo: ${DEMO_URL} (QR → ${QR_PAYLOAD} · 버전 ${QR_INFO.version} · ${QR_INFO.modules}+${2 * QR_INFO.quiet} 모듈 · ${QR_INFO.px}px)` : 'demo: DEMO_URL 없음');
  if (!DEMO_URL) console.log("경고: 공개 시연 주소(DEMO_URL · docs/presentation/demo_url.txt)가 없습니다 — 본편 7·11번은 '질의응답 때 노트북으로 세 화면 시연', 보조 B18·B19·B27 은 '배포 주소 발표 전 입력'으로 만들었습니다. 배포 뒤 주소를 넣고 다시 빌드하세요.");
  QR_WARN.forEach((w) => console.log(`경고: ${w}`));
  if (warns.size) { console.log('말하기 속도·길이 경고:'); warns.forEach((w) => console.log(`  - ${w}`)); }
})().catch((e) => { console.error(e); process.exit(1); });

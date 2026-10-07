"""AI 부정사용 탐지 평가 보고서(docs/ai/AI_평가.md)를 JSON 에서 생성한다 — 숫자를 손으로 적지 않는다.

입력(모두 다른 스크립트가 만든 결과 — 이 스크립트는 계산을 다시 하지 않고 읽어서 표로 옮긴다):
  docs/ai/metrics.json      scripts/eval_metrics.py        표준 지표(합성 데이터 기준, 16조건 × 시드 30)
  docs/ai/calibration.json  scripts/calibrate_synthetic.py 공식 집계 vs 합성 보정표
  docs/ai/redteam.json      scripts/eval_redteam.py        블라인드 레드팀 라운드 1(패턴 설계자가 특징을 보지 않음)
  docs/ai/external.json     scripts/eval_external.py       외부 벤치마크(다른 도메인)
  docs/fraud_eval.json      scripts/eval_fraud.py          기존 집계(일치 확인용)
  docs/business/사업화_수치.json · data/snapshots/daegu_mealcard_merchants.json — 출처 URL·라이선스
  app/fraud.py              합성 데이터 생성 규칙(기본값을 모듈에서 읽음)

  .venv/bin/python scripts/render_ai_report.py [--in docs/ai] [--out docs/ai/AI_평가.md] [--check]

--check 는 파일을 쓰지 않고, 지금 JSON 으로 만든 내용과 저장된 파일이 다르면 1 로 끝난다(보고서가 JSON 보다 낡았는지 확인).
"""
from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import fraud  # noqa: E402

DEFAULT_IN = ROOT / "docs" / "ai"
DEFAULT_OUT = DEFAULT_IN / "AI_평가.md"

SYN = "합성 데이터 기준"
BLIND = "패턴 설계자가 특징을 보지 않음"
OTHER = "다른 도메인(거래 단위 카드 사기 등)"


# ── 서식 도우미 ─────────────────────────────────────────────


def f(x, nd: int = 3) -> str:
    if x is None:
        return "—"
    if isinstance(x, float) and x != x:  # NaN
        return "—"
    return f"{x:.{nd}f}"


def ci(c, nd: int = 3) -> str:
    if not c or c[0] is None:
        return "—"
    return f"[{c[0]:.{nd}f}, {c[1]:.{nd}f}]"


def pct(x, nd: int = 1) -> str:
    return "—" if x is None else f"{x * 100:.{nd}f}%"


def kn(pair: Sequence[int]) -> str:
    return f"{pair[0]}/{pair[1]}"


def n(x) -> str:
    return f"{int(x):,}"


def table(header: Sequence[str], rows: Sequence[Sequence], align: Optional[str] = None) -> List[str]:
    """Markdown 표. align: 열마다 'l' 또는 'r' 문자열(없으면 첫 열 왼쪽, 나머지 오른쪽)."""
    al = align or ("l" + "r" * (len(header) - 1))
    sep = ["---:" if a == "r" else "---" for a in al]
    out = ["| " + " | ".join(str(h) for h in header) + " |", "| " + " | ".join(sep) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in r) + " |")
    return out


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def by_id(items: list) -> Dict[str, dict]:
    return {c["id"]: c for c in items}


def confusion(op: dict) -> str:
    return f"{n(op['tp'])} / {n(op['fp'])} / {n(op['fn'])} / {n(op['tn'])}"


def fa(x, nd: int = 3) -> str:
    """AUC 값 — 1.000 으로 반올림되지만 1 이 아닌 값은 한 자리 더 보여 포화(정확히 1)와 구분한다."""
    if x is None:
        return "—"
    if 1.0 - 0.5 * 10 ** -nd <= x < 1.0:
        return f"{x:.{nd + 1}f}"
    return f(x, nd)


def fci(c, nd: int = 3) -> str:
    if not c or c[0] is None:
        return "—"
    if any(1.0 - 0.5 * 10 ** -nd <= x < 1.0 for x in c):  # 한쪽이라도 한 자리 더 필요하면 둘 다 같은 자리로
        return f"[{c[0]:.{nd + 1}f}, {c[1]:.{nd + 1}f}]"
    return f"[{f(c[0], nd)}, {f(c[1], nd)}]"


def prec(op: dict) -> str:
    """경보가 하나도 없으면 정밀도는 정의되지 않는다(0/0)."""
    return "— (경보 없음)" if op["tp"] + op["fp"] == 0 else f(op["precision"])


def f1s(op: dict) -> str:
    return "—" if op["tp"] + op["fp"] == 0 else f(op["f1"])


# ── 입력 묶음 ───────────────────────────────────────────────


class Inputs:
    def __init__(self, in_dir: Path):
        self.in_dir = in_dir
        self.metrics = load(in_dir / "metrics.json")
        self.calib = load(in_dir / "calibration.json")
        self.redteam = load(in_dir / "redteam.json")
        self.external = load(in_dir / "external.json")
        self.fraud_eval = load(ROOT / "docs" / "fraud_eval.json")
        self.business = load(ROOT / "docs" / "business" / "사업화_수치.json")
        self.snapshot_source = load(ROOT / "data" / "snapshots" / "daegu_mealcard_merchants.json")
        self.M = by_id(self.metrics["conditions"])
        self.R = by_id(self.redteam["conditions"])
        self.REF = by_id(self.redteam["reference_existing_patterns"]["conditions"])
        self.fig_dir = in_dir / "fig"

    def fig(self, name: str) -> str:
        return f"fig/{name}"


# ── 합성 데이터 생성 규칙(모듈에서 읽음) ─────────────────────


def generation_rules() -> dict:
    sig = inspect.signature(fraud.simulate_month).parameters
    msig = inspect.signature(fraud.simulated_merchants).parameters
    src = inspect.getsource(fraud.simulate_month)
    camo = re.search(r"if camouflage:[\s\S]*?rng\.sample\(households, k=(\d+)\)", src)
    popular = re.search(r"popular_lunch[\s\S]*?rng\.sample\(households, k=(\d+)\)", src.split("by_id = ")[-1])
    hoods = re.search(r'"hood": \(i - 1\) % (\d+)', inspect.getsource(fraud.simulated_merchants))
    return {
        "n_restaurants": msig["n_restaurants"].default,
        "n_convenience": msig["n_convenience"].default,
        "n_households": sig["n_households"].default,
        "camouflage_households": int(camo.group(1)) if camo else None,
        "popular_households": int(popular.group(1)) if popular else None,
        "hoods": int(hoods.group(1)) if hoods else None,
        "meal_windows": fraud.MEAL_WINDOWS,
        "min_tx": fraud.MIN_TX,
        "decisive_z": fraud.DECISIVE_Z,
        "profile": fraud.DEFAULT_PROFILE,
    }


def hhmm(h: float) -> str:
    return f"{int(h):02d}:{int(round((h - int(h)) * 60)):02d}"


# ── 조건 이름 ───────────────────────────────────────────────


def cond_desc(p: dict, rules: dict) -> str:
    parts = []
    if p.get("camouflage"):
        parts.append(f"위장(정상 손님 {rules['camouflage_households']}가구)")
    parts.append(f"부정 규모 {round(p.get('intensity', 1.0) * 100)}%")
    if p.get("split_style") == "evasive":
        parts.append("회피형 쪼개기(8,000~8,900원)")
    if p.get("children") is False:
        parts.append("아동 수 미사용")
    if p.get("profile"):
        parts.append(f"보정 프로필 `{p['profile']}`")
    return " · ".join(parts)


# ── 본문 ────────────────────────────────────────────────────


def provenance(I: Inputs) -> List[str]:
    m, c, r, e = I.metrics, I.calib, I.redteam, I.external
    rows = [
        ["`docs/ai/metrics.json`", "`scripts/eval_metrics.py`", m["generated"], f"`{m['git']}` (탐지기 `{m['detector_commit']}`)", m["note"]],
        ["`docs/ai/calibration.json`", "`scripts/calibrate_synthetic.py`", c["generated"], f"`{c['git']}`" + (" · 작업 트리 변경 있음" if c.get("git_dirty") else ""), c["note"]],
        ["`docs/ai/redteam.json`", "`scripts/eval_redteam.py` + `scripts/redteam_sim.py`", r["generated"],
         f"탐지기 `{r['git']['detector_head']}`" + (" · 작업 트리 변경 있음" if r["git"].get("detector_worktree_dirty") else "")
         + f" · 패턴 `{r['git']['pattern_commit']['commit'][:7]}`", r["note"]],
        ["`docs/ai/external.json`", "`scripts/eval_external.py`", e["generated"], f"`{e['git']}`" + (" · 작업 트리 변경 있음" if e.get("git_dirty") else ""), e["note"]],
    ]
    return table(["파일", "만든 스크립트", "생성일", "커밋", "머리 표기(note)"], rows, "lllll")


def summary(I: Inputs) -> List[str]:
    M, R, REF = I.M, I.R, I.REF
    base, c10 = M["base"], M["camo_10"]
    b_l, c_l = base["auc"]["level"], c10["auc"]["level"]
    sus10 = c10["operating_points"]["suspend"]
    n_cond = len(I.metrics["conditions"])
    fp_total = sum(c["operating_points"]["suspend"]["fp"] for c in I.metrics["conditions"])
    fpr_up = max(c["operating_points"]["suspend"]["fpr_ci_exact"][1] for c in I.metrics["conditions"])
    rh = I.redteam["headline"]["redteam_base"]
    ref0 = REF["existing_base"]
    ext = I.external
    ours = [s for s in ext["summary"] if s["method"] == "robust_z_iforest"]
    lr = {s["dataset"]: s for s in ext["summary"] if s["method"] == "logreg"}
    det_mm = next(s for s in ext["summary"] if s["dataset"] == "sparkov_mm" and s["method"] == "detector_level")
    lower = [s["dataset"] for s in ours if s["ap"] < lr[s["dataset"]]["ap"]] + (["sparkov_mm"] if det_mm["ap"] < lr["sparkov_mm"]["ap"] else [])
    n_ds = len(ours) + 1
    lower_txt = f"{n_ds}개 모두" if len(lower) == n_ds else f"{n_ds}개 중 {len(lower)}개"
    best = max(ours, key=lambda s: s["roc_auc"])
    worst = min(ours, key=lambda s: s["roc_auc"])
    L = []
    L.append(f"1. **{SYN}(순환 평가)** — 운영 점수 (c)의 ROC AUC 는 기본 조건에서 {f(b_l['roc'])}·PR AUC {f(b_l['ap'])} 로 포화됩니다(변별력 없음). "
             f"부정 가맹점을 정상 손님 속에 숨기고 부정 규모를 10%로 줄인 '위장 10%'에서 ROC AUC {f(c_l['roc'])} {ci(c_l['roc_ci'])}, "
             f"PR AUC {f(c_l['ap'])} {ci(c_l['ap_ci'])}(무작위 기준선 = 유병률 {f(c10['prevalence'])}), 정지 권고 재현율 {sus10['tp']}/{sus10['tp'] + sus10['fn']} 입니다. "
             f"{n_cond}개 조건 모두에서 정상 가맹점 정지 권고는 합계 {fp_total}건(조건별 FPR 95% 정확 구간 상한 최대 {f(fpr_up, 4)})입니다.")
    L.append(f"2. **블라인드 레드팀 라운드 1 — {BLIND}** — 탐지기를 만들지 않은 작성자가 낸 새 수법 {rh['n_patterns']}종 중 {rh['patterns_reviewed_any']}종이 "
             f"검토 대기열(확인 필요 이상)에 올랐고(가맹점-월 {kn(rh['review_recall'])}), 정지 권고는 {kn(rh['suspend_recall'])} 입니다. "
             f"운영 점수 ROC AUC {f(rh['level_roc'])} {ci(rh['level_roc_ci'])}, PR AUC {f(rh['level_ap'])} {ci(rh['level_ap_ci'])}(기준선 {f(rh['ap_random_baseline'])}). "
             f"같은 조건·같은 모집단에서 기존 3종은 ROC AUC {f(ref0['auc']['level']['roc'])}, 정지 권고 {ref0['operating_points']['suspend']['tp']}/{ref0['pos']} — 이 차이가 순환 평가의 크기입니다. "
             f"정상 가맹점 정지 권고는 {rh['false_suspend']}건으로 늘지 않았습니다.")
    L.append(f"3. **외부 벤치마크 — {OTHER}, 방법 참고이며 우리 성능이 아님** — 라벨을 쓰지 않는 같은 방법(강건 z + Isolation Forest)의 ROC AUC 는 "
             f"{best['dataset']} {f(best['roc_auc'])} 에서 {worst['dataset']} {f(worst['roc_auc'])} 까지 데이터마다 크게 다르고, PR AUC 는 {lower_txt}에서 "
             f"지도 기준선(로지스틱 회귀)보다 낮습니다. 탐지기를 코드 수정 없이 Sparkov 가맹점-월에 적용하면 ROC AUC {f(det_mm['roc_auc'])} {ci(det_mm['roc_auc_ci'])} — "
             f"양성이 '도난 카드가 쓰인 가맹점'이라 탐지기가 노리는 가맹점 공모와 다릅니다.")
    L.append("")
    # 한 표 요약
    rows = []
    for cid, label in (("base", "기본"), ("camo_50", "위장 50%"), ("camo_10", "위장 10%")):
        c = M[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        rows.append([f"합성 · 기존 3종 · {label}", f"{n(c['scored']['n'])} / {c['scored']['pos']}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(c["prevalence"]), confusion(s), prec(s), f(s["recall"]), f1s(s), kn([rv["tp"], rv["tp"] + rv["fn"]])])
    for cid in ("redteam_base", "redteam_camo_100", "redteam_camo_50"):
        c = R[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        rows.append([f"레드팀 라운드 1 · {c['label']}", f"{n(c['n'])} / {c['pos']}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(c["ap_random_baseline"]), confusion(s), prec(s), f(s["recall"]), f1s(s), kn([rv["tp"], rv["tp"] + rv["fn"]])])
    L += table(["평가(가맹점-월, 시드 30)", "n / 양성", "ROC AUC (c) [95% CI]", "PR AUC (c) [95% CI]", "PR 기준선", "정지 권고 TP / FP / FN / TN",
                "정밀도", "재현율", "F1", "검토 대기열 재현율"], rows, "lrrrrrrrrr")
    L.append("")
    L.append(f"표 읽는 법: 합성 행은 모집단 A(판정 대상 = 한 달 결제 {fraud.MIN_TX}건 이상), 레드팀 행은 모집단 B(가맹점 전부 — 판정 보류는 '정상' 예측). "
             "CI 는 시드-월 부트스트랩 95%(1,000회). 정밀도가 1.000 인 행은 정지 권고에 오권고가 없었다는 뜻이고(정확 구간은 4.3절), '경보 없음'은 정지 권고가 한 건도 없어 정밀도가 정의되지 않는다는 뜻입니다. "
             "모든 행이 합성 데이터 기준입니다 — 실제 부정사용 탐지 성능이 아닙니다.")
    return L


def section_unit(I: Inputs, rules: dict) -> List[str]:
    m = I.metrics
    base = I.M["base"]
    L = ["## 1. 무엇을 어떻게 쟀나 — 단위 · 라벨 · 점수 · 운영점", ""]
    per_month = base["scored"]["n"] / base["n_months"]
    L.append(f"- **단위.** {m['unit']}. 시드 하나가 한 달이고 시드 {m['seeds']}개는 서로 독립인 한 달 {m['seeds']}개입니다({m['seeds']}개월 연속 데이터가 아님).")
    L.append(f"- **라벨.** 양성 = 심은 부정 가맹점(`{m['positives']}`: {', '.join('`' + p + '`' for p in m['patterns'])}). 음성 = {m['negatives']}. "
             "라벨은 시뮬레이터가 심은 역할이지 관측된 사실이 아닙니다.")
    L.append(f"- **규모.** 기본 조건 판정 대상은 한 달 평균 {per_month:.1f}곳, 그중 양성 {base['scored']['pos'] / base['n_months']:.0f}곳(유병률 {f(base['prevalence'])}). "
             f"시드 {m['seeds']}개 합산 양성 {base['scored']['pos']} · 음성 {n(base['scored']['neg'])}. 불균형이므로 ROC AUC 와 함께 PR AUC(average precision, 무작위 기준선 = 유병률)와 운영점 혼동행렬을 봅니다.")
    L.append(f"- **모집단.** A(`scored`, 기본) = {m['population']['scored']}. B(`all`) = {m['population']['all']}. 합성 지표는 A, 레드팀은 B 가 기본입니다(레드팀이 결제를 흩어 판정 보류를 만들면 보류가 곧 놓침이므로).")
    L.append(f"- **신뢰구간.** 부트스트랩: {m['ci']['bootstrap']['n']:,}회, {m['ci']['bootstrap']['rng']}, 단위 {m['ci']['bootstrap']['unit']}. "
             f"비율형 지표에는 {m['ci']['exact']}.")
    L.append("")
    L.append("**점수 세 가지** — 탐지기(`app/fraud.py detect`)를 바꾸지 않고 결과 rows 에서 만듭니다.")
    L.append("")
    L += table(["기호", "정의"], [[f"`{k}`", v] for k, v in m["scores"].items()], "ll")
    L.append("")
    L.append("**운영점** — 화면의 등급이 어느 점수의 어느 문턱인지.")
    L.append("")
    L += table(["운영점", "이름", "점수 ≥ 문턱", "같은 뜻"],
               [[k, v["label"], f"`{v['score']}` ≥ {v['threshold']}", v["equivalent"]] for k, v in m["operating_points"].items()], "llll")
    L.append("")
    L.append(f"정지 권고(OP1)는 이상 점수 상위 10%(`outlier`)와 규칙 증거(이유 2개 이상 또는 건수 특징 z ≥ {f(rules['decisive_z'], 0)})의 **결합**이라 모델 점수 (a)의 곡선 위에 놓이지 않습니다. "
             "그래서 그림에서는 OP1 을 (c) 곡선 위의 점으로만 찍었습니다. 심사에서 묻는 'AI 의 AUC' 는 (a), 시스템이 실제로 내는 순서는 (c) 입니다.")
    L.append("")
    return L


def section_sources(I: Inputs, rules: dict) -> List[str]:
    L = ["## 2. 데이터 출처", ""]
    s = I.snapshot_source["source"]
    L.append("### 2.1 공공데이터")
    L.append("")
    L += table(["데이터", "제공", "기준일 · 받은 날", "행 수", "라이선스", "URL", "이 평가에서 쓰인 곳"],
               [[s["name"], s["provider"], f"{I.snapshot_source['records'][0].get('as_of', '—')} · {I.snapshot_source['fetched_at'][:10]}",
                 n(I.snapshot_source["count"]), s["license"], s["portal"],
                 "편의점 가맹점 비중(보정표 3절). 탐지 시연·평가의 가맹점은 실존 가게에 의심 딱지를 붙이지 않도록 가상 가맹점을 씀"]], "lllllll")
    L.append("")
    L.append("### 2.2 공식 집계 (보정의 기준)")
    L.append("")
    rows = []
    for sid, it in I.calib["official_source_ids"].items():
        b = I.business["items"].get(sid, {})
        url = b.get("source_url") or "—"
        v = it["value"]
        val = (f"{v:,}" if isinstance(v, int) else f"{v:g}") + (f" {b['unit']}" if b.get("unit") else "") if isinstance(v, (int, float)) else str(v)
        rows.append([sid, it["label"], val, it.get("source_title") or b.get("formula") or "—", it.get("published") or "—", url])
    L += table(["id", "항목", "값", "출처", "발표", "URL"], rows, "llllll")
    L.append("")
    L.append("값과 원문 인용은 `docs/business/사업화_수치.json`·`docs/business/출처.md` 에 있고, 보정 스크립트가 id 로 읽습니다(id 가 없으면 멈춤).")
    L.append("")
    L.append(f"### 2.3 외부 벤치마크 데이터 — {OTHER}")
    L.append("")
    rows = []
    for key, d in I.external["datasets"].items():
        if d.get("status") != "ok":
            continue
        cnt = d["counts"]
        sha = ", ".join(x["sha256"][:12] for x in d["files"])
        if "transactions" in cnt:  # 가맹점-월 집계
            size = f"거래 {n(cnt['transactions'])} / 사기 {n(cnt['fraud_transactions'])} → 가맹점 {n(cnt['merchants'])} × {cnt['months']}개월"
        else:
            size = f"{n(cnt['rows'])} / {n(cnt['positives'])} ({f(cnt['positive_rate'], 4)})"
        rows.append([f"`{key}`", d["name"], d["unit"], size, d["license"], d["url"], d["citation"], sha])
    L += table(["키", "데이터", "단위", "행 / 양성 (비율)", "라이선스", "출처", "인용", "sha256(앞 12자리)"], rows, "llllllll")
    L.append("")
    cc = I.external["datasets"]["creditcard"].get("cross_check")
    if cc:
        L.append(f"- creditcard 는 두 사본({' · '.join('`' + p + '`' for p in cc['compared'])})을 대조했습니다: 행 {n(cc['rows'][0])} · {n(cc['rows'][1])}, "
                 f"양성 {cc['positives'][0]} · {cc['positives'][1]}, 특징 최대 차이 {cc['max_abs_diff_features']}, 라벨 동일 {'예' if cc['labels_identical'] else '아니오'}.")
    L.append("- 파일은 저장소 밖(`EXTDATA_DIR`, 데이터셋마다 자기 폴더)에 두고 크기·sha256 을 `external.json` 에 고정했습니다. 저장소에는 지표 JSON 과 그림만 있습니다. "
             "인증 없이 받는 경로는 OpenML(creditcard)만 이번에 확인했고, 나머지는 원 출처 표기와 해시로 같은 파일인지 확인합니다. Kaggle 자격 증명은 쓰지 않았습니다.")
    L.append("- BAF 는 비상업 라이선스(CC BY-NC-SA 4.0)라 평가·문서 인용에만 쓰고 제품 학습 데이터로 쓰지 않습니다.")
    L.append("")
    L.append(f"### 2.4 합성 데이터 생성 규칙 — {SYN}")
    L.append("")
    p = rules["profile"]
    meal = " · ".join(f"{hhmm(a)}~{hhmm(b)}" for a, b in rules["meal_windows"])
    gen = [
        ["가맹점", f"가상 {rules['n_restaurants'] + rules['n_convenience']}곳 — 일반음식점 {rules['n_restaurants']} · 편의점 {rules['n_convenience']}, 가상 동네 {rules['hoods']}개 (`simulated_merchants`)"],
        ["가구", f"{rules['n_households']}가구, 아동 1·2·3명 비율 {':'.join(str(w) for w in p['children_weights'])}, 가구마다 동네 단골 음식점 3 + 편의점 1"],
        ["금액", f"1회 한도 {n(fraud_cfg('LIMIT'))}원 · 아동 1명 월 {n(fraud_cfg('MONTHLY'))}원(시연 설정 — 바꾸지 않음), 음식점 메뉴 {n(min(p['menu']))}~{n(max(p['menu']))}원, 편의점 {n(p['conv_amount_range'][0])}~{n(p['conv_amount_range'][1] - 1)}원"],
        ["결제 횟수", f"가구당 월 {p['visits_per_household'][0]}~{p['visits_per_household'][1]}회, 가구가 남기는 지원금 비율 {pct(p['normal_floor'][0], 0)}~{pct(p['normal_floor'][1], 0)}"],
        ["식사 시간대(`MEAL_WINDOWS`)", meal],
        ["정상인데 부정과 닮은 행동", "다자녀 가구의 연속 결제 · 편의점 추가 결제 · 식사 뒤 디저트 결제(`realistic_noise`)"],
        ["심은 부정(양성)", " · ".join(f"`{k}` {v}" for k, v in fraud.FRAUD_PATTERNS.items())],
        ["정상 주의 사례(음성)", " · ".join(f"`{k}` {v}" for k, v in fraud.BENIGN_EDGE.items())],
        ["위장(`camouflage`)", f"부정 가맹점마다 정상 가구 {rules['camouflage_households']}곳을 단골로 붙임"],
        ["부정 규모(`intensity`)", "카드깡은 몰림 횟수, 쪼개기·월말은 참여 가구 수에 곱하는 배율(1.0 = 기본)"],
        ["회피형 쪼개기(`split_style=evasive`)", "한도 금액 대신 8,000~8,900원으로 쪼갬"],
    ]
    L += table(["항목", "규칙(모두 팀의 가정 — `app/fraud.py` 에서 읽음)"], gen, "ll")
    L.append("")
    L.append("부정 수법과 정상 행동 비율은 모두 팀이 정한 가정이고 실제 적발 사례에서 가져왔다는 근거는 없습니다. 이 가정이 공식 집계와 얼마나 다른지가 3절, "
             "이 가정을 모르는 사람이 낸 수법이 5절입니다.")
    L.append("")
    return L


def fraud_cfg(name: str) -> int:
    """eval_metrics.py 와 같은 시연 상수 — scripts/eval_metrics.py 의 정의를 읽는다."""
    src = (ROOT / "scripts" / "eval_metrics.py").read_text(encoding="utf-8")
    mm = re.search(r"END, LIMIT, MONTHLY = (\d+), (\d+), (\d+)", src)
    if not mm:
        raise RuntimeError("scripts/eval_metrics.py 에서 시연 상수를 찾지 못했습니다")
    return {"END": int(mm.group(1)), "LIMIT": int(mm.group(2)), "MONTHLY": int(mm.group(3))}[name]


def _stat(v: dict, key: str, unit: str) -> str:
    if v is None or key not in v:
        return "—"
    x = v[key]
    if unit == "비율":
        return pct(x["mean"])
    if unit.startswith("원"):
        return f"{x['mean']:,.0f}"
    return f"{x['mean']:.2f}"


def _official(o: Optional[dict]) -> str:
    if not o:
        return "출처 없음"
    v, u = o["value"], o["unit"]
    if u == "비율":
        return pct(v)
    if u.startswith("원"):
        return f"{v:,.0f} {u}"
    return f"{v:.2f} {u}"


def section_calibration(I: Inputs) -> List[str]:
    C = I.calib
    L = ["## 3. 합성 데이터 보정 — 공식 집계와 나란히", ""]
    L.append(f"> {C['note']}")
    L.append("")
    L.append("**한계(표보다 먼저 읽을 것)**")
    L.append("")
    for i, lim in enumerate(C["limits"], 1):
        L.append(f"{i}. {lim}")
    L.append("")
    L.append(f"합성 열은 시드 {C['args']['seeds']}개의 평균입니다. '전체' = 심은 부정 포함(공식 집계와 같은 성격 — 비교 대상), '정상만' = 정상 결제만(프로필 조정의 손잡이).")
    L.append("")
    rows = []
    for r in C["rows"]:
        unit = (r.get("official") or {}).get("unit", "비율" if "share" in r["stat"] else "")
        if r["stat"] in ("per_tx_amount", "amount_per_child_month"):
            unit = "원"
        syn = r.get("synthetic", {})
        d, o = syn.get("default", {}), syn.get("official_2025", {})
        rows.append([r["label"], f"{_stat(d, 'all', unit)} ({_stat(d, 'normal', unit)})", f"{_stat(o, 'all', unit)} ({_stat(o, 'normal', unit)})",
                     _official(r.get("official")), (r.get("official") or {}).get("formula", "—"), "예" if r["comparable"] else "아니오", r["comparability"]])
    L += table(["통계량", "합성 기본: 전체 (정상만)", "합성 보정 프로필: 전체 (정상만)", "공식 집계", "공식 산식 · 출처 id", "비교", "비교 가능성"], rows, "lrrrlll")
    L.append("")
    T = C["profile_params"]["targets"]
    rows = []
    for k, t in T.items():
        unit = "비율" if "share" in k else "건"
        fmt = (lambda x: pct(x)) if unit == "비율" else (lambda x: f"{x:.2f}")
        rows.append([k, f"`{t['knob']}`", t["source"], fmt(t["target"]), fmt(t["achieved"]["default"]["all"]), fmt(t["achieved"]["official_2025"]["all"]),
                     f"{t['gap_all']['default']['rel'] * 100:+.0f}% → {t['gap_all']['official_2025']['rel'] * 100:+.0f}%", "예" if t["closer_than_default"] else "아니오"])
    L.append("**보정 프로필이 맞추려 한 세 목표** (`profile_params.targets`, 전체 결제 기준)")
    L.append("")
    L += table(["목표", "손잡이", "출처", "공식", "기본", "보정", "상대 차이 기본 → 보정", "가까워졌나"], rows, "lllrrrrl")
    L.append("")
    ov = C["profile_params"]["overrides"]["official_2025"]
    eff = C["profile_params"]["effective"]
    L.append("손잡이 값: " + " · ".join(f"`{k}` {eff['default'][k]} → {v}" for k, v in ov.items()) + ". 부정 패턴·주입량·주의 사례는 프로필이 건드리지 않습니다.")
    L.append("")
    L.append(f"**맞출 수 없는 목표.** {C['profile_params']['feasibility']}")
    L.append("")
    # 보정 프로필에서의 탐지
    L.append(f"**보정 프로필에서도 탐지가 유지되나** ({SYN}, 모집단 A, `metrics.json`)")
    L.append("")
    rows = []
    for cid in ("base", "profile_official", "camo_50", "profile_official_camo_50"):
        c = I.M[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        night = c["benign_edge_levels"].get("night_convenience", {})
        rows.append([c["label"], f"{n(c['scored']['n'])} / {c['scored']['pos']}", n(c["n_unscored_total"]["n"]), f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", confusion(s), kn([rv["tp"], rv["tp"] + rv["fn"]]),
                     " · ".join(f"{k} {v}" for k, v in night.items())])
    L += table(["조건", "판정 대상 n / 양성", "판정 보류(전체)", "ROC AUC (c)", "PR AUC (c)", "정지 권고 TP/FP/FN/TN", "검토 대기열 재현율", "24시 편의점(주의 사례) 등급 분포"], rows, "lrrrrrrl")
    L.append("")
    L.append("읽는 법: 보정 프로필은 정상 소비 분포만 바꿉니다. 결제 횟수가 줄어 판정 보류 가맹점이 늘고, 심야 결제를 편의점 전체에 조금 퍼뜨려 24시 편의점(주의 사례)이 "
             "'확인 필요'에서 '참고'로 많이 내려갑니다. 탐지가 좋아지거나 나빠졌다고 읽지 않습니다 — 분포가 공식 집계 쪽으로 움직여도 지표가 무너지지 않았다는 확인입니다.")
    L.append("")
    L.append(f"![합성 vs 공식 집계]({I.fig('calibration.png')})")
    L.append("")
    return L


def section_metrics(I: Inputs, rules: dict) -> List[str]:
    m = I.metrics
    conds = m["conditions"]
    L = [f"## 4. 표준 지표 — {SYN} (순환 평가)", ""]
    L.append(f"> {m['note']}")
    L.append("")
    L.append(f"조건마다 같은 시드 1~{m['seeds']} 을 써서 조건 사이 비교는 짝지은 비교입니다. 탐지기: {m['detector']}.")
    L.append("")
    L.append("### 4.1 조건")
    L.append("")
    rows = []
    for c in conds:
        rows.append([f"`{c['id']}`", c["label"], cond_desc(c["params"], rules), f"{n(c['scored']['n'])} / {c['scored']['pos']} / {n(c['scored']['neg'])}",
                     f(c["prevalence"]), f(c["fraud_tx_share"]["median"], 2)])
    L += table(["id", "이름", "설정", "판정 대상 n / 양성 / 음성", "유병률(= PR 기준선)", "부정 매출 중 부정 거래 비중(중앙값)"], rows, "lllrrr")
    L.append("")
    L.append("### 4.2 곡선 지표 — ROC AUC · PR AUC")
    L.append("")
    L.append("합산(pooled) 값과 시드-월 부트스트랩 95% CI. '시드별' 은 한 달(양성 4 · 음성 약 106)마다 따로 잰 값의 중앙값 [최솟값].")
    L.append("")
    rows = []
    for c in conds:
        a, b, lv = c["auc"]["anomaly_pct"], c["auc"]["rule"], c["auc"]["level"]
        pm = lv["per_month"]
        rows.append([f"`{c['id']}`", f"{fa(a['roc'])} / {fa(a['ap'])}", f"{fa(b['roc'])} / {fa(b['ap'])}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f"{fa(pm['roc_median'])} [{fa(pm['roc_min'])}]", f"{fa(pm['ap_median'])} [{fa(pm['ap_min'])}]",
                     f"{f(abs(c['auc']['anomaly_raw']['roc'] - a['roc']), 4)}"])
    L += table(["id", "(a) 모델 ROC / PR", "(b) 규칙 ROC / PR", "(c) 운영 ROC AUC [95% CI]", "(c) 운영 PR AUC [95% CI]", "(c) 시드별 ROC 중앙값 [최소]",
                "(c) 시드별 PR 중앙값 [최소]", "(a) 원값과 백분위의 ROC 차이"], rows, "lrrrrrrr")
    L.append("")
    worst_mix = max(abs(c["auc"]["anomaly_raw"]["roc"] - c["auc"]["anomaly_pct"]["roc"]) for c in conds)
    sat = [c["id"] for c in conds if c["auc"]["level"]["roc"] >= 1.0 and c["auc"]["level"]["ap"] >= 1.0]
    L.append(f"- 포화: {len(sat)}개 조건({', '.join('`' + s + '`' for s in sat)})에서 (c)의 ROC·PR AUC 가 1.000 이고 부트스트랩 CI 가 [1, 1] 로 무너집니다. "
             "이 조건들은 '심은 것을 못 잡지는 않는다'는 하한 확인일 뿐이고, 변별력은 위장·축소·회피 조건과 레드팀(5절)에 있습니다. 포화된 비율에는 아래 운영점 표의 Clopper–Pearson 정확 구간을 봅니다.")
    L.append(f"- 모델 점수 원값(달마다 따로 학습된 숲의 값)과 백분위의 ROC AUC 차이는 최대 {f(worst_mix, 4)} 입니다 — 달 사이 섞임은 무시할 만합니다.")
    b10 = I.M["camo_10"]["auc"]["rule"]
    L.append(f"- 규칙 점수 (b)만 쓰면 이유 없는 가맹점이 모두 동률이라 위장 10%에서 ROC {f(b10['roc'])} · PR {f(b10['ap'])} 로 떨어집니다. 운영 점수 (c)가 같은 등급 안을 모델 순위로 정렬해 이 손실을 메웁니다.")
    L.append("")
    for op, title in (("suspend", "4.3 운영점 OP1 — 정지 권고"), ("review", "4.4 운영점 OP2 — 확인 필요 이상(검토 대기열)")):
        L.append(f"### {title}")
        L.append("")
        rows = []
        for c in conds:
            o = c["operating_points"][op]
            rows.append([f"`{c['id']}`", o["tp"], o["fp"], o["fn"], n(o["tn"]), f"{f(o['precision'])} {ci(o['precision_ci_exact'])}",
                         f"{f(o['recall'])} {ci(o['recall_ci_boot'])} {ci(o['recall_ci_exact'])}", f"{f(o['f1'])} {ci(o['f1_ci_boot'])}",
                         f"{f(o['fpr'], 4)} {ci(o['fpr_ci_exact'], 4)}", f"{f(o['queue_per_month']['normal'], 2)}"])
        L += table(["id", "TP", "FP", "FN", "TN", "정밀도 [정확]", "재현율 [부트] [정확]", "F1 [부트]", "FPR [정확]", "정상 가맹점 월평균"], rows, "lrrrrrrrrr")
        L.append("")
    L.append("- [부트] = 시드-월 부트스트랩 95%, [정확] = Clopper–Pearson 95%(음성이 시드로 군집이라 명목보다 좁을 수 있음). '정상 가맹점 월평균' 은 그 운영점에 걸리는 주의 사례 외 정상 가맹점 수의 월평균(검토 부담).")
    L.append("")
    L.append("### 4.5 참고 이상(OP3)과 모델만(IF 상위 10%) — 규칙의 몫과 모델의 몫")
    L.append("")
    rows = []
    for c in conds:
        o3, o4 = c["operating_points"]["note"], c["operating_points"]["if_only"]
        rows.append([f"`{c['id']}`", confusion(o3), f"{f(o3['precision'])} / {f(o3['recall'])}", confusion(o4), f"{f(o4['precision'])} / {f(o4['recall'])}"])
    L += table(["id", "OP3 TP/FP/FN/TN", "OP3 정밀도 / 재현율", "IF 상위 10% TP/FP/FN/TN", "IF 정밀도 / 재현율"], rows, "lrrrr")
    L.append("")
    L.append("### 4.6 패턴별 재현율")
    L.append("")
    pats = m["patterns"]
    rows = []
    for c in conds:
        s, r = c["operating_points"]["suspend"]["per_pattern_recall"], c["operating_points"]["review"]["per_pattern_recall"]
        rows.append([f"`{c['id']}`"] + [kn(s[p]) for p in pats] + [kn(r[p]) for p in pats])
    L += table(["id"] + [f"정지 권고 · {p}" for p in pats] + [f"검토 대기열 · {p}" for p in pats], rows, "l" + "r" * (2 * len(pats)))
    L.append("")
    c10 = I.M["camo_10"]["operating_points"]
    L.append(f"- 위장 10%에서 정지 권고로 남은 것은 `month_end_drain` {kn(c10['suspend']['per_pattern_recall']['month_end_drain'])} 이고 카드깡 "
             f"{kn(c10['suspend']['per_pattern_recall']['card_cashing'])}, 쪼개기 {kn(c10['suspend']['per_pattern_recall']['split_payment'])} 입니다. "
             "월말 소진이 남는 것은 탐지기가 강해서가 아니라 가구마다 남은 잔액을 다 쓰게 한 주입 방식 때문입니다.")
    L.append("")
    L.append("### 4.7 순위 지표 — 운영 점수 (c)")
    L.append("")
    rows = []
    for c in conds:
        rk = c["ranking"]["level"]
        rows.append([f"`{c['id']}`", f"{f(rk['precision_at_4_mean'])} [{f(rk['precision_at_4_min'])}]", f"{f(rk['recall_at_top10pct_mean'])} [{f(rk['recall_at_top10pct_min'])}]",
                     f"{rk['worst_fraud_rank_max']} (평균 {f(rk['worst_fraud_rank_mean'], 1)})"])
    L += table(["id", "precision@4 평균 [최소]", "recall@상위 10% 평균 [최소]", "부정 가맹점 최악 순위"], rows, "lrrr")
    L.append("")
    L.append(f"{m['ranking_note']}.")
    L.append("")
    L.append("### 4.8 등급별 월평균 가맹점 수와 주의 사례")
    L.append("")
    for cid in ("base", "camo_10"):
        c = I.M[cid]
        L.append(f"**{c['label']}** (`{cid}`)")
        L.append("")
        lv = c["levels_per_month"]
        L += table(["등급", "부정", "주의 사례", "그 밖의 정상"], [[k, f(v["fraud"], 2), f(v["benign_edge"], 2), f(v["normal"], 2)] for k, v in lv.items()], "lrrr")
        L.append("")
        L.append("주의 사례 등급 분포(시드 30): " + " · ".join(f"`{k}` " + ", ".join(f"{a} {b}" for a, b in v.items()) for k, v in c["benign_edge_levels"].items()))
        L.append("")
    L.append("### 4.9 기존 집계와 일치 확인")
    L.append("")
    fe = I.fraud_eval["summary"]
    stress = {round(r["intensity"], 2): r for r in fe["stress_camouflaged"]}
    rows = []
    ok_all = True
    mp = [("base", None)] + [(f"camo_{round(x * 100)}", x) for x in sorted(stress, reverse=True)]
    for cid, inten in mp:
        if cid not in I.M:
            continue
        s = I.M[cid]["operating_points"]["suspend"]
        old = fe["fraud_recommended"] if inten is None else stress[inten]["fraud_recommended"]
        old_fp = fe["false_recommendations_total"] if inten is None else stress[inten]["false_recommendations"]
        new = f"{s['tp']}/{s['tp'] + s['fn']}"
        same = (new == old) and (old_fp == s["fp"])
        ok_all &= same
        rows.append([f"`{cid}`", old, new, old_fp, s["fp"], "일치" if same else "불일치"])
    L += table(["조건", "fraud_eval.json 정지 권고", "metrics.json OP1 TP/양성", "기존 오권고", "OP1 FP", "확인"], rows, "lrrrrl")
    L.append("")
    tn_ok = fe["non_fraud_merchant_evaluations"] == I.M["base"]["operating_points"]["suspend"]["tn"] + I.M["base"]["operating_points"]["suspend"]["fp"]
    L.append(f"기본 조건 정상 판정 수: 기존 {n(fe['non_fraud_merchant_evaluations'])} · 새 지표 TN+FP {n(I.M['base']['operating_points']['suspend']['tn'] + I.M['base']['operating_points']['suspend']['fp'])} — "
             f"{'일치' if tn_ok else '불일치'}. 기존 덱·문서의 '120/120 · 오권고 0/3,193' 표현은 새 지표의 OP1 혼동행렬과 같은 숫자입니다.")
    L.append("")
    figs = [("roc_pr_base.png", "기본 조건 — 세 점수의 ROC·PR 곡선과 운영점(포화)"),
            ("roc_pr_camo_50.png", "위장 50% — 세 점수의 ROC·PR 곡선과 운영점"),
            ("roc_pr_conditions.png", "조건별 운영 점수 (c) 곡선 겹침 + OP1 점"),
            ("roc_pr_conditions_evasive.png", "회피형 쪼개기·아동 수 미사용 조건의 (c) 곡선"),
            ("auc_by_condition.png", "조건 × ROC/PR AUC, 부트스트랩 95% CI"),
            ("confusion_suspend.png", "OP1 정지 권고 혼동행렬 — 기본 · 위장 50% · 위장 10%"),
            ("confusion_review.png", "OP2 확인 필요 이상 혼동행렬 — 기본 · 위장 50% · 위장 10%"),
            ("pattern_recall.png", "패턴별 재현율(Clopper–Pearson 95% 오차막대)"),
            ("pattern_recall_evasive.png", "회피형 쪼개기 조건의 패턴별 재현율")]
    for name, cap in figs:
        if name in m.get("figures", []):
            L.append(f"![{cap}]({I.fig(name)})")
            L.append("")
            L.append(f"*{cap} — {SYN}.*")
            L.append("")
    return L


def section_redteam(I: Inputs) -> List[str]:
    R = I.redteam
    bp = R["blind_protocol"]
    ge = bp["git_evidence"]
    L = [f"## 5. 블라인드 레드팀 라운드 1 — {BLIND} · {SYN}", ""]
    L.append(f"> {R['note']}")
    L.append("")
    L.append("### 5.1 규약과 준수 기록")
    L.append("")
    rows = [
        ["작성자", bp["author"]],
        ["작성자 선언", f"\"{bp['declaration']}\" — 규약 문구와 일치: {'예' if bp['declaration_matches'] else '아니오'}"],
        ["작성자에게 준 것", bp["given_to_author"]],
        ["작성자에게 주지 않은 것", bp["withheld_from_author"]],
        ["작성자가 참고했다고 밝힌 것", " · ".join(bp["consulted_files"])],
        ["순서", bp["order"]],
        ["패턴 선커밋", f"`{R['git']['pattern_commit']['commit'][:12]}` ({R['git']['pattern_commit']['branch']}) · {ge['commit_time']} · 바꾼 파일 {', '.join(ge['commit_files'])} · "
                       f"평가 전 커밋: {'예' if ge['commit_before_evaluation'] else '아니오'} · 평가에 쓴 파일과 커밋 내용 동일: {'예' if ge['pattern_file_identical_to_commit'] else '아니오'}"],
        ["탐지기 불변", f"패턴 커밋 이후 탐지기 정의 변경: {'있음' if ge['detector_diff_vs_pattern_commit']['detector_changed'] else '없음'} "
                     f"(바뀐 것은 시뮬레이션 쪽 {', '.join(ge['detector_diff_vs_pattern_commit']['changed_top_level'])}) · 결과를 본 뒤 탐지기 수정: {'있음' if bp['detector_modified_after_results'] else '없음'}"],
        ["강제 방식", bp["enforcement"]],
        ["라운드", str(bp["round"])],
    ]
    L += table(["항목", "기록(`redteam.json blind_protocol`)"], rows, "ll")
    L.append("")
    L.append("### 5.2 새 수법 4종 (작성자 설명 그대로)")
    L.append("")
    base = I.R["redteam_base"]
    rows = []
    for k, desc in R["patterns"].items():
        rows.append([f"`{k}`", R["pattern_short_names"].get(k, k), desc, f(base["fraud_tx_share_by_pattern"].get(k), 2)])
    L += table(["키", "이름", "수법(작성자 설명)", "부정 매출 중 부정 거래 비중(기본, 중앙값)"], rows, "lllr")
    L.append("")
    inj = base["injected_tx_per_month"]
    L.append(f"한 달에 패턴 가맹점 {base['pattern_merchants_per_month']['mean']:.0f}곳, 주입 거래 평균 {inj['mean']:.1f}건(최소 {inj['min']} · 최대 {inj['max']}). "
             f"장부 규칙 점검: 평가자 쪽 위반 {base['ledger_check']['months_with_violations']}개월 · 작성자 자가 점검 실패 {base['author_selfcheck']['months_failed']}개월. "
             f"기존 3종과 겹치는 '변형' {len(R['variants'])}종.")
    L.append("")
    L.append("### 5.3 결과 — 모집단 B(가맹점 전부, 판정 보류 = 정상)")
    L.append("")
    rows = []
    for c in R["conditions"]:
        lv, a = c["auc"]["level"], c["auc"]["anomaly_pct"]
        s, rv = c["operating_points"]["suspend"], c["operating_points"]["review"]
        h = c["headline"]
        rows.append([c["label"], f"{n(c['n'])} / {c['pos']}", f"{f(lv['roc'])} {ci(lv['roc_ci'])}", f"{f(lv['ap'])} {ci(lv['ap_ci'])}", f"{f(a['roc'])} / {f(a['ap'])}",
                     f(c["ap_random_baseline"]), confusion(s), confusion(rv), f"{f(rv['recall'])} {ci(rv['recall_ci_exact'])}", prec(rv),
                     f"{h['patterns_reviewed_any']} / {h['n_patterns']}"])
    L += table(["조건", "n / 양성", "ROC AUC (c) [95% CI]", "PR AUC (c) [95% CI]", "(a) 모델 ROC / PR", "PR 기준선", "정지 권고 TP/FP/FN/TN",
                "검토 대기열 TP/FP/FN/TN", "검토 재현율 [정확]", "검토 정밀도", "검토 대기열에 오른 수법"], rows, "lrrrrrrrrrr")
    L.append("")
    L.append("**수법별 재현율** (검토 대기열 · 정지 권고, 가맹점-월)")
    L.append("")
    pats = list(R["patterns"])
    rows = []
    for c in R["conditions"]:
        h = c["headline"]
        rows.append([c["label"]] + [f"{kn(h['per_pattern_review'][p])} · {kn(h['per_pattern_suspend'][p])}" for p in pats])
    L += table(["조건"] + [R["pattern_short_names"].get(p, p) for p in pats], rows, "l" + "r" * len(pats))
    L.append("")
    L.append("**진단(기본 조건)** — 수법마다 등급 분포, 이상 점수 상위 10% 비율, 화면에 붙은 이유, 모델 순위")
    L.append("")
    rows = []
    for p, d in base["diagnostics"].items():
        reasons = ", ".join(f"{d['reason_labels'].get(k, k)} {v}" for k, v in d["reasons_fired"].items()) or "없음"
        rows.append([R["pattern_short_names"].get(p, p), " · ".join(f"{k} {v}" for k, v in d["levels"].items()), kn(d["outlier"]), reasons,
                     f"{d['rank_median']:g} (최악 {d['rank_worst']})", f(d["household_share_here"]["median"], 2)])
    L += table(["수법", "등급 분포(시드 30)", "IF 상위 10%", "붙은 이유(횟수)", "모델 순위 중앙값", "부정 가구의 이 가맹점 결제 비중(중앙값)"], rows, "llrlrr")
    L.append("")
    L.append("**대비 — 같은 조건 · 같은 모집단 B 의 기존 3종(순환 평가, 블라인드 아님)**")
    L.append("")
    rows = []
    for (rid, ref_id) in (("redteam_base", "existing_base"), ("redteam_camo_100", "existing_camo_100"), ("redteam_camo_50", "existing_camo_50")):
        c, e = I.R[rid], I.REF[ref_id]
        rows.append([c["label"], f"{fa(e['auc']['level']['roc'])} → {fa(c['auc']['level']['roc'])}", f"{fa(e['auc']['level']['ap'])} → {fa(c['auc']['level']['ap'])}",
                     f"{e['operating_points']['suspend']['tp']}/{e['pos']} → {c['operating_points']['suspend']['tp']}/{c['pos']}",
                     f"{e['operating_points']['review']['tp']}/{e['pos']} → {c['operating_points']['review']['tp']}/{c['pos']}",
                     f"{e['operating_points']['suspend']['fp']} → {c['operating_points']['suspend']['fp']}"])
    L += table(["조건", "ROC AUC (c) 기존 → 레드팀", "PR AUC (c) 기존 → 레드팀", "정지 권고 기존 → 레드팀", "검토 대기열 기존 → 레드팀", "오권고 기존 → 레드팀"], rows, "lrrrrr")
    L.append("")
    L.append("### 5.4 무엇을 놓쳤나 — 사후 분석(눈가림 해제 후 탐지기 담당 작성, 숫자 없음)")
    L.append("")
    for para in R["postmortem"].strip().split("\n"):
        L.append(f"> {para}" if para.strip() else ">")
    L.append("")
    L.append(f"원문: `{R['postmortem_source']}`. 라운드 2 후보는 구현·평가하지 않았습니다. 고친다면 라운드 1 결과는 그대로 두고 새 작성자의 새 수법으로 다시 블라인드 평가합니다.")
    L.append("")
    L.append(f"![블라인드 레드팀 라운드 1]({I.fig('redteam.png')})")
    L.append("")
    L.append(f"*블라인드 레드팀 라운드 1 — {BLIND} · {SYN}.*")
    L.append("")
    return L


def section_external(I: Inputs) -> List[str]:
    E = I.external
    L = [f"## 6. 외부 벤치마크 — {OTHER} · 방법 참고, 우리 성능 아님", ""]
    L.append(f"> {E['note']}")
    L.append("")
    for x in E["notes"]:
        L.append(f"- {x}")
    L.append("")
    L.append("**방법**")
    L.append("")
    L += table(["키", "이름", "라벨 사용", "설명"], [[f"`{k}`", v["label"], "예(지도)" if v["labels_used"] else "아니오", v["desc"]] for k, v in E["methods"].items()], "llll")
    L.append("")
    L.append(f"{E['budget_note']}. 신뢰구간: 부트스트랩 {E['ci']['bootstrap']['n']:,}회({E['ci']['bootstrap']['unit']}, {E['ci']['bootstrap']['note']}), {E['ci']['exact']}. "
             f"Isolation Forest 는 random_state {E['if_seeds']} 의 평균.")
    L.append("")
    L.append("### 6.1 분할")
    L.append("")
    rows = []
    for key, d in E["datasets"].items():
        res = d.get("result", {})
        sp = res.get("split") or d.get("split") or {}
        tr, te = res.get("train"), res.get("test")
        if key == "sparkov_mm":
            t = res["test"]
            rows.append([f"`{key}`", sp.get("method", ""), sp.get("desc", ""), "—", f"{n(t['n'])} / {t['positives']} ({f(t['prevalence'], 4)})", res.get("label", "")])
        else:
            rows.append([f"`{key}`", sp.get("method", ""), sp.get("desc", ""), f"{n(tr['rows'])} / {n(tr['positives'])}", f"{n(te['rows'])} / {n(te['positives'])} ({f(te['positive_rate'], 4)})", d.get("feature_note", "")])
    L += table(["키", "분할", "설명", "학습 행 / 양성", "시험 행 / 양성 (유병률)", "특징 · 라벨"], rows, "llllll")
    L.append("")
    L.append("### 6.2 결과 — 시험 집합")
    L.append("")
    rows = []
    for s in E["summary"]:
        rows.append([f"`{s['dataset']}`", s["method_label"], "예" if s["labels_used"] else "아니오", f"{f(s['roc_auc'])} {ci(s['roc_auc_ci'])}",
                     f"{f(s['ap'])} {ci(s['ap_ci'])}", f(s["prevalence"], 4), f"{pct(s['budget'], 0)}", f(s["budget_recall"]), f(s["budget_precision"])])
    L += table(["데이터", "방법", "라벨", "ROC AUC [95% CI]", "PR AUC [95% CI]", "PR 기준선", "경보 예산", "예산 재현율", "예산 정밀도"], rows, "lllrrrrrr")
    L.append("")
    L.append("### 6.3 creditcard — 경보 예산별 혼동행렬 (우리 방법 vs 지도 기준선)")
    L.append("")
    cc = E["datasets"]["creditcard"]["result"]
    rows = []
    for mk in ("robust_z_iforest", "logreg"):
        for b, o in cc["methods"][mk]["budgets"].items():
            rows.append([E["methods"][mk]["short"], pct(float(b), 1), n(o["flagged"]), o["tp"], n(o["fp"]), o["fn"], n(o["tn"]), f(o["precision"]),
                         f"{f(o['recall'])} {ci(o['recall_ci_exact'])}", f(o["f1"])])
    L += table(["방법", "예산", "경보", "TP", "FP", "FN", "TN", "정밀도", "재현율 [정확]", "F1"], rows, "lrrrrrrrrr")
    L.append("")
    cv = cc.get("cv")
    if cv:
        L.append(f"**{cv['method']}**")
        L.append("")
        L += table(["방법", "ROC AUC 평균 ± 표준편차", "PR AUC 평균 ± 표준편차"],
                   [[E["methods"][k]["short"], f"{f(v['roc_auc_mean'])} ± {f(v['roc_auc_std'])}", f"{f(v['ap_mean'])} ± {f(v['ap_std'])}"] for k, v in cv["methods"].items()], "lrr")
        L.append("")
        ours_cv, ours_t = cv["methods"]["robust_z_iforest"]["ap_mean"], cc["methods"]["robust_z_iforest"]["ap"]
        L.append(f"시간순 분할의 PR AUC({f(ours_t)})가 층화 교차검증({f(ours_cv)})보다 훨씬 낮습니다 — 시간이 지나 분포가 바뀌면 비지도 방법의 상위 경보가 더 흐려진다는 뜻이며, 운영 환경에 가까운 것은 시간순 쪽입니다.")
        L.append("")
    L.append("### 6.4 Sparkov 가맹점-월 — 탐지기를 코드 수정 없이 그대로 적용")
    L.append("")
    mm = E["datasets"]["sparkov_mm"]["result"]
    L.append(f"- 양성: {mm['label']}. {mm['label_choice']}.")
    L.append(f"- 탐지기: {mm['detector']}. 한도 대용: {mm['cap_note']}.")
    t = mm["test"]
    rows = []
    for k, v in t["methods"].items():
        rows.append([E["merchant_month_methods"][k]["short"], "예" if E["merchant_month_methods"][k]["labels_used"] else "아니오", f"{f(v['roc_auc'])} {ci(v['roc_auc_ci'])}", f"{f(v['ap'])} {ci(v['ap_ci'])}"])
    L.append("")
    L.append(f"**시험 월({t['months']}개월, n {n(t['n'])}, 양성 {t['positives']}, 기준선 {f(t['ap_random_baseline'], 4)})**")
    L.append("")
    L += table(["방법", "라벨", "ROC AUC [95% CI]", "PR AUC [95% CI]"], rows, "llrr")
    L.append("")
    a = mm["all_months_detector_only"]
    rows = [[v["label"], n(v["flagged"]), v["tp"], n(v["fp"]), n(v["fn"]), n(v["tn"]), f(v["precision"]), f(v["recall"]), f"{f(v['fpr'], 4)} {ci(v['fpr_ci_exact'], 4)}"]
            for v in a["operating_points"].values()]
    L.append(f"**전체 {a['months']}개월 — 탐지기 운영점(n {n(a['n'])}, 양성 {n(a['positives'])})** — {a['note']}")
    L.append("")
    L += table(["운영점", "걸린 수", "TP", "FP", "FN", "TN", "정밀도", "재현율", "FPR [정확]"], rows, "lrrrrrrrr")
    L.append("")
    rows = []
    for k, s in mm["sensitivity"].items():
        lv = s["methods"]["detector_level"]
        op = s["operating_points"]["suspend"]
        rows.append([f"{s['label_k']}건 이상", n(s["positives"]), f(s["prevalence"]), f"{f(lv['roc_auc'])} {ci(lv['roc_auc_ci'])}", f"{f(lv['ap'])} {ci(lv['ap_ci'])}", f"{op['tp']} / {op['fp']}"])
    L.append("**양성 문턱 민감도(전체 월, 탐지기 운영 점수)**")
    L.append("")
    L += table(["양성 정의", "양성", "유병률", "ROC AUC [95% CI]", "PR AUC [95% CI]", "정지 권고 TP / FP"], rows, "lrrrrr")
    L.append("")
    dw = t.get("diagnostic_within_category")
    if dw:
        L.append(f"**{dw['note']}**: "
                 + " · ".join(f"{E['merchant_month_methods'][k]['short']} ROC {f(v['roc_auc'])} / PR {f(v['ap'])}" for k, v in dw["methods"].items())
                 + f" (업종 안 PR 기준선 {f(next(iter(dw['methods'].values()))['ap_random_baseline'])}).")
        L.append("")
    # 해석 — 비지도 vs 지도
    ours = {s["dataset"]: s for s in E["summary"] if s["method"] == "robust_z_iforest"}
    lr = {s["dataset"]: s for s in E["summary"] if s["method"] == "logreg"}
    amt = {s["dataset"]: s for s in E["summary"] if s["method"] in ("amount_only", "mean_amount")}
    L.append("### 6.5 읽는 법 — 비지도(우리 방법) vs 지도")
    L.append("")
    rows = []
    for ds in ours:
        o, l = ours[ds], lr[ds]
        am = amt.get(ds)
        rows.append([f"`{ds}`", f"{f(o['roc_auc'])} / {f(o['ap'])}", f"{f(l['roc_auc'])} / {f(l['ap'])}", f"{f(am['roc_auc'])} / {f(am['ap'])}" if am else "—",
                     "예" if (am and o["roc_auc"] > am["roc_auc"]) else ("—" if not am else "아니오"), f"{o['ap'] / l['ap']:.2f}"])
    det = next((s for s in E["summary"] if s["dataset"] == "sparkov_mm" and s["method"] == "detector_level"), None)
    if det:
        l, am = lr["sparkov_mm"], amt.get("sparkov_mm")
        rows.append(["`sparkov_mm` (탐지기 (c))", f"{f(det['roc_auc'])} / {f(det['ap'])}", f"{f(l['roc_auc'])} / {f(l['ap'])}", f"{f(am['roc_auc'])} / {f(am['ap'])}" if am else "—",
                     "예" if (am and det["roc_auc"] > am["roc_auc"]) else ("—" if not am else "아니오"), f"{det['ap'] / l['ap']:.2f}"])
    L += table(["데이터", "우리 방법 ROC / PR", "로지스틱 회귀 ROC / PR", "자명 기준선 ROC / PR", "자명 기준선을 넘나(ROC)", "PR AUC 비(우리 ÷ 지도)"], rows, "lrrrlr")
    L.append("")
    L.append("- 라벨 없이 순위를 매기는 방법은 '평소와 다름'을 위로 올릴 뿐 '부정'을 배우지 않습니다. 그래서 ROC AUC 는 데이터에 따라 높게 나와도, 희귀한 양성을 상위 경보에 모으는 PR AUC 는 라벨로 학습한 기준선보다 낮습니다. "
             "사업 초기에 라벨이 없을 때 쓰는 방법이고, 담당자 확인 결과(정지·소명)가 쌓이면 지도 모델을 더하는 것이 다음 단계입니다.")
    L.append("- 데이터마다 결과 차이가 큰 것(계좌 개설 신청 BAF 는 무작위 수준)은 이 방법이 특징이 부정 행동을 직접 담을 때만 통한다는 뜻입니다. 우리 탐지기의 특징은 부정 수법을 가정해 만들었으므로, 그 가정 밖의 수법에는 5절처럼 약합니다.")
    L.append("")
    caps = {"external_roc_pr.png": "creditcard 시험 집합 — 방법별 ROC·PR 곡선",
            "external_roc_pr_sparkov.png": "Sparkov 거래 시험 집합 — 방법별 ROC·PR 곡선",
            "external_summary.png": "데이터 × 방법의 ROC AUC · PR AUC (부트스트랩 95% CI)",
            "external_confusion.png": "경보 예산별 혼동행렬",
            "external_merchant_month.png": "Sparkov 가맹점-월 — 탐지기를 그대로 적용한 결과"}
    for p in E.get("figures", []):
        name = Path(p).name
        cap = caps.get(name, name)
        L.append(f"![{cap}]({I.fig(name)})")
        L.append("")
        L.append(f"*{cap} — {OTHER}, 방법의 일반 성능 참고이며 대구 증명지갑 부정탐지의 성능이 아님.*")
        L.append("")
    return L


def section_honest(I: Inputs) -> List[str]:
    M, R, REF = I.M, I.R, I.REF
    L = ["## 7. 정직한 해석", ""]
    L.append("### 7.1 순환 평가를 얼마나 덜었나")
    L.append("")
    e, r = REF["existing_base"], R["redteam_base"]
    L += table(["방향", "무엇을 더했나", "덜어 낸 것", "남은 것"], [
        ["표준 지표(4절)", "가맹점-월 혼동행렬 · ROC/PR AUC · 시드-월 부트스트랩과 정확 구간 · 16조건", "'120/120' 하나로 끝나던 보고를 운영점·조건·패턴별로 나눔", "여전히 같은 팀이 낸 패턴 — 기본 조건은 포화"],
        ["보정(3절)", "정부 공식 집계와 나란한 비교표 · 공식 집계 쪽으로 옮긴 정상 소비 프로필", "합성 분포가 현실과 얼마나 다른지 숫자로 보임", "전국 평균 몇 가지에 맞춘 것 — 대구 분포 아님, 미사용 비율은 맞출 수 없음"],
        ["블라인드 레드팀(5절)", f"특징을 보지 않은 작성자의 새 수법 {I.redteam['n_patterns']}종", f"출제자 분리: 같은 조건 ROC AUC {f(e['auc']['level']['roc'])} → {f(r['auc']['level']['roc'])}, 검토 대기열 {e['operating_points']['review']['tp']}/{e['pos']} → {r['operating_points']['review']['tp']}/{r['pos']}",
         "작성자도 합성 세계 안에서 수법을 만들었고, 사람 팀원이 아니라 별도 AI 세션 — 블라인드는 선언과 git 순서로만 지킴"],
        ["외부 벤치마크(6절)", f"라벨 있는 공개 데이터 {len([d for d in I.external['datasets'].values() if d.get('status') == 'ok'])}개에서 같은 방법과 지도 기준선", "방법(강건 z + IF)의 일반 성능을 따로 봄", "도메인·단위·특징이 달라 우리 문제의 성능을 말하지 않음"],
    ], "llll")
    L.append("")
    L.append("### 7.2 말할 수 있는 것과 말할 수 없는 것")
    L.append("")
    c10 = M["camo_10"]
    fp_total = sum(c["operating_points"]["suspend"]["fp"] for c in I.metrics["conditions"]) + sum(c["operating_points"]["suspend"]["fp"] for c in I.redteam["conditions"])
    L.append(f"- **말할 수 있는 것.** 합성 세계 안에서 심은 수법은 숨겨도 순위로는 대부분 위쪽에 남고(위장 10% ROC AUC {f(c10['auc']['level']['roc'])}), 정지 권고는 보수적입니다 — 합성 16조건과 레드팀 3조건을 합쳐 정상 가맹점 정지 권고 {fp_total}건. "
             "모르는 수법 앞에서 탐지기는 거짓 경보를 늘리지 않고 조용해집니다.")
    L.append(f"- **말할 수 없는 것.** 실제 부정 탐지율. 모르는 수법의 절반은 검토 대기열에도 오르지 않았고(레드팀 기본 {kn(R['redteam_base']['headline']['review_recall'])}), 숨기면 더 떨어집니다(위장 50% {kn(R['redteam_camo_50']['headline']['review_recall'])}). "
             "그래서 자동 차단이 아니라 담당자가 볼 목록으로만 씁니다.")
    L.append("- **포화.** 기본 조건 지표(AUC 1.000)는 변별력이 없습니다. 머리기사로 쓰지 않습니다.")
    L.append("- **여전히 합성.** 정상 행동 분포·부정 수법·위장 방식 모두 가정이고, 보정 프로필도 전국 평균 몇 가지에 맞춘 것뿐입니다.")
    L.append("")
    L.append("### 7.3 실데이터 계획")
    L.append("")
    L.append("- 대구 빅데이터활용센터의 대구로 결제 반출본은 아직 받지 못했습니다. 받으면 `docs/REALDATA.md` 대로 매핑만 바꿔 같은 탐지기에 넣습니다(코드 수정 없음, 회원 식별값은 HMAC 가명).")
    L.append("- 실데이터에는 정답이 없으므로 처음에는 이 보고서의 지표 가운데 라벨이 필요 없는 칸 — 등급별 월평균 가맹점 수(검토 부담) — 만 냅니다: "
             "`.venv/bin/python scripts/eval_real_metrics.py --real 반출본.csv --map mapping.json`.")
    L.append("- 담당자 확인 결과(정지 확정 · 소명 인정)가 쌓이면 가맹점-월 라벨 파일을 `--labels` 로 넣어 같은 정의의 ROC AUC · PR AUC · 운영점 혼동행렬을 냅니다. "
             "이 라벨은 탐지기가 올린 가맹점 위주로 생기므로(확인 편향) 놓친 부정은 보이지 않는다는 한계를 함께 적습니다.")
    L.append("")
    L.append("### 7.4 남은 문제")
    L.append("")
    issues = []
    if I.calib.get("git_dirty") or I.external.get("git_dirty") or I.redteam["git"].get("detector_worktree_dirty"):
        issues.append("보정·레드팀·외부 벤치마크 JSON 은 작업 트리에 커밋 전 변경이 있는 상태에서 만들어졌습니다(각 JSON 의 git 필드). 커밋 뒤 다시 돌리면 해시가 깨끗해집니다.")
    issues.append("설계서(평가_설계.md 7.1)의 파일 이름과 실제가 다릅니다: `calibrate_sim.py` → `calibrate_synthetic.py`, `external_benchmark.py` → `eval_external.py`, "
                  "`plot_ai.py` → 각 스크립트가 그림을 직접 그림, `ai_report.py` → `render_ai_report.py`, `tests/test_ai_eval.py` → 스크립트별 테스트 파일.")
    issues.append("`eval_metrics.py --sim redteam` 의 기본 출력도 `docs/ai/redteam.json` 이라 실행하면 `eval_redteam.py` 의 결과(구조가 다름)를 덮어씁니다. 레드팀 지표는 `eval_redteam.py` 로 냅니다.")
    issues.append(f"Python 3.9 에서는 문법 검사만 했고 실제 실행은 {I.external['env']['python']} 입니다(외부 벤치마크 env 기록).")
    issues.append("외부 데이터 다운로드 경로는 OpenML 만 확인했습니다. 나머지는 이미 받아 둔 파일을 sha256 으로 고정해 썼습니다.")
    for x in issues:
        L.append(f"- {x}")
    L.append("")
    return L


def section_repro(I: Inputs) -> List[str]:
    m, c, r, e = I.metrics, I.calib, I.redteam, I.external
    L = ["## 8. 재현 명령", ""]
    L.append("```bash")
    L.append(f"# 표준 지표 ({SYN}) — 시드 {m['args']['seeds']} · 부트스트랩 {m['args']['bootstrap']} · 그림 9장")
    L.append(f".venv/bin/python scripts/eval_metrics.py --seeds {m['args']['seeds']} --bootstrap {m['args']['bootstrap']} --jobs 4 --out docs/ai/metrics.json --fig docs/ai/fig")
    L.append("# 보정표 + 보정 프로필 탐지 지표")
    L.append(f".venv/bin/python scripts/calibrate_synthetic.py --seeds {c['args']['seeds']}")
    L.append(f"# 블라인드 레드팀 라운드 1 ({BLIND}) — 패턴 자가 점검 → 평가")
    L.append(".venv/bin/python scripts/redteam_sim.py --selfcheck --seeds 3")
    L.append(f".venv/bin/python scripts/eval_redteam.py --seeds {r['seeds']}")
    L.append(f"# 외부 벤치마크 ({OTHER}) — 데이터는 저장소 밖, 격리 모드(-I)")
    L.append("EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py --download")
    L.append(f"EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py --seeds {e['args']['seeds']} --bootstrap {e['args']['bootstrap']}")
    L.append("# 이 보고서 + README·ARCHITECTURE 의 AI 수치 구역(<!-- ai-… --> 표시 안)")
    L.append(".venv/bin/python scripts/render_ai_report.py            # --check 는 JSON 과 어긋나면 1 로 끝남")
    L.append("# 실데이터 — 같은 정의의 가맹점-월 지표(라벨이 없으면 검토 부담만)")
    L.append(".venv/bin/python scripts/eval_real_metrics.py --real 반출본.csv --map mapping.json [--labels 확인결과.csv]")
    L.append("```")
    L.append("")
    sec = m.get("seconds", {})
    L.append(f"기록된 실행 시간: 보정 {c['seconds']:.0f}초 · 레드팀 {r['seconds']:.0f}초 · 외부 벤치마크 {e['seconds_total']:.0f}초"
             + (f" · 표준 지표 {sec['total']:.1f}초(행 캐시 사용)" if sec.get("rows_from_cache") else (f" · 표준 지표 {sec.get('total', 0):.0f}초" if sec else "")) + ". 기계에 따라 다릅니다. 테스트는 `--seeds 2` 수준으로 돌립니다.")
    L.append("")
    return L


def render(in_dir: Path = DEFAULT_IN) -> str:
    I = Inputs(in_dir)
    rules = generation_rules()
    L: List[str] = []
    L.append("# AI 부정사용 탐지 — 평가 보고서")
    L.append("")
    L.append("표준 지표(혼동행렬 · ROC AUC · PR AUC · 95% 신뢰구간) · 공식 집계 보정 · 블라인드 레드팀 · 외부 벤치마크. 심사 배점 A1(적절한 데이터와 AI 기술을 효과적으로 활용했는가)에 답하는 근거 문서입니다.")
    L.append("")
    L.append("> 이 문서는 `scripts/render_ai_report.py` 가 아래 JSON 을 읽어 **생성**합니다. 표와 본문의 숫자는 모두 JSON 에서 왔고 손으로 적은 결과 수치는 없습니다. "
             "고칠 때는 JSON 을 만든 스크립트를 다시 돌린 뒤 이 생성기를 다시 실행합니다. 설계는 [평가_설계.md](평가_설계.md).")
    L.append("")
    L += provenance(I)
    L.append("")
    L.append(f"**표기 약속.** 합성 데이터 수치에는 '{SYN}', 레드팀에는 '{BLIND}', 외부 벤치마크에는 '{OTHER}'를 붙입니다. 어느 것도 실제 부정사용 탐지 성능이 아닙니다.")
    L.append("")
    L.append("## 요약")
    L.append("")
    L += summary(I)
    L.append("")
    L += section_unit(I, rules)
    L += section_sources(I, rules)
    L += section_calibration(I)
    L += section_metrics(I, rules)
    L += section_redteam(I)
    L += section_external(I)
    L += section_honest(I)
    L += section_repro(I)
    return "\n".join(L).rstrip() + "\n"


# ── README · ARCHITECTURE 의 생성 구역 ──────────────────────
# 두 문서의 AI 수치는 표시된 구역 안만 이 생성기가 고친다(구역 밖 글은 사람이 쓴 그대로).

def arch_block(I: Inputs) -> str:
    M, R, RT = I.M, I.R, I.redteam
    rows = []
    for cid, label in (("base", "합성 · 기본"), ("camo_50", "합성 · 위장 50%"), ("camo_10", "합성 · 위장 10%")):
        c = M[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        rows.append([label, f"{fa(lv['roc'])} {fci(lv['roc_ci'])}", f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(c["prevalence"]), confusion(s), kn([rv["tp"], rv["tp"] + rv["fn"]])])
    for cid in ("redteam_base", "redteam_camo_100"):
        c = R[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        rows.append([f"블라인드 레드팀 · {c['label']}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}", f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(c["ap_random_baseline"]), confusion(s),
                     kn([rv["tp"], rv["tp"] + rv["fn"]])])
    h = RT["headline"]["redteam_base"]
    sn = RT["pattern_short_names"]
    caught = [sn.get(p, p) for p, v in h["per_pattern_review"].items() if v[0] > 0]
    missed = [f"{sn.get(p, p)} {kn(v)}" for p, v in h["per_pattern_review"].items() if v[0] == 0]
    po, pc = M["profile_official"]["operating_points"]["suspend"], M["profile_official_camo_50"]
    cc = I.external["datasets"]["creditcard"]["result"]["methods"]
    L = ["### 표준 지표 · 보정 · 블라인드 레드팀 · 외부 벤치마크 ([docs/ai/AI_평가.md](docs/ai/AI_평가.md))", ""]
    L.append(f"위의 \"{M['base']['operating_points']['suspend']['tp']}/{M['base']['scored']['pos']} 정지 권고 · 오탐 {M['base']['operating_points']['suspend']['fp']}/{n(M['base']['scored']['neg'])}\"은 "
             "정지 권고 운영점 하나의 집계입니다. 같은 결과를 가맹점-월 단위 표준 지표(혼동행렬 · ROC AUC · PR AUC · 시드-월 부트스트랩 95% CI)로 다시 쟀고, "
             "순환 평가를 덜기 위해 출제자를 분리한 블라인드 레드팀과 라벨 있는 외부 데이터를 더했습니다. 아래 숫자는 `docs/ai/*.json` 에서 `scripts/render_ai_report.py` 가 넣습니다.")
    L.append("")
    L += table(["평가 (가맹점-월, 시드 30)", "ROC AUC (운영 점수) [95% CI]", "PR AUC (운영 점수) [95% CI]", "PR 무작위 기준선", "정지 권고 TP / FP / FN / TN", "검토 대기열 재현율"], rows, "lrrrrr")
    L.append("")
    L.append("- 합성 행은 **합성 데이터 기준**(순환 평가)이고, 기본 조건은 포화(AUC 1.000)라 변별력이 없습니다. 운영 점수 = 등급 + 같은 등급 안의 Isolation Forest 순위(화면 목록 순서).")
    L.append(f"- 블라인드 레드팀(**패턴 설계자가 특징을 보지 않음**): 새 수법 {h['n_patterns']}종 중 {len(caught)}종({', '.join(caught)})만 검토 대기열에 올랐고 "
             f"{', '.join(missed)} — 특징이 수급자 단위의 기계적 반복과 평소 동네를 보지 않기 때문입니다(사후 분석). 정상 가맹점 정지 권고는 {h['false_suspend']}건으로 늘지 않았습니다.")
    L.append(f"- 보정: 공식 집계(D-F06~D-F08)에 맞춘 정상 소비 프로필에서도 정지 권고 {po['tp']}/{po['tp'] + po['fn']} · 오권고 {po['fp']}, "
             f"위장 50% PR AUC {fa(pc['auc']['level']['ap'])}. 미사용 비율은 1회 한도 구조상 맞출 수 없어 맞추지 않았습니다.")
    L.append(f"- 외부 벤치마크(**다른 도메인 — 거래 단위 카드 사기**, 방법 참고): creditcard 시간순 분할에서 같은 방법(라벨 없음) ROC AUC {f(cc['robust_z_iforest']['roc_auc'])} · "
             f"PR AUC {f(cc['robust_z_iforest']['ap'])}, 지도 기준선(로지스틱 회귀) {f(cc['logreg']['roc_auc'])} · {f(cc['logreg']['ap'])}. 라벨이 생기면 지도 모델을 더하는 것이 다음 단계입니다.")
    return "\n".join(L)


def readme_inline(I: Inputs) -> str:
    c10 = I.M["camo_10"]["auc"]["level"]
    fp = sum(c["operating_points"]["suspend"]["fp"] for c in I.metrics["conditions"])
    h = I.redteam["headline"]["redteam_base"]
    cc = I.external["datasets"]["creditcard"]["result"]["methods"]["robust_z_iforest"]
    return (f"표준 지표(합성 데이터 기준, 가맹점-월): 위장 10%에서 운영 점수 ROC AUC {f(c10['roc'])} · PR AUC {f(c10['ap'])}, {len(I.metrics['conditions'])}개 조건 정상 가맹점 정지 권고 {fp}건 · "
            f"블라인드 레드팀(패턴 설계자가 특징을 보지 않음) 새 수법 {h['n_patterns']}종 중 {h['patterns_reviewed_any']}종 검토 대기열 · "
            f"외부 벤치마크(다른 도메인) creditcard ROC AUC {f(cc['roc_auc'])} · PR AUC {f(cc['ap'])} — [docs/ai/AI_평가.md](docs/ai/AI_평가.md)")


def a1_block(I: Inputs) -> str:
    c10 = I.M["camo_10"]
    h = I.redteam["headline"]["redteam_base"]
    ext = [d for d in I.external["datasets"].values() if d.get("status") == "ok"]
    srcs = sorted({d["folder"] for d in ext})
    ours = [s for s in I.external["summary"] if s["method"] in ("robust_z_iforest",) or (s["dataset"] == "sparkov_mm" and s["method"] == "detector_level")]
    lr = {s["dataset"]: s for s in I.external["summary"] if s["method"] == "logreg"}
    lower = sum(1 for s in ours if s["ap"] < lr[s["dataset"]]["ap"])
    fp = sum(c["operating_points"]["suspend"]["fp"] for c in I.metrics["conditions"]) + sum(c["operating_points"]["suspend"]["fp"] for c in I.redteam["conditions"])
    b = I.M["base"]["operating_points"]["suspend"]
    return (f"팀장 피드백(외부·공개 데이터로 근거를 늘리고 혼동행렬·ROC AUC 같은 수치를 달라)과 A1(적절한 데이터와 AI 기술의 효과적 활용)에 맞춰 "
            f"본편 8번과 보조 B13~B16 을 고치고 B23(표준 지표)·B24(보정표 · 블라인드 레드팀 · 외부 벤치마크)를 더했습니다. "
            f"'{b['tp']}/{b['tp'] + b['fn']} · 오권고 {b['fp']}/{n(b['fp'] + b['tn'])}' 집계는 그대로 두고 같은 결과를 가맹점-월 혼동행렬 · ROC AUC · PR AUC · 시드-월 부트스트랩 95% CI 로 다시 쟀습니다"
            f"(합성 데이터 기준) — 숨기고 10분의 1에서 운영 점수 ROC AUC {f(c10['auc']['level']['roc'], 2)} · PR AUC {f(c10['auc']['level']['ap'], 2)}(무작위 {f(c10['prevalence'], 2)}), "
            f"PR AUC 를 규칙만 쓴 경우({f(c10['auc']['rule']['ap'], 2)})와 AI 점수만 쓴 경우({f(c10['auc']['anomaly_pct']['ap'], 2)})로 나눠 AI 모델의 몫을 보였습니다. "
            f"출제자를 분리한 블라인드 레드팀(패턴 설계자가 특징을 보지 않음 — 별도 AI 세션이 작성)은 새 수법 {h['n_patterns']}종 중 {h['patterns_reviewed_any']}종만 검토 목록에 올려"
            f"(ROC AUC {f(h['level_roc'], 2)} · PR AUC {f(h['level_ap'], 2)}) 순환 평가의 크기를 숫자로 드러냈고, 합성 16조건과 레드팀 3조건 모두 정상 가게 정지 권고는 {fp}건입니다. "
            f"여기에 정부 공식 집계(D-F06~D-F08)와의 보정표, 라벨 있는 공개 사기 데이터 {len(srcs)}종({len(ext)}개 평가 — 다른 도메인)에서 같은 방법과 지도 기준선의 비교"
            f"(PR AUC 는 {len(ours)}곳 중 {lower}곳에서 지도학습보다 낮음 — 라벨이 쌓이면 지도 모델을 더하는 근거)를 더했습니다. 근거 문서는 `docs/ai/AI_평가.md`. "
            f"7.5의 A1 추정 점수는 올리지 않습니다 — 지표와 근거는 늘었지만 여전히 합성 데이터이고 실데이터 검증은 아직이라, 점수는 심사가 다시 매길 몫입니다.")


DOC_BLOCKS = [
    (ROOT / "ARCHITECTURE.md", "ai-eval", arch_block, "block"),
    (ROOT / "README.md", "ai-readme", readme_inline, "inline"),
    (ROOT / "docs" / "presentation" / "심사기준_점검.md", "ai-a1", a1_block, "block"),
]


def _splice(src: str, name: str, body: str, kind: str) -> str:
    if kind == "block":
        pat = re.compile(rf"(<!-- {name}:begin[^>]*-->\n)(.*?)(<!-- {name}:end -->)", re.S)
        body = body + "\n"
    else:
        pat = re.compile(rf"(<!-- {name} -->)(.*?)(<!-- /{name} -->)", re.S)
    if not pat.search(src):
        raise RuntimeError(f"생성 구역 표시 <!-- {name} … --> 가 없습니다")
    return pat.sub(lambda m: m.group(1) + body + m.group(3), src, count=1)


def sync_docs(in_dir: Path, check: bool) -> List[Path]:
    """README·ARCHITECTURE 의 생성 구역을 지금 JSON 으로 맞춘다. check 면 쓰지 않고 어긋난 파일만 돌려준다."""
    I = Inputs(in_dir)
    stale = []
    for path, name, fn, kind in DOC_BLOCKS:
        src = path.read_text(encoding="utf-8")
        new = _splice(src, name, fn(I), kind)
        if new != src:
            stale.append(path)
            if not check:
                path.write_text(new, encoding="utf-8")
    return stale


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="docs/ai/*.json → docs/ai/AI_평가.md (숫자를 손으로 적지 않는 보고서) + README·ARCHITECTURE 생성 구역")
    p.add_argument("--in", dest="in_dir", default=str(DEFAULT_IN), help="JSON 폴더 (기본 docs/ai)")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--check", action="store_true", help="쓰지 않고, 저장된 파일이 지금 JSON 으로 만든 내용과 다르면 1 로 끝냄")
    p.add_argument("--no-docs", action="store_true", help="README·ARCHITECTURE 생성 구역은 건드리지 않음")
    a = p.parse_args(argv)
    text = render(Path(a.in_dir))
    out = Path(a.out)
    if a.check:
        cur = out.read_text(encoding="utf-8") if out.exists() else ""
        stale = [] if a.no_docs else sync_docs(Path(a.in_dir), check=True)
        if cur != text or stale:
            print(f"JSON 과 어긋남: {', '.join(str(x) for x in ([out] if cur != text else []) + stale)} — .venv/bin/python scripts/render_ai_report.py 로 다시 만드세요")
            sys.exit(1)
        print(f"{out} 최신")
        return
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({len(text.splitlines())}줄)")
    if not a.no_docs:
        for x in sync_docs(Path(a.in_dir), check=False):
            print(f"updated {x.relative_to(ROOT)} (생성 구역)")


if __name__ == "__main__":
    main()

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
OTHER = "다른 도메인(거래 단위 카드 사기·송금·계좌 개설 사기)"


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

    def fp_each(self, redteam: bool = True) -> list:
        """조건별 정상 가맹점 정지 권고(FP) 건수 — 합성 조건(+ 레드팀 조건). 문장에 '0건'을 손으로 적지 않으려고 쓴다."""
        conds = list(self.metrics["conditions"]) + (list(self.redteam["conditions"]) if redteam else [])
        return [c["operating_points"]["suspend"]["fp"] for c in conds]


def fp_phrase(xs: Sequence[int]) -> str:
    """조건별 FP 목록 → '조건마다 0건' 또는 '조건별 0·1·…건'."""
    return f"조건마다 {xs[0]}건" if len(set(xs)) == 1 else f"조건별 {'·'.join(str(x) for x in xs)}건"


# ── 합성 데이터 생성 규칙(모듈에서 읽음) ─────────────────────


def deck_datasets(I: "Inputs") -> Dict[str, dict]:
    """발표 자료(덱·대본·청중용 한 장)에 싣는 외부 데이터 — comparison 의 license_deck_ok 가 거짓(비상업 라이선스 BAF)이면 결과도 개수 집계도 뺀다."""
    no = {x["dataset"] for x in I.external.get("comparison", []) if x.get("license_deck_ok") is False}
    return {k: d for k, d in I.external["datasets"].items() if d.get("status") == "ok" and k not in no}


def families(ds) -> int:
    return len({d["folder"] for d in ds})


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
    st = {s["file"]: s for s in source_status(I)}

    def src_cell(name: str) -> str:
        s = st[name]
        if not s["recorded"]:
            return "기록 없음"
        same = "모두 같음" if not s["mismatch"] else "다름: " + ", ".join(s["mismatch"])
        return f"`{s['git']}`" + (" · 작업 트리 변경 있음" if s["dirty"] else "") + f" · 소스 sha256({', '.join(Path(x).name for x in s['files'])}) = 지금 파일: {same}"
    rows = [
        ["`docs/ai/metrics.json`", "`scripts/eval_metrics.py`", m["generated"], src_cell("metrics.json"), m["note"]],
        ["`docs/ai/calibration.json`", "`scripts/calibrate_synthetic.py`", c["generated"], src_cell("calibration.json"), c["note"]],
        ["`docs/ai/redteam.json`", "`scripts/eval_redteam.py` + `scripts/redteam_sim.py`", r["generated"],
         src_cell("redteam.json") + f" · 패턴 선커밋 `{r['git']['pattern_commit']['commit'][:7]}`", r["note"]],
        ["`docs/ai/external.json`", "`scripts/eval_external.py`", e["generated"], src_cell("external.json"), e["note"]],
    ]
    L = table(["파일", "만든 스크립트", "생성일", "만든 코드(커밋 · 소스 해시 대조)", "머리 표기(note)"], rows, "lllll")
    L.append("")
    L.append("결과 JSON 은 자기를 담을 커밋의 해시를 미리 알 수 없어(커밋 전에 만들어짐) 'git' 은 그 직전 커밋이고 '작업 트리 변경 있음'으로 표시됩니다. 대신 실행된 소스 파일의 "
             "sha256 을 함께 기록했고, `render_ai_report.py --check` 가 지금 파일과 다르면 실패합니다 — 이 보고서와 같은 커밋의 코드에서 나온 숫자라는 확인입니다.")
    return L


def summary(I: Inputs) -> List[str]:
    M, R, REF = I.M, I.R, I.REF
    base, c10 = M["base"], M["camo_10"]
    b_l, c_l = base["auc"]["level"], c10["auc"]["level"]
    a10, r10 = c10["auc"]["anomaly_pct"], c10["auc"]["rule"]
    d10 = (c10.get("diagnostic_auc") or {}).get("suspend_then_ai", {})
    sus10 = c10["operating_points"]["suspend"]
    fpr_up = max(c["operating_points"]["suspend"]["fpr_ci_exact"][1] for c in I.metrics["conditions"])
    fp_each = sorted({c["operating_points"]["suspend"]["fp"] for c in I.metrics["conditions"]})
    rh = I.redteam["headline"]["redteam_base"]
    ra = rh["auc_population_scored"]
    rb = rh["auc_population_all"]
    ps = (c10.get("prevalence_sensitivity") or {}).get("subsample", {}).get("k1", {})
    comp = {x["dataset"]: x for x in I.external.get("comparison", [])}
    ext_ok = [k for k, d in I.external["datasets"].items() if d.get("status") == "ok"]
    below_sup = [k for k, x in comp.items() if x["supervised"]["ap"] is not None and x["ours"]["ap"] < x["supervised"]["ap"]]
    below_triv = [k for k, x in comp.items() if x.get("beats_trivial_pr") is False]
    mm = comp.get("sparkov_mm", {})
    sn = I.redteam["pattern_short_names"]
    axes = rh.get("caught_exposed_axes", {})
    L = []
    L.append(f"1. **{SYN}(순환 평가)** — 기본 조건은 ROC·PR AUC {f(b_l['roc'])} 로 포화되어 변별력이 없습니다(머리기사로 쓰지 않음). "
             f"'위장 10%'(정상 손님 40가구 속에 숨기고 부정 규모 10분의 1 — 덱의 '숨기고 10분의 1')에서 운영 순서 (c)는 ROC AUC {f(c_l['roc'])} {ci(c_l['roc_ci'])}, "
             f"PR AUC(AP) {f(c_l['ap'])} {ci(c_l['ap_ci'])}(무작위 기준선 = 유병률 {f(c10['prevalence'])})입니다. 같은 조건에서 AI 점수 (a)만으로 순위를 매기면 PR AUC {f(a10['ap'])}, "
             f"규칙 점수 (b)만이면 {f(r10['ap'])} — 운영 순서가 AI 점수보다 낮은 것은 이유가 붙은 정상 가게(24시 편의점 등)가 먼저 올라오기 때문이고, 정지 권고만 앞에 두고 나머지를 AI 순위로 "
             f"정렬하면 {f(d10.get('ap'))} 입니다(사후 진단 — 운영 규칙 아님, 4.10). 정지 권고 재현율 {sus10['tp']}/{sus10['tp'] + sus10['fn']}, 정상 가맹점 정지 권고는 "
             f"{len(I.metrics['conditions'])}개 조건 각각 {'·'.join(str(x) for x in fp_each)}건(조건별 FPR 95% 정확 구간 상한 최대 {f(fpr_up, 4)} — 같은 정상 한 달 {I.metrics['seeds']}개를 "
             f"여러 부정 조건과 함께 다시 잰 것이라 서로 독립인 증거가 아님). PR AUC 는 유병률 가정 위의 값이라, 부정 가맹점을 한 달 1곳(유병률 {f(ps.get('prevalence'))})으로 줄이면 "
             f"위장 10% 운영 순서 PR AUC 는 평균 {f((ps.get('level:ap') or {}).get('mean'))} 입니다(4.11).")
    L.append(f"2. **블라인드 레드팀 라운드 1 — {BLIND}** — 탐지기를 만들지 않은 별도 AI 세션(같은 계열 모델)이 부록 A 만 보고 낸 새 수법 {rh['n_patterns']}종 중 "
             f"{rh['patterns_reviewed_any']}종이 검토 대기열(확인 필요 이상)에 올랐습니다(가맹점-월 {kn(rh['review_recall'])}, 정지 권고 {kn(rh['suspend_recall'])}). "
             f"그중 {', '.join(sn.get(p, p) for p in rh.get('borderline', []))}는 평가자 판정으로 기존 한도액 수법의 경계 사례라, 빼면 새 수법 {rh['n_patterns_excl_borderline']}종 중 "
             f"{rh['patterns_reviewed_any_excl_borderline']}종입니다. 잡힌 수법은 모두 부록 A 에 드러난 축({', '.join(sorted(set(v for v in axes.values() if v)))})을 썼고, "
             f"드러나지 않은 축의 수법({', '.join(sn.get(p, p) for p in rh.get('missed_unexposed', []))})은 하나도 잡지 못했습니다. "
             f"합성 조건과 같은 모집단 A(판정 대상)에서 운영 순서 ROC AUC {f(ra['level']['roc'])} {ci(ra['level']['roc_ci'])} · PR AUC {f(ra['level']['ap'])} {ci(ra['level']['ap_ci'])}"
             f"(기준선 {f(rh['ap_random_baseline_scored'])}) — 규칙 {f(ra['rule']['ap'])} · AI 점수 {f(ra['anomaly_pct']['ap'])} · 운영 순서 {f(ra['level']['ap'])}(PR AUC). "
             f"정상 가맹점 정지 권고는 {rh['false_suspend']}건입니다. 지시문에 결제 건수 힌트가 있었던 점도 한계로 적습니다(5.1).")
    trivial_txt = ""
    if below_triv:
        trivial_txt = (f" Sparkov 두 평가(거래·가맹점-월)에서는 금액만 쓴 자명 기준선보다도 PR AUC 가 낮고, 탐지기를 그대로 적용한 가맹점-월은 ROC AUC 도 "
                       f"{f(mm.get('ours', {}).get('roc'))} < {f((mm.get('trivial') or {}).get('roc'))} 입니다.")
    L.append(f"3. **외부 벤치마크 — {OTHER}, 방법 참고이며 우리 성능이 아님** — 라벨 있는 공개 사기 데이터 {families(I.external['datasets'][k] for k in ext_ok)}종({len(ext_ok)}개 평가; creditcard 만 실거래, Sparkov·PaySim·BAF 는 생성기 합성)에서 "
             f"같은 방법(강건 z + Isolation Forest, 라벨 없음)의 PR AUC 는 {len(comp)}개 중 {len(below_sup)}개에서 지도 기준선(로지스틱 회귀)보다 낮습니다.{trivial_txt} "
             "이 결과를 우리 성능의 근거로도 일반화의 근거로도 쓰지 않습니다 — 라벨이 쌓이면 지도 모델을 더해야 한다는 근거로만 씁니다.")
    L.append("")
    rows = []
    for cid, label in (("base", "기본(포화 — 하한 확인)"), ("camo_50", "위장 50%"), ("camo_10", "위장 10%")):
        c = M[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        rows.append([f"합성 · 기존 3종 · {label}", "A", f"{n(c['scored']['n'])} / {c['scored']['pos']}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(c["prevalence"]), confusion(s), prec_exact(s), f(s["recall"]), f1s(s),
                     confusion(rv), prec(rv), f1s(rv)])
    for cid in ("redteam_base", "redteam_camo_100", "redteam_camo_50"):
        c = R[cid]
        sc = c["population_scored"]
        lv, s, rv = sc["auc"]["level"], sc["operating_points"]["suspend"], sc["operating_points"]["review"]
        rows.append([f"레드팀 라운드 1 · {c['label']}", "A", f"{n(sc['scored']['n'])} / {sc['scored']['pos']}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(sc["ap_random_baseline"]), confusion(s), prec_exact(s), f(s["recall"]), f1s(s),
                     confusion(rv), prec(rv), f1s(rv)])
    L += table(["평가(가맹점-월, 시드 30)", "모집단", "n / 양성", "ROC AUC (c) [95% CI]", "PR AUC(AP) (c) [95% CI]", "PR 기준선", "정지 권고 TP / FP / FN / TN",
                "정지 정밀도 (분자/분모, 95% 하한)", "정지 재현율", "정지 F1", "검토 목록 TP / FP / FN / TN", "검토 정밀도", "검토 F1"], rows, "llrrrrrrrrrrr")
    L.append("")
    L.append(f"표 읽는 법: 모든 행이 모집단 A(판정 대상 = 한 달 결제 {fraud.MIN_TX}건 이상)라 같은 단위로 비교됩니다(레드팀의 모집단 B 값은 5.3). (c) = 운영 순서(등급 + 같은 등급 안 AI 순위), "
             "PR AUC 는 계단식 average precision(AP — 사다리꼴 보간 아님). CI 는 시드-월 부트스트랩 95%(1,000회). 정지 정밀도 1.000 은 오권고가 없었다는 뜻일 뿐이라 분모와 Clopper–Pearson 95% 하한을 함께 적었고, "
             "'경보 없음'은 정지 권고가 한 건도 없어 정밀도가 정의되지 않는다는 뜻입니다. 모든 행이 합성 데이터 기준입니다 — 실제 부정사용 탐지 성능이 아닙니다.")
    return L


def section_unit(I: Inputs, rules: dict) -> List[str]:
    m = I.metrics
    base = I.M["base"]
    L = ["## 1. 무엇을 어떻게 쟀나 — 단위 · 라벨 · 점수 · 운영점", ""]
    per_month = base["scored"]["n"] / base["n_months"]
    L.append(f"- **단위.** {m['unit']}. 시드 하나가 한 달이고 시드 {m['seeds']}개는 서로 독립인 한 달 {m['seeds']}개입니다({m['seeds']}개월 연속 데이터가 아님).")
    L.append(f"- **라벨.** 양성 = 심은 부정 가맹점(`{m['positives']}`: {', '.join('`' + p + '`' for p in m['patterns'])}). 음성 = {m['negatives']}. "
             "라벨은 시뮬레이터가 심은 역할이지 관측된 사실이 아닙니다.")
    L.append(f"- **규모와 유병률 가정.** 기본 조건 판정 대상은 한 달 평균 {per_month:.1f}곳, 그중 양성 {base['scored']['pos'] / base['n_months']:.0f}곳(유병률 {f(base['prevalence'])}). "
             f"시드 {m['seeds']}개 합산 양성 {base['scored']['pos']} · 음성 {n(base['scored']['neg'])}. 이 유병률은 팀이 정한 평가 설정이지 현실의 공모 가맹점 비율이 아닙니다 — "
             "PR AUC·정밀도는 이 가정 위의 값이라 유병률을 낮춘 민감도를 4.11 에 따로 둡니다. 불균형이므로 ROC AUC 와 함께 PR AUC 와 운영점 혼동행렬을 봅니다.")
    L.append("- **PR AUC 의 정의.** 계단식 average precision(AP = Σ(R_k − R_{k−1})·P_k, `sklearn.metrics.average_precision_score` 와 같음). 사다리꼴로 보간한 PR 곡선 아래 넓이와는 값이 다릅니다. "
             "무작위 기준선 = 유병률.")
    L.append(f"- **모집단.** A(`scored`) = {m['population']['scored']}. B(`all`) = {m['population']['all']}. 합성·레드팀 모두 A 로 나란히 비교합니다. "
             "B 는 '판정 보류된 양성을 놓침으로 센다'는 재현율 기준에서만 보수적이고, 보류 가맹점이 모두 음성이면 최저 점수의 쉬운 음성이 더해져 ROC AUC 는 A 보다 오릅니다 — "
             "레드팀처럼 결제를 문턱 아래로 흩는 수법이 나올 수 있을 때 보류 양성 수와 함께 봅니다.")
    L.append(f"- **신뢰구간.** 부트스트랩: {m['ci']['bootstrap']['n']:,}회, {m['ci']['bootstrap']['rng']}, 단위 {m['ci']['bootstrap']['unit']}. "
             f"비율형 지표에는 {m['ci']['exact']}.")
    L.append("")
    L.append("**점수 세 가지** — 탐지기(`app/fraud.py detect`)를 바꾸지 않고 결과 rows 에서 만듭니다.")
    L.append("")
    L += table(["기호", "정의"], [[f"`{k}`", v] for k, v in m["scores"].items()] + [[f"`{k}`", v] for k, v in (m.get("diagnostic_scores") or {}).items()], "ll")
    L.append("")
    L.append("**운영점** — 화면의 등급이 어느 점수의 어느 문턱인지.")
    L.append("")
    L += table(["운영점", "이름", "점수 ≥ 문턱", "같은 뜻"],
               [[k, v["label"], f"`{v['score']}` ≥ {v['threshold']}", v["equivalent"]] for k, v in m["operating_points"].items()], "llll")
    L.append("")
    L.append(f"정지 권고(OP1)는 이상 점수 상위 10%(`outlier`)와 규칙 증거(이유 2개 이상 또는 건수 특징 z ≥ {f(rules['decisive_z'], 0)})의 **결합**이라 모델 점수 (a)의 곡선 위에 놓이지 않습니다. "
             "그래서 그림에서는 OP1 을 (c) 곡선 위의 점으로만 찍었습니다. 'AI 점수만의 AUC' 는 (a), 시스템이 실제로 내는 순서(화면 목록 순)는 (c) 입니다 — 둘을 함께 적습니다.")
    L.append("")
    return L


def section_sources(I: Inputs, rules: dict) -> List[str]:
    L = ["## 2. 데이터 출처", ""]
    s = I.snapshot_source["source"]
    L.append("### 2.1 공공데이터")
    L.append("")
    rows = [[s["name"], s["provider"], f"{I.snapshot_source['records'][0].get('as_of', '—')} · {I.snapshot_source['fetched_at'][:10]}",
             n(I.snapshot_source["count"]), s["license"], s["portal"],
             "편의점 가맹점 비중(보정표 3절). 탐지 시연·평가의 가맹점은 실존 가게에 의심 딱지를 붙이지 않도록 가상 가맹점을 씀"]]
    rp = I.calib.get("reference_public", {})
    if rp.get("status") == "ok":
        src = rp["source"]
        rows.append([src["name"], src["provider"], f"{'·'.join(str(q) for q in src['quarters'])} 분기 · 재다운로드 대조 sha256 {src['sha256'][:12]}",
                     n(src["rows"]), src["license"], src["page"], "시간대별 매출 비중 참고값(3절) — 다른 도시·일반 소비자 매출이라 보정 목표가 아님"])
    L += table(["데이터", "제공", "기준일 · 받은 날", "행 수", "라이선스", "URL", "이 평가에서 쓰인 곳"], rows, "lllllll")
    L.append("")
    L.append("- 쓰지 않은 공공데이터: 제주 급식카드 가맹점 목록 — 받은 경로 기록이 없고 업종 열이 없어(상호명으로만 편의점을 가려야 함) 두 번째 편의점 비중 비교점으로 쓰지 않았습니다.")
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
    L.append("값과 원문 인용은 `docs/business/사업화_수치.json`·`docs/business/출처.md` 에 있고, 보정 스크립트가 id 로 읽습니다(id 가 없으면 멈춤). "
             "CONV-SHARE 는 전국 공식 집계가 아니라 대구 공공데이터(2022-11-01)를 저장소가 직접 계산한 값입니다.")
    L.append("")
    L.append(f"### 2.3 외부 벤치마크 데이터 — {OTHER}")
    L.append("")
    acq = (I.external.get("acquisition") or {}).get("sources", {})
    deck = deck_datasets(I)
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
        a = acq.get(d.get("folder"), {})
        got = (f"{a.get('kind', '—')} · {a.get('url', d.get('download_url', '—'))} · 다시 받아 sha256 {'일치' if a.get('identical') else ('불일치' if a.get('identical') is False else '대조 안 함')}"
               if a else d.get("download_url", "—"))
        lic = d["license"] + ("" if key in deck else " — 발표 자료에는 싣지 않음")
        rows.append([f"`{key}`", d["name"], d.get("nature") or "—", d["unit"], size, lic, got, d["citation"], sha])
    L += table(["키", "데이터", "성격", "단위", "행 / 양성 (비율)", "라이선스", "받은 경로 · 재다운로드 대조", "인용", "sha256(앞 12자리)"], rows, "lllllllll")
    L.append("")
    cc = I.external["datasets"]["creditcard"].get("cross_check")
    if cc:
        other = next((x for x in cc["compared"] if not x.startswith(I.external["datasets"]["creditcard"].get("folder", "") + "/")), cc["compared"][-1])
        other_src = acq.get(other.split("/")[0], {})
        L.append(f"- creditcard 는 두 사본({' · '.join('`' + p + '`' for p in cc['compared'])})을 대조했습니다: 행 {n(cc['rows'][0])} · {n(cc['rows'][1])}, "
                 f"양성 {cc['positives'][0]} · {cc['positives'][1]}, 특징 최대 차이 {cc['max_abs_diff_features']}, 라벨 동일 {'예' if cc['labels_identical'] else '아니오'}. "
                 f"대조용 사본 `{other}` 은 선택입니다 — `--download` 는 받지 않고, 폴더에 없으면 이 대조만 생략합니다(평가는 그대로). "
                 + (f"받는 경로: {other_src.get('kind', '—')} · {other_src['url']} (`--verify-download` 가 같은 경로로 받아 sha256 을 대조)." if other_src.get("url") else "받는 경로 기록 없음."))
    A = I.external.get("acquisition") or {}
    if A:
        ok = sum(1 for v in A["sources"].values() if v.get("identical"))
        L.append(f"- 받은 경로 대조({A['checked_at'][:10]}, `{A.get('source_file', 'docs/ai/external_acquisition.json')}`): 위 표의 경로와 대조용 사본 경로로 인증 없이 다시 받아 평가에 쓴 파일과 sha256 을 비교했고 "
                 f"{len(A['sources'])}개 중 {ok}개가 같았습니다. {A['note']}. Kaggle 공개 API 는 GET 이면 서명된 저장소 주소로 넘겨 주지만 HEAD 요청(`curl -I`)에는 404 를 돌려주므로, "
                 "확인은 GET 으로 합니다. BAF 는 Kaggle 묶음이 커서 Hugging Face 의 비공식 미러(Base.csv 하나)로 받았습니다 — 미러이므로 원본과의 동일성은 확인하지 못했습니다.")
    else:
        L.append("- 받은 경로 대조 기록 없음 — `eval_external.py --verify-download` 로 만듭니다.")
    L.append("- 파일은 저장소 밖(`EXTDATA_DIR`, 데이터셋마다 자기 폴더)에 두고 크기·sha256 을 `external.json` 에 고정해, 다음 실행에서 같은 파일인지 확인합니다. 저장소에는 지표 JSON 과 그림만 있습니다. "
             "Kaggle 자격 증명은 쓰지 않았습니다.")
    L.append("- BAF 는 비상업 라이선스(CC BY-NC-SA 4.0)라 이 평가 보고서의 인용에만 쓰고, 사업화를 다루는 발표 자료와 제품 학습 데이터에는 쓰지 않습니다. "
             f"발표 자료(덱·대본·청중용 한 장)는 결과 표·그림뿐 아니라 '외부 데이터 몇 종'·'몇 개 중 몇 개' 같은 개수 집계에서도 BAF 를 빼므로, 그쪽 숫자는 "
             f"{families(deck.values())}종({len(deck)}개 평가)입니다(이 보고서는 {families(d for d in I.external['datasets'].values() if d.get('status') == 'ok')}종).")
    L.append("- 검토했지만 쓰지 않은 데이터: Fraud-Detection-Handbook 모의 거래(단말 단위 부정 시나리오가 있어 가맹점-월 비교에 맞음) — 파일이 Python pickle 이라 읽는 순간 임의 코드가 실행될 수 있어 "
             "내려받은 그대로는 열지 않았습니다. IBM TabFormer · UCI Online Retail II 는 받아 두었지만 이번 평가에는 쓰지 않았습니다.")
    L.append("")
    L.append(f"### 2.4 합성 데이터 생성 규칙 — {SYN}")
    L.append("")
    p = rules["profile"]
    meal = " · ".join(f"{hhmm(a)}~{hhmm(b)}" for a, b in rules["meal_windows"])
    be = (I.calib.get("benign_edge_check") or {}).get("popular_lunch", {})
    meas = (be.get("measured") or {}).get("default", {}).get("lunch_ratio", {})
    edge_txt = " · ".join(f"`{k}` {v}" for k, v in fraud.BENIGN_EDGE.items())
    if meas:
        edge_txt += (f" — 설명 문구의 '평소의 3배'는 실제 코드와 다릅니다: 시뮬레이션에서 인기 분식집의 점심(11~14시) 결제 건수는 그 밖의 정상 음식점 중앙값의 "
                     f"약 {meas['mean']:.1f}배(시드 평균, 최소 {meas['min']:.1f} · 최대 {meas['max']:.1f} — `calibration.json benign_edge_check`)")
    gen = [
        ["가맹점", f"가상 {rules['n_restaurants'] + rules['n_convenience']}곳 — 일반음식점 {rules['n_restaurants']} · 편의점 {rules['n_convenience']}, 가상 동네 {rules['hoods']}개, 대구 서구로 표시 (`simulated_merchants`)"],
        ["가구", f"{rules['n_households']}가구, 아동 1·2·3명 비율 {':'.join(str(w) for w in p['children_weights'])}, 가구마다 동네 단골 음식점 3 + 편의점 1"],
        ["금액", f"1회 한도 {n(fraud_cfg('LIMIT'))}원 · 아동 1명 월 {n(fraud_cfg('MONTHLY'))}원(시연 설정 — 바꾸지 않음), 음식점 메뉴 {n(min(p['menu']))}~{n(max(p['menu']))}원, 편의점 {n(p['conv_amount_range'][0])}~{n(p['conv_amount_range'][1] - 1)}원"],
        ["결제 횟수", f"가구당 월 {p['visits_per_household'][0]}~{p['visits_per_household'][1]}회, 가구가 남기는 지원금 비율 {pct(p['normal_floor'][0], 0)}~{pct(p['normal_floor'][1], 0)}"],
        ["식사 시간대(`MEAL_WINDOWS`)", meal],
        ["정상인데 부정과 닮은 행동", "다자녀 가구의 연속 결제 · 편의점 추가 결제 · 식사 뒤 디저트 결제(`realistic_noise`)"],
        ["심은 부정(양성)", " · ".join(f"`{k}` {v}" for k, v in fraud.FRAUD_PATTERNS.items())],
        ["정상 주의 사례(음성)", edge_txt],
        ["위장(`camouflage`)", f"부정 가맹점마다 정상 가구 {rules['camouflage_households']}곳을 단골로 붙임"],
        ["부정 규모(`intensity`)", "카드깡은 몰림 횟수, 쪼개기·월말은 참여 가구 수에 곱하는 배율(1.0 = 기본)"],
        ["회피형 쪼개기(`split_style=evasive`)", "한도 금액 대신 8,000~8,900원으로 쪼갬"],
    ]
    L += table(["항목", "규칙(모두 팀의 가정 — `app/fraud.py` 에서 읽음)"], gen, "ll")
    L.append("")
    L.append("부정 수법과 정상 행동 비율은 모두 팀이 정한 가정이고 실제 적발 사례에서 가져왔다는 근거는 없습니다. 이 가정이 공식 집계와 얼마나 다른지가 3절, "
             "탐지기를 만들지 않은 별도 AI 세션이 이 가정을 보지 않고 낸 수법이 5절입니다.")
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
    lab = C.get("profile_label", "보정 프로필")
    L = ["## 3. 합성 데이터 보정 — 공식 집계와 나란히", ""]
    L.append(f"> {C['note']}")
    L.append("")
    L.append("**한계(표보다 먼저 읽을 것)**")
    L.append("")
    for i, lim in enumerate(C["limits"], 1):
        L.append(f"{i}. {lim}")
    L.append("")
    L.append(f"합성 열은 시드 {C['args']['seeds']}개의 평균입니다. {C['synthetic_columns']}.")
    L.append("")
    rows = []
    for r in C["rows"]:
        unit = (r.get("official") or {}).get("unit", "비율" if "share" in r["stat"] else "")
        if r["stat"] in ("per_tx_amount", "amount_per_child_month"):
            unit = "원"
        syn = r.get("synthetic", {})
        d, o = syn.get("default", {}), syn.get("official_2025", {})
        rows.append([r["label"], f"{_stat(d, 'normal', unit)} ({_stat(d, 'all', unit)})", f"{_stat(o, 'normal', unit)} ({_stat(o, 'all', unit)})",
                     _official(r.get("official")), r.get("official_scope") or "—", (r.get("official") or {}).get("formula", "—"),
                     "예" if r["comparable"] else "아니오", r["comparability"]])
    L += table(["통계량", "합성 기본: 정상만 (전체)", f"합성 {lab}: 정상만 (전체)", "공식 집계", "공식 범위·기간", "공식 산식 · 출처 id", "비교", "비교 가능성"], rows, "lrrrllll")
    L.append("")
    S = C.get("summary", {})
    if S:
        L.append(f"**요약({S['basis']}).** " + " · ".join(f"{k} {v}" for k, v in S["counts"].items()) + " — "
                 + " / ".join(f"{k}: {', '.join(v)}" for k, v in S["by_status"].items() if k in ("공식 쪽으로 옮겨감", "공식 값에서 멀어짐")) + ".")
        L.append("")
    T = C["profile_params"]["targets"]
    rows = []
    for k, t in T.items():
        unit = "비율" if "share" in k else "건"
        fmt = (lambda x: pct(x)) if unit == "비율" else (lambda x: f"{x:.2f}")
        rows.append([k, f"`{t['knob']}`", t["source"], fmt(t["target"]), fmt(t["achieved"]["default"]["normal"]), fmt(t["achieved"]["official_2025"]["normal"]),
                     f"{t['gap_normal']['default']['rel'] * 100:+.0f}% → {t['gap_normal']['official_2025']['rel'] * 100:+.0f}%", "예" if t["closer_than_default"] else "아니오",
                     f"{fmt(t['achieved']['default']['all'])} → {fmt(t['achieved']['official_2025']['all'])}", t.get("unit_note", "")])
    L.append(f"**{lab}이 목표로 둔 세 통계** (`profile_params.targets`, 판정은 정상 결제만)")
    L.append("")
    L += table(["목표", "손잡이", "출처", "공식", "기본(정상만)", "보정(정상만)", "상대 차이 기본 → 보정", "가까워졌나", "참고: 전체 열 기본 → 보정", "단위·기준"], rows, "lllrrrrlrl")
    L.append("")
    nt = T.get("night_amount_share")
    if nt:
        L.append(f"심야 비율은 정상 결제만 보면 기본 {pct(nt['achieved']['default']['normal'])} → 보정 {pct(nt['achieved']['official_2025']['normal'])} 로 공식 {pct(nt['target'])} 쪽으로 옮겨 갔지만 "
                 "여전히 그보다 낮습니다. 예전 판의 '보정 뒤 전체 열이 공식 값에 가까워졌다'는 판정은 평가용으로 심은 부정(카드깡 등)의 심야 결제에서 나온 것이라 철회합니다.")
        L.append("")
    SE = C["profile_params"].get("side_effects") or {}
    if SE:
        rows = []
        for k, v in SE.items():
            fmt = (lambda x: f"{x:,.0f}") if "amount" in k else (lambda x: f"{x:.1f}")
            rows.append([k, fmt(v["official"]), fmt(v["achieved"]["default"]), fmt(v["achieved"]["official_2025"]), "예" if v["closer_than_default"] else "아니오"])
        L.append("**프로필의 대가 — 단위와 무관한 금액 기준 지표**(정상 결제만)")
        L.append("")
        L += table(["지표", "공식", "기본", "보정", "가까워졌나"], rows, "lrrrl")
        L.append("")
    ov = C["profile_params"]["overrides"]["official_2025"]
    eff = C["profile_params"]["effective"]
    L.append("손잡이 값: " + " · ".join(f"`{k}` {eff['default'][k]} → {v}" for k, v in ov.items()) + ". 부정 패턴·주입량·주의 사례는 프로필이 건드리지 않습니다.")
    L.append("")
    L.append(f"**맞출 수 없는 목표.** {C['profile_params']['feasibility']}")
    L.append("")
    rp = C.get("reference_public", {})
    if rp.get("status") == "ok":
        L.append(f"**참고 — 공공 상권 시간대 매출(서울, 일반 소비자).** {rp['note']}. 업종 묶음: " + " · ".join(f"{k} = {', '.join(v)}" for k, v in rp["source"]["industries"].items())
                 + f" ({rp['source']['industry_note']}).")
        L.append("")
        rows = []
        for kind in rp["source"]["industries"]:
            rr = [x for x in rp["rows"] if x["kind"] == kind and x["weight"] == "amount"]
            rows.append([f"{kind} · 서울(금액)"] + [pct(x["seoul"]) for x in rr])
            rows.append([f"{kind} · 합성 기본(정상만, 금액)"] + [pct(x["synthetic"]["default"]) for x in rr])
            rows.append([f"{kind} · 합성 {lab}(정상만, 금액)"] + [pct(x["synthetic"]["official_2025"]) for x in rr])
        slots = [x["slot"] for x in rp["rows"] if x["kind"] == next(iter(rp["source"]["industries"])) and x["weight"] == "amount"]
        L += table(["업종 · 출처"] + [f"{s_}시" for s_ in slots], rows, "l" + "r" * len(slots))
        L.append("")
        L.append(f"읽는 법: {rp['night_note']}. 합성 음식점은 점심(11~14시)에 서울 일반 음식점보다 훨씬 몰려 있고 21시 이후 매출이 없습니다 — 급식카드는 아동 식사라 일반 소비자와 "
                 "다를 수 있지만, 이 차이를 현실 분포의 근거로 쓰지도, 맞추지도 않았습니다.")
        L.append("")
    elif rp:
        L.append(f"**참고 — 공공 상권 시간대 매출**: {rp.get('reason', '없음')}")
        L.append("")
    L.append(f"**{lab}에서도 탐지가 유지되나** ({SYN}, 모집단 A, `metrics.json`)")
    L.append("")
    rows = []
    for cid in ("base", "profile_official", "camo_50", "profile_official_camo_50"):
        c = I.M[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        night = c["benign_edge_levels"].get("night_convenience", {})
        rows.append([c["label"], f"{n(c['scored']['n'])} / {c['scored']['pos']}", n(c["n_unscored_total"]["n"]), f"{fa(lv['roc'])} {fci(lv['roc_ci'])}",
                     f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", confusion(s), kn([rv["tp"], rv["tp"] + rv["fn"]]),
                     " · ".join(f"{k} {v}" for k, v in night.items())])
    L += table(["조건", "판정 대상 n / 양성", "판정 보류(전체)", "ROC AUC (c)", "PR AUC(AP) (c)", "정지 권고 TP/FP/FN/TN", "검토 대기열 재현율", "24시 편의점(주의 사례) 등급 분포"], rows, "lrrrrrrl")
    L.append("")
    L.append(f"읽는 법: {lab}은 정상 소비 분포만 바꿉니다. 결제 횟수가 줄어 판정 보류 가맹점이 늘고, 심야 결제를 편의점 전체에 조금 퍼뜨려 24시 편의점(주의 사례)이 "
             "'확인 필요'에서 '참고'로 많이 내려갑니다. 탐지가 좋아지거나 나빠졌다고 읽지 않습니다 — 일부 통계(건수·심야)를 공식 쪽으로 옮겨도 지표가 무너지지 않았다는 확인일 뿐이고, "
             "집행액·미사용 비율은 오히려 공식 값에서 멀어졌습니다.")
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
    L.append(f"조건마다 같은 시드 1~{m['seeds']} 을 써서 조건 사이 비교는 짝지은 비교입니다. 탐지기: {m['detector']}. "
             "이름: '위장 10%' = 정상 손님 40가구 속에 숨기고 부정 규모를 10분의 1로 줄인 조건(덱 8번의 '숨기고 10분의 1'), '위장 50%' = 숨기고 절반.")
    L.append("")
    L.append("### 4.1 조건")
    L.append("")
    rows = []
    for c in conds:
        rows.append([f"`{c['id']}`", c["label"], cond_desc(c["params"], rules), f"{n(c['scored']['n'])} / {c['scored']['pos']} / {n(c['scored']['neg'])}",
                     f(c["prevalence"]), f(c["fraud_tx_share"]["median"], 2)])
    L += table(["id", "이름", "설정", "판정 대상 n / 양성 / 음성", "유병률(= PR 기준선)", "부정 매출 중 부정 거래 비중(중앙값)"], rows, "lllrrr")
    L.append("")
    L.append("### 4.2 곡선 지표 — ROC AUC · PR AUC(AP)")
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
    L += table(["id", "(a) AI 점수 ROC / PR(AP)", "(b) 규칙 ROC / PR(AP)", "(c) 운영 순서 ROC AUC [95% CI]", "(c) 운영 순서 PR AUC(AP) [95% CI]", "(c) 시드별 ROC 중앙값 [최소]",
                "(c) 시드별 PR 중앙값 [최소]", "(a) 원값과 백분위의 ROC 차이"], rows, "lrrrrrrr")
    L.append("")
    worst_mix = max(abs(c["auc"]["anomaly_raw"]["roc"] - c["auc"]["anomaly_pct"]["roc"]) for c in conds)
    sat = [c["id"] for c in conds if c["auc"]["level"]["roc"] >= 1.0 and c["auc"]["level"]["ap"] >= 1.0]
    L.append(f"- 포화: {len(sat)}개 조건({', '.join('`' + s + '`' for s in sat)})에서 (c)의 ROC·PR AUC 가 1.000 이고 부트스트랩 CI 가 [1, 1] 로 무너집니다. "
             "이 조건들은 '심은 것을 못 잡지는 않는다'는 하한 확인일 뿐이고, 변별력은 위장·축소·회피 조건과 레드팀(5절)에 있습니다. 포화된 비율에는 아래 운영점 표의 Clopper–Pearson 정확 구간을 봅니다.")
    L.append(f"- 모델 점수 원값(달마다 따로 학습된 숲의 값)과 백분위의 ROC AUC 차이는 최대 {f(worst_mix, 4)} 입니다 — 달 사이 섞임은 무시할 만합니다.")
    b10, a10, c10_ = I.M["camo_10"]["auc"]["rule"], I.M["camo_10"]["auc"]["anomaly_pct"], I.M["camo_10"]["auc"]["level"]
    L.append(f"- 위장 10%에서 규칙 점수 (b)만 쓰면 ROC {f(b10['roc'])} · PR {f(b10['ap'])}, AI 점수 (a)만이면 PR {f(a10['ap'])}, 운영 순서 (c)는 PR {f(c10_['ap'])} 입니다 — "
             "(c)가 (a)보다 낮은 이유와 대안 정렬 진단은 4.10.")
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
    fpm = I.fp_each(redteam=False)
    L.append(f"- 정상 가맹점 정지 권고는 {fp_phrase(fpm)}이지만, 모든 조건이 같은 시드 1~{I.metrics['seeds']} 의 정상 한 달을 공유하므로 조건을 합친 '{sum(fpm)}건'은 서로 독립인 증거가 아닙니다 — "
             f"조건별 {str(fpm[0]) if len(set(fpm)) == 1 else 'FP'}/n 과 정확 구간 상한으로만 읽습니다.")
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
    L.append("### 4.7 순위 지표 — 운영 순서 (c)")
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
    mp = [("base", None)] + [(f"camo_{round(x * 100)}", x) for x in sorted(stress, reverse=True)]
    for cid, inten in mp:
        if cid not in I.M:
            continue
        s = I.M[cid]["operating_points"]["suspend"]
        old = fe["fraud_recommended"] if inten is None else stress[inten]["fraud_recommended"]
        old_fp = fe["false_recommendations_total"] if inten is None else stress[inten]["false_recommendations"]
        new = f"{s['tp']}/{s['tp'] + s['fn']}"
        same = (new == old) and (old_fp == s["fp"])
        rows.append([f"`{cid}`", old, new, old_fp, s["fp"], "일치" if same else "불일치"])
    L += table(["조건", "fraud_eval.json 정지 권고", "metrics.json OP1 TP/양성", "기존 오권고", "OP1 FP", "확인"], rows, "lrrrrl")
    L.append("")
    tn_ok = fe["non_fraud_merchant_evaluations"] == I.M["base"]["operating_points"]["suspend"]["tn"] + I.M["base"]["operating_points"]["suspend"]["fp"]
    L.append(f"기본 조건 정상 판정 수: 기존 {n(fe['non_fraud_merchant_evaluations'])} · 새 지표 TN+FP {n(I.M['base']['operating_points']['suspend']['tn'] + I.M['base']['operating_points']['suspend']['fp'])} — "
             f"{'일치' if tn_ok else '불일치'}. 기존 덱·문서의 '120/120 · 오권고 0/3,193' 표현은 새 지표의 OP1 혼동행렬과 같은 숫자이며, 포화된 기본 조건의 값입니다.")
    L.append("")
    L += metrics_extra(I)
    figs = [("roc_pr_base.png", "기본 조건 — 세 점수의 ROC·PR 곡선과 운영점(포화)"),
            ("roc_pr_camo_50.png", "위장 50% — 세 점수의 ROC·PR 곡선과 운영점"),
            ("roc_pr_conditions.png", "조건별 운영 순서 (c) 곡선 겹침 + OP1 점"),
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
    sn = R["pattern_short_names"]
    L = [f"## 5. 블라인드 레드팀 라운드 1 — {BLIND} · {SYN}", ""]
    L.append(f"> {R['note']}")
    L.append("")
    L.append("### 5.1 규약과 준수 기록")
    L.append("")
    rows = [
        ["작성자", bp["author"] + " — 사람 팀원·외부인이 아니라 탐지기 작성자와 같은 계열 모델(Claude)의 별도 세션"],
        ["작성자 선언", f"\"{bp['declaration']}\" — 규약 문구와 일치: {'예' if bp['declaration_matches'] else '아니오'}"],
        ["작성자에게 준 것", bp["given_to_author"]],
        ["지시문 원문", f"`{bp.get('prompt_file', '—')}` · sha256 `{(bp.get('prompt_sha256') or '—')[:16]}…` (전송본 그대로 커밋)"],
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
    if bp.get("prompt_caveats"):
        L.append("**눈가림의 한계(지시문을 다시 읽고 적음)**")
        L.append("")
        for x in bp["prompt_caveats"]:
            L.append(f"- {x}")
        L.append("")
    L.append("### 5.2 새 수법 4종 (작성자 설명 그대로) · 평가자의 변형 판정")
    L.append("")
    base = I.R["redteam_base"]
    adj = (R.get("adjudication") or {}).get("patterns", {})
    rows = []
    for k, desc in R["patterns"].items():
        a = adj.get(k, {})
        rows.append([f"`{k}`", sn.get(k, k), desc, f(base["fraud_tx_share_by_pattern"].get(k), 2), a.get("verdict", "—"), a.get("exposed_axis") or "없음", a.get("reason", "—")])
    L += table(["키", "이름", "수법(작성자 설명)", "부정 매출 중 부정 거래 비중(기본, 중앙값)", "평가자 판정", "부록 A 에 드러난 축", "판정 근거"], rows, "lllrlll")
    L.append("")
    A = R.get("adjudication") or {}
    if A:
        L.append(f"판정: {A['decided_by']} · {A['decided_when']}. 규칙: {A['rule']}.")
        L.append("")
    inj = base["injected_tx_per_month"]
    L.append(f"한 달에 패턴 가맹점 {base['pattern_merchants_per_month']['mean']:.0f}곳, 주입 거래 평균 {inj['mean']:.1f}건(최소 {inj['min']} · 최대 {inj['max']}). "
             f"장부 규칙 점검: 평가자 쪽 위반 {base['ledger_check']['months_with_violations']}개월 · 작성자 자가 점검 실패 {base['author_selfcheck']['months_failed']}개월. "
             f"작성자가 따로 표시한 '변형'(REDTEAM_VARIANTS) {len(R['variants'])}종 · 평가자 판정 경계 사례 {len(base['headline'].get('borderline', []))}종.")
    L.append("")
    L.append("### 5.3 결과 — 모집단 A(판정 대상)와 B(가맹점 전부)")
    L.append("")
    L.append(f"{R['population'].get('note', '')}. 이번 라운드의 판정 보류 양성은 조건마다 " + " · ".join(f"{c['label']} {c['unscored']['pos']}" for c in R["conditions"]) + "곳입니다.")
    L.append("")
    rows = []
    for c in R["conditions"]:
        sc = c["population_scored"]
        la, lb = sc["auc"]["level"], c["auc"]["level"]
        s, rv = sc["operating_points"]["suspend"], sc["operating_points"]["review"]
        h = c["headline"]
        rows.append([c["label"], f"{n(sc['scored']['n'])} / {sc['scored']['pos']}", f"{f(la['roc'])} {ci(la['roc_ci'])}", f"{f(la['ap'])} {ci(la['ap_ci'])}",
                     f(sc["ap_random_baseline"]), f"{f(lb['roc'])} / {f(lb['ap'])} (n {n(c['n'])})",
                     confusion(s), confusion(rv), f"{f(rv['recall'])} {ci(rv['recall_ci_exact'])}", prec(rv), f1s(rv),
                     f"{h['patterns_reviewed_any']} / {h['n_patterns']} (경계 제외 {h['patterns_reviewed_any_excl_borderline']} / {h['n_patterns_excl_borderline']})"])
    L += table(["조건", "A: n / 양성", "A: ROC AUC (c) [95% CI]", "A: PR AUC(AP) (c) [95% CI]", "A: PR 기준선", "B: ROC / PR (c)", "A: 정지 권고 TP/FP/FN/TN",
                "A: 검토 목록 TP/FP/FN/TN", "검토 재현율 [정확]", "검토 정밀도", "검토 F1", "검토 대기열에 오른 수법"], rows, "lrrrrrrrrrrr")
    L.append("")
    L.append("**점수 분해(모집단 A, PR AUC(AP))** — 출제자를 분리하면 AI 점수의 몫도 작아진다")
    L.append("")
    rows = []
    for c in R["conditions"]:
        a = c["headline"]["auc_population_scored"]
        rows.append([c["label"], f"{f(a['rule']['ap'])} {ci(a['rule']['ap_ci'])}", f"{f(a['anomaly_pct']['ap'])} {ci(a['anomaly_pct']['ap_ci'])}", f"{f(a['level']['ap'])} {ci(a['level']['ap_ci'])}",
                     f"{f(a['rule']['roc'])} / {f(a['anomaly_pct']['roc'])} / {f(a['level']['roc'])}"])
    L += table(["조건", "(b) 규칙", "(a) AI 점수", "(c) 운영 순서", "ROC (b) / (a) / (c)"], rows, "lrrrr")
    L.append("")
    L.append("**수법별 재현율** (검토 대기열 · 정지 권고, 가맹점-월)")
    L.append("")
    pats = list(R["patterns"])
    rows = []
    for c in R["conditions"]:
        h = c["headline"]
        rows.append([c["label"]] + [f"{kn(h['per_pattern_review'][p])} · {kn(h['per_pattern_suspend'][p])}" for p in pats])
    L += table(["조건"] + [sn.get(p, p) + (" (경계)" if p in base["headline"].get("borderline", []) else "") for p in pats], rows, "l" + "r" * len(pats))
    L.append("")
    L.append("**진단(기본 조건)** — 수법마다 등급 분포, 이상 점수 상위 10% 비율, 화면에 붙은 이유, 모델 순위")
    L.append("")
    rows = []
    for p, d in base["diagnostics"].items():
        reasons = ", ".join(f"{d['reason_labels'].get(k, k)} {v}" for k, v in d["reasons_fired"].items()) or "없음"
        rows.append([sn.get(p, p), " · ".join(f"{k} {v}" for k, v in d["levels"].items()), kn(d["outlier"]), reasons,
                     f"{d['rank_median']:g} (최악 {d['rank_worst']})", f(d["household_share_here"]["median"], 2)])
    L += table(["수법", "등급 분포(시드 30)", "IF 상위 10%", "붙은 이유(횟수)", "모델 순위 중앙값", "부정 가구의 이 가맹점 결제 비중(중앙값)"], rows, "llrlrr")
    L.append("")
    L.append("**대비 — 같은 조건 · 같은 모집단 B 의 기존 3종(순환 평가, 블라인드 아님)** — 모집단 A 의 기존 3종 값은 4절의 `base`·`camo_100`·`camo_50`(같은 시드·같은 설정)")
    L.append("")
    rows = []
    for (rid, ref_id, mid) in (("redteam_base", "existing_base", "base"), ("redteam_camo_100", "existing_camo_100", "camo_100"), ("redteam_camo_50", "existing_camo_50", "camo_50")):
        c, e, mm = I.R[rid], I.REF[ref_id], I.M.get(mid)
        sc = c["population_scored"]
        rows.append([c["label"], f"{fa(e['auc']['level']['roc'])} → {fa(c['auc']['level']['roc'])}",
                     (f"{fa(mm['auc']['level']['roc'])} → {fa(sc['auc']['level']['roc'])}" if mm else "—"),
                     f"{fa(e['auc']['level']['ap'])} → {fa(c['auc']['level']['ap'])}",
                     f"{e['operating_points']['suspend']['tp']}/{e['pos']} → {c['operating_points']['suspend']['tp']}/{c['pos']}",
                     f"{e['operating_points']['review']['tp']}/{e['pos']} → {c['operating_points']['review']['tp']}/{c['pos']}",
                     f"{e['operating_points']['suspend']['fp']} → {c['operating_points']['suspend']['fp']}"])
    L += table(["조건", "B: ROC AUC (c) 기존 → 레드팀", "A: ROC AUC (c) 기존 → 레드팀", "B: PR AUC (c) 기존 → 레드팀", "정지 권고 기존 → 레드팀", "검토 대기열 기존 → 레드팀", "오권고 기존 → 레드팀"], rows, "lrrrrrr")
    L.append("")
    L.append("### 5.4 무엇을 놓쳤나 — 사후 분석(눈가림 해제 후 탐지기 담당 작성, 숫자 없음)")
    L.append("")
    for para in R["postmortem"].strip().split("\n"):
        L.append(f"> {para}" if para.strip() else ">")
    L.append("")
    L.append(f"원문: `{R['postmortem_source']}`. 라운드 2 후보는 구현·평가하지 않았습니다. 고친다면 라운드 1 결과는 그대로 두고 새 작성자(가능하면 사람 외부인)의 새 수법으로, "
             "결제 건수 힌트 없이 다시 블라인드 평가합니다.")
    L.append("")
    L.append(f"![블라인드 레드팀 라운드 1]({I.fig('redteam.png')})")
    L.append("")
    L.append(f"*블라인드 레드팀 라운드 1 — {BLIND} · {SYN}. 그림의 AUC 는 모집단 B.*")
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
    units = E["ci"]["bootstrap"].get("unit_by_dataset") or {}
    L.append(f"{E['budget_note']}. 신뢰구간: 부트스트랩 {E['ci']['bootstrap']['n']:,}회({E['ci']['bootstrap']['note']}) — 재표본 단위 "
             + " · ".join(f"{k} {v}" for k, v in units.items()) + f". {E['ci']['exact']}. Isolation Forest 는 random_state {E['if_seeds']} 의 평균.")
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
    L += table(["데이터", "방법", "라벨", "ROC AUC [95% CI]", "PR AUC(AP) [95% CI]", "PR 기준선", "경보 예산", "예산 재현율", "예산 정밀도"], rows, "lllrrrrrr")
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
        prev_t, prev_all = cc["test"]["positive_rate"], I.external["datasets"]["creditcard"]["counts"]["positive_rate"]
        L.append(f"시간순 분할의 PR AUC({f(ours_t)})가 층화 교차검증({f(ours_cv)})보다 훨씬 낮습니다. 시간이 지나 분포가 바뀌면 비지도 방법의 상위 경보가 흐려지는 것으로 보이지만 "
                 f"검증하지 않은 해석이고, 시험 구간 유병률({pct(prev_t, 2)})이 전체({pct(prev_all, 2)} — 층화 교차검증의 각 겹도 거의 같음)보다 낮은 것도 일부 기여합니다(PR AUC 는 유병률에 따라 달라짐). "
                 f"무작위 기준선 대비 배수로 보면 시간순 {ours_t / prev_t:.0f}배 · 교차검증 {ours_cv / prev_all:.0f}배라 유병률 차이만으로 설명되지는 않습니다. 운영 환경에 가까운 것은 시간순 쪽입니다.")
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
    L.append(f"**시험 월({t['months']}개월, n {n(t['n'])}, 양성 {t['positives']}, 기준선 {f(t['ap_random_baseline'], 4)})** — CI 는 월 군집 {t['months']}개라 믿기 어렵습니다")
    L.append("")
    L += table(["방법", "라벨", "ROC AUC [95% CI]", "PR AUC(AP) [95% CI]"], rows, "llrr")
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
    L += table(["양성 정의", "양성", "유병률", "ROC AUC [95% CI]", "PR AUC(AP) [95% CI]", "정지 권고 TP / FP"], rows, "lrrrrr")
    L.append("")
    dw = t.get("diagnostic_within_category")
    if dw:
        L.append(f"**{dw['note']}**: "
                 + " · ".join(f"{E['merchant_month_methods'][k]['short']} ROC {f(v['roc_auc'])} / PR {f(v['ap'])}" for k, v in dw["methods"].items())
                 + f" (업종 안 PR 기준선 {f(next(iter(dw['methods'].values()))['ap_random_baseline'])}).")
        L.append("")
    L.append("### 6.5 읽는 법 — 우리 방법 vs 지도 기준선 vs 자명 기준선(ROC 와 PR 둘 다)")
    L.append("")
    rows = []
    for x in E.get("comparison", []):
        tv = x.get("trivial")
        rows.append([f"`{x['dataset']}`", x.get("nature") or "—", f"{f(x['ours']['roc'])} / {f(x['ours']['ap'])}", f"{f(x['supervised']['roc'])} / {f(x['supervised']['ap'])}",
                     f"{f(tv['roc'])} / {f(tv['ap'])} ({tv['label']})" if tv else "— (금액 열 없음)", f(x["pr_baseline"], 4),
                     ("—" if x["beats_trivial_roc"] is None else ("예" if x["beats_trivial_roc"] else "아니오")),
                     ("—" if x["beats_trivial_pr"] is None else ("예" if x["beats_trivial_pr"] else "**아니오**")),
                     f(x["pr_ratio_vs_supervised"], 2), "아니오(비상업 라이선스)" if not x.get("license_deck_ok", True) else "예"])
    L += table(["데이터", "성격", "우리 방법 ROC / PR", "로지스틱 회귀 ROC / PR", "자명 기준선 ROC / PR", "PR 무작위 기준선", "자명 기준선을 넘나(ROC)", "자명 기준선을 넘나(PR)",
                "PR AUC 비(우리 ÷ 지도)", "발표 자료에 싣나"], rows, "llrrrrllrl")
    L.append("")
    mmx = next((x for x in E.get("comparison", []) if x["dataset"] == "sparkov_mm"), None)
    L.append("- 라벨 없이 순위를 매기는 방법은 '평소와 다름'을 위로 올릴 뿐 '부정'을 배우지 않습니다. 그래서 ROC AUC 는 데이터에 따라 높게 나와도, 희귀한 양성을 상위 경보에 모으는 PR AUC 는 라벨로 학습한 기준선보다 낮습니다. "
             "사업 초기에 라벨이 없을 때 쓰는 방법이고, 담당자 확인 결과(정지·소명)가 쌓이면 지도 모델을 더하는 것이 다음 단계입니다.")
    L.append("- 우리 입력 형태(카드·가맹점·금액·시각)와 가장 닮은 Sparkov 에서는 거래 단위·가맹점-월 모두 금액만 쓴 자명 기준선보다 PR AUC 가 낮습니다."
             + (f" 탐지기를 그대로 적용한 가맹점-월은 ROC AUC 도 {f(mmx['ours']['roc'])} < {f(mmx['trivial']['roc'])} 이고, 시험 월 정지 권고 {mmx['suspend_test']['flagged']}건 중 정답 {mmx['suspend_test']['tp']}건"
                f"(전체 월 {mmx['suspend_all_months']['flagged']}건 중 {mmx['suspend_all_months']['tp']}건)입니다." if mmx and mmx.get("trivial") else "")
             + " 그 데이터의 양성은 도난 카드가 쓰인 가맹점이라 가맹점 공모와 다르지만, 이 결과를 우리 성능의 근거로도 일반화의 근거로도 쓰지 않습니다.")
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
    h = r["headline"]
    ext_ok = [d for d in I.external["datasets"].values() if d.get("status") == "ok"]
    fams = sorted({d["folder"] for d in ext_ok})
    L += table(["방향", "무엇을 더했나", "덜어 낸 것", "남은 것"], [
        ["표준 지표(4절)", f"가맹점-월 혼동행렬 · ROC/PR AUC · 시드-월 부트스트랩과 정확 구간 · {len(I.metrics['conditions'])}조건 · 유병률 민감도", "'120/120' 하나로 끝나던 보고를 운영점·조건·패턴별로 나눔", "여전히 같은 팀이 낸 패턴 — 기본 조건은 포화"],
        ["보정(3절)", "정부 공식 집계와 나란한 비교표(정상만 기준) · 공식 건수·심야 쪽으로 옮긴 정상 소비 프로필 · 서울 상권 시간대 참고", "합성 분포가 현실과 얼마나 다른지 숫자로 보임",
         "전국 평균 몇 가지와의 비교일 뿐 — 대구 분포 아님, 집행액·미사용 비율은 프로필로 오히려 멀어짐, 심야 비율도 아직 낮음"],
        ["블라인드 레드팀(5절)", f"특징을 보지 않은 별도 AI 세션의 새 수법 {I.redteam['n_patterns']}종(1종은 평가자 판정 경계 사례)",
         f"출제자 분리: 같은 조건 검토 대기열 {e['operating_points']['review']['tp']}/{e['pos']} → {r['operating_points']['review']['tp']}/{r['pos']}, "
         f"모집단 A ROC AUC {fa(M['base']['auc']['level']['roc'])} → {f(h['auc_population_scored']['level']['roc'])}",
         "잡힌 수법은 모두 부록 A 에 드러난 축을 씀 · 작성자는 같은 계열 모델 · 지시문에 결제 건수 힌트 · 블라인드는 선언과 git 순서로만 지킴"],
        ["외부 벤치마크(6절)", f"라벨 있는 공개 사기 데이터 {len(fams)}종({len(ext_ok)}개 평가)에서 같은 방법·지도 기준선·자명 기준선", "방법(강건 z + IF)의 일반 성능을 따로 봄",
         "도메인·단위·특징이 달라 우리 문제의 성능을 말하지 않음 · Sparkov 에서는 자명 기준선에 짐"],
    ], "llll")
    L.append("")
    L.append("### 7.2 말할 수 있는 것과 말할 수 없는 것")
    L.append("")
    c10 = M["camo_10"]
    fp_each = sorted({c["operating_points"]["suspend"]["fp"] for c in I.metrics["conditions"]} | {c["operating_points"]["suspend"]["fp"] for c in I.redteam["conditions"]})
    up = max(c["operating_points"]["suspend"]["fpr_ci_exact"][1] for c in I.metrics["conditions"])
    ds = (I.metrics.get("daegu_scale") or {}).get("conditions", {}).get("base", {})
    L.append(f"- **말할 수 있는 것.** 합성 세계 안에서 심은 수법은 숨겨도 순위로는 대부분 위쪽에 남고(위장 10% 운영 순서 ROC AUC {f(c10['auc']['level']['roc'])}), 정지 권고는 보수적입니다 — "
             f"합성·레드팀 조건마다 정상 가맹점 정지 권고 {'·'.join(str(x) for x in fp_each)}건(조건별 95% 상한 최대 {f(up, 4)}; 모든 조건이 같은 정상 한 달 {I.metrics['seeds']}개를 공유해 합친 0건은 독립 증거가 아님"
             + (f" — 대구 가맹점 수에 비례로 대면 월 최대 약 {ds['monthly_false_suspend_upper']:g}곳" if ds else "") + "). "
             "모르는 수법 앞에서 탐지기는 거짓 경보를 늘리지 않고 조용해집니다.")
    L.append(f"- **말할 수 없는 것.** 실제 부정 탐지율. 모르는 수법의 절반은 검토 대기열에도 오르지 않았고(레드팀 기본 {kn(R['redteam_base']['headline']['review_recall'])}), 잡힌 것도 부록 A 에 드러난 축뿐이며, "
             f"숨기면 더 떨어집니다(위장 50% {kn(R['redteam_camo_50']['headline']['review_recall'])}). 그래서 자동 차단이 아니라 담당자가 볼 목록으로만 씁니다.")
    L.append("- **유병률.** PR AUC 와 정밀도는 '한 달 약 110곳 중 4곳'이라는 평가 설정 위의 값입니다. 실제 공모 가맹점이 더 드물면 같은 탐지기라도 검토 목록의 정밀도가 크게 떨어집니다(4.11).")
    L.append("- **포화.** 기본 조건 지표(AUC 1.000)는 변별력이 없습니다. 머리기사로 쓰지 않습니다.")
    L.append("- **여전히 합성.** 정상 행동 분포·부정 수법·위장 방식 모두 가정이고, 보정 프로필은 공식 건수·심야 쪽으로 옮겼을 뿐 공식 집계에 맞춘 것이 아닙니다.")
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
    st = source_status(I)
    if any(s["dirty"] for s in st):
        issues.append("결과 JSON 의 'git' 은 결과를 담은 커밋 직전 커밋이라 모두 '작업 트리 변경 있음'으로 남습니다(결과는 자기를 담을 커밋의 해시를 알 수 없음). 대신 소스 sha256 을 기록해 "
                      "`render_ai_report.py --check` 가 지금 파일과 대조합니다.")
    issues.append("설계서(평가_설계.md 7.1)의 파일 이름과 실제가 다릅니다: `calibrate_sim.py` → `calibrate_synthetic.py`, `external_benchmark.py` → `eval_external.py`, "
                  "`plot_ai.py` → 각 스크립트가 그림을 직접 그림, `ai_report.py` → `render_ai_report.py`, `tests/test_ai_eval.py` → 스크립트별 테스트 파일.")
    issues.append("지표 구현이 둘입니다(`eval_metrics.py` 와 `ai_metrics_common.py` — 보정·레드팀이 씀). 판정 보류 점수 규칙(조건 전체 최솟값 − 1)을 맞췄고, 같은 입력에서 두 구현의 AUC·운영점이 같은지 테스트로 확인합니다.")
    issues.append("블라인드 레드팀 작성자는 같은 계열 모델의 별도 세션이었고 지시문에 결제 건수 힌트가 있었습니다. 다음 라운드는 사람 외부인에게, 힌트 없이 맡깁니다.")
    issues.append(f"Python 3.9.23 에서는 그림·pandas 를 쓰지 않는 AI 평가 테스트(지표 · 레드팀 · 보정 · 탐지기)만 실행해 통과를 확인했고, 그림·외부 데이터 경로와 이 보고서의 결과는 {I.external['env']['python']} 에서 만들었습니다(외부 벤치마크 env 기록).")
    issues.append("BAF 는 비공식 미러에서 받아 원본과의 동일성은 확인하지 못했고, 비상업 라이선스라 발표 자료에는 싣지 않습니다.")
    for x in issues:
        L.append(f"- {x}")
    L.append("")
    return L


def section_repro(I: Inputs) -> List[str]:
    m, c, r, e = I.metrics, I.calib, I.redteam, I.external
    L = ["## 8. 재현 명령과 결과 파일", ""]
    L.append("```bash")
    L.append(f"# 표준 지표 ({SYN}) — 시드 {m['args']['seeds']} · 부트스트랩 {m['args']['bootstrap']} · 그림 9장")
    L.append(f".venv/bin/python scripts/eval_metrics.py --seeds {m['args']['seeds']} --bootstrap {m['args']['bootstrap']} --jobs 4 --out docs/ai/metrics.json --fig docs/ai/fig")
    L.append("# 보정표 + 보정 프로필 탐지 지표 (서울 상권 참고 파일을 읽으므로 -I)")
    L.append("EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/calibrate_synthetic.py --seoul-download /경로/extdata   # 서울 열린데이터광장에서 받기(한 번)")
    L.append(f"EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/calibrate_synthetic.py --seeds {c['args']['seeds']}")
    L.append(f"# 블라인드 레드팀 라운드 1 ({BLIND}) — 패턴 자가 점검 → 평가 → 사후 분석 붙이기")
    L.append(".venv/bin/python scripts/redteam_sim.py --selfcheck --seeds 3")
    L.append(f".venv/bin/python scripts/eval_redteam.py --seeds {r['seeds']}")
    L.append(".venv/bin/python scripts/eval_redteam.py --attach-postmortem")
    L.append(f"# 외부 벤치마크 ({OTHER}) — 데이터는 저장소 밖, 격리 모드(-I)")
    L.append("EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py --download                      # 인증 없이 받기")
    L.append("EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py --verify-download /경로/verify    # 다시 받아 sha256 대조 → docs/ai/external_acquisition.json")
    L.append(f"EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py --seeds {e['args']['seeds']} --bootstrap {e['args']['bootstrap']}")
    L.append("# 이 보고서 + README·ARCHITECTURE·심사기준_점검 의 AI 수치 구역(<!-- ai-… --> 표시 안)")
    L.append(".venv/bin/python scripts/render_ai_report.py            # --check 는 JSON·소스 해시와 어긋나면 1 로 끝남")
    L.append("# 실데이터 — 같은 정의의 가맹점-월 지표(라벨이 없으면 검토 부담만)")
    L.append(".venv/bin/python scripts/eval_real_metrics.py --real 반출본.csv --map mapping.json [--labels 확인결과.csv]")
    L.append("```")
    L.append("")
    sec = m.get("seconds", {})
    L.append(f"기록된 실행 시간: 보정 {c['seconds']:.0f}초 · 레드팀 {r['seconds']:.0f}초 · 외부 벤치마크 {e['seconds_total']:.0f}초"
             + (f" · 표준 지표 {sec['total']:.1f}초(행 캐시 사용)" if sec.get("rows_from_cache") else (f" · 표준 지표 {sec.get('total', 0):.0f}초" if sec else "")) + ". 기계에 따라 다릅니다. 테스트는 `--seeds 2` 수준으로 돌립니다.")
    L.append("")
    L.append("**결과 파일과 만든 코드**")
    L.append("")
    L += provenance(I)
    L.append("")
    return L


def data_map(I: Inputs) -> List[str]:
    """첫 화면 — 어떤 데이터를 어디에 썼고, 그것으로 무엇을 말할 수 있고 없는지."""
    ext_ok = [k for k, d in I.external["datasets"].items() if d.get("status") == "ok"]
    families = sorted({I.external["datasets"][k]["folder"] for k in ext_ok})
    natures = {k: I.external["datasets"][k].get("nature") for k in ext_ok}
    real = [k for k, v in natures.items() if v and v.startswith("실거래")]
    synth = sorted({k.split("_")[0] for k, v in natures.items() if v and not v.startswith("실거래")})
    rp = I.calib.get("reference_public", {})
    seoul_ok = rp.get("status") == "ok"
    summ = I.calib.get("summary", {}).get("counts", {})
    rows = [
        ["공공데이터 — 대구 급식카드 가맹점 " + n(I.snapshot_source["count"]) + "곳" + (" · 서울 상권 시간대 매출(참고)" if seoul_ok else ""),
         "합성 가맹점 구성(편의점 비중) · 시간대 분포 비교(3절)",
         "합성 가맹점·시간대 분포가 공개 데이터와 어디서 다른지",
         "급식카드 결제 행동(가맹점 목록일 뿐이고, 서울 자료는 다른 도시의 일반 소비자 매출)"],
        ["정부 공식 집계 — 국무조정실·복지부 2026-06 전국 급식카드 조사(D-F05~D-F08)",
         "보정표 · 공식 건수·심야 쪽으로 옮긴 보정 프로필(3절)",
         f"합성 분포가 공식 집계와 얼마나 다른지 — 옮겨 간 것 {summ.get('공식 쪽으로 옮겨감', 0)} · 멀어진 것 {summ.get('공식 값에서 멀어짐', 0)} · 출처 없음 {summ.get('출처 없음', 0)}",
         "대구 분포, 부정 수법의 실제 빈도(허위 결제 55명은 적발분)"],
        [f"외부 공개 사기 데이터 {len(families)}종({len(ext_ok)}개 평가) — "
         f"{', '.join(real)} 실거래 · {', '.join(synth)} 생성기 합성",
         "같은 방법(강건 z + Isolation Forest)을 지도·자명 기준선과 비교(6절)",
         "라벨 없는 방법의 일반적 한계 — 지도학습보다 PR AUC 가 낮고, 우리 입력과 가장 닮은 Sparkov 에서는 금액만 본 기준선보다도 낮음",
         f"우리 성능 — {OTHER}라 단위·특징·유병률이 다름"],
        [f"합성 한 달 × {I.metrics['seeds']} (기존 3종 · 블라인드 레드팀 4종)",
         "혼동행렬 · ROC/PR AUC · 시드-월 95% CI(4·5절)",
         "심은 수법을 숨겨도 순위로 남는지, 모르는 수법에 얼마나 약한지",
         "실제 부정 탐지율 — 정상 행동·부정 수법 모두 가정"],
    ]
    L = ["## 데이터 지도 — 무엇을 어디에 썼나", ""]
    L += table(["데이터", "쓴 곳", "말할 수 있는 것", "말할 수 없는 것"], rows, "llll")
    L.append("")
    return L


def metrics_extra(I: Inputs) -> List[str]:
    """4.10 AI 점수 vs 운영 순서(대안 정렬 진단) · 4.11 유병률 민감도 · 4.12 대구 규모 환산."""
    M = I.M
    L = ["### 4.10 AI 점수 (a) · 규칙 (b) · 운영 순서 (c) — 왜 (c) 가 (a) 보다 낮은 조건이 있나", ""]
    rows = []
    for c in I.metrics["conditions"]:
        d = (c.get("diagnostic_auc") or {}).get("suspend_then_ai")
        if not d:
            continue
        a, b, lv = c["auc"]["anomaly_pct"], c["auc"]["rule"], c["auc"]["level"]
        rows.append([f"`{c['id']}`", f"{fa(a['ap'])} {fci(a['ap_ci'])}", f"{fa(b['ap'])} {fci(b['ap_ci'])}", f"{fa(lv['ap'])} {fci(lv['ap_ci'])}",
                     f"{fa(d['ap'])} {fci(d.get('ap_ci'))}", f"{fa(lv['roc'])} / {fa(d['roc'])}"])
    L += table(["id", "(a) AI 점수 PR AUC [CI]", "(b) 규칙 PR AUC [CI]", "(c) 운영 순서 PR AUC [CI]", "진단: 정지 권고 먼저 + AI 순위 PR AUC [CI]", "ROC (c) / 진단"], rows, "lrrrrr")
    L.append("")
    L.append("- 운영 순서 (c)는 이유가 하나라도 붙은 가게(확인 필요)를 이유 없는 가게보다 무조건 위에 둡니다. 24시 편의점 같은 정상 주의 사례와 이유가 붙은 정상 가게가 이유 없는 부정 가게보다 "
             "먼저 올라오므로, 숨김이 강한 조건에서 (c)의 PR AUC 가 AI 점수 (a)보다 낮아집니다.")
    L.append("- 진단 정렬(정지 권고는 그대로 맨 앞, 나머지는 AI 순위)은 **결과를 본 뒤 추가한 사후 진단**이고 운영 규칙이 아닙니다. 정지 권고는 설명할 이유가 있어야 해서 그대로 두고, "
             "검토 목록 안 정렬을 AI 순위로 바꾸는 안은 다음 라운드에서 새 레드팀 수법으로 따로 잽니다. 규칙 점수 (b)가 낮은 것의 상당 부분은 이유 없는 가맹점이 모두 0 점으로 동률인 구조 탓이라 "
             "'규칙의 몫'으로 읽기 어렵습니다.")
    L.append("")
    L.append("### 4.11 유병률 가정 민감도 — PR AUC·정밀도는 '한 달 약 110곳 중 4곳' 위의 값")
    L.append("")
    L.append(f"{I.metrics.get('prevalence_sensitivity_note', '')}.")
    L.append("")
    rows = []
    for c in I.metrics["conditions"]:
        ps = c.get("prevalence_sensitivity")
        if not ps:
            continue
        sub = ps["subsample"]
        row = [f"`{c['id']}`", f"{f(ps['base_prevalence'])} → {f(c['auc']['level']['ap'])}"]
        for k in ("k2", "k1"):
            x = sub.get(k)
            row.append(f"{f(x['prevalence'])} → {f(x['level:ap']['mean'])} [{f(x['level:ap']['range'][0])}, {f(x['level:ap']['range'][1])}]" if x else "—")
        x1 = sub.get("k1")
        row.append(f"{f(x1['anomaly_pct:ap']['mean'])}" if x1 else "—")
        row.append(f"{f(x1['review:precision']['mean'])}" if x1 else "—")
        rows.append(row)
    L += table(["id", "지금 유병률 → (c) PR AUC", "한 달 2곳 → (c) PR AUC 평균 [추첨 범위]", "한 달 1곳 → (c) PR AUC 평균 [추첨 범위]", "한 달 1곳 (a) AI 점수 PR AUC", "한 달 1곳 검토 목록 정밀도"],
               rows, "lrrrrr")
    L.append("")
    rows = []
    for c in I.metrics["conditions"]:
        ps = c.get("prevalence_sensitivity")
        if not ps:
            continue
        an = ps["analytic"]
        keys = [k for k in an["review"] if k.startswith("precision_at_")]
        row = [f"`{c['id']}`"]
        for k in keys:
            rv, sv = an["review"][k], an["suspend"][k]
            row.append(f"검토 {f(rv['point'])} (하한 {f(rv['lower_with_fpr_upper'])}) · 정지 {f(sv['point'])} (하한 {f(sv['lower_with_fpr_upper'])})")
        rows.append(row)
        hdr_keys = keys
    if rows:
        L.append("**해석적 환산** — 재현율·FPR 이 그대로라고 볼 때 유병률 π 에서의 정밀도 = Rπ / (Rπ + FPR(1−π)). 하한은 FPR 의 95% 정확 구간 상한을 넣은 값(정지 권고는 FPR 이 0 이라 점추정이 늘 1).")
        L.append("")
        L += table(["id", "π = 지금 유병률(조건별, 4.1)"] + [f"π = {float(k.split('_')[-1]):.1%}" for k in hdr_keys[1:]], rows, "l" + "r" * len(hdr_keys))
        L.append("")
    L.append("- 정밀도·PR AUC 를 말할 때는 이 유병률 가정을 함께 말합니다. 유병률과 무관한 운영 지표는 정상 가게 검토 부담(4.4 의 '정상 가맹점 월평균')과 FPR 입니다.")
    L.append("")
    ds = I.metrics.get("daegu_scale") or {}
    if ds.get("conditions"):
        L.append(f"### 4.12 대구 규모 감각 — {ds['label']} {n(ds['merchants'])}곳에 비례로 대 보기")
        L.append("")
        L.append(f"{ds['note']}.")
        L.append("")
        rows = []
        for cid, v in ds["conditions"].items():
            rows.append([f"`{cid}`", f"{f(v['suspend_fpr'], 4)} (상한 {f(v['suspend_fpr_upper_exact'], 4)})", f"{v['monthly_false_suspend_point']:g} (상한 {v['monthly_false_suspend_upper']:g})",
                         f(v["review_fpr"], 4), f"{v['monthly_normal_review_point']:g} [{v['monthly_normal_review_ci_exact'][0]:g}, {v['monthly_normal_review_ci_exact'][1]:g}]"])
        L += table(["조건", "정지 권고 FPR (95% 상한)", "대구 월 정상 가게 정지 권고 (상한)", "검토 목록 FPR", "대구 월 정상 가게 검토 [95%]"], rows, "lrrrr")
        L.append("")
        L.append("- 오권고 0 건이어도 95% 상한으로는 대구 전체에서 월 몇 곳까지 가능하다는 뜻입니다 — 그래서 정지는 담당자가 확인한 뒤에만 합니다. 검토 목록의 정상 가게는 24시 편의점 같은 주의 사례를 포함합니다.")
        L.append("")
    return L


def prec_exact(op: dict) -> str:
    """정밀도와 분모·정확 하한 — 포화된 1.000 을 숫자 하나로 두지 않는다."""
    k = op["tp"] + op["fp"]
    if k == 0:
        return "— (경보 없음)"
    lo = (op.get("precision_ci_exact") or [None, None])[0]
    return f"{f(op['precision'])} ({op['tp']}/{k}" + (f", 하한 {f(lo)})" if lo is not None else ")")


def source_status(I: "Inputs") -> List[dict]:
    """각 결과 JSON 이 기록한 소스 sha256 이 지금 파일과 같은가 — 결과를 담은 커밋의 해시는 결과보다 늦게 생기므로 내용 해시로 대조한다."""
    import hashlib
    out = []
    for name, d in (("metrics.json", I.metrics), ("calibration.json", I.calib), ("redteam.json", I.redteam), ("external.json", I.external)):
        src = d.get("source") or {}
        files = src.get("sha256") or {}
        mism = []
        for rel, h in files.items():
            p = ROOT / rel
            cur = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            if cur != h:
                mism.append(rel)
        out.append({"file": name, "git": src.get("git"), "dirty": src.get("git_dirty"), "files": sorted(files), "mismatch": mism,
                    "recorded": bool(files)})
    return out



def render(in_dir: Path = DEFAULT_IN) -> str:
    I = Inputs(in_dir)
    rules = generation_rules()
    L: List[str] = []
    L.append("# AI 부정사용 탐지 — 평가 보고서")
    L.append("")
    L.append("표준 지표(혼동행렬 · ROC AUC · PR AUC · 95% 신뢰구간) · 공식 집계 보정 · 블라인드 레드팀 · 외부 벤치마크. 심사 배점 A1(적절한 데이터와 AI 기술을 효과적으로 활용했는가)에 답하는 근거 문서입니다.")
    L.append("")
    L.append("> 이 문서는 `scripts/render_ai_report.py` 가 `docs/ai/*.json` 을 읽어 **생성**합니다. 표와 본문의 숫자는 모두 JSON 에서 왔고 손으로 적은 결과 수치는 없습니다. "
             "고칠 때는 JSON 을 만든 스크립트를 다시 돌린 뒤 이 생성기를 다시 실행합니다. 설계는 [평가_설계.md](평가_설계.md), 결과 파일과 만든 코드의 해시는 8절.")
    L.append("")
    L.append(f"**표기 약속.** 합성 데이터 수치에는 '{SYN}', 레드팀에는 '{BLIND}', 외부 벤치마크에는 '{OTHER}'를 붙입니다. 어느 것도 실제 부정사용 탐지 성능이 아닙니다.")
    L.append("")
    L += data_map(I)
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
    for cid, label in (("base", "합성 · 기본(포화)"), ("camo_50", "합성 · 위장 50%"), ("camo_10", "합성 · 위장 10%")):
        c = M[cid]
        lv, s, rv = c["auc"]["level"], c["operating_points"]["suspend"], c["operating_points"]["review"]
        rows.append([label, f"{fa(lv['roc'])} {fci(lv['roc_ci'])}", f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(c["prevalence"]), confusion(s), confusion(rv)])
    for cid in ("redteam_base", "redteam_camo_100"):
        c = R[cid]
        sc = c["population_scored"]
        lv, s, rv = sc["auc"]["level"], sc["operating_points"]["suspend"], sc["operating_points"]["review"]
        rows.append([f"블라인드 레드팀 · {c['label']}", f"{fa(lv['roc'])} {fci(lv['roc_ci'])}", f"{fa(lv['ap'])} {fci(lv['ap_ci'])}", f(sc["ap_random_baseline"]), confusion(s), confusion(rv)])
    h = RT["headline"]["redteam_base"]
    sn = RT["pattern_short_names"]
    caught = [sn.get(p, p) for p, v in h["per_pattern_review"].items() if v[0] > 0]
    missed = [f"{sn.get(p, p)} {kn(v)}" for p, v in h["per_pattern_review"].items() if v[0] == 0]
    po, pc = M["profile_official"]["operating_points"]["suspend"], M["profile_official_camo_50"]
    cc = I.external["datasets"]["creditcard"]["result"]["methods"]
    comp = {x["dataset"]: x for x in I.external.get("comparison", [])}
    L = ["### 표준 지표 · 보정 · 블라인드 레드팀 · 외부 벤치마크 ([docs/ai/AI_평가.md](docs/ai/AI_평가.md))", ""]
    L.append(f"위의 \"{M['base']['operating_points']['suspend']['tp']}/{M['base']['scored']['pos']} 정지 권고 · 오탐 {M['base']['operating_points']['suspend']['fp']}/{n(M['base']['scored']['neg'])}\"은 "
             "포화된 기본 조건에서 정지 권고 운영점 하나의 집계입니다. 같은 결과를 가맹점-월 단위 표준 지표(혼동행렬 · ROC AUC · PR AUC(AP) · 시드-월 부트스트랩 95% CI)로 다시 쟀고, "
             "순환 평가를 덜기 위해 출제자를 분리한 블라인드 레드팀과 라벨 있는 외부 데이터를 더했습니다. 아래 숫자는 `docs/ai/*.json` 에서 `scripts/render_ai_report.py` 가 넣습니다.")
    L.append("")
    L += table(["평가 (가맹점-월, 시드 30, 모집단 A)", "ROC AUC (운영 순서) [95% CI]", "PR AUC(AP) (운영 순서) [95% CI]", "PR 무작위 기준선", "정지 권고 TP / FP / FN / TN", "검토 목록 TP / FP / FN / TN"], rows, "lrrrrr")
    L.append("")
    L.append("- 합성 행은 **합성 데이터 기준**(순환 평가)이고, 기본 조건은 포화(AUC 1.000)라 변별력이 없습니다. 운영 순서 = 등급 + 같은 등급 안의 Isolation Forest 순위(화면 목록 순서). "
             "PR AUC 는 유병률(한 달 약 110곳 중 4곳) 가정 위의 값입니다.")
    L.append(f"- 블라인드 레드팀(**패턴 설계자가 특징을 보지 않음** — 별도 AI 세션 작성): 새 수법 {h['n_patterns']}종 중 {len(caught)}종({', '.join(caught)})만 검토 대기열에 올랐고 "
             f"(경계 사례를 빼면 {h['n_patterns_excl_borderline']}종 중 {h['patterns_reviewed_any_excl_borderline']}종) {', '.join(missed)} — 잡힌 것은 부록 A 에 드러난 축(심야·한도 금액)뿐이고, "
             f"특징이 수급자 단위의 기계적 반복과 평소 동네를 보지 않습니다(사후 분석). 정상 가맹점 정지 권고는 {h['false_suspend']}건으로 늘지 않았습니다.")
    L.append(f"- 보정: 공식 건수·심야 비율 쪽으로 옮긴 정상 소비 프로필에서도 정지 권고 {po['tp']}/{po['tp'] + po['fn']} · 오권고 {po['fp']}, "
             f"위장 50% PR AUC {fa(pc['auc']['level']['ap'])}. 아동당 집행액·미사용 비율은 1회 한도 구조상 맞출 수 없어 이 프로필에서 오히려 공식 값에서 멀어졌습니다.")
    sp = comp.get("sparkov", {})
    L.append(f"- 외부 벤치마크(**다른 도메인 — 거래 단위 카드 사기·송금·계좌 개설 사기**, 방법 참고): creditcard 시간순 분할에서 같은 방법(라벨 없음) ROC AUC {f(cc['robust_z_iforest']['roc_auc'])} · "
             f"PR AUC {f(cc['robust_z_iforest']['ap'])}, 지도 기준선(로지스틱 회귀) {f(cc['logreg']['roc_auc'])} · {f(cc['logreg']['ap'])}."
             + (f" 우리 입력과 가장 닮은 Sparkov 에서는 금액만 쓴 자명 기준선보다도 PR AUC 가 낮습니다({f(sp['ours']['ap'])} < {f(sp['trivial']['ap'])})." if sp.get("trivial") else "")
             + " 라벨이 생기면 지도 모델을 더하는 것이 다음 단계입니다.")
    return "\n".join(L)


def readme_inline(I: Inputs) -> str:
    c10 = I.M["camo_10"]["auc"]["level"]
    h = I.redteam["headline"]["redteam_base"]
    cc = I.external["datasets"]["creditcard"]["result"]["methods"]["robust_z_iforest"]
    return (f"표준 지표(합성 데이터 기준, 가맹점-월): 위장 10%에서 운영 순서 ROC AUC {f(c10['roc'])} · PR AUC {f(c10['ap'])}, 정상 가맹점 정지 권고는 {fp_phrase(I.fp_each())} · "
            f"블라인드 레드팀(패턴 설계자가 특징을 보지 않음 — 별도 AI 세션) 새 수법 {h['n_patterns']}종 중 {h['patterns_reviewed_any']}종 검토 대기열(경계 사례 제외 시 {h['n_patterns_excl_borderline']}종 중 "
            f"{h['patterns_reviewed_any_excl_borderline']}종) · 외부 벤치마크(다른 도메인) creditcard ROC AUC {f(cc['roc_auc'])} · PR AUC {f(cc['ap'])} — [docs/ai/AI_평가.md](docs/ai/AI_평가.md)")


def a1_block(I: Inputs) -> str:
    c10 = I.M["camo_10"]
    h = I.redteam["headline"]["redteam_base"]
    ra = h["auc_population_scored"]
    ext = [d for d in I.external["datasets"].values() if d.get("status") == "ok"]
    srcs = sorted({d["folder"] for d in ext})
    comp = I.external.get("comparison", [])
    lower = sum(1 for x in comp if x["supervised"]["ap"] is not None and x["ours"]["ap"] < x["supervised"]["ap"])
    triv = [x["dataset"] for x in comp if x.get("beats_trivial_pr") is False]
    b = I.M["base"]["operating_points"]["suspend"]
    gen_n = len({d["folder"] for d in ext if not (d.get("nature") or "").startswith("실거래")})
    triv_names = "·".join(sorted({I.external["datasets"][k]["name"].split()[0] for k in triv if k in I.external["datasets"]})) or "—"
    deck = deck_datasets(I)
    return (f"팀장 피드백(외부·공개 데이터로 근거를 늘리고 혼동행렬·ROC AUC 같은 수치를 달라)과 A1(적절한 데이터와 AI 기술의 효과적 활용)에 맞춰 "
            f"본편 8번과 보조 B13~B16 을 고치고 B23(표준 지표)·B24(공식 집계 보정표 · 외부 공개 사기 데이터)·B25(블라인드 레드팀)를 더했고, 질의응답에 Q25~Q30(외부 데이터 · 합성 대 현실 · 운영 순서 · 블라인드의 한계 · 놓친 수법 · 유병률)을 신설했습니다. "
            f"포화된 '{b['tp']}/{b['tp'] + b['fn']} · 오권고 {b['fp']}/{n(b['fp'] + b['tn'])}' 집계는 하한 확인으로만 두고 같은 결과를 가맹점-월 혼동행렬 · ROC AUC · PR AUC(AP) · 시드-월 부트스트랩 95% CI 로 다시 쟀습니다"
            f"(합성 데이터 기준) — 숨기고 10분의 1에서 운영 순서 ROC AUC {f(c10['auc']['level']['roc'], 2)} · PR AUC {f(c10['auc']['level']['ap'], 2)}(무작위 {f(c10['prevalence'], 2)}). "
            f"점수를 나누면 같은 조건에서 규칙만 {f(c10['auc']['rule']['ap'], 2)} · AI 점수만 {f(c10['auc']['anomaly_pct']['ap'], 2)} · 운영 순서 {f(c10['auc']['level']['ap'], 2)} 이고(순환 평가), "
            f"출제자를 분리한 블라인드 레드팀에서는 규칙 {f(ra['rule']['ap'], 2)} · AI 점수 {f(ra['anomaly_pct']['ap'], 2)} · 운영 순서 {f(ra['level']['ap'], 2)} 로 차이가 훨씬 작습니다 — "
            f"AI 의 몫은 순환 평가 숫자보다 작게 읽어야 합니다. 블라인드 레드팀(패턴 설계자가 특징을 보지 않음 — 같은 계열 모델의 별도 AI 세션이 작성)은 새 수법 {h['n_patterns']}종 중 "
            f"{h['patterns_reviewed_any']}종만 검토 목록에 올렸고(경계 사례를 빼면 {h['n_patterns_excl_borderline']}종 중 {h['patterns_reviewed_any_excl_borderline']}종, 잡힌 것은 모두 부록 A 에 드러난 축), "
            f"정상 가게 정지 권고는 {fp_phrase(I.fp_each())}입니다(같은 정상 한 달을 공유해 합친 {sum(I.fp_each())}건은 독립 증거가 아님). "
            f"여기에 정부 공식 집계(D-F06~D-F08)와의 보정표(정상 결제만 기준 — 건수·심야 쪽으로는 옮겼고 집행액·미사용은 멀어짐), 라벨 있는 공개 사기 데이터 {len(srcs)}종({len(ext)}개 평가 — 다른 도메인, {gen_n}종은 생성기 합성)에서 "
            f"같은 방법과 지도·자명 기준선의 비교(PR AUC 는 {len(comp)}개 중 {lower}개에서 지도학습보다 낮고, {len(triv)}개({triv_names})에서는 금액만 쓴 기준선보다도 낮음)를 더했습니다"
            f"(덱·대본·청중용 한 장은 비상업 라이선스인 BAF 를 결과와 개수 집계에서 모두 빼 {families(deck.values())}종 {len(deck)}개 평가). "
            f"근거 문서는 `docs/ai/AI_평가.md`. 7.5의 A1 추정 점수는 올리지 않습니다 — 지표와 근거는 늘었지만 여전히 합성 데이터이고 실데이터 검증은 아직이라, 점수는 심사가 다시 매길 몫입니다.")


def handout_block(I: Inputs) -> str:
    """청중용 한 장(docs/presentation/handout/기술요약_1장.html)의 AI 수치 칸 — 포화된 기본 조건 대신 숨긴 조건·블라인드 레드팀·외부 데이터."""
    c10 = I.M["camo_10"]
    lv, s10 = c10["auc"]["level"], c10["operating_points"]["suspend"]
    h = I.redteam["headline"]["redteam_base"]
    up = max(c["operating_points"]["suspend"]["fpr_ci_exact"][1] for c in I.metrics["conditions"])
    deck = deck_datasets(I)  # 청중용 한 장도 발표 자료 — 비상업 라이선스(BAF)는 개수 집계에서도 뺀다
    comp = [x for x in I.external.get("comparison", []) if x["dataset"] in deck]
    lower = sum(1 for x in comp if x["supervised"]["ap"] is not None and x["ours"]["ap"] < x["supervised"]["ap"])
    fams = families(deck.values())
    b = I.M["base"]["operating_points"]["suspend"]
    kpis = [
        (f"PR AUC {f(lv['ap'], 2)}", f"숨기고 부정 1/10일 때(무작위 {f(c10['prevalence'], 2)})"),
        (f"{s10['tp']}/{s10['tp'] + s10['fn']}", f"같은 조건의 정지 권고 · 정상 가게 오권고 {s10['fp']}"),
        (f"{h['patterns_reviewed_any']}/{h['n_patterns']}", "별도 AI가 따로 만든 새 수법 중 검토 목록에 오른 수"),
        (f"{lower}/{len(comp)}", f"외부 사기 데이터 {fams}종에서 지도학습보다 PR AUC 낮음"),
    ]
    L = ['      <div class="kpis">']
    for big, small in kpis:
        L.append(f'        <div class="kpi"><b>{big}</b><span>{small}</span></div>')
    L.append("      </div>")
    L.append(f'      <p class="syn">합성 데이터 기준 · 순환 평가라 실제 성능 아님(기본 {b["tp"]}/{b["tp"] + b["fn"]}·오권고 {b["fp"]}은 포화). 외부 데이터는 다른 도메인. 근거 docs/ai/AI_평가.md</p>')
    return "\n".join(L)


DOC_BLOCKS = [
    (ROOT / "ARCHITECTURE.md", "ai-eval", arch_block, "block"),
    (ROOT / "README.md", "ai-readme", readme_inline, "inline"),
    (ROOT / "docs" / "presentation" / "심사기준_점검.md", "ai-a1", a1_block, "block"),
    (ROOT / "docs" / "presentation" / "handout" / "기술요약_1장.html", "ai-handout", handout_block, "block"),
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
    p.add_argument("--check", action="store_true", help="쓰지 않고, 저장된 파일이 지금 JSON 으로 만든 내용과 다르거나 소스 해시가 지금 파일과 다르면 1 로 끝냄")
    p.add_argument("--no-docs", action="store_true", help="README·ARCHITECTURE 생성 구역은 건드리지 않음")
    a = p.parse_args(argv)
    text = render(Path(a.in_dir))
    out = Path(a.out)
    if a.check:
        cur = out.read_text(encoding="utf-8") if out.exists() else ""
        stale = [] if a.no_docs else sync_docs(Path(a.in_dir), check=True)
        bad_src = [f"{s['file']}: {', '.join(s['mismatch'])}" for s in source_status(Inputs(Path(a.in_dir))) if s["mismatch"]]
        if cur != text or stale or bad_src:
            msg = ", ".join(str(x) for x in ([out] if cur != text else []) + stale)
            if bad_src:
                msg += (" · " if msg else "") + "결과를 만든 소스가 지금 파일과 다름 — " + "; ".join(bad_src)
            print(f"JSON 과 어긋남: {msg} — 스크립트를 다시 돌리고 .venv/bin/python scripts/render_ai_report.py 로 다시 만드세요")
            sys.exit(1)
        print(f"{out} 최신 · 소스 해시 일치")
        return
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({len(text.splitlines())}줄)")
    if not a.no_docs:
        for x in sync_docs(Path(a.in_dir), check=False):
            print(f"updated {x.relative_to(ROOT)} (생성 구역)")


if __name__ == "__main__":
    main()

"""외부 라벨 벤치마크 — docs/ai/평가_설계.md 6절.

다른 도메인(거래 단위 카드 사기 · 모바일 송금 사기 · 계좌 개설 사기)의 **라벨 있는 공개 데이터**에서 우리 탐지기와 같은 방법
(특징 → 강건 z(중앙값·MAD) → Isolation Forest 순위)이 희귀한 양성을 얼마나 위로 올리는지 잰다. 지도 기준선(로지스틱 회귀)과
자명 기준선(금액만)을 같은 시험 집합에 함께 낸다. **방법의 일반 성능 참고이며 대구 증명지갑 부정탐지의 성능이 아니다.**

데이터셋(각자 --data-dir 아래 자기 폴더, 저장소에 넣지 않는다)
  creditcard        ULB/OpenML #1597 — 거래 단위, PCA 특징. 1차 분할 시간순 70/30, 2차 층화 5겹
  sparkov           Sparkov(kartik2112) — 거래 단위, 카드·가맹점·업종·금액·시각 → 우리 입력 형태로 특징을 만든다. 공식 train/test(시간순)
  sparkov_mm        같은 데이터를 가맹점×월로 묶어 app/fraud.py detect 를 코드 수정 없이 그대로 적용(가맹점-월 단위)
  paysim            PaySim — 모바일 송금, 시간(step)순 70/30
  baf               Bank Account Fraud(NeurIPS 2022) Base — 신청 단위, 월 0–5 학습 / 6–7 시험(원 논문 분할). CC BY-NC-SA: 평가만

데이터 파일을 읽으므로 격리 모드(-I)로, 데이터 폴더가 아닌 곳에서 실행한다:

  EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py --download          # 없는 파일만 받기
  EXTDATA_DIR=/경로/extdata .venv/bin/python -I scripts/eval_external.py \\
      [--datasets creditcard,sparkov,sparkov_mm,paysim,baf] [--seeds 5] [--bootstrap 1000] [--max-rows N] \\
      [--out docs/ai/external.json] [--fig-dir docs/ai/fig]
  .venv/bin/python scripts/eval_external.py --plot-only [--out docs/ai/external.json]        # JSON 에서 그림만 다시

누수 방지: 강건 z 의 중앙값·MAD, Isolation Forest, 로지스틱 회귀 모두 학습 구간에서만 적합하고 시험 구간에서 점수를 낸다.
카드·계좌 이력 특징은 그 거래 **이전** 기록만 쓴다(라벨 미사용). 경보 예산(상위 0.1·0.5·1·10%)은 시험 집합 안의 순위로 자른다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import subprocess
import sys
import time
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app import fraud  # noqa: E402

NOTE = "다른 도메인(거래 단위 카드 사기·모바일 송금 사기·계좌 개설 사기, 가맹점-월 집계 1종 포함) — 방법의 일반 성능 참고이며 대구 증명지갑 부정탐지의 성능이 아님"
NOTES = [
    "도메인(거래·송금·계좌 개설 사기 vs 가맹점-월 단위 급식카드 오용), 특징, 유병률이 모두 다르다. 공유되는 것은 '강건 z 정규화 + Isolation Forest 로 순위 매기기'라는 단계뿐이다.",
    "sparkov·paysim·baf 는 생성기로 만든 합성 데이터다(creditcard 만 실제 거래를 PCA 로 익명화한 것).",
    "sparkov_mm 의 양성은 '그 달 그 가맹점에서 도난 카드 결제가 k건 이상'이지 가맹점 공모(카드깡)가 아니다 — 탐지기가 노리는 부정과 다르다.",
    "논문 보고값과 비교하지 않는다(출처 없는 숫자를 들이지 않기 위해). 모든 수치는 이 스크립트가 낸 것이다.",
    "자명 기준선(금액만)을 ROC 와 PR AUC 둘 다로 본다(comparison). Sparkov 거래·가맹점-월 두 평가에서는 우리 방법이 금액만 쓴 기준선보다 PR AUC 가 낮다 — "
    "가맹점-월에서는 ROC AUC 도 낮다. 우리 입력 형태와 가장 닮은 데이터에서 자명 기준선에 진다는 뜻이며, 이 결과를 우리 성능·일반화의 근거로 쓰지 않는다.",
    "creditcard 의 V1~V28 은 데이터 제공자가 시험 구간까지 포함한 전체 데이터에 PCA 를 적합한 값이라, 시간순 분할로도 피할 수 없는 약한 누수가 있다.",
    "신뢰구간의 재표본 단위: Sparkov 거래는 카드 단위 군집(같은 카드의 거래는 독립이 아님), creditcard·PaySim·BAF 는 행 단위(카드·계좌 식별자가 없거나 "
    "거의 한 번씩만 나옴 — 독립이 아니면 구간이 좁게 나올 수 있음), sparkov_mm 은 시험 월 6개를 군집으로 — 군집이 6개뿐이라 백분위 구간을 믿기 어렵다.",
    "BAF 는 CC BY-NC-SA 4.0(비상업)이다 — 평가 보고서의 인용에만 쓰고, 사업화를 다루는 발표 자료와 제품 학습 데이터에는 쓰지 않는다.",
]
NATURE = {"creditcard": "실거래(PCA 익명화)", "sparkov": "생성기 합성(Sparkov)", "sparkov_mm": "생성기 합성(Sparkov) · 가맹점-월 집계",
          "paysim": "생성기 합성(PaySim)", "baf": "생성 모형 합성(프라이버시 보존)"}
BOOT_UNIT = {"creditcard": "행(거래) — 카드 식별자 없음", "sparkov": "카드(cc_num) 군집", "sparkov_mm": "월 군집(시험 6개월 — 군집이 적어 구간을 믿기 어려움)",
             "paysim": "행(거래) — 출금 계좌가 거의 한 번씩만 나옴", "baf": "행(신청)"}
BUDGETS = [0.001, 0.005, 0.01, 0.1]
IF_PARAMS = {"n_estimators": 300, "contamination": "auto"}  # app/fraud.py detect 와 같은 설정
Z_CLIP = 20.0
RULE_Z = 4.0  # detect 의 이유 문턱(z ≥ 4)과 같은 값
MM_LABEL_K = 3  # 가맹점-월 1차 라벨: 도난 카드 결제 3건 이상 (유병률이 우리 문제 약 3.6% 에 가장 가까운 정의 — 결과를 보기 전에 정함)
MM_SENS_K = (1, 2, 5)
MM_BUDGET = 0.1  # 우리 운영 컷(달 안 상위 10%)

METHODS = {
    "robust_z_iforest": {"label": "강건 z + Isolation Forest (우리 방법)", "short": "강건 z + IF (우리 방법)", "labels_used": False,
                         "desc": "학습 구간 중앙값·1.4826·MAD(최소 척도: 비율 0.02, 건수 1.0)로 z, ±20 절단 → IsolationForest(n_estimators=300, contamination='auto') 를 학습 구간에 적합, 점수 = −score_samples. 업종/유형 열이 있으면 그 안에서 z (detect 의 '업종 안 z' 와 같음)"},
    "robust_z_rule": {"label": "강건 z 규칙 점수 (|z|≥4 개수 + 최대 |z|/20)", "short": "강건 z 규칙", "labels_used": False,
                      "desc": "detect 의 규칙 점수 (b) 와 같은 꼴. 외부 특징은 '클수록 수상' 방향이 정해져 있지 않아 |z| 를 쓴다"},
    "logreg": {"label": "로지스틱 회귀 (지도 기준선)", "short": "로지스틱 회귀 (지도)", "labels_used": True,
               "desc": "StandardScaler + LogisticRegression(class_weight='balanced', max_iter=1000), 학습 구간 라벨로 적합. 점수 = decision_function. 범주 열은 원-핫"},
    "amount_only": {"label": "금액만 (자명 기준선)", "short": "금액만", "labels_used": False,
                    "desc": "금액이 클수록 수상하다고 보는 순위. 방법이 자명 기준선을 넘는지 확인용"},
}
MM_METHODS = {
    "detector_level": {"label": "탐지기 운영 점수 (c) 등급 + 0.999×백분위", "short": "탐지기 (c) 운영 점수", "labels_used": False},
    "detector_anomaly_pct": {"label": "탐지기 모델 점수 (a) IF 백분위", "short": "탐지기 (a) IF 백분위", "labels_used": False},
    "detector_rule": {"label": "탐지기 규칙 점수 (b) 이유 수 + 최대 z/20", "short": "탐지기 (b) 규칙", "labels_used": False},
    "logreg": {"label": "로지스틱 회귀 (지도, 같은 가맹점 특징 + 업종)", "short": "로지스틱 회귀 (지도)", "labels_used": True},
    "mean_amount": {"label": "평균 결제 금액만 (자명 기준선)", "short": "평균 금액만", "labels_used": False},
}

DATASETS = {
    "creditcard": {
        "name": "ULB Credit Card Fraud (creditcard, 2013) — OpenML #1597",
        "domain": "거래 단위 카드 사기 — 유럽 카드 소지자 2013-09 이틀치 실제 거래(PCA 로 익명화). 가맹점 ID 가 없어 가맹점-월 검증에는 못 씀",
        "unit": "거래",
        "sources": [("openml_creditcard", ["creditcard.arff"]), ("kaggle_mlg_ulb_creditcard", ["creditcard.csv"])],
        "url": "https://www.openml.org/d/1597 (ARFF: https://openml.org/data/v1/download/1673544/creditcard.arff) · 원본 https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud",
        "license": "OpenML 표기 Public · Kaggle 원본 ODbL 1.0(Database) + DbCL 1.0(Contents)",
        "citation": "A. Dal Pozzolo, O. Caelen, R. A. Johnson, G. Bontempi, 'Calibrating Probability with Undersampling for Unbalanced Classification', IEEE CIDM 2015",
        "download": {"folder": "openml_creditcard", "url": "https://openml.org/data/v1/download/1673544/creditcard.arff", "file": "creditcard.arff"},
    },
    "sparkov": {
        "name": "Sparkov Credit Card Transactions Fraud Detection (kartik2112) — fraudTrain/fraudTest",
        "domain": "거래 단위 카드 사기(도난 카드 — 사기 주체가 카드 쪽) — Sparkov 생성기로 만든 미국 합성 데이터 2019-01~2020-12. 카드·가맹점·업종·금액·시각이 있어 우리 입력(가명 주소·가맹점·금액·시각)과 형태가 가장 닮음",
        "unit": "거래",
        "sources": [("kaggle_kartik2112_sparkov", ["fraudTrain.csv", "fraudTest.csv"])],
        "url": "https://www.kaggle.com/datasets/kartik2112/fraud-detection",
        "license": "CC0 1.0 Public Domain (Kaggle 표기)",
        "citation": "K. Shenoy, 'Credit Card Transactions Fraud Detection Dataset' (Kaggle), B. Harris 의 Sparkov Data Generation 도구로 생성",
        "download": {"folder": "kaggle_kartik2112_sparkov", "url": "https://www.kaggle.com/api/v1/datasets/download/kartik2112/fraud-detection",
                     "zip_members": ["fraudTrain.csv", "fraudTest.csv"]},
    },
    "paysim": {
        "name": "PaySim — Synthetic Financial Datasets For Fraud Detection (ealaxi/paysim1)",
        "domain": "모바일 송금 사기(계좌 탈취 후 이체·현금화) — PaySim 시뮬레이터 합성 데이터 30일(step=1시간). 가맹점 개념이 없어 우리 도메인과 가장 멂",
        "unit": "거래",
        "sources": [("kaggle_ealaxi_paysim1", ["PS_20174392719_1491204439457_log.csv"])],
        "url": "https://www.kaggle.com/datasets/ealaxi/paysim1",
        "license": "CC BY-SA 4.0",
        "citation": "E. A. Lopez-Rojas, A. Elmir, S. Axelsson, 'PaySim: A financial mobile money simulator for fraud detection', EMSS 2016",
        "download": {"folder": "kaggle_ealaxi_paysim1", "url": "https://www.kaggle.com/api/v1/datasets/download/ealaxi/paysim1",
                     "zip_members": ["PS_20174392719_1491204439457_log.csv"]},
    },
    "baf": {
        "name": "Bank Account Fraud (BAF) Dataset Suite, NeurIPS 2022 — Base.csv",
        "domain": "은행 계좌 개설 신청 사기 — 프라이버시 보존 생성 모형으로 만든 합성 데이터, 거래가 아니라 신청 단위. 거래 시각·가맹점이 없음",
        "unit": "신청",
        "sources": [("baf_neurips2022", ["Base.csv"])],
        "url": "https://www.kaggle.com/datasets/sgpjesus/bank-account-fraud-dataset-neurips-2022 (Base.csv HF 미러: https://huggingface.co/datasets/jAEhEEkIM/operationbench-baf-raw)",
        "license": "CC BY-NC-SA 4.0 — 비상업 조건: 평가·문서 인용에만 쓰고 제품 학습 데이터로 쓰지 않음",
        "citation": "S. Jesus et al., 'Turning the Tables: Biased, Imbalanced, Dynamic Tabular Datasets for ML Evaluation', NeurIPS 2022 Datasets and Benchmarks",
        "download": {"folder": "baf_neurips2022", "url": "https://huggingface.co/datasets/jAEhEEkIM/operationbench-baf-raw/resolve/main/Base.csv", "file": "Base.csv"},
    },
}
DATASETS["sparkov_mm"] = dict(DATASETS["sparkov"], name="Sparkov — 가맹점×월 집계 (탐지기 그대로 적용)", unit="가맹점-월",
                              domain="Sparkov 거래를 가맹점×달력월로 묶음. 양성 = 그 달 그 가맹점에서 도난 카드 결제가 k건 이상 — 가맹점 공모가 아니라 도난 카드가 그 가맹점에서 쓰인 것")
DATASET_ORDER = ["creditcard", "sparkov", "sparkov_mm", "paysim", "baf"]


# ── 공통 ───────────────────────────────────────────────


def log(msg: str) -> None:
    print(f"[eval_external {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def git_head() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def git_dirty() -> bool:
    try:
        return bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip())
    except Exception:  # noqa: BLE001
        return True


def _r(x, nd: int = 4):
    if x is None:
        return None
    if isinstance(x, (list, tuple)):
        return [_r(v, nd) for v in x]
    x = float(x)
    return None if math.isnan(x) else round(x, nd)


def _clean(obj):
    """JSON 직렬화: numpy 값·NaN 정리."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(obj, np.bool_):
        return bool(obj)
    return obj


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_source(data_dir: Path, ds_id: str) -> Optional[Tuple[str, List[Path]]]:
    """데이터셋의 첫 번째로 완전한 폴더(필요한 파일이 모두 있는 곳)를 찾는다."""
    for folder, files in DATASETS[ds_id]["sources"]:
        paths = [data_dir / folder / f for f in files]
        if all(p.is_file() for p in paths):
            return folder, paths
    return None


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def file_meta(data_dir: Path, paths: List[Path]) -> list:
    """파일 크기·sha256·수정 시각. zip 에서 꺼낸 파일의 mtime 은 원본 묶음 안의 시각이라 받은 날짜는 폴더 시각(folder_mtime_utc)으로 본다."""
    out = []
    for p in paths:
        st = p.stat()
        out.append({"path": str(p.relative_to(data_dir)), "bytes": st.st_size, "sha256": sha256_file(p),
                    "mtime_utc": _utc(st.st_mtime), "folder_mtime_utc": _utc(p.parent.stat().st_mtime)})
    return out


def cross_check_creditcard(data_dir: Path, used: str) -> Optional[dict]:
    """OpenML ARFF 와 Kaggle 원본 CSV 가 둘 다 있으면 같은 데이터인지 대조한다(행 수·사기 수·모든 수치 열)."""
    paths = {folder: data_dir / folder / files[0] for folder, files in DATASETS["creditcard"]["sources"]}
    if not all(p.is_file() for p in paths.values()):
        return None
    a = load_creditcard([paths["openml_creditcard"]], None)
    b = load_creditcard([paths["kaggle_mlg_ulb_creditcard"]], None)
    same_shape = a["X"].shape == b["X"].shape
    return {"compared": [str(p.relative_to(data_dir)) for p in paths.values()], "used": used,
            "rows": [int(len(a["y"])), int(len(b["y"]))], "positives": [int(a["y"].sum()), int(b["y"].sum())],
            "max_abs_diff_features": _r(float(np.max(np.abs(a["X"] - b["X"]))) if same_shape else None, 12),
            "labels_identical": bool(same_shape and np.array_equal(a["y"], b["y"])),
            "other_file": file_meta(data_dir, [paths["kaggle_mlg_ulb_creditcard" if used == "openml_creditcard" else "openml_creditcard"]])}


def _http_get(url: str, dest: Path) -> int:
    """리다이렉트를 따라 받아 .part 에 쓰고 끝나면 이름을 바꾼다(프록시·CA 는 환경 설정을 그대로 쓴다)."""
    req = urllib.request.Request(url, headers={"User-Agent": "daegu-proof-wallet-eval/1.0"})
    part = dest.with_name(dest.name + ".part")
    n = 0
    with urllib.request.urlopen(req, timeout=120) as resp, open(part, "wb") as f:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            n += len(chunk)
    part.replace(dest)
    return n


def download(data_dir: Path, ds_ids: Sequence[str]) -> list:
    """없는 데이터셋만 받는다(이미 있으면 재사용). zip 은 정해진 이름의 파일만 꺼낸다(경로 조작 방지)."""
    report = []
    done = set()
    for ds_id in ds_ids:
        spec = DATASETS[ds_id]["download"]
        if spec["folder"] in done:
            continue
        done.add(spec["folder"])
        if resolve_source(data_dir, ds_id):
            report.append({"dataset": ds_id, "status": "재사용(이미 있음)"})
            continue
        folder = data_dir / spec["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        try:
            if "zip_members" in spec:
                zpath = folder / "archive.zip"
                n = _http_get(spec["url"], zpath)
                with zipfile.ZipFile(zpath) as z:
                    names = {Path(i.filename).name: i for i in z.infolist() if not i.is_dir()}
                    for member in spec["zip_members"]:
                        info = names.get(member)
                        if info is None or "/" in member or ".." in member:
                            raise RuntimeError(f"zip 안에 {member} 가 없음")
                        with z.open(info) as src, open(folder / member, "wb") as dst:
                            for chunk in iter(lambda: src.read(1 << 22), b""):
                                dst.write(chunk)
                zpath.unlink()
            else:
                n = _http_get(spec["url"], folder / spec["file"])
            report.append({"dataset": ds_id, "status": "받음", "bytes": n, "url": spec["url"], "seconds": round(time.time() - t0, 1)})
        except Exception as e:  # noqa: BLE001
            report.append({"dataset": ds_id, "status": "실패", "error": f"{type(e).__name__}: {e}", "url": spec["url"]})
    return report


VERIFY_SOURCES = {
    # 폴더 → 인증 없이 받는 경로. 같은 파일인지 sha256 으로 대조한다(--verify-download). Kaggle API 는 GET 이면 302(서명된 저장소 주소)로
    # 넘겨 주고 HEAD 요청에는 404 를 돌려준다 — 'curl -I' 로 확인하면 없는 것처럼 보이므로 GET 으로 확인한다.
    "openml_creditcard": {"dataset": "creditcard", "url": DATASETS["creditcard"]["download"]["url"], "file": "creditcard.arff",
                          "kind": "공식(OpenML)"},
    "kaggle_mlg_ulb_creditcard": {"dataset": "creditcard(대조용 사본)", "url": "https://www.kaggle.com/api/v1/datasets/download/mlg-ulb/creditcardfraud",
                                  "zip_members": ["creditcard.csv"], "kind": "공식(Kaggle 공개 API, 인증 없음)"},
    "kaggle_kartik2112_sparkov": {"dataset": "sparkov", "url": DATASETS["sparkov"]["download"]["url"],
                                  "zip_members": ["fraudTrain.csv", "fraudTest.csv"], "kind": "공식(Kaggle 공개 API, 인증 없음)"},
    "kaggle_ealaxi_paysim1": {"dataset": "paysim", "url": DATASETS["paysim"]["download"]["url"],
                              "zip_members": ["PS_20174392719_1491204439457_log.csv"], "kind": "공식(Kaggle 공개 API, 인증 없음)"},
    "baf_neurips2022": {"dataset": "baf", "url": DATASETS["baf"]["download"]["url"], "file": "Base.csv",
                        "kind": "비공식 미러(Hugging Face) — 원 출처 Kaggle sgpjesus/bank-account-fraud-dataset-neurips-2022"},
}


def verify_download(data_dir: Path, verify_dir: Path, folders: Optional[Sequence[str]] = None) -> dict:
    """인증 없는 경로로 다시 받아(verify_dir — 저장소 밖, 쓰고 나서 지움) 평가에 쓴 파일(data_dir)과 sha256 이 같은지 대조한다.

    결과는 external.json 의 acquisition 으로 들어간다: 어디서(URL·미러 여부)·언제 받았고, 다시 받았을 때 같은 파일이었는지.
    """
    out = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "method": "GET(리다이렉트 따라감) → zip 이면 정해진 파일만 꺼냄 → sha256 대조",
           "note": "Kaggle 원본은 해시를 공개하지 않으므로 '원본과 같다'가 아니라 '이 경로로 다시 받으면 평가에 쓴 파일과 같다'를 확인한다",
           "sources": {}}
    for folder, spec in VERIFY_SOURCES.items():
        if folders and folder not in folders:
            continue
        rec = {"dataset": spec["dataset"], "url": spec["url"], "kind": spec["kind"], "files": {}}
        tgt = verify_dir / folder
        tgt.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        try:
            names = spec.get("zip_members") or [spec["file"]]
            if "zip_members" in spec:
                zpath = tgt / "archive.zip"
                rec["bytes_downloaded"] = _http_get(spec["url"], zpath)
                with zipfile.ZipFile(zpath) as z:
                    members = {Path(i.filename).name: i for i in z.infolist() if not i.is_dir()}
                    for member in names:
                        info = members.get(member)
                        if info is None or "/" in member or ".." in member:
                            raise RuntimeError(f"zip 안에 {member} 가 없음")
                        with z.open(info) as src, open(tgt / member, "wb") as dst:
                            for chunk in iter(lambda: src.read(1 << 22), b""):
                                dst.write(chunk)
                zpath.unlink()
            else:
                rec["bytes_downloaded"] = _http_get(spec["url"], tgt / spec["file"])
            for member in names:
                new = sha256_file(tgt / member)
                used_path = data_dir / folder / member
                used = sha256_file(used_path) if used_path.is_file() else None
                rec["files"][member] = {"sha256_redownload": new, "sha256_used": used, "identical": used is not None and new == used}
                (tgt / member).unlink()
            rec["status"] = "ok"
            rec["identical"] = all(f["identical"] for f in rec["files"].values())
        except Exception as e:  # noqa: BLE001
            rec["status"] = "실패"
            rec["error"] = f"{type(e).__name__}: {e}"
            rec["identical"] = None
        rec["seconds"] = round(time.time() - t0, 1)
        out["sources"][folder] = rec
        log(f"verify {folder}: {rec['status']} 동일={rec.get('identical')} ({rec['seconds']}초)")
    return out


def stratified_subsample(y: np.ndarray, max_rows: Optional[int], seed: int = 0) -> Optional[np.ndarray]:
    """부류 비율을 지키는 부분표본(행 순서 유지). 필요 없으면 None."""
    n = len(y)
    if not max_rows or max_rows >= n:
        return None
    rng = np.random.default_rng(seed)
    keep = []
    for c in (0, 1):
        idx = np.flatnonzero(y == c)
        k = max(1, int(round(len(idx) * max_rows / n))) if len(idx) else 0
        keep.append(rng.choice(idx, size=min(k, len(idx)), replace=False))
    return np.sort(np.concatenate(keep))


# ── 강건 z (detect 의 _robust_z 와 같은 식, 학습 구간 기준) ─────────


class RobustZ:
    """특징별 z = (x − 중앙값) / (1.4826·MAD + 최소 척도), ±20 절단. 최소 척도는 app/fraud.py _robust_z 와 같다(비율 0.02, 건수 1.0).

    detect 는 한 달 안의 같은 값으로 중앙값을 구하지만, 여기서는 누수를 막기 위해 학습 구간에서 구한 값을 시험 구간에 쓴다.
    groups 를 주면 그 안에서 따로 구한다(detect 의 '업종 안 z'). 학습에 없던 그룹은 전체 값을 쓴다.
    """

    def __init__(self, count_mask: Sequence[bool]):
        self.count_mask = np.asarray(count_mask, dtype=bool)

    def _stats(self, X: np.ndarray) -> tuple:
        med = np.median(X, axis=0)
        mad = np.median(np.abs(X - med), axis=0)
        return med, 1.4826 * mad + np.where(self.count_mask, 1.0, 0.02)

    def fit(self, X: np.ndarray, groups: Optional[np.ndarray] = None) -> "RobustZ":
        X = np.asarray(X, dtype=float)
        self.global_ = self._stats(X)
        self.by_group_ = {}
        if groups is not None:
            for g in np.unique(groups):
                self.by_group_[g] = self._stats(X[groups == g])
        return self

    def transform(self, X: np.ndarray, groups: Optional[np.ndarray] = None) -> np.ndarray:
        X = np.asarray(X, dtype=float)
        med, scale = self.global_
        Z = (X - med) / scale
        if groups is not None:
            for g, (m, s) in self.by_group_.items():
                mask = groups == g
                if mask.any():
                    Z[mask] = (X[mask] - m) / s
        np.clip(Z, -Z_CLIP, Z_CLIP, out=Z)
        return Z


def rule_score(Z: np.ndarray) -> np.ndarray:
    """detect 의 규칙 점수 (b) 꼴: |z| ≥ 4 인 특징 수 + 최대 |z| / 20."""
    A = np.abs(Z)
    return (A >= RULE_Z).sum(axis=1) + A.max(axis=1) / Z_CLIP


# ── 빠른 ROC AUC · AP (가중치 = 부트스트랩 복원추출 횟수) ─────────────


class Ranked:
    """점수를 한 번 정렬해 두고 가중 ROC AUC · AP 를 O(n) 으로 다시 계산한다.

    동점은 한 덩어리로 처리한다(ROC 는 사다리꼴 = 동점 쌍 0.5, AP 는 sklearn average_precision_score 와 같은
    계단식 Σ(R_k − R_{k−1})·P_k — 보간 없음). 가중치 없이 부르면 sklearn 과 같은 값(tests 에서 확인).
    """

    def __init__(self, y: np.ndarray, s: np.ndarray):
        s = np.asarray(s, dtype=float)
        self.order = np.argsort(-s, kind="mergesort")
        self.y = np.asarray(y, dtype=float)[self.order]
        ss = s[self.order]
        self.ends = np.r_[np.flatnonzero(ss[1:] != ss[:-1]), len(ss) - 1]
        self.n = len(ss)

    def _cum(self, w: Optional[np.ndarray]) -> tuple:
        if w is None:
            wy, wn = self.y, 1.0 - self.y
        else:
            ws = w[self.order]
            wy = ws * self.y
            wn = ws - wy
        return np.cumsum(wy)[self.ends], np.cumsum(wn)[self.ends]

    def auc_ap(self, w: Optional[np.ndarray] = None) -> tuple:
        tp, fp = self._cum(w)
        P, N = tp[-1], fp[-1]
        if P <= 0 or N <= 0:
            return float("nan"), float("nan")
        tpr = np.r_[0.0, tp / P]
        fpr = np.r_[0.0, fp / N]
        roc = float(np.sum(np.diff(fpr) * (tpr[1:] + tpr[:-1]) * 0.5))
        denom = tp + fp
        prec = np.divide(tp, denom, out=np.zeros_like(tp), where=denom > 0)
        ap = float(np.sum(np.diff(tpr) * prec))
        return roc, ap

    def curve(self, max_points: int = 160) -> dict:
        """그림용 곡선(상위 순위 쪽을 촘촘히 — 순위의 로그 간격)."""
        tp, fp = self._cum(None)
        P, N = tp[-1], fp[-1]
        idx = np.unique(np.clip(np.geomspace(1, len(tp), max_points).astype(int) - 1, 0, len(tp) - 1))
        idx = np.unique(np.r_[idx, len(tp) - 1])
        t, f = tp[idx], fp[idx]
        return {"fpr": _r(np.r_[0.0, f / N].tolist(), 5), "tpr": _r(np.r_[0.0, t / P].tolist(), 5),
                "recall": _r((t / P).tolist(), 5), "precision": _r((t / (t + f)).tolist(), 5)}

    def top_k(self, k: int) -> np.ndarray:
        flag = np.zeros(self.n, dtype=bool)
        flag[self.order[:k]] = True
        return flag


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> list:
    from scipy.stats import beta
    if n <= 0:
        return [0.0, 1.0]
    lo = float(beta.ppf(alpha / 2, k, n - k + 1)) if k > 0 else 0.0
    hi = float(beta.ppf(1 - alpha / 2, k + 1, n - k)) if k < n else 1.0
    return [lo, hi]


def _op_stats(tp: float, fp: float, fn: float, tn: float) -> dict:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "fpr": fpr}


def _pct_ci(values: list) -> Optional[list]:
    v = np.asarray([x for x in values if not math.isnan(x)], dtype=float)
    if not len(v):
        return None
    return _r([np.percentile(v, 2.5), np.percentile(v, 97.5)])


def _confusion_entry(y: np.ndarray, f: np.ndarray, boots: dict, key, n_boot: int) -> dict:
    tp = int(np.sum(f & (y == 1))); fp = int(np.sum(f & (y == 0)))
    fn = int(np.sum(~f & (y == 1))); tn = int(np.sum(~f & (y == 0)))
    st = _op_stats(tp, fp, fn, tn)
    ci = (lambda k2: _pct_ci(boots[(key, k2)]) if n_boot else None)
    return {"flagged": int(f.sum()), "tp": tp, "fp": fp, "fn": fn, "tn": tn, **{k: _r(v) for k, v in st.items()},
            "precision_ci": ci("precision"), "recall_ci": ci("recall"), "f1_ci": ci("f1"), "fpr_ci": ci("fpr"),
            "recall_ci_exact": _r(clopper_pearson(tp, tp + fn)), "precision_ci_exact": _r(clopper_pearson(tp, tp + fp)),
            "fpr_ci_exact": _r(clopper_pearson(fp, fp + tn))}


def evaluate_scores(y: np.ndarray, scores: Dict[str, np.ndarray], budgets: Sequence[float], n_boot: int, rng_seed: int = 0,
                    cluster: Optional[np.ndarray] = None, flags: Optional[Dict[Tuple[str, float], np.ndarray]] = None,
                    curves: bool = True, extra_flags: Optional[Dict[str, np.ndarray]] = None) -> Tuple[dict, dict]:
    """방법별 ROC AUC · AP · 경보 예산 혼동행렬과 부트스트랩 95% CI → (방법별 결과, extra_flags 의 혼동행렬).

    cluster 가 없으면 행 단위 복원추출, 있으면 그 단위(예: 월)로 복원추출. 모든 방법·경보가 같은 재표본을 쓴다(짝지은 비교).
    flags 를 주지 않으면 예산 b 마다 점수 상위 ceil(b·n) 행을 경보로 둔다(동점은 행 순서로 끊는다).
    extra_flags 는 점수와 무관한 경보(예: 탐지기 등급 운영점)로, 같은 재표본으로 혼동행렬 CI 를 낸다.
    """
    y = np.asarray(y, dtype=int)
    n = len(y)
    ranked = {m: Ranked(y, s) for m, s in scores.items()}
    if flags is None:
        flags = {(m, b): ranked[m].top_k(max(1, int(math.ceil(b * n)))) for m in scores for b in budgets}
    all_flags = dict(flags)
    all_flags.update({("__extra__", k): v for k, v in (extra_flags or {}).items()})
    flag_idx = {key: np.flatnonzero(f) for key, f in all_flags.items()}
    pos_idx = np.flatnonzero(y == 1)

    boots: dict = defaultdict(list)
    if n_boot:
        rng = np.random.default_rng(rng_seed)
        if cluster is not None:
            _, inv = np.unique(cluster, return_inverse=True)
            C = int(inv.max()) + 1
        for _ in range(n_boot):
            if cluster is None:
                w = np.bincount(rng.integers(0, n, n), minlength=n).astype(float)
            else:
                w = np.bincount(rng.integers(0, C, C), minlength=C).astype(float)[inv]
            P = float(w[pos_idx].sum())
            N = float(w.sum()) - P
            for m, r in ranked.items():
                roc, ap = r.auc_ap(w)
                boots[(m, "roc")].append(roc)
                boots[(m, "ap")].append(ap)
            for key, idx in flag_idx.items():
                wf = w[idx]
                tp = float(wf @ y[idx])
                fp = float(wf.sum()) - tp
                st = _op_stats(tp, fp, P - tp, N - fp)
                for k2 in ("precision", "recall", "f1", "fpr"):
                    boots[(key, k2)].append(st[k2])

    out = {}
    for m, r in ranked.items():
        roc, ap = r.auc_ap()
        res = {"roc_auc": _r(roc), "roc_auc_ci": _pct_ci(boots[(m, "roc")]) if n_boot else None,
               "ap": _r(ap), "ap_ci": _pct_ci(boots[(m, "ap")]) if n_boot else None, "budgets": {}}
        for b in budgets:
            if (m, b) in flags:
                res["budgets"][str(b)] = _confusion_entry(y, flags[(m, b)], boots, (m, b), n_boot)
        if curves:
            res["curve"] = r.curve()
        out[m] = res
    extra = {k: _confusion_entry(y, v, boots, ("__extra__", k), n_boot) for k, v in (extra_flags or {}).items()}
    return out, extra


# ── 데이터셋 적재 → 공통 형태 ─────────────────────────────
# prep = {X, features, count_mask, y, is_test, group, group_name, cat, cat_names, amount, split, sampling, extra}


def _hours_flags(hour: np.ndarray) -> tuple:
    late = (hour >= 22) | (hour < 6)
    meal = np.zeros(len(hour), dtype=bool)
    for a, b in fraud.MEAL_WINDOWS:
        meal |= (hour >= a) & (hour < b)
    return late.astype(float), (~meal).astype(float)


def _apply_sample(prep: dict, idx: Optional[np.ndarray], max_rows: Optional[int]) -> dict:
    if idx is None:
        prep["sampling"] = None
        return prep
    n0 = len(prep["y"])
    for k in ("X", "y", "is_test", "group", "cat", "amount", "cluster"):
        if prep.get(k) is not None:
            prep[k] = prep[k][idx]
    prep["sampling"] = {"method": "층화 부분표본(부류 비율 유지, 행 순서 유지) — numpy default_rng(0)",
                        "max_rows": max_rows, "rows_before": n0, "rows_after": int(len(idx))}
    return prep


def load_creditcard(paths: List[Path], max_rows: Optional[int]) -> dict:
    import pandas as pd
    p = paths[0]
    if p.suffix == ".arff":
        names, skip = [], 0
        with open(p, "r", encoding="utf-8") as f:
            for i, line in enumerate(f):
                s = line.strip()
                if s.lower().startswith("@attribute"):
                    names.append(s.split()[1].strip("'\""))
                elif s.lower().startswith("@data"):
                    skip = i + 1
                    break
        df = pd.read_csv(p, skiprows=skip, header=None, names=names, quotechar="'")
    else:
        df = pd.read_csv(p)
    df["Class"] = df["Class"].astype(str).str.strip("'\"").astype(int)
    df = df.sort_values("Time", kind="mergesort").reset_index(drop=True)
    feats = [f"V{i}" for i in range(1, 29)] + ["Amount"]
    y = df["Class"].to_numpy(int)
    n = len(df)
    is_test = np.arange(n) >= int(round(0.7 * n))
    prep = {"X": df[feats].to_numpy(float), "features": feats, "count_mask": [False] * len(feats), "y": y, "is_test": is_test,
            "group": None, "group_name": None, "cat": None, "cat_names": [], "amount": df["Amount"].to_numpy(float),
            "split": {"method": "시간순 70/30", "desc": "Time 오름차순 앞 70% 학습 / 뒤 30% 시험. Time 은 분할에만 쓰고 특징에서 뺌",
                      "time_col": "Time", "boundary": float(df["Time"].iloc[int(round(0.7 * n))])},
            "feature_note": "V1~V28(PCA 성분) + Amount. Time 은 분할에만 사용"}
    return _apply_sample(prep, stratified_subsample(y, max_rows), max_rows)


def load_sparkov_frame(paths: List[Path]):
    import pandas as pd
    cols = ["trans_date_trans_time", "cc_num", "merchant", "category", "amt", "is_fraud"]
    parts = []
    for p in paths:
        d = pd.read_csv(p, usecols=cols)
        d["is_test"] = p.name == "fraudTest.csv"
        parts.append(d)
    df = pd.concat(parts, ignore_index=True)
    dt = pd.to_datetime(df["trans_date_trans_time"], format="%Y-%m-%d %H:%M:%S")
    # 현지 시각 문자열을 KST 로 해석해 epoch 로 바꾼다 → detect 의 _hour(KST) 가 원래의 현지 시각을 본다(KST 는 서머타임 없음)
    df["ts"] = ((dt.dt.tz_localize("Asia/Seoul") - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(seconds=1)).astype("int64")
    df["hour"] = (dt.dt.hour + dt.dt.minute / 60.0).astype(float)
    df["ym"] = (dt.dt.year * 100 + dt.dt.month).astype(int)
    df["row"] = np.arange(len(df))
    return df.drop(columns=["trans_date_trans_time"])


def sparkov_tx_prep(df, max_rows: Optional[int]) -> dict:
    """우리 입력 형태(카드=가명 주소, 가맹점, 업종, 금액, 시각)로만 만든 거래 특징. 카드 이력은 그 거래 이전 기록만 쓴다."""
    import pandas as pd
    n = len(df)
    card = pd.factorize(df["cc_num"])[0]
    merch = pd.factorize(df["merchant"])[0]
    ts = df["ts"].to_numpy(np.int64)
    amt = df["amt"].to_numpy(float)
    order = np.lexsort((df["row"].to_numpy(), ts, card))
    c_o, t_o, a_o, m_o = card[order], ts[order], amt[order], merch[order]
    first = np.r_[True, c_o[1:] != c_o[:-1]]
    gap = np.where(first, 30 * 86400, np.r_[0, np.diff(t_o)]).astype(float)
    key = c_o.astype(np.int64) * 10_000_000_000 + t_o
    tx24 = np.arange(n) - np.searchsorted(key, key - 86400, side="left")
    s_o = pd.Series(a_o)
    past_cnt = s_o.groupby(c_o).cumcount().to_numpy()
    past_sum = s_o.groupby(c_o).cumsum().to_numpy() - a_o
    past_mean = past_sum / np.maximum(past_cnt, 1)
    ok = (past_cnt > 0) & (past_mean > 0)
    ratio = np.ones(n)
    ratio[ok] = a_o[ok] / past_mean[ok]
    new_m = (pd.Series(np.zeros(n)).groupby([c_o, m_o]).cumcount().to_numpy() == 0).astype(float)
    feats_o = np.column_stack([np.log1p(np.minimum(gap, 30 * 86400)), tx24.astype(float), np.minimum(ratio, 1000.0), new_m])
    hist = np.empty_like(feats_o)
    hist[order] = feats_o
    late, offmeal = _hours_flags(df["hour"].to_numpy(float))
    X = np.column_stack([np.log1p(amt), late, offmeal, hist])
    feats = ["log_amount", "late_night", "off_meal", "card_log_gap_since_prev", "card_tx_prev_24h", "amount_vs_card_past_mean",
             "card_new_merchant"]
    y = df["is_fraud"].to_numpy(int)
    prep = {"X": X, "features": feats, "count_mask": [f == "card_tx_prev_24h" for f in feats], "y": y,
            "is_test": df["is_test"].to_numpy(bool), "group": df["category"].astype(str).to_numpy(), "group_name": "category(업종)",
            "cat": None, "cat_names": [], "amount": amt, "cluster": card,
            "split": {"method": "공식 분할(시간순)", "desc": "fraudTrain.csv(2019-01-01~2020-06-21) 학습 / fraudTest.csv(2020-06-21~2020-12-31) 시험"},
            "feature_note": "금액(log), 심야(22~6시)·식사 시간 밖 여부(detect 와 같은 창), 카드별 직전 거래 간격·지난 24시간 거래 수·과거 평균 대비 금액·처음 가는 가맹점 여부 — 카드 이력은 그 거래 이전만. 인구통계·위치 열은 우리 입력에 없어 쓰지 않음"}
    return _apply_sample(prep, stratified_subsample(y, max_rows), max_rows)


def load_paysim(paths: List[Path], max_rows: Optional[int]) -> dict:
    import pandas as pd
    df = pd.read_csv(paths[0], usecols=["step", "type", "amount", "nameOrig", "oldbalanceOrg", "nameDest", "isFraud"])
    df = df.sort_values("step", kind="mergesort").reset_index(drop=True)
    n = len(df)
    amount = df["amount"].to_numpy(float)
    old = df["oldbalanceOrg"].to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        drain = np.where(old > 0, np.clip(amount / np.where(old > 0, old, 1.0), 0, 2), 0.0)
    hour = ((df["step"].to_numpy(int) - 1) % 24).astype(float)
    late, _ = _hours_flags(hour)
    dest = pd.factorize(df["nameDest"])[0]
    orig = pd.factorize(df["nameOrig"])[0]
    z = pd.Series(np.zeros(n))
    dest_prev = z.groupby(dest).cumcount().to_numpy().astype(float)
    orig_prev = z.groupby(orig).cumcount().to_numpy().astype(float)
    X = np.column_stack([np.log1p(amount), late, drain, np.log1p(dest_prev), orig_prev])
    feats = ["log_amount", "late_night", "balance_drain_ratio", "dest_log_prev_count", "orig_prev_count"]
    y = df["isFraud"].to_numpy(int)
    steps = df["step"].to_numpy(int)
    cut = int(steps[int(round(0.7 * n))])
    is_test = steps > cut
    prep = {"X": X, "features": feats, "count_mask": [f == "orig_prev_count" for f in feats], "y": y, "is_test": is_test,
            "group": df["type"].astype(str).to_numpy(), "group_name": "type(거래 유형)", "cat": None, "cat_names": [], "amount": amount,
            "split": {"method": "시간(step)순 약 70/30", "desc": f"step ≤ {cut} 학습 / step > {cut} 시험 (같은 step 을 나누지 않음)", "step_cut": cut},
            "feature_note": "금액(log), 심야 여부(step 을 시각으로 본 가정: hour = (step−1) mod 24), 출금 계좌 잔액 대비 금액(우리 장부의 '가명 주소의 남은 지원금'에 대응), 수취 계좌·출금 계좌의 이전 거래 수. 수취 계좌 잔액 열(시뮬레이터 산출물로 알려진 누수)과 isFlaggedFraud(규칙 출력)는 쓰지 않음"}
    return _apply_sample(prep, stratified_subsample(y, max_rows), max_rows)


def load_baf(paths: List[Path], max_rows: Optional[int]) -> dict:
    import pandas as pd
    df = pd.read_csv(paths[0])
    cats = [c for c in ("payment_type", "employment_status", "housing_status", "source", "device_os") if c in df.columns]
    nums = [c for c in df.columns if c not in cats + ["fraud_bool", "month"]]
    onehot = pd.get_dummies(df[cats].astype(str), prefix=cats, dtype=float)
    y = df["fraud_bool"].to_numpy(int)
    prep = {"X": df[nums].to_numpy(float), "features": nums, "count_mask": [False] * len(nums), "y": y,
            "is_test": df["month"].to_numpy(int) >= 6, "group": None, "group_name": None,
            "cat": onehot.to_numpy(float), "cat_names": list(onehot.columns), "amount": None,
            "split": {"method": "월 기준(원 논문)", "desc": "month 0~5 학습 / 6~7 시험"},
            "feature_note": "수치 열 전부(결측 표시 −1 그대로). 범주 열 5개는 로지스틱 회귀에만 원-핫으로(강건 z·IF 는 수치 열만). 금액 열이 없어 자명 기준선 생략"}
    return _apply_sample(prep, stratified_subsample(y, max_rows), max_rows)


# ── 거래(신청) 단위 벤치마크 ─────────────────────────────


def _lr_matrix(prep: dict, mask: np.ndarray, levels: Optional[list]) -> np.ndarray:
    parts = [prep["X"][mask]]
    if prep["group"] is not None:
        g = prep["group"][mask]
        parts.append(np.column_stack([(g == lv).astype(float) for lv in levels]))
    if prep["cat"] is not None:
        parts.append(prep["cat"][mask])
    return np.hstack(parts)


def fit_score(prep: dict, train: np.ndarray, test: np.ndarray, seeds: Sequence[int]) -> tuple:
    """학습 구간에서 적합, 시험 구간 점수. (scores, per_seed_if_scores, seconds)"""
    from sklearn.ensemble import IsolationForest
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    t = {}
    X, y, g = prep["X"], prep["y"], prep["group"]
    t0 = time.time()
    rz = RobustZ(prep["count_mask"]).fit(X[train], None if g is None else g[train])
    Ztr = rz.transform(X[train], None if g is None else g[train])
    Zte = rz.transform(X[test], None if g is None else g[test])
    t["robust_z"] = time.time() - t0

    t0 = time.time()
    per_seed = {}
    for s in seeds:
        model = IsolationForest(random_state=int(s), **IF_PARAMS).fit(Ztr)
        per_seed[int(s)] = -model.score_samples(Zte)
    t["isolation_forest"] = time.time() - t0

    t0 = time.time()
    levels = sorted(set(g[train].tolist())) if g is not None else None
    lr = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000))
    lr.fit(_lr_matrix(prep, train, levels), y[train])
    lr_score = lr.decision_function(_lr_matrix(prep, test, levels))
    t["logreg"] = time.time() - t0

    scores = {"robust_z_iforest": per_seed[int(seeds[0])], "robust_z_rule": rule_score(Zte), "logreg": lr_score}
    if prep["amount"] is not None:
        scores["amount_only"] = prep["amount"][test]
    return scores, per_seed, {k: round(v, 1) for k, v in t.items()}


def _counts(y: np.ndarray) -> dict:
    n = int(len(y)); pos = int(y.sum())
    return {"rows": n, "positives": pos, "positive_rate": _r(pos / n if n else 0.0, 6)}


def run_tabular(prep: dict, seeds: Sequence[int], n_boot: int, budgets: Sequence[float], cv_folds: int = 0) -> dict:
    t0 = time.time()
    y = prep["y"]
    train, test = ~prep["is_test"], prep["is_test"]
    scores, per_seed, secs = fit_score(prep, train, test, seeds)
    t1 = time.time()
    cluster = prep["cluster"][test] if prep.get("cluster") is not None else None
    res, _ = evaluate_scores(y[test], scores, budgets, n_boot, cluster=cluster)
    secs["metrics_bootstrap"] = round(time.time() - t1, 1)
    yt = y[test]
    ps = {"seeds": [int(s) for s in seeds], "roc_auc": [], "ap": []}
    for s in seeds:
        roc, ap = Ranked(yt, per_seed[int(s)]).auc_ap()
        ps["roc_auc"].append(_r(roc)); ps["ap"].append(_r(ap))
    for k in ("roc_auc", "ap"):
        v = np.array(ps[k], dtype=float)
        ps[f"{k}_mean"] = _r(v.mean())
        ps[f"{k}_std"] = _r(v.std(ddof=1)) if len(v) > 1 else 0.0
    res["robust_z_iforest"]["per_seed"] = ps
    res["robust_z_iforest"]["ci_on"] = f"random_state={int(seeds[0])} 의 점수 (씨앗 간 변동은 per_seed)"
    out = {
        "split": prep["split"], "train": _counts(y[train]), "test": _counts(yt),
        "bootstrap_unit": "카드 군집" if cluster is not None else "행",
        "test_clusters": int(len(np.unique(cluster))) if cluster is not None else None,
        "ap_random_baseline": _r(yt.mean(), 6), "methods": res, "seconds": secs,
    }
    if cv_folds:
        out_cv = run_cv(prep, cv_folds, int(seeds[0]))
        out["cv"] = out_cv
    out["seconds"]["total"] = round(time.time() - t0, 1)
    return out


def run_cv(prep: dict, folds: int, seed: int) -> dict:
    """2차: 층화 k겹(시간 무시, shuffle random_state=0). 방법별 ROC AUC · AP 평균 ± 표준편차. IF 는 random_state=seed 하나."""
    from sklearn.model_selection import StratifiedKFold
    y = prep["y"]
    skf = StratifiedKFold(n_splits=folds, shuffle=True, random_state=0)
    per: dict = defaultdict(lambda: {"roc_auc": [], "ap": []})
    for tr_idx, te_idx in skf.split(np.zeros(len(y)), y):
        train = np.zeros(len(y), dtype=bool); train[tr_idx] = True
        scores, _, _ = fit_score(prep, train, ~train, [seed])
        for m, s in scores.items():
            roc, ap = Ranked(y[~train], s).auc_ap()
            per[m]["roc_auc"].append(_r(roc)); per[m]["ap"].append(_r(ap))
    out = {"method": f"층화 {folds}겹 교차검증(시간 무시, shuffle random_state=0) — 2차 분할", "methods": {}}
    for m, d in per.items():
        r = np.array(d["roc_auc"], float); a = np.array(d["ap"], float)
        out["methods"][m] = {"roc_auc_folds": d["roc_auc"], "ap_folds": d["ap"], "roc_auc_mean": _r(r.mean()), "roc_auc_std": _r(r.std(ddof=1)),
                             "ap_mean": _r(a.mean()), "ap_std": _r(a.std(ddof=1))}
    return out


# ── 가맹점-월: app/fraud.py detect 를 그대로 ─────────────────


def month_window_end(ym: int) -> int:
    """YYYYMM 다음 달 1일 0시(KST 해석)의 epoch."""
    y, m = divmod(int(ym), 100)
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    from zoneinfo import ZoneInfo
    return int(datetime(y, m, 1, tzinfo=ZoneInfo("Asia/Seoul")).timestamp())


def detect_month_rows(frame, ym: int, cap: int, window_end: int, seed: int, category: Dict[str, str]) -> list:
    """한 달치 거래를 Payment 로 바꿔 detect 를 코드 수정 없이 돌리고 가맹점-월 행을 만든다(점수 (a)(b)(c) 는 설계 2.1 정의)."""
    payments = [fraud.Payment(tx=str(t), beneficiary=str(c), shop_id=str(m), amount=int(a), ts=int(s), source="external")
                for t, c, m, a, s in zip(frame["tx"].tolist(), frame["card"].tolist(), frame["merchant"].tolist(),
                                         frame["amount_cents"].tolist(), frame["ts"].tolist())]
    shops = sorted(set(frame["merchant"].astype(str).tolist()))
    merchants = {s: {"shop_id": s, "name": s, "type": category.get(s, "기타")} for s in shops}
    rep = fraud.detect(payments, merchants, max_per_payment=cap, window_end=window_end, seed=seed, children=None)
    fcount = frame.loc[frame["is_fraud"] == 1, "merchant"].astype(str).value_counts().to_dict()
    n_scored = len(rep["rows"])
    level_rank = {"정지 권고": 3, "확인 필요": 2, "참고": 1, "정상": 0}
    out = []
    for r in rep["rows"]:
        pct = 1.0 - (r["rank"] - 1) / n_scored
        max_z = max((x["z"] for x in r["reasons"]), default=0.0)
        f = r["features"]
        out.append({"month": int(ym), "shop_id": r["shop_id"], "type": r["type"], "fraud_tx": int(fcount.get(r["shop_id"], 0)),
                    "level": r["level"], "outlier": bool(r["outlier"]), "evidence": int(r["evidence"]),
                    "anomaly_raw": float(r["anomaly"]), "anomaly_pct": pct, "rule": r["evidence"] + max_z / 20.0,
                    "level_score": level_rank[r["level"]] + 0.999 * pct, "features": f,
                    "mean_amount": f["total"] / f["n_tx"] if f["n_tx"] else 0.0})
    return out, {"payments": rep["payments"], "scored": n_scored, "insufficient": rep["merchants_insufficient"], "counts": rep["counts"]}


MM_OPS = {
    "suspend": ("정지 권고", lambda r: r["level"] == "정지 권고"),
    "review": ("확인 필요 이상(검토 대기열)", lambda r: r["level"] in ("정지 권고", "확인 필요")),
    "note": ("참고 이상", lambda r: r["level"] != "정상"),
    "if_only": ("IF 상위 10%만", lambda r: r["outlier"]),
}
LR_MM_FEATURES = ["n_tx", "n_beneficiaries", "total", "at_limit_share", "off_meal_share", "late_night_share", "rapid_repeat_share",
                  "max_burst_share", "concentration_share", "month_end_share", "limit_split_events", "offmeal_limit_bursts",
                  "month_end_limit_repeats"]


def _within_group_auc(y: np.ndarray, s: np.ndarray, groups: np.ndarray) -> dict:
    """업종(그룹)마다 ROC AUC · AP 를 따로 구해 양성 수로 가중 평균 — 업종 사이 기저율 차이를 뺀 '같은 업종 안 순위' 능력."""
    roc_w = ap_w = prev_w = 0.0
    used = pos = 0
    for g in np.unique(groups):
        m = groups == g
        yg = y[m]
        if yg.min() == yg.max():
            continue
        roc, ap = Ranked(yg, s[m]).auc_ap()
        k = int(yg.sum())
        roc_w += roc * k; ap_w += ap * k; prev_w += yg.mean() * k
        used += 1; pos += k
    if not pos:
        return {"roc_auc": None, "ap": None, "ap_random_baseline": None, "groups_used": 0, "positives_used": 0}
    return {"roc_auc": _r(roc_w / pos), "ap": _r(ap_w / pos), "ap_random_baseline": _r(prev_w / pos), "groups_used": used, "positives_used": pos}


def _mm_eval(rows: list, k: int, n_boot: int, budget: float, extra_scores: Optional[Dict[str, np.ndarray]] = None,
             curves: bool = True, within_group: bool = False) -> dict:
    """가맹점-월 행 → 탐지기 점수 (a)(b)(c) + 추가 점수의 ROC·AP·달 안 상위 10% 혼동행렬, 탐지기 운영점 4개. 부트스트랩 단위 = 월."""
    y = np.array([int(r["fraud_tx"] >= k) for r in rows], dtype=int)
    month = np.array([r["month"] for r in rows])
    scores = {"detector_level": np.array([r["level_score"] for r in rows]), "detector_anomaly_pct": np.array([r["anomaly_pct"] for r in rows]),
              "detector_rule": np.array([r["rule"] for r in rows])}
    scores.update(extra_scores or {})
    flags = {}
    for m, s in scores.items():  # 달 안에서 상위 10% (detect 의 IF 컷과 같은 자리)
        f = np.zeros(len(rows), dtype=bool)
        for mo in np.unique(month):
            idx = np.flatnonzero(month == mo)
            f[idx[np.argsort(-s[idx], kind="mergesort")[:max(1, int(math.ceil(budget * len(idx))))]]] = True
        flags[(m, budget)] = f
    op_flags = {op: np.array([fn(r) for r in rows], dtype=bool) for op, (_lab, fn) in MM_OPS.items()}
    res, ops = evaluate_scores(y, scores, [budget], n_boot, cluster=month, flags=flags, curves=curves, extra_flags=op_flags)
    for op, (lab, _fn) in MM_OPS.items():
        ops[op] = {"label": lab, **ops[op]}
    by_count = {}  # 도난 카드 결제 수(5 이상은 묶음)별로 각 운영점이 몇 곳을 올렸나 — 양성뿐 아니라 0~k−1 건도 보인다
    for c in sorted({min(r["fraud_tx"], 5) for r in rows}):
        sel = [r for r in rows if min(r["fraud_tx"], 5) == c]
        by_count[f"{c}+" if c == 5 else str(c)] = {"n": len(sel), **{op: sum(1 for r in sel if fn(r)) for op, (_l, fn) in MM_OPS.items()}}
    out = {"label_k": k, "n": int(len(y)), "positives": int(y.sum()), "prevalence": _r(y.mean() if len(y) else 0.0),
           "ap_random_baseline": _r(y.mean() if len(y) else 0.0), "months": int(len(np.unique(month))),
           "methods": res, "operating_points": ops, "flagged_by_fraud_count": by_count}
    if within_group:
        groups = np.array([r["type"] for r in rows])
        out["diagnostic_within_category"] = {
            "note": "사후 진단(1차 결과를 본 뒤 추가 — 1차 지표를 대체하지 않음): 업종마다 따로 잰 AUC 의 양성 수 가중 평균. 탐지기는 업종 안에서 z 를 매겨 업종 간 기저율 차이를 일부러 지우므로, 업종 효과를 뺀 순위 능력을 따로 본다",
            "methods": {m: _within_group_auc(y, s, groups) for m, s in scores.items()},
            "category_prevalence": {g: _r(y[groups == g].mean()) for g in sorted(set(groups.tolist()))}}
    return out


def merchant_month_eval(frame, *, train_months: Sequence[int], test_months: Sequence[int], window_end: Dict[int, int],
                        cap: Optional[int] = None, n_boot: int = 1000, sens_boot: int = 200, label_k: int = MM_LABEL_K,
                        sens_k: Sequence[int] = MM_SENS_K) -> dict:
    """frame 열: tx, card, merchant, category, amount_cents(int), ts(int epoch), month(int), is_fraud(0/1).

    1) 달마다 detect 를 그대로 돌린다(라벨 미사용, 아동 수 없음). 2) 지도 기준선은 같은 가맹점 특징 + 업종 원-핫으로
    학습 월에서 적합해 시험 월에 점수를 낸다. 비교는 시험 월에서, 탐지기만의 결과는 전체 월에서도 낸다.
    """
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    t0 = time.time()
    train_months, test_months = [int(m) for m in train_months], [int(m) for m in test_months]
    if cap is None:
        cap = int(np.quantile(frame.loc[frame["month"].isin(train_months), "amount_cents"].to_numpy(), 0.99))
        cap_note = "학습 월 결제 금액의 99분위(라벨 미사용) — 1회 한도가 없는 데이터라 '한도 금액 꽉 채움'을 '상위 1% 고액 결제'로 둔다"
    else:
        cap_note = "호출자가 준 값"
    cat = frame.groupby("merchant")["category"].agg(lambda s: s.value_counts().index[0]).astype(str).to_dict()
    rows, month_info = [], {}
    months = sorted(set(train_months) | set(test_months))
    for i, mo in enumerate(months):
        sub = frame[frame["month"] == mo]
        r, info = detect_month_rows(sub, mo, cap, window_end[mo], i, cat)
        rows.extend(r)
        month_info[str(mo)] = info
        log(f"  가맹점-월 {mo}: 결제 {info['payments']:,} · 판정 {info['scored']} · 보류 {info['insufficient']}")
    t_detect = time.time() - t0

    train_rows = [r for r in rows if r["month"] in train_months]
    test_rows = [r for r in rows if r["month"] in test_months]
    levels = sorted({r["type"] for r in rows})

    def mat(rs):
        X = np.array([[float(r["features"].get(f, 0.0)) for f in LR_MM_FEATURES] for r in rs], dtype=float)
        G = np.array([[float(r["type"] == lv) for lv in levels] for r in rs], dtype=float)
        return np.hstack([X, G])

    t1 = time.time()
    y_tr = np.array([int(r["fraud_tx"] >= label_k) for r in train_rows], dtype=int)
    lr = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000)).fit(mat(train_rows), y_tr)
    extra = {"logreg": lr.decision_function(mat(test_rows)), "mean_amount": np.array([r["mean_amount"] for r in test_rows])}
    t_lr = time.time() - t1

    t2 = time.time()
    out = {
        "cap_cents": int(cap), "cap_note": cap_note, "label": f"가맹점-월 양성 = 그 달 그 가맹점의 도난 카드(is_fraud) 결제 {label_k}건 이상",
        "label_choice": "결과를 보기 전에 정함: 유병률이 우리 문제(한 달 약 110곳 중 4곳, 약 3.6%)에 가장 가까운 정의. 다른 문턱은 sensitivity 에",
        "detector": "app/fraud.py detect — 코드 수정 없음. children=None(아동 수 없음), 업종 = category, seed = 월 순번",
        "train_months": train_months, "test_months": test_months, "month_info": month_info,
        "population": "판정 대상(n_tx ≥ MIN_TX) 가맹점-월",
        "test": _mm_eval(test_rows, label_k, n_boot, MM_BUDGET, extra, within_group=True),
        "all_months_detector_only": _mm_eval(rows, label_k, n_boot, MM_BUDGET, curves=False),
        "sensitivity": {},
    }
    out["test"]["note"] = "시험 월만 — 탐지기(라벨 미사용)와 로지스틱 회귀(학습 월 라벨로 적합)·평균 금액을 같은 행에서 비교"
    out["all_months_detector_only"]["note"] = "탐지기는 학습이 없으므로 전체 월에서도 냄(달마다 독립 — 우리 평가의 시드-월과 같은 꼴)"
    for k in sens_k:
        e = _mm_eval(rows, k, sens_boot, MM_BUDGET, curves=False)
        out["sensitivity"][f"k{k}"] = {"label_k": k, "n": e["n"], "positives": e["positives"], "prevalence": e["prevalence"],
                                       "bootstrap": sens_boot,
                                       "methods": {m: {kk: v[kk] for kk in ("roc_auc", "roc_auc_ci", "ap", "ap_ci")} for m, v in e["methods"].items()},
                                       "operating_points": {op: {kk: v[kk] for kk in ("tp", "fp", "fn", "tn", "precision", "recall")}
                                                            for op, v in e["operating_points"].items()}}
    out["seconds"] = {"detect": round(t_detect, 1), "logreg": round(t_lr, 1), "metrics_bootstrap": round(time.time() - t2, 1),
                      "total": round(time.time() - t0, 1)}
    return out


def sparkov_mm_frame(df):
    import pandas as pd
    fr = pd.DataFrame({"tx": df["row"].to_numpy(), "card": df["cc_num"].astype(str).to_numpy(), "merchant": df["merchant"].astype(str).to_numpy(),
                       "category": df["category"].astype(str).to_numpy(), "amount_cents": np.round(df["amt"].to_numpy(float) * 100).astype(np.int64),
                       "ts": df["ts"].to_numpy(np.int64), "month": df["ym"].to_numpy(int), "is_fraud": df["is_fraud"].to_numpy(int)})
    return fr


# ── 실행 ───────────────────────────────────────────────


def run(data_dir: Path, datasets: Sequence[str], seeds: int = 5, n_boot: int = 1000, max_rows: Optional[int] = None,
        cv_folds: int = 5, mm_months: Optional[int] = None) -> dict:
    t_all = time.time()
    seed_list = list(range(seeds))
    result = {
        "note": NOTE, "notes": NOTES, "generated": date.today().isoformat(), "git": git_head(), "git_dirty": git_dirty(),
        "source": {"git": git_head(), "git_dirty": git_dirty(),
                   "sha256": {rel: sha256_file(ROOT / rel) for rel in ("app/fraud.py", "scripts/eval_external.py")},
                   "note": "sha256 은 실행된 소스 파일 내용 — render_ai_report.py --check 가 지금 파일과 대조한다"},
        "script": "scripts/eval_external.py",
        "args": {"datasets": list(datasets), "seeds": seeds, "bootstrap": n_boot, "max_rows": max_rows, "cv_folds": cv_folds, "mm_months": mm_months},
        "env": {"python": platform.python_version(), **_versions()},
        "methods": METHODS, "merchant_month_methods": MM_METHODS,
        "budgets": BUDGETS,
        "budget_note": "경보 예산 b = 시험 집합에서 점수 상위 ceil(b·n) 행을 경보로 둔 운영점. 우리 운영점(상위 10%)을 유병률 0.1~1% 데이터에 그대로 쓰면 뜻이 없어 0.1·0.5·1% 를 함께 둠. 동점은 행 순서로 끊음",
        "ci": {"bootstrap": {"n": n_boot, "rng": "numpy default_rng(0)", "unit": "데이터셋별 — unit_by_dataset",
                             "unit_by_dataset": BOOT_UNIT,
                             "note": "모든 방법이 같은 재표본을 씀(짝지은 비교). 백분위 2.5·97.5"},
               "exact": "Clopper-Pearson 95% (경보 예산의 재현율·정밀도)"},
        "if_seeds": seed_list,
        "datasets": {},
    }
    frames: dict = {}
    for ds in datasets:
        meta = DATASETS[ds]
        entry = {k: meta[k] for k in ("name", "domain", "unit", "url", "license", "citation")}
        entry["nature"] = NATURE.get(ds)
        entry["download_url"] = meta["download"]["url"]
        src = resolve_source(data_dir, ds)
        if src is None:
            entry.update(status="skipped", reason=f"데이터 없음: {data_dir} 아래 {[s[0] for s in meta['sources']]} 중 완전한 폴더가 없음 (--download 로 받기)")
            result["datasets"][ds] = entry
            log(f"{ds}: 건너뜀 (데이터 없음)")
            continue
        folder, paths = src
        t0 = time.time()
        log(f"{ds}: 해시 계산 · 적재 ({folder})")
        entry["files"] = file_meta(data_dir, paths)
        entry["folder"] = folder
        entry.update(_run_dataset(ds, data_dir, folder, paths, frames, seed_list, n_boot, max_rows, cv_folds, mm_months, t0))
        entry["status"] = "ok"
        entry["seconds"] = round(time.time() - t0, 1)
        result["datasets"][ds] = entry
        log(f"{ds}: 끝 ({entry['seconds']}초)")
    result["summary"] = build_summary(result)
    result["comparison"] = build_comparison(result)
    result["seconds_total"] = round(time.time() - t_all, 1)
    return _clean(result)


def _run_dataset(ds: str, data_dir: Path, folder: str, paths: List[Path], frames: dict, seed_list: list, n_boot: int, max_rows: Optional[int],
                 cv_folds: int, mm_months: Optional[int], t0: float) -> dict:
    """데이터셋 하나를 적재·평가해 external.json 의 항목 필드를 돌려준다. 오류는 그대로 올린다(반쯤 만든 JSON 을 남기지 않음)."""
    entry: dict = {}
    if ds == "creditcard":
        prep = load_creditcard(paths, max_rows)
        entry["cross_check"] = cross_check_creditcard(data_dir, folder)
    elif ds in ("sparkov", "sparkov_mm"):
        if "sparkov" not in frames:
            frames["sparkov"] = load_sparkov_frame(paths)
        df = frames["sparkov"]
        if ds == "sparkov":
            prep = sparkov_tx_prep(df, max_rows)
    elif ds == "paysim":
        prep = load_paysim(paths, max_rows)
    elif ds == "baf":
        prep = load_baf(paths, max_rows)
    else:
        raise KeyError(ds)
    entry["seconds_load"] = round(time.time() - t0, 1)
    if ds == "sparkov_mm":
        fr = sparkov_mm_frame(df)
        all_months = sorted(fr["month"].unique().tolist())
        train_m = [m for m in all_months if m <= 202006]
        test_m = [m for m in all_months if m >= 202007]
        if mm_months:
            train_m, test_m = train_m[:max(1, mm_months - 1)], test_m[:1]
        fr = fr[fr["month"].isin(train_m + test_m)]
        entry["counts"] = {"transactions": int(len(fr)), "fraud_transactions": int(fr["is_fraud"].sum()),
                           "merchants": int(fr["merchant"].nunique()), "months": len(train_m) + len(test_m)}
        entry["split"] = {"method": "월 기준 시간순", "desc": f"학습 월 {train_m[0]}~{train_m[-1]} ({len(train_m)}개월) / 시험 월 {test_m[0]}~{test_m[-1]} ({len(test_m)}개월)"}
        entry["sampling"] = None if not mm_months else {"method": f"앞쪽 학습 월 {len(train_m)}개 + 시험 월 {len(test_m)}개만 (--mm-months)"}
        entry["result"] = merchant_month_eval(fr, train_months=train_m, test_months=test_m,
                                              window_end={m: month_window_end(m) for m in train_m + test_m},
                                              n_boot=n_boot, sens_boot=min(n_boot, 200))
    else:
        y = prep["y"]
        entry["counts"] = {**_counts(y), "features": prep["features"], "group": prep["group_name"]}
        entry["feature_note"] = prep["feature_note"]
        entry["sampling"] = prep["sampling"]
        log(f"{ds}: {len(y):,}행 · 양성 {int(y.sum()):,} — 적합·점수·부트스트랩")
        entry["result"] = run_tabular(prep, seed_list, n_boot, BUDGETS, cv_folds=cv_folds if ds == "creditcard" else 0)
    return entry


def _versions() -> dict:
    out = {}
    for mod in ("numpy", "pandas", "sklearn", "scipy"):
        try:
            out[mod] = __import__(mod).__version__
        except Exception:  # noqa: BLE001
            out[mod] = None
    return out


def build_summary(result: dict) -> list:
    """덱·보고서용 한 줄 요약(데이터셋 × 방법): ROC AUC · AP 와 CI, 유병률, 1%(가맹점-월은 달 안 10%) 경보 예산의 재현율·정밀도."""
    rows = []
    for ds in DATASET_ORDER:
        e = result["datasets"].get(ds)
        if not e or e.get("status") != "ok":
            continue
        if ds == "sparkov_mm":
            t = e["result"]["test"]
            for m, v in t["methods"].items():
                b = v["budgets"].get(str(MM_BUDGET), {})
                rows.append({"dataset": ds, "unit": e["unit"], "method": m, "method_label": MM_METHODS[m]["short"],
                             "labels_used": MM_METHODS[m]["labels_used"], "roc_auc": v["roc_auc"], "roc_auc_ci": v["roc_auc_ci"],
                             "ap": v["ap"], "ap_ci": v["ap_ci"], "prevalence": t["prevalence"], "test_n": t["n"], "test_pos": t["positives"],
                             "budget": MM_BUDGET, "budget_recall": b.get("recall"), "budget_precision": b.get("precision")})
        else:
            t = e["result"]
            for m, v in t["methods"].items():
                b = v["budgets"].get("0.01", {})
                rows.append({"dataset": ds, "unit": e["unit"], "method": m, "method_label": METHODS[m]["short"],
                             "labels_used": METHODS[m]["labels_used"], "roc_auc": v["roc_auc"], "roc_auc_ci": v["roc_auc_ci"],
                             "ap": v["ap"], "ap_ci": v["ap_ci"], "prevalence": t["ap_random_baseline"], "test_n": t["test"]["rows"],
                             "test_pos": t["test"]["positives"], "budget": 0.01, "budget_recall": b.get("recall"),
                             "budget_precision": b.get("precision")})
    return rows


def build_comparison(result: dict) -> list:
    """데이터셋마다 우리 방법 · 지도 기준선 · 자명 기준선(금액만)을 ROC 와 PR AUC 둘 다로 나란히 — '자명 기준선을 넘나'를 두 지표로 판정한다."""
    out = []
    for ds in DATASET_ORDER:
        e = result["datasets"].get(ds)
        if not e or e.get("status") != "ok":
            continue
        if ds == "sparkov_mm":
            t = e["result"]["test"]
            ours, sup, triv = t["methods"]["detector_level"], t["methods"]["logreg"], t["methods"].get("mean_amount")
            ours_label, triv_label, base = "탐지기 (c) 운영 점수(코드 수정 없음)", "평균 금액만", t["ap_random_baseline"]
            ops = t.get("operating_points", {})
            extra = {"suspend_test": {k: ops.get("suspend", {}).get(k) for k in ("flagged", "tp", "fp")}}
            allm = e["result"].get("all_months_detector_only", {}).get("operating_points", {})
            extra["suspend_all_months"] = {k: allm.get("suspend", {}).get(k) for k in ("flagged", "tp", "fp")}
        else:
            t = e["result"]
            ours, sup, triv = t["methods"]["robust_z_iforest"], t["methods"]["logreg"], t["methods"].get("amount_only")
            ours_label, triv_label, base = "강건 z + IF (우리 방법)", "금액만", t["ap_random_baseline"]
            extra = {}
        row = {"dataset": ds, "nature": NATURE.get(ds), "unit": e["unit"], "bootstrap_unit": BOOT_UNIT.get(ds), "pr_baseline": base,
               "ours": {"label": ours_label, "roc": ours["roc_auc"], "roc_ci": ours["roc_auc_ci"], "ap": ours["ap"], "ap_ci": ours["ap_ci"]},
               "supervised": {"label": "로지스틱 회귀(지도, 라벨 사용)", "roc": sup["roc_auc"], "ap": sup["ap"]},
               "trivial": ({"label": triv_label, "roc": triv["roc_auc"], "ap": triv["ap"]} if triv else None),
               "beats_trivial_roc": (ours["roc_auc"] > triv["roc_auc"]) if triv else None,
               "beats_trivial_pr": (ours["ap"] > triv["ap"]) if triv else None,
               "beats_random_pr": ours["ap"] > base if base is not None else None,
               "pr_ratio_vs_supervised": round(ours["ap"] / sup["ap"], 4) if sup["ap"] else None,
               "license_deck_ok": ds != "baf", **extra}
        out.append(row)
    return out


# ── 그림 (matplotlib Agg · Noto Sans CJK KR) ─────────────────

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]  # docs/ai 의 다른 그림과 같은 순서
INK, INK2, GRID, MUTED = "#0b0b0b", "#52514e", "#e6e5e1", "#898781"
METHOD_COLOR = {"robust_z_iforest": SERIES[0], "logreg": SERIES[1], "amount_only": SERIES[2], "robust_z_rule": SERIES[3],
                "detector_level": SERIES[0], "detector_anomaly_pct": SERIES[0], "mean_amount": SERIES[2], "detector_rule": SERIES[3]}
DS_LABEL = {"creditcard": "creditcard (ULB, 거래)", "sparkov": "Sparkov (거래)", "sparkov_mm": "Sparkov (가맹점-월, 탐지기 그대로)",
            "paysim": "PaySim (송금)", "baf": "BAF (계좌 개설 신청)"}
_FONT = {"name": None, "done": False}


def plot_setup():
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager
    from matplotlib import pyplot as plt
    if not _FONT["done"]:
        for p in sorted(Path("/usr/share/fonts/opentype/noto").glob("NotoSansCJK*.ttc")):
            try:
                font_manager.fontManager.addfont(str(p))
            except Exception:  # noqa: BLE001
                pass
        names = {f.name for f in font_manager.fontManager.ttflist}
        _FONT["name"] = next((n for n in ("Noto Sans CJK KR", "Noto Serif CJK KR") if n in names), None)
        _FONT["done"] = True
        if _FONT["name"] is None:
            print("경고: Noto Sans CJK KR 글꼴이 없어 기본 글꼴로 그립니다(한글이 깨질 수 있음)", file=sys.stderr)
    plt.rcParams.update({
        "font.family": _FONT["name"] or "DejaVu Sans", "font.size": 9.5, "axes.titlesize": 10.5, "axes.labelsize": 9.5,
        "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
        "legend.frameon": False, "legend.fontsize": 8.5, "figure.dpi": 100, "savefig.dpi": 170, "axes.unicode_minus": False,
        "figure.facecolor": "white", "axes.facecolor": "white", "axes.axisbelow": True,
    })
    return plt


def _fmt_ci(ci: Optional[list]) -> str:
    return f" [{ci[0]:.3f}, {ci[1]:.3f}]" if ci else ""


def _suptitle(fig, text: str) -> None:
    fig.suptitle(text, fontsize=9.5, color=INK2, x=0.01, ha="left")


def fig_roc_pr(result: dict, ds: str, path: Path) -> Optional[Path]:
    e = result["datasets"].get(ds)
    if not e or e.get("status") != "ok":
        return None
    plt = plot_setup()
    t = e["result"]
    methods = [m for m in ("robust_z_iforest", "logreg", "amount_only") if m in t["methods"]]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 5.0))
    for m in methods:
        v = t["methods"][m]
        c = v["curve"]
        lab = METHODS[m]["short"]
        ax1.plot(c["fpr"], c["tpr"], color=METHOD_COLOR[m], lw=1.8, label=f"{lab} · ROC AUC {v['roc_auc']:.3f}{_fmt_ci(v['roc_auc_ci'])}")
        ax2.plot(c["recall"], c["precision"], color=METHOD_COLOR[m], lw=1.8, drawstyle="steps-post",
                 label=f"{lab} · AP {v['ap']:.3f}{_fmt_ci(v['ap_ci'])}")
        b = v["budgets"].get("0.01")
        if b:
            ax1.plot([b["fpr"]], [b["recall"]], marker="o", ms=6, mfc="white", mec=METHOD_COLOR[m], mew=1.4, ls="none", zorder=5)
            ax2.plot([b["recall"]], [b["precision"]], marker="o", ms=6, mfc="white", mec=METHOD_COLOR[m], mew=1.4, ls="none", zorder=5)
    ax1.plot([0, 1], [0, 1], color=GRID, lw=1, ls="--")
    ax1.set_xscale("symlog", linthresh=0.01)
    ax1.set_xlim(0, 1.0)
    ax1.set_xlabel("위양성률 FPR (0.01 아래는 선형, 위는 로그 눈금)")
    ax1.set_ylabel("재현율 TPR")
    ax1.set_title("ROC — 동그라미 = 경보 예산 상위 1%", loc="left", color=INK)
    prev = t["ap_random_baseline"]
    ax2.axhline(prev, color=MUTED, lw=1, ls="--")
    ax2.set_xlabel("재현율")
    ax2.set_ylabel("정밀도")
    ax2.set_title(f"PR(정밀도-재현율) — 점선 = 무작위 기준선(유병률 {prev:.4f})", loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.set_ylim(-0.02, 1.05)
        ax.legend(loc="upper left", bbox_to_anchor=(0.0, -0.17), fontsize=7.8)
    ax2.set_xlim(-0.02, 1.02)
    te = t["test"]
    _suptitle(fig, f"외부 벤치마크 {DS_LABEL[ds]} — 다른 도메인, 방법 참고(우리 성능 아님) · 시험 {te['rows']:,}건 중 양성 {te['positives']:,} · {t['split']['method']} · [ ] = 95% 부트스트랩 CI")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def fig_summary(result: dict, path: Path) -> Optional[Path]:
    rows = result.get("summary") or []
    if not rows:
        return None
    plt = plot_setup()
    ds_list = [d for d in DATASET_ORDER if any(r["dataset"] == d for r in rows)]
    groups = [("우리 방법 — 강건 z + IF (라벨 미사용) · 가맹점-월은 탐지기 (c)", {"robust_z_iforest", "detector_level"}),
              ("지도 기준선 — 로지스틱 회귀 (라벨 사용)", {"logreg"}), ("자명 기준선 — 금액만", {"amount_only", "mean_amount"})]
    fig, axes = plt.subplots(1, 2, figsize=(11, 0.95 * len(ds_list) + 1.9), sharey=True)
    offs = [-0.24, 0.0, 0.24]
    for ax, key, title, lo_x in ((axes[0], "roc_auc", "ROC AUC (점선 0.5 = 무작위)", 0.3), (axes[1], "ap", "PR AUC = AP (회색 눈금 = 유병률 = 무작위)", 0.0)):
        if key == "ap":
            for di, d in enumerate(ds_list):
                prev = next(r["prevalence"] for r in rows if r["dataset"] == d)
                ax.plot([prev, prev], [di - 0.38, di + 0.38], color=MUTED, lw=1.2, zorder=1)
        else:
            ax.axvline(0.5, color=MUTED, lw=1, ls="--", zorder=1)
        for gi, (glab, ms) in enumerate(groups):
            color = SERIES[gi]
            for di, d in enumerate(ds_list):
                r = next((r for r in rows if r["dataset"] == d and r["method"] in ms), None)
                if r is None or r[key] is None:
                    continue
                x = r[key]
                ci = r[f"{key}_ci"] or [x, x]
                yv = di + offs[gi]
                ax.plot([ci[0], ci[1]], [yv, yv], color=color, lw=1.6, solid_capstyle="round", zorder=2)
                ax.plot([x], [yv], "o", ms=6.5, color=color, mec="white", mew=1.0, zorder=3,
                        label=glab if (ax is axes[0] and di == next(i for i, dd in enumerate(ds_list) if any(rr["dataset"] == dd and rr["method"] in ms for rr in rows))) else None)
                ax.text(max(ci[1], x) + 0.012, yv, f"{x:.3f}", fontsize=7.4, color=INK2, ha="left", va="center")
        ax.set_title(title, loc="left", color=INK)
        ax.set_xlim(lo_x, 1.08)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(range(len(ds_list)))
    axes[0].set_yticklabels([DS_LABEL[d] for d in ds_list])
    axes[0].set_ylim(len(ds_list) - 0.5, -0.5)  # 위에서부터 DATASET_ORDER
    fig.legend(loc="upper left", bbox_to_anchor=(0.01, 0.93), ncol=3, fontsize=7.8)
    _suptitle(fig, "외부 라벨 벤치마크 요약 — 다른 도메인, 방법의 일반 성능 참고(대구 증명지갑 성능 아님) · 시험 집합 · 가로 막대 = 95% 부트스트랩 CI")
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    fig.savefig(path)
    plt.close(fig)
    return path


def fig_confusion(result: dict, path: Path) -> Optional[Path]:
    """경보 예산 1% 의 혼동행렬: 데이터셋 × (우리 방법, 지도 기준선)."""
    ds_list = [d for d in ("creditcard", "sparkov", "paysim", "baf") if result["datasets"].get(d, {}).get("status") == "ok"]
    if not ds_list:
        return None
    plt = plot_setup()
    from matplotlib.colors import LinearSegmentedColormap
    cmap = LinearSegmentedColormap.from_list("blue", ["#f4f8fd", "#2a78d6"])
    ms = ["robust_z_iforest", "logreg"]
    fig, axes = plt.subplots(len(ds_list), 2, figsize=(7.4, 2.35 * len(ds_list) + 0.6), squeeze=False)
    for i, d in enumerate(ds_list):
        t = result["datasets"][d]["result"]
        for j, m in enumerate(ms):
            ax = axes[i][j]
            b = t["methods"][m]["budgets"]["0.01"]
            M = np.array([[b["tp"], b["fn"]], [b["fp"], b["tn"]]], dtype=float)
            # 칸마다 행(실제 부류) 안의 비율로 색칠 — 음성 칸이 양성 칸을 덮지 않게
            frac = M / np.maximum(M.sum(axis=1, keepdims=True), 1)
            ax.imshow(frac, cmap=cmap, vmin=0, vmax=1)
            labels = [["TP", "FN"], ["FP", "TN"]]
            for a in range(2):
                for c in range(2):
                    ax.text(c, a, f"{labels[a][c]}\n{int(M[a, c]):,}\n({frac[a, c]:.1%})", ha="center", va="center", fontsize=8,
                            color="white" if frac[a, c] > 0.6 else INK)
            ax.set_xticks([0, 1]); ax.set_xticklabels(["경보", "통과"])
            ax.set_yticks([0, 1]); ax.set_yticklabels(["사기", "정상"])
            ax.grid(False)
            ax.set_title(f"{DS_LABEL[d]} · {METHODS[m]['short']}\n정밀도 {b['precision']:.3f} · 재현율 {b['recall']:.3f}", fontsize=8.6, loc="left", color=INK)
    _suptitle(fig, "경보 예산 상위 1% 혼동행렬 — 다른 도메인, 방법 참고(우리 성능 아님) · 색 = 실제 부류 안의 비율")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def fig_merchant_month(result: dict, path: Path) -> Optional[Path]:
    e = result["datasets"].get("sparkov_mm")
    if not e or e.get("status") != "ok":
        return None
    plt = plot_setup()
    t = e["result"]["test"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4.3))
    spec = [("detector_level", dict(lw=1.9)), ("detector_anomaly_pct", dict(lw=1.5, ls=(0, (4, 2)))), ("logreg", dict(lw=1.9)), ("mean_amount", dict(lw=1.6))]
    for m, st in spec:
        v = t["methods"][m]
        c = v["curve"]
        lab = MM_METHODS[m]["short"]
        ax1.plot(c["fpr"], c["tpr"], color=METHOD_COLOR[m], label=f"{lab} · ROC AUC {v['roc_auc']:.3f}", **st)
        ax2.plot(c["recall"], c["precision"], color=METHOD_COLOR[m], drawstyle="steps-post", label=f"{lab} · AP {v['ap']:.3f}", **st)
    marks = {"suspend": "o", "review": "s", "if_only": "D"}
    for op, mk in marks.items():
        o = t["operating_points"][op]
        ax1.plot([o["fpr"]], [o["recall"]], marker=mk, ms=7, mfc="white", mec=INK, mew=1.2, ls="none", label=f"탐지기 운영점: {o['label']}", zorder=5)
        ax2.plot([o["recall"]], [o["precision"]], marker=mk, ms=7, mfc="white", mec=INK, mew=1.2, ls="none", zorder=5)
    ax1.plot([0, 1], [0, 1], color=GRID, lw=1, ls="--")
    ax1.set_xlabel("위양성률 FPR"); ax1.set_ylabel("재현율 TPR")
    ax1.set_title("ROC — 시험 월", loc="left", color=INK)
    prev = t["prevalence"]
    ax2.axhline(prev, color=MUTED, lw=1, ls="--")
    ax2.set_xlabel("재현율"); ax2.set_ylabel("정밀도")
    ax2.set_title(f"PR — 시험 월 · 점선 = 무작위 기준선(유병률 {prev:.3f})", loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.set_xlim(-0.02, 1.02); ax.set_ylim(-0.02, 1.05)
    ax1.legend(loc="lower right", fontsize=7.2)
    ax2.legend(loc="upper right", fontsize=7.2)
    _suptitle(fig, f"Sparkov 가맹점-월(탐지기 app/fraud.py 그대로) — 양성 = 도난 카드 결제 {t['label_k']}건 이상(가맹점 공모 아님) · 시험 {t['months']}개월 "
                   f"{t['n']:,}건 중 양성 {t['positives']} · 다른 도메인, 우리 성능 아님")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def make_figures(result: dict, fig_dir: Path) -> list:
    fig_dir.mkdir(parents=True, exist_ok=True)
    made = [
        fig_roc_pr(result, "creditcard", fig_dir / "external_roc_pr.png"),
        fig_roc_pr(result, "sparkov", fig_dir / "external_roc_pr_sparkov.png"),
        fig_summary(result, fig_dir / "external_summary.png"),
        fig_confusion(result, fig_dir / "external_confusion.png"),
        fig_merchant_month(result, fig_dir / "external_merchant_month.png"),
    ]
    return [str(p.relative_to(ROOT)) if p and p.is_relative_to(ROOT) else str(p) for p in made if p]


def main(argv: Optional[list] = None) -> int:
    import os
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=os.environ.get("EXTDATA_DIR"), help="외부 데이터 폴더 (기본: 환경변수 EXTDATA_DIR)")
    ap.add_argument("--datasets", default=",".join(DATASET_ORDER), help=f"쉼표 구분: {','.join(DATASET_ORDER)}")
    ap.add_argument("--download", action="store_true", help="없는 데이터셋만 받고 끝낸다(이미 있으면 재사용)")
    ap.add_argument("--seeds", type=int, default=5, help="Isolation Forest random_state 개수 (0..N−1, 설계 6.3: 5)")
    ap.add_argument("--bootstrap", type=int, default=1000, help="부트스트랩 횟수")
    ap.add_argument("--max-rows", type=int, default=None, help="거래 단위 데이터셋을 이 행 수로 층화 부분표본(빠른 확인용)")
    ap.add_argument("--cv-folds", type=int, default=5, help="creditcard 2차 분할 층화 k겹 (0 이면 생략)")
    ap.add_argument("--mm-months", type=int, default=None, help="sparkov_mm 을 앞쪽 몇 개월만(빠른 확인용, 마지막 1개월은 시험)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "ai" / "external.json"))
    ap.add_argument("--fig-dir", default=str(ROOT / "docs" / "ai" / "fig"), help="그림 폴더 ('none' 이면 그리지 않음)")
    ap.add_argument("--plot-only", action="store_true", help="--out 의 JSON 에서 그림만 다시 그린다(데이터 불필요)")
    ap.add_argument("--verify-download", default=None, metavar="DIR",
                    help="인증 없는 경로로 DIR(저장소 밖)에 다시 받아 --data-dir 의 파일과 sha256 을 대조하고 --acquisition 에 기록한 뒤 끝낸다")
    ap.add_argument("--acquisition", default=str(ROOT / "docs" / "ai" / "external_acquisition.json"),
                    help="취득 경로 대조 기록(JSON). 있으면 평가 결과의 acquisition 으로 옮긴다")
    a = ap.parse_args(argv)

    out = Path(a.out)
    if a.plot_only:
        result = json.loads(out.read_text(encoding="utf-8"))
        print("\n".join(make_figures(result, Path(a.fig_dir))))
        return 0
    if not a.data_dir:
        ap.error("데이터 폴더를 --data-dir 또는 환경변수 EXTDATA_DIR 로 지정하세요 (저장소 밖)")
    data_dir = Path(a.data_dir).resolve()
    if data_dir == ROOT or ROOT in data_dir.parents:
        ap.error("데이터 폴더는 저장소 밖에 두세요")
    datasets = [d.strip() for d in a.datasets.split(",") if d.strip()]
    bad = [d for d in datasets if d not in DATASETS]
    if bad:
        ap.error(f"알 수 없는 데이터셋: {bad}")
    if a.download:
        rep = download(data_dir, datasets)
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0 if all(r["status"] != "실패" for r in rep) else 1
    if a.verify_download:
        vdir = Path(a.verify_download).resolve()
        if vdir == ROOT or ROOT in vdir.parents:
            ap.error("--verify-download 폴더는 저장소 밖에 두세요")
        acq = verify_download(data_dir, vdir)
        Path(a.acquisition).write_text(json.dumps(acq, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps({k: {"status": v["status"], "identical": v["identical"]} for k, v in acq["sources"].items()}, ensure_ascii=False))
        return 0 if all(v["identical"] for v in acq["sources"].values()) else 1
    result = run(data_dir, datasets, seeds=a.seeds, n_boot=a.bootstrap, max_rows=a.max_rows, cv_folds=a.cv_folds, mm_months=a.mm_months)
    acq_path = Path(a.acquisition)
    if acq_path.is_file():
        result["acquisition"] = json.loads(acq_path.read_text(encoding="utf-8"))
        result["acquisition"]["source_file"] = str(acq_path.relative_to(ROOT)) if acq_path.is_relative_to(ROOT) else str(acq_path)
    if a.fig_dir != "none":
        result["figures"] = make_figures(result, Path(a.fig_dir))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"저장: {out} ({result['seconds_total']}초)")
    for r in result["summary"]:
        log(f"  {r['dataset']:<11} {r['method_label']:<22} ROC {r['roc_auc']} {r['roc_auc_ci']} · AP {r['ap']} {r['ap_ci']} (유병률 {r['prevalence']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

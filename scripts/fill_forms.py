"""공식 서식(붙임1~4 hwpx)에서 붙임1~3만 남기고, 알고 있는 칸(공모주제·과제명)을 채운다.

  .venv/bin/python scripts/fill_forms.py
입력: docs/forms/원본_붙임1-4_참가제출서류.hwpx (im-challenge.com 공식 서식)
출력: docs/forms/붙임1-3_참가신청서류_작성본.hwpx

팀명·팀원 인적사항·동의 여부·날짜·서명은 채우지 않는다(개인정보이고 서명 날짜와 맞아야 한다).
한글 호환을 위해 XML을 통째로 다시 쓰지 않고 필요한 부분만 고친다.
"""
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "forms" / "원본_붙임1-4_참가제출서류.hwpx"
OUT = ROOT / "docs" / "forms" / "붙임1-3_참가신청서류_작성본.hwpx"
TITLE = "대구 증명지갑: 낙인 없는 복지 집행을 위한 블록체인 신뢰 인프라"
TOPIC = "❺ 블록체인 기반 신뢰 인프라"


def top_level_paragraph_starts(xml: str) -> list:
    """<hs:sec> 바로 아래 문단의 시작 위치. 표 안의 문단은 건너뛴다."""
    starts, depth = [], 0
    for m in re.finditer(r"<hp:p\b[^>]*?(/?)>|</hp:p>", xml):
        if m.group(0).startswith("</"):
            depth -= 1
        elif m.group(1) == "/":
            if depth == 0:
                starts.append(m.start())
        else:
            if depth == 0:
                starts.append(m.start())
            depth += 1
    return starts


def edit_section(xml: str) -> str:
    # 1) 공모주제 ❺ 체크
    before = f"<hp:t>□ {TOPIC}</hp:t>"
    if xml.count(before) != 1:
        sys.exit("공모주제 ❺ 체크박스를 찾지 못했습니다. 서식이 바뀌었는지 확인하세요.")
    xml = xml.replace(before, f"<hp:t>■ {TOPIC}</hp:t>")

    # 2) 과제명: '과제명' 라벨 다음 셀의 빈 run에 제목을 넣고, 줄 배치 캐시는 지워 한글이 다시 계산하게 한다
    label = xml.index("<hp:t>과제명</hp:t>")
    cell = xml.index("<hp:tc", label)
    cell_end = xml.index("</hp:tc>", cell)
    seg = xml[cell:cell_end]
    if 'colAddr="1" rowAddr="1"' not in seg or '<hp:run charPrIDRef="14"/>' not in seg:
        sys.exit("과제명 입력 칸 구조가 예상과 다릅니다.")
    seg = seg.replace('<hp:run charPrIDRef="14"/>', f'<hp:run charPrIDRef="14"><hp:t>{TITLE}</hp:t></hp:run>', 1)
    seg = re.sub(r"<hp:linesegarray>.*?</hp:linesegarray>", "", seg, count=1, flags=re.S)
    xml = xml[:cell] + seg + xml[cell_end:]

    # 3) 붙임4(제안요약서) 문단부터 끝까지 제거 — 붙임4는 별도 파일로 제출한다
    starts = top_level_paragraph_starts(xml)
    cut = next(s for s in starts if "붙임 4" in xml[s:s + 4000] and xml.find("붙임 4", s) < (starts[starts.index(s) + 1] if starts.index(s) + 1 < len(starts) else len(xml)))
    close = xml.rindex("</hs:sec>")
    xml = xml[:cut] + xml[close:]
    return xml


def edit_preview(text: str) -> str:
    cut = text.find("<붙임 4")
    if cut > 0:
        text = text[:cut].rstrip() + "\r\n"
    return text.replace(f"□ {TOPIC}", f"■ {TOPIC}").replace("<과제명><>", f"<과제명><{TITLE}>")


def main() -> None:
    if not SRC.exists():
        sys.exit(f"원본 서식이 없습니다: {SRC}")
    with zipfile.ZipFile(SRC) as zin:
        names = zin.namelist()
        if names[0] != "mimetype" or zin.getinfo("mimetype").compress_type != zipfile.ZIP_STORED:
            sys.exit("원본 hwpx의 mimetype 항목이 규칙과 다릅니다.")
        data = {n: zin.read(n) for n in names}
        infos = {n: zin.getinfo(n) for n in names}

    section = edit_section(data["Contents/section0.xml"].decode("utf-8"))
    ET.fromstring(section.encode("utf-8"))  # 잘못된 XML이면 여기서 멈춘다
    data["Contents/section0.xml"] = section.encode("utf-8")
    if "Preview/PrvText.txt" in data:
        data["Preview/PrvText.txt"] = edit_preview(data["Preview/PrvText.txt"].decode("utf-8")).encode("utf-8")

    with zipfile.ZipFile(OUT, "w") as zout:
        for n in names:  # 원본 순서 유지, mimetype은 맨 앞·무압축
            zi = zipfile.ZipInfo(n, date_time=infos[n].date_time)
            zi.compress_type = zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = infos[n].external_attr
            zout.writestr(zi, data[n])
    print(f"→ {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

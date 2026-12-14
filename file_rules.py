"""
결과 파일 이름·위치 규칙 (한 곳에서 관리)

크롤러(crawl_utils.py)와 병합 스크립트(merge_Kim_and_Chang.py, merge_all.py)가 함께 씀.
병합 스크립트는 Actions의 finalize job(Selenium 없음)에서 돌기 때문에,
이 파일은 파이썬 기본 기능(os, re, json, datetime)만 사용함.

파일 이름 규칙
    data/YYYY-MM-DD/{로펌}_YYMMDD.csv            오늘 첫 실행
    data/YYYY-MM-DD/{로펌}_YYMMDD_HHMM.csv       같은 날 두 번째 실행부터
    data/YYYY-MM-DD/{로펌}_YYMMDD[_HHMM]_no1.csv 김앤장 분할 파일
    (각 CSV 옆에 같은 이름의 .status.json)
"""
import json
import os
import re
from datetime import datetime

DATA_DIR = "data"

# 로펌 파일 접두어 → 회사명 (통합 파일과 경고 메시지에 사용)
FIRMS = {
    "Kim_and_Chang": "김앤장",
    "BKL": "태평양",
    "Lee_Ko": "광장",
    "Shin_Kim": "세종",
    "Hwawoo": "화우",
}
ALL_PREFIX = "All_Lawfirms"   # 5개 로펌 통합 파일 접두어


# ---------------------------------------------------------------- 이번 실행
def run_info():
    """
    이번 실행의 (날짜 폴더 'YYYY-MM-DD', 'YYMMDD', 실행 꼬리표).
    - Actions에서는 prepare job이 정한 RUN_DATE / RUN_SUFFIX를 모든 job이 똑같이 씀
      (오늘 첫 실행이면 RUN_SUFFIX="", 같은 날 두 번째부터는 "_HHMM")
    - 로컬 실행처럼 값이 없으면 날짜는 오늘, 꼬리표는 None (= 쓰는 쪽이 상황에 맞게 판단)
    """
    date_folder = os.environ.get("RUN_DATE") or datetime.now().strftime("%Y-%m-%d")
    run_suffix = os.environ.get("RUN_SUFFIX")
    if run_suffix and not re.fullmatch(r"_\d{4}", run_suffix):
        raise ValueError(f"RUN_SUFFIX 형식이 올바르지 않습니다: {run_suffix!r} (예: _1625)")
    return date_folder, yymmdd(date_folder), run_suffix


def yymmdd(date_folder):
    """'2026-12-10' → '261210'"""
    return date_folder.replace("-", "")[2:]


def stem(prefix, date_folder, run_suffix="", part=None):
    """확장자 뺀 파일 경로. 예: data/2026-12-10/BKL_261210_1625 , .../Kim_and_Chang_261210_no3"""
    tail = f"_{part}" if part else ""
    return os.path.join(DATA_DIR, date_folder, f"{prefix}_{yymmdd(date_folder)}{run_suffix}{tail}")


# ---------------------------------------------------------------- 파일 이름 패턴
def result_pattern(prefix):
    """최종 결과 파일: {prefix}_YYMMDD.csv / {prefix}_YYMMDD_HHMM.csv (분할 파일 _no1 등은 제외)"""
    return re.compile(rf"^{re.escape(prefix)}_(\d{{6}})(?:_(\d{{4}}))?\.csv$")


def part_pattern(prefix):
    """분할 파일: {prefix}_YYMMDD[_HHMM]_noN.csv"""
    return re.compile(rf"^{re.escape(prefix)}_(\d{{6}})(?:_(\d{{4}}))?_no(\d+)\.csv$")


def _run_order(hhmm):
    """같은 날 실행 순서: 꼬리표 없는 파일이 첫 실행"""
    return hhmm or "0000"


def date_folders(before=None):
    """data 아래 날짜 폴더 목록(오름차순). before를 주면 그보다 이전 날짜만"""
    try:
        names = sorted(f for f in os.listdir(DATA_DIR) if os.path.isdir(os.path.join(DATA_DIR, f)))
    except FileNotFoundError:
        return []
    return [f for f in names if before is None or f < before]


# ---------------------------------------------------------------- 이전 결과 찾기
def find_latest_result(prefix, before_folder):
    """before_folder(YYYY-MM-DD)보다 이전 날짜 중, 해당 로펌 결과 파일이 있는 가장 최근 폴더의
    가장 마지막 실행 파일 경로. 없으면 None."""
    pat = result_pattern(prefix)
    for f in reversed(date_folders(before_folder)):
        runs = [(_run_order(m.group(2)), m.group(0))
                for m in map(pat.match, os.listdir(os.path.join(DATA_DIR, f))) if m]
        if runs:
            return os.path.join(DATA_DIR, f, max(runs)[1])
    return None


def latest_run(prefixes, use_parts=False):
    """로컬 실행용: 주어진 로펌들의 파일이 있는 가장 최근 (날짜 폴더, 실행 꼬리표).
    use_parts=True면 분할 파일(_noN) 기준. 없으면 (None, None)"""
    pats = [(part_pattern if use_parts else result_pattern)(p) for p in prefixes]
    for f in reversed(date_folders()):
        runs = [m.group(2) or "" for name in os.listdir(os.path.join(DATA_DIR, f))
                for pat in pats for m in [pat.match(name)] if m]
        if runs:
            latest = max(runs, key=_run_order)
            return f, (f"_{latest}" if latest else "")
    return None, None


# ---------------------------------------------------------------- 상태 파일
def read_status(path_stem):
    """{stem}.status.json 내용(dict). 파일이 없으면 None"""
    path = path_stem + ".status.json"
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def describe_status(status):
    """상태 파일 내용을 한 줄 설명으로. 완료면 None"""
    if status is None:
        return "상태 파일 없음 (job이 중간에 종료됨)"
    if status.get("running"):
        return f"실행 중 상태로 끝남 (job이 강제 종료됨, 시작 {status.get('started_at')})"
    if not status.get("complete"):
        return (f"실패 단위 {status.get('failed_units')}, "
                f"건너뛴 인원 {len(status.get('skipped_people', []))}명")
    return None
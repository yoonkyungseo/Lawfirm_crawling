"""
김앤장 분할 결과 병합 + 신규(Y)/퇴사(Out) 판정

    python merge_Kim_and_Chang.py --parts 10

- 이번 실행의 분할 파일을 합치고 url 기준 중복 제거
    오늘 첫 실행        : Kim_and_Chang_YYMMDD_no1.csv ~ _no10.csv      → Kim_and_Chang_YYMMDD.csv
    같은 날 두 번째부터 : Kim_and_Chang_YYMMDD_HHMM_no1.csv ~ _no10.csv → Kim_and_Chang_YYMMDD_HHMM.csv
- 이번 실행 날짜보다 이전의 가장 최근 병합본과 비교해 new 컬럼 채움
  (같은 날 여러 번 돌려도 지난번 정기 실행과 비교)
- 분할 수집 중 하나라도 미완료면 퇴사자(Out)를 판정하지 않음
  (일부만 수집된 상태에서 판정하면 재직자가 대량으로 Out 처리되기 때문)

※ Actions의 finalize job은 pandas만 설치하므로 crawl_utils(Selenium 필요)를 불러오지 않고 같은 규칙을 여기 둠
"""
import argparse
import json
import os
import re
import sys

import pandas as pd

BASE = "data"
PREFIX = "Kim_and_Chang"
MERGED_RE = re.compile(rf"^{PREFIX}_(\d{{6}})(?:_(\d{{4}}))?\.csv$")              # 병합본
PART_RE = re.compile(rf"^{PREFIX}_(\d{{6}})(?:_(\d{{4}}))?_no(\d+)\.csv$")          # 분할 파일


def folders(before=None):
    out = sorted(f for f in os.listdir(BASE) if os.path.isdir(os.path.join(BASE, f)))
    return [f for f in out if before is None or f < before]


def this_run():
    """이번 실행의 (날짜 폴더, 실행 꼬리표).
    Actions: prepare job이 정한 RUN_DATE / RUN_SUFFIX.
    로컬: 분할 파일이 있는 가장 최근 폴더에서 가장 늦은 실행."""
    run_date = os.environ.get("RUN_DATE")
    run_suffix = os.environ.get("RUN_SUFFIX")
    if run_date and run_suffix is not None:
        return run_date, run_suffix
    for f in reversed(folders()):
        runs = [m.group(2) or "" for m in map(PART_RE.match, os.listdir(os.path.join(BASE, f))) if m]
        if runs:
            latest = max(runs, key=lambda r: r or "0000")
            return f, (f"_{latest}" if latest else "")
    return None, None


def previous_merged(before_folder):
    """before_folder보다 이전 날짜 중 병합본이 있는 가장 최근 폴더의 가장 마지막 실행 병합본"""
    for f in reversed(folders(before_folder)):
        runs = [(m.group(2) or "0000", m.group(0))
                for m in map(MERGED_RE.match, os.listdir(os.path.join(BASE, f))) if m]
        if runs:
            return os.path.join(BASE, f, max(runs)[1])
    return None


def check_parts(stem, parts):
    """기대한 분할 파일이 모두 있고 완료됐는지 확인. 문제 목록 반환"""
    problems = []
    for i in range(1, parts + 1):
        tag = f"no{i}"
        path = f"{stem}_{tag}"
        if not os.path.exists(path + ".csv"):
            problems.append(f"{tag}: CSV 없음 (job이 중간에 종료됨)")
            continue
        if not os.path.exists(path + ".status.json"):
            problems.append(f"{tag}: 상태 파일 없음 (job이 중간에 종료됨)")
            continue
        with open(path + ".status.json", encoding="utf-8") as f:
            st = json.load(f)
        if st.get("running"):
            problems.append(f"{tag}: 실행 중 상태로 끝남 (job이 강제 종료됨, 시작 {st.get('started_at')})")
        elif not st.get("complete"):
            problems.append(f"{tag}: 실패 구분 {st.get('failed_units')}, "
                            f"건너뛴 인원 {len(st.get('skipped_people', []))}명")
    return problems


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", type=int, default=10, help="분할 수 (no1 ~ noN)")
    args = parser.parse_args()

    folder, run_suffix = this_run()
    if folder is None:
        print("::error::병합할 김앤장 분할 파일이 없습니다.")
        sys.exit(1)
    yymmdd = folder.replace("-", "")[2:]
    stem = os.path.join(BASE, folder, f"{PREFIX}_{yymmdd}{run_suffix}")

    part_files = sorted(f"{stem}_no{i}.csv" for i in range(1, args.parts + 1)
                        if os.path.exists(f"{stem}_no{i}.csv"))
    if not part_files:
        print(f"::error::이번 실행({folder}{run_suffix or ', 첫 실행'})의 김앤장 분할 파일이 없습니다.")
        sys.exit(1)
    combined = pd.concat([pd.read_csv(p) for p in part_files], ignore_index=True)
    cur = combined.drop_duplicates(subset=["url"], keep="first").copy()
    print(f"[{folder}{run_suffix}] 분할 파일 {len(part_files)}개, 중복 제거 전 {len(combined)}명 → 후 {len(cur)}명")

    problems = check_parts(stem, args.parts)
    for p in problems:
        print(f"::warning::김앤장 {p}")
    complete = not problems

    prev_path = previous_merged(folder)
    if prev_path is None:
        print("비교할 이전 병합본이 없어 new 컬럼을 '-'로 채웁니다.")
        cur["new"] = "-"
        save_df = cur
    else:
        old = pd.read_csv(prev_path)
        print(f"이전 병합본: {prev_path} (총 {len(old)}명, 그중 Out {int((old['new'] == 'Out').sum())}명)")
        old_active = old.loc[old["new"] != "Out"].copy()
        old_urls = set(old_active["url"].astype(str))
        cur_urls = set(cur["url"].astype(str))

        cur["new"] = cur["url"].astype(str).map(lambda u: "-" if u in old_urls else "Y")
        missing = old_active.loc[~old_active["url"].astype(str).isin(cur_urls)].copy()

        if complete:
            missing["new"] = "Out"
            print(f"신규 {int((cur['new'] == 'Y').sum())}명, 퇴사 {len(missing)}명")
        else:
            # 수집이 덜 됐으므로 이번에 안 보인 사람을 퇴사로 단정하지 않고 표시만 해 둠
            missing["new"] = "확인필요"
            print(f"::warning::수집 미완료로 퇴사 판정을 생략했습니다. 이전 명단에만 있는 {len(missing)}명은 "
                  f"'확인필요'로 남깁니다.")
        save_df = pd.concat([cur, missing], ignore_index=True)

    out_path = f"{stem}.csv"
    save_df.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"저장 완료: {out_path} ({len(save_df)}행)")


if __name__ == "__main__":
    main()

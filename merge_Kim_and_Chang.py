"""
김앤장 분할 결과 병합 + 신규(Y)/퇴사(Out) 판정

    python merge_Kim_and_Chang.py --parts 10

- 가장 최근 수집 폴더(data/YYYY-MM-DD)의 Kim_and_Chang_YYMMDD_no*.csv를 합치고 url 기준 중복 제거
- 직전 병합본(Kim_and_Chang_YYMMDD.csv)과 비교해 new 컬럼 채움
- 분할 수집 중 하나라도 미완료면 퇴사자(Out)를 판정하지 않음
  (일부만 수집된 상태에서 판정하면 재직자가 대량으로 Out 처리되기 때문)
"""
import argparse
import glob
import json
import os
import sys

import pandas as pd

BASE = "data"


def short_date(folder):
    return folder.replace("-", "")[2:]


def latest_crawl_folder():
    folders = sorted(f for f in os.listdir(BASE) if os.path.isdir(os.path.join(BASE, f)))
    for f in reversed(folders):
        if glob.glob(os.path.join(BASE, f, f"Kim_and_Chang_{short_date(f)}_no*.csv")):
            return f
    return None


def previous_merged(before_folder):
    folders = sorted(f for f in os.listdir(BASE)
                     if os.path.isdir(os.path.join(BASE, f)) and f < before_folder)
    for f in reversed(folders):
        path = os.path.join(BASE, f, f"Kim_and_Chang_{short_date(f)}.csv")
        if os.path.exists(path):
            return path
    return None


def check_parts(folder, parts):
    """기대한 분할 파일이 모두 있고 완료됐는지 확인. 문제 목록 반환"""
    problems = []
    for i in range(1, parts + 1):
        tag = f"no{i}"
        prefix = os.path.join(BASE, folder, f"Kim_and_Chang_{short_date(folder)}_{tag}")
        if not os.path.exists(prefix + ".csv"):
            problems.append(f"{tag}: CSV 없음 (job이 중간에 종료됨)")
            continue
        if not os.path.exists(prefix + ".status.json"):
            problems.append(f"{tag}: 상태 파일 없음 (job이 중간에 종료됨)")
            continue
        with open(prefix + ".status.json", encoding="utf-8") as f:
            st = json.load(f)
        if not st.get("complete"):
            problems.append(f"{tag}: 실패 구분 {st.get('failed_units')}, "
                            f"건너뛴 인원 {len(st.get('skipped_people', []))}명")
    return problems


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", type=int, default=10, help="분할 수 (no1 ~ noN)")
    args = parser.parse_args()

    folder = latest_crawl_folder()
    if folder is None:
        print("::error::병합할 김앤장 분할 파일이 없습니다.")
        sys.exit(1)

    part_files = sorted(glob.glob(os.path.join(BASE, folder, f"Kim_and_Chang_{short_date(folder)}_no*.csv")))
    combined = pd.concat([pd.read_csv(p) for p in part_files], ignore_index=True)
    cur = combined.drop_duplicates(subset=["url"], keep="first").copy()
    print(f"[{folder}] 분할 파일 {len(part_files)}개, 중복 제거 전 {len(combined)}명 → 후 {len(cur)}명")

    problems = check_parts(folder, args.parts)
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

    out_path = os.path.join(BASE, folder, f"Kim_and_Chang_{short_date(folder)}.csv")
    save_df.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"저장 완료: {out_path} ({len(save_df)}행)")


if __name__ == "__main__":
    main()

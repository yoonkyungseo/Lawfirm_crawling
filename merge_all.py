"""
5개 로펌 결과를 하나의 CSV로 합치기

    python merge_all.py --kc-parts 10

- 이번 실행(RUN_DATE + RUN_SUFFIX)의 로펌별 최종 파일을 읽어서 이어 붙임
    김앤장 : Kim_and_Chang_YYMMDD[_HHMM].csv  (분할 파일이 아니라 merge_Kim_and_Chang.py가 만든 병합본)
    나머지 : BKL / Lee_Ko / Shin_Kim / Hwawoo _YYMMDD[_HHMM].csv
- 결과: data/YYYY-MM-DD/All_Lawfirms_YYMMDD[_HHMM].csv
- 이번 실행 결과 파일이 없는 로펌은 빼고 합치고, 빠진 로펌 이름을 경고로 남김
- 파일은 있지만 수집이 미완료인 로펌은 포함하되, 어떤 로펌이 미완료인지 경고로 남김

파일 이름 규칙은 file_rules.py를 씀 (Selenium 없이 pandas만으로 실행 가능)
"""
import argparse
import os
import sys

import pandas as pd

from file_rules import ALL_PREFIX, FIRMS, describe_status, latest_run, read_status, run_info, stem


def this_run():
    """이번 실행의 (날짜 폴더, 실행 꼬리표).
    Actions: prepare job이 정한 RUN_DATE / RUN_SUFFIX.
    로컬: 로펌 결과 파일이 있는 가장 최근 폴더에서 가장 늦은 실행."""
    date_folder, _, run_suffix = run_info()
    if os.environ.get("RUN_DATE") and run_suffix is not None:
        return date_folder, run_suffix
    return latest_run(list(FIRMS))


def firm_problem(prefix, folder, run_suffix, kc_parts):
    """로펌의 이번 수집이 미완료면 이유 문자열, 완료면 None"""
    if prefix == "Kim_and_Chang":  # 김앤장은 분할 job들의 상태를 모두 확인
        problems = []
        for i in range(1, kc_parts + 1):
            part = stem(prefix, folder, run_suffix, f"no{i}")
            if not os.path.exists(part + ".csv"):
                problems.append(f"no{i} 결과 없음")
                continue
            p = describe_status(read_status(part))
            if p:
                problems.append(f"no{i} {p}")
        return " / ".join(problems) or None
    return describe_status(read_status(stem(prefix, folder, run_suffix)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kc-parts", type=int, default=10, help="김앤장 분할 수 (no1 ~ noN)")
    args = parser.parse_args()

    folder, run_suffix = this_run()
    if folder is None:
        print("::error::합칠 로펌 결과 파일이 없습니다.")
        sys.exit(1)
    run_label = f"{folder}{run_suffix}" if run_suffix else f"{folder} 첫 실행"

    frames, missing, incomplete = [], [], []
    print(f"[{run_label}] 로펌별 결과")
    for prefix, name in FIRMS.items():
        path = stem(prefix, folder, run_suffix) + ".csv"
        if not os.path.exists(path):
            missing.append(name)
            print(f"  {name:4} 없음  ({os.path.basename(path)})")
            continue
        df = pd.read_csv(path)
        frames.append(df)
        problem = firm_problem(prefix, folder, run_suffix, args.kc_parts)
        if problem:
            incomplete.append(f"{name}({problem})")
        counts = df["new"].value_counts().to_dict() if "new" in df else {}
        detail = ", ".join(f"{k} {v}" for k, v in counts.items())
        print(f"  {name:4} {len(df):5}행  {'미완료' if problem else '완료'}  [{detail}]")

    if missing:
        print(f"::warning::통합 파일에서 빠진 로펌: {', '.join(missing)} "
              f"(이번 실행 {run_label}의 결과 파일이 없음)")
    if incomplete:
        print(f"::warning::수집이 미완료인 채로 통합에 포함된 로펌: {', '.join(incomplete)}")

    if not frames:
        print("::error::이번 실행에서 합칠 수 있는 로펌 결과가 하나도 없습니다.")
        sys.exit(1)

    # 컬럼 순서는 첫 번째 파일 기준 (5개 로펌 모두 같은 컬럼)
    all_df = pd.concat(frames, ignore_index=True)[list(frames[0].columns)]
    out_path = stem(ALL_PREFIX, folder, run_suffix) + ".csv"
    all_df.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"저장 완료: {out_path} (로펌 {len(frames)}곳, {len(all_df)}행)")


if __name__ == "__main__":
    main()
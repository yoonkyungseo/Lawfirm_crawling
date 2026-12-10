"""
로펌 크롤러 공통 모듈 (BKL, Lee_Ko, Shin_Kim, Hwawoo)

- 드라이버 생성 / 재시작
- 드라이버가 죽은 오류(ReadTimeoutError 등) 판별
- 수집 결과 기록, 중간 저장, 퇴사자 판정, 상태 파일
"""
import json
import os
import re
import sys
import time
import traceback
from collections import defaultdict
from datetime import datetime

import pandas as pd
from selenium import webdriver
from selenium.common.exceptions import InvalidSessionIdException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from urllib3.exceptions import HTTPError as Urllib3HTTPError  # ReadTimeoutError, ProtocolError, MaxRetryError의 부모
from webdriver_manager.chrome import ChromeDriverManager

COLUMNS = ['company', 'name', 'job', 'call', 'email', 'introduction', 'related_fields', 'career', 'education',
           'eligibility', 'awards', 'assessment', 'performance', 'language', 'activity', 'url', 'new']

MAX_PERSON_FAIL = 2       # 같은 사람에서 이만큼 실패하면 건너뜀
PAGE_LOAD_TIMEOUT = 110   # 느린 날을 견디되, Selenium 통신 제한(120초)보다 짧게 → ReadTimeoutError 대신 처리 가능한 TimeoutException
SAVE_EVERY = 20           # 이 인원마다 중간 저장

DEAD_MARKERS = ("chrome not reachable", "session deleted", "disconnected", "invalid session id",
                "no such window", "target window already closed", "tab crashed",
                # 렌더러가 멈춘 상태. 같은 브라우저로 재시도하면 계속 같은 오류가 나므로 재시작 대상
                "timed out receiving message from renderer")


# ---------------------------------------------------------------- 오류 판별
def is_driver_dead(e):
    """크롬/드라이버를 새로 띄워야 하는 오류인지"""
    if isinstance(e, (Urllib3HTTPError, ConnectionError, InvalidSessionIdException)):
        return True
    if isinstance(e, WebDriverException) and any(m in str(e).lower() for m in DEAD_MARKERS):
        return True
    return False


def reraise_if_dead(e):
    """`except: pass` 자리에 넣어서, '요소 없음'은 넘기고 드라이버 오류만 위로 올림"""
    if is_driver_dead(e):
        raise e


# ---------------------------------------------------------------- 드라이버
_service = None


def _get_service():
    global _service
    if _service is None:
        _service = Service(ChromeDriverManager().install())
    return _service


def create_driver(extra_args=(), page_load_strategy="eager"):
    """page_load_strategy="eager": HTML(DOM)만 준비되면 진행.
    이미지·외부 스크립트 등 느린 리소스를 기다리다 60초 타임아웃이 나는 것을 막음.
    요소는 각 스크립트의 WebDriverWait / sleep으로 기다리므로 수집 결과에는 영향 없음"""
    options = Options()
    options.add_argument("--headless")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    for arg in extra_args:
        options.add_argument(arg)
    if page_load_strategy:
        options.page_load_strategy = page_load_strategy

    for attempt in range(1, 4):
        try:
            driver = webdriver.Chrome(service=_get_service(), options=options)
            driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
            driver.set_script_timeout(PAGE_LOAD_TIMEOUT)
            return driver
        except Exception:
            print(f"드라이버 생성 실패 ({attempt}/3)")
            traceback.print_exc()
            time.sleep(10)
    raise RuntimeError("드라이버를 생성하지 못했습니다.")


def quit_driver(driver):
    if driver is None:
        return
    try:
        driver.quit()
    except Exception:
        pass


def recover(driver, e, label, attempt, max_attempts, wait=None):
    """실패 로그를 남기고, 드라이버가 죽었으면 닫고 None을 돌려줌.
    새 드라이버는 다음 시도의 try 안에서 만들므로, 생성 실패도 재시도 횟수에 포함됨"""
    dead = driver is None or is_driver_dead(e)
    print(f"[{label}] 시도 {attempt}/{max_attempts} 실패: {type(e).__name__} "
          f"→ {'드라이버 재시작' if dead else '페이지 재진입'} 후 이어서 진행")
    print("-" * 30)
    traceback.print_exc()
    print("-" * 30)
    # 사이트가 느리거나 일시적으로 막힌 경우를 위해 재시도 간격을 점점 늘림 (15, 30, 45 … 최대 90초)
    time.sleep(wait if wait is not None else min(15 * attempt, 90))
    if dead:
        quit_driver(driver)
        return None
    return driver


# ---------------------------------------------------------------- 실행 정보
def run_info():
    """
    이번 실행의 (날짜 폴더 'YYYY-MM-DD', 'YYMMDD', 실행 꼬리표).
    - Actions에서는 prepare job이 정한 RUN_DATE / RUN_SUFFIX를 모든 job이 똑같이 씀
      (오늘 첫 실행이면 RUN_SUFFIX="", 같은 날 두 번째부터는 "_HHMM")
    - 로컬 실행처럼 값이 없으면 날짜는 오늘, 꼬리표는 None(= Recorder가 파일 존재 여부로 판단)
    """
    date_folder = os.environ.get("RUN_DATE") or datetime.now().strftime("%Y-%m-%d")
    yymmdd = date_folder.replace("-", "")[2:]
    run_suffix = os.environ.get("RUN_SUFFIX")
    if run_suffix and not re.fullmatch(r"_\d{4}", run_suffix):
        raise ValueError(f"RUN_SUFFIX 형식이 올바르지 않습니다: {run_suffix!r} (예: _1625)")
    return date_folder, yymmdd, run_suffix


def result_pattern(prefix):
    """결과 파일명: {prefix}_YYMMDD.csv 또는 {prefix}_YYMMDD_HHMM.csv (분할 파일 _no1 등은 제외)"""
    return re.compile(rf"^{re.escape(prefix)}_(\d{{6}})(?:_(\d{{4}}))?\.csv$")


def find_latest_result(prefix, before_folder):
    """before_folder(YYYY-MM-DD)보다 이전 날짜 중, 해당 로펌 결과 파일이 있는 가장 최근 폴더의
    가장 마지막 실행 파일 경로. 같은 날 여러 번 돌렸다면 _HHMM이 가장 늦은 것(꼬리표 없는 파일이 첫 실행)."""
    pat = result_pattern(prefix)
    try:
        folders = sorted((f for f in os.listdir('data')
                          if os.path.isdir(os.path.join('data', f)) and f < before_folder), reverse=True)
    except FileNotFoundError:
        return None
    for f in folders:
        runs = []
        for name in os.listdir(os.path.join('data', f)):
            m = pat.match(name)
            if m:
                runs.append((m.group(2) or "0000", name))
        if runs:
            return os.path.join('data', f, max(runs)[1])
    return None


# ---------------------------------------------------------------- 이전 결과
def load_previous(prefix):
    """오늘(이번 실행 날짜)보다 이전의 가장 최근 결과에서 재직자(Out 제외)만.
    같은 날 다시 돌려도 오전 결과가 아니라 지난번 정기 실행과 비교하도록 김앤장 merge와 같은 기준을 씀."""
    date_folder, _, _ = run_info()
    path = find_latest_result(prefix, date_folder)
    if path is None:
        print("참고할 이전 파일이 존재하지 않습니다.")
        return pd.DataFrame(), set()
    print(f"참고할 이전 파일을 찾았습니다: {path}")
    df_old = pd.read_csv(path)
    print(f"저번 총 인원 수 : {len(df_old)}, 저번 퇴사자: {len(df_old.loc[df_old['new'] == 'Out'])}")
    df_old = df_old.loc[df_old['new'] != "Out"]
    print(len(df_old), "명과 비교하여 퇴사자가 있는지 확인하겠습니다.")
    return df_old, set(df_old['url'].astype(str))


# ---------------------------------------------------------------- 기록
class Recorder:
    """
    - add(): 수집에 성공한 사람만 중복 목록(done)에 등록
    - record_fail()/is_given_up(): 같은 사람이 계속 실패하면 건너뜀
    - unit_failed(): 카테고리 등 단위 전체가 재시도 끝에 실패
    - save(): 중간 저장 (이전 명단에만 있는 사람은 '확인필요'로 표시)
    - finish(): 완료면 퇴사자 Out 판정, 미완료면 '확인필요' 유지 + 실패 종료
    """

    def __init__(self, prefix, df_old, suffix=None):
        """
        prefix : 파일명 앞부분 (예: BKL)
        df_old : 이전 재직자 명단. 빈 DataFrame이면 퇴사 판정을 하지 않음
                 (김앤장처럼 분할 수집 후 merge에서 판정하는 경우)
        suffix : 분할 수집용 꼬리표 (예: no1 → Kim_and_Chang_YYMMDD_no1.csv)

        파일명: 오늘 첫 실행        → {prefix}_YYMMDD[_no1].csv
                같은 날 두 번째부터 → {prefix}_YYMMDD_HHMM[_no1].csv  (앞 실행 결과를 덮어쓰지 않음)
        """
        date_folder, yymmdd, run_suffix = run_info()
        os.makedirs(f"data/{date_folder}", exist_ok=True)
        tag = f"_{suffix}" if suffix else ""
        if run_suffix is None:  # 로컬 실행: 같은 이름 파일이 이미 있으면 두 번째 실행으로 봄
            exists = os.path.exists(f"data/{date_folder}/{prefix}_{yymmdd}{tag}.csv")
            run_suffix = datetime.now().strftime("_%H%M") if exists else ""
        base = f"data/{date_folder}/{prefix}_{yymmdd}{run_suffix}{tag}"
        self.prefix = prefix + tag
        self.csv_path = f"{base}.csv"
        self.status_path = f"{base}.status.json"
        self.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"결과 파일: {self.csv_path}")
        self.df_old = df_old
        self.rows, self.done = [], set()
        self.fail = defaultdict(int)
        self.failed_units = []
        # 시작하자마자 '실행 중(미완료)'으로 기록 → 중간에 강제 종료돼도 예전 '완료' 기록이 남지 않음.
        # 정상적으로 끝나면 finish()가 실제 결과로 덮어씀
        self._write_status({"prefix": self.prefix, "running": True, "complete": False,
                            "started_at": self.started_at})

    def _write_status(self, status):
        with open(self.status_path, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)

    # --- 사람 단위
    def is_done(self, key):
        return key in self.done

    def is_given_up(self, key):
        return key not in self.done and self.fail[key] >= MAX_PERSON_FAIL

    def record_fail(self, key):
        self.fail[key] += 1
        print(f"  ! {' '.join(map(str, key))} 수집 실패 ({self.fail[key]}/{MAX_PERSON_FAIL})")

    def given_up_keys(self):
        """현재 건너뛴(포기한) 사람들의 key 목록"""
        return [k for k, v in self.fail.items() if v >= MAX_PERSON_FAIL and k not in self.done]

    def allow_retry(self, keys):
        """건너뛴 사람들에게 다시 MAX_PERSON_FAIL번의 기회를 줌"""
        for k in keys:
            self.fail[k] = 0

    def give_up(self, key):
        self.fail[key] = max(self.fail[key], MAX_PERSON_FAIL)
        print(f"  ! {' '.join(map(str, key))} 건너뜀")

    def add(self, key, row):
        if key in self.done:  # 재시도 중 같은 사람이 두 번 들어가지 않도록
            return
        self.rows.append(row)
        self.done.add(key)
        if len(self.rows) % SAVE_EVERY == 0:
            self.save()

    # --- 단위(카테고리 등)
    def unit_failed(self, unit):
        self.failed_units.append(unit)
        print(f"::warning::{self.prefix}: {unit} 수집 실패 → 일부만 수집됨")

    # --- 저장
    def _skipped(self):
        return [list(k) for k, v in self.fail.items() if v >= MAX_PERSON_FAIL and k not in self.done]

    def _build(self, complete):
        df = pd.DataFrame(self.rows, columns=COLUMNS)
        if not self.df_old.empty:
            cur_urls = set(df['url'].astype(str))
            missing = self.df_old.loc[~self.df_old['url'].astype(str).isin(cur_urls)].copy()
            if not missing.empty:
                missing['new'] = "Out" if complete else "확인필요"
                df = pd.concat([df, missing], ignore_index=True)
        return df

    def save(self):
        self._build(complete=False).to_csv(self.csv_path, index=False, encoding='utf-8-sig')

    def finish(self):
        skipped = self._skipped()
        complete = not self.failed_units and not skipped
        df = self._build(complete)
        df.to_csv(self.csv_path, index=False, encoding='utf-8-sig')

        status = {
            "prefix": self.prefix,
            "running": False,
            "started_at": self.started_at,
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "collected": len(self.rows),
            "failed_units": self.failed_units,
            "skipped_people": skipped,
            "complete": complete,
        }
        self._write_status(status)
        print(json.dumps(status, ensure_ascii=False, indent=2))

        if complete:
            print(f"저장 완료: {self.csv_path} (수집 {len(self.rows)}명, 퇴사자 {int((df['new'] == 'Out').sum())}명)")
            sys.exit(0)
        if self.df_old.empty:
            print(f"::warning::{self.prefix}: 수집 미완료 (실패 단위 {self.failed_units}, 건너뛴 인원 {len(skipped)}명)")
        else:
            n = int((df['new'] == '확인필요').sum())
            print(f"::warning::{self.prefix}: 수집 미완료로 퇴사 판정을 생략했습니다. "
                  f"이전 명단에만 있는 {n}명은 '확인필요'로 남깁니다.")
        sys.exit(1)

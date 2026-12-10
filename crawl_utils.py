"""
로펌 크롤러 공통 모듈 (BKL, Lee_Ko, Shin_Kim, Hwawoo)

- 드라이버 생성 / 재시작
- 드라이버가 죽은 오류(ReadTimeoutError 등) 판별
- 수집 결과 기록, 중간 저장, 퇴사자 판정, 상태 파일
"""
import glob
import json
import os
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


# ---------------------------------------------------------------- 이전 결과
def load_previous(prefix):
    """기존 스크립트와 같은 방식: 가장 최근 폴더의 {prefix}*.csv에서 재직자(Out 제외)만"""
    try:
        folders = sorted(f for f in os.listdir('data') if os.path.isdir(os.path.join('data', f)))
        old_files = glob.glob(os.path.join('data', folders[-1], f"{prefix}*.csv")) if folders else []
    except FileNotFoundError:
        old_files = []
    if not old_files:
        print("참고할 이전 파일이 존재하지 않습니다.")
        return pd.DataFrame(), set()
    print(f"참고할 이전 파일을 찾았습니다: {old_files[0]}")
    df_old = pd.read_csv(old_files[0])
    print(f"저번 달 총 인원 수 : {len(df_old)}, 저번 달 퇴사자: {len(df_old.loc[df_old['new'] == 'Out'])}")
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
        """
        today_folder = datetime.now().strftime("%Y-%m-%d")
        today = datetime.now().strftime("%y%m%d")
        os.makedirs(f"data/{today_folder}", exist_ok=True)
        base = f"data/{today_folder}/{prefix}_{today}" + (f"_{suffix}" if suffix else "")
        self.prefix = prefix + (f"_{suffix}" if suffix else "")
        self.csv_path = f"{base}.csv"
        self.status_path = f"{base}.status.json"
        self.df_old = df_old
        self.rows, self.done = [], set()
        self.fail = defaultdict(int)
        self.failed_units = []

    # --- 사람 단위
    def is_done(self, key):
        return key in self.done

    def is_given_up(self, key):
        return key not in self.done and self.fail[key] >= MAX_PERSON_FAIL

    def record_fail(self, key):
        self.fail[key] += 1
        print(f"  ! {' '.join(map(str, key))} 수집 실패 ({self.fail[key]}/{MAX_PERSON_FAIL})")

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
            "collected": len(self.rows),
            "failed_units": self.failed_units,
            "skipped_people": skipped,
            "complete": complete,
        }
        with open(self.status_path, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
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

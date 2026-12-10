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
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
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


# ================================================================ 실행 엔진
# 5개 크롤러가 같은 방식으로 재시도하도록 하는 공통 흐름.
# 각 크롤러는 "단위(카테고리 등) 하나를 수집하는 함수"만 만들고, 나머지는 Runner가 처리함.
#
#   1회차: 모든 단위를 차례로. 단위마다 max_attempts번 시도 (멈춘 브라우저는 재시작)
#   2회차: 1회차에서 실패한 단위 + 건너뛴 사람이 있는 단위만 다시
#          (실패했던 페이지 / 건너뛴 사람이 있던 페이지부터 이어서)
#   시작 전 사이트 접속 확인, 단위 2개 연속 실패 시 재확인, 제한 시간(기본 320분)

TIME_LIMIT_MIN = 320       # Actions job 제한(340분)보다 짧게
RETRY_PASS_WAIT = 60       # 1회차가 끝나고 2회차 시작 전 대기(초)
PAGE_CHANGE_TIMEOUT = 30   # 페이지 넘기기/더보기 후 목록이 바뀔 때까지 기다리는 최대 시간(초)


class DeadlineReached(Exception):
    """제한 시간이 지나 결과를 저장하고 끝내기 위한 신호"""


class PageNotUpdated(Exception):
    """페이지 번호나 더보기를 눌렀는데 목록이 바뀌지 않은 경우"""


def wait_until(condition, timeout=PAGE_CHANGE_TIMEOUT, interval=1):
    """condition()이 True가 될 때까지 기다림. 요소가 다시 그려지는 중의 '없음' 오류는 무시"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            if condition():
                return True
        except Exception as e:
            reraise_if_dead(e)
        time.sleep(interval)
    return False


def click_and_wait_change(driver, click, changed, what):
    """click() 후 changed()가 True가 될 때까지 대기. 안 바뀌면 한 번 더 click(), 그래도 안 되면 PageNotUpdated"""
    click()
    if wait_until(changed):
        return
    print(f"  {what} 후 목록이 바뀌지 않아 한 번 더 누릅니다.")
    click()
    if not wait_until(changed):
        raise PageNotUpdated(f"{what} 후 목록이 바뀌지 않습니다")


def page_opens(url):
    """사이트 접속 확인용: 주소가 열리고 본문이 보이면 성공"""
    def check(driver):
        driver.get(url)
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    return check


class Runner:
    """
    crawl_unit(driver, unit, runner) 를 받아 1·2회차로 실행.
    crawl_unit 안에서 쓰는 것:
      runner.needs_reload        : 이번 시도에서 페이지를 새로 열어야 하는지 (재시도이거나 새 브라우저)
      runner.check_time()        : 사람 한 명 수집 전마다 호출 (제한 시간 확인)
      runner.resume_page(unit)   : 이어서 시작할 페이지 (처음이면 1)
      runner.set_page(unit, p)   : 지금 작업 중인 페이지 기록
      runner.person_failed(key, unit, page) : 사람 수집 실패 기록 (2회차에서 그 페이지부터 다시 보기 위함)
    """

    def __init__(self, name, rec, factory=create_driver, site_check=None, max_attempts=5,
                 retry_wait=None, fresh_driver_per_unit=False, time_limit_min=None):
        self.name, self.rec, self.factory, self.site_check = name, rec, factory, site_check
        self.max_attempts, self.retry_wait = max_attempts, retry_wait
        self.fresh_driver_per_unit = fresh_driver_per_unit
        limit = time_limit_min if time_limit_min is not None else float(os.environ.get("TIME_LIMIT_MIN", TIME_LIMIT_MIN))
        self.time_limit_min = limit
        self.deadline = time.time() + limit * 60
        self.driver = None
        self.progress = {}   # 단위 → 작업하던 페이지
        self.where = {}      # 실패한 사람 → (단위, 페이지)
        self.needs_reload = True

    # ---------- crawl_unit 안에서 쓰는 것
    def check_time(self):
        if time.time() > self.deadline:
            raise DeadlineReached()

    def resume_page(self, unit):
        return self.progress.get(unit, 1)

    def set_page(self, unit, page):
        self.progress[unit] = page

    def person_failed(self, key, unit, page=None):
        self.rec.record_fail(key)
        self.where.setdefault(key, (unit, page))

    # ---------- 내부
    def _check_site(self, tries=4):
        """사이트가 열리는지 확인. 실패하면 30, 60, 120초 간격으로 다시. 끝내 안 되면 False"""
        if self.site_check is None:
            return True
        for attempt in range(1, tries + 1):
            try:
                if self.driver is None:
                    self.driver = self.factory()
                    self.needs_reload = True
                start = time.time()
                self.site_check(self.driver)
                print(f"[{self.name}] 사이트 접속 확인 ({time.time() - start:.0f}초)")
                if self.fresh_driver_per_unit:
                    quit_driver(self.driver)
                    self.driver = None
                return True
            except Exception as e:
                print(f"[{self.name}] 사이트 접속 확인 실패 ({attempt}/{tries}): {type(e).__name__}")
                quit_driver(self.driver)
                self.driver = None
                if attempt < tries:
                    time.sleep(30 * 2 ** (attempt - 1))
        return False

    def _run_once(self, unit, crawl_unit, label):
        """단위 하나를 최대 max_attempts번 시도. 성공하면 True"""
        for attempt in range(1, self.max_attempts + 1):
            created = False
            try:
                if self.driver is None:
                    self.driver = self.factory()
                    created = True
                self.needs_reload = created or attempt > 1
                crawl_unit(self.driver, unit, self)
                return True
            except DeadlineReached:
                raise
            except Exception as e:
                self.driver = recover(self.driver, e, label, attempt, self.max_attempts, wait=self.retry_wait)
            finally:
                if self.fresh_driver_per_unit:
                    quit_driver(self.driver)
                    self.driver = None
        return False

    def _pass(self, targets, crawl_unit, label_of, pass_name):
        """targets를 차례로 수집. 반환: (실패한 단위 목록, {중단 사유: 시도하지 못한 단위 목록})"""
        failed, aborted = [], {}
        failed_in_a_row = 0
        for idx, unit in enumerate(targets):
            label = label_of(unit)
            try:
                if self._run_once(unit, crawl_unit, label):
                    failed_in_a_row = 0
                    continue
                print(f"[{label}] {pass_name} 실패 → 나중에 다시 시도할 목록에 추가")
                failed.append(unit)
                failed_in_a_row += 1
                # 단위 2개가 연달아 통째로 실패하면 사이트 접속부터 다시 확인 → 안 되면 남은 단위는 시도하지 않음
                if failed_in_a_row >= 2:
                    if not self._check_site():
                        print(f"::error::[{self.name}] 수집 도중 사이트가 열리지 않게 되었습니다. "
                              "'Re-run failed jobs'로 다시 실행해 주세요.")
                        aborted["사이트 접속 불가"] = targets[idx + 1:]
                        return failed, aborted
                    failed_in_a_row = 0
            except DeadlineReached:
                print(f"::warning::[{self.name}] 제한 시간 {self.time_limit_min:g}분이 지나 수집을 멈추고 결과를 저장합니다.")
                aborted["시간 초과"] = targets[idx:]
                return failed, aborted
            finally:
                self.rec.save()  # 단위 하나 끝날 때마다 저장
        return failed, aborted

    # ---------- 실행
    def run(self, units, crawl_unit, label_of=str):
        """units 전체를 1·2회차로 수집하고 rec.finish()로 마무리 (프로세스 종료)"""
        units = list(units)
        if not self._check_site():
            print(f"::error::[{self.name}] 이 러너에서 사이트가 열리지 않습니다. 사이트가 이 IP를 막았거나 응답이 없는 상태입니다. "
                  "Actions 화면에서 'Re-run failed jobs'로 다른 러너에서 다시 실행해 주세요.")
            for u in units:
                self.rec.unit_failed(f"{label_of(u)} (사이트 접속 불가)")
            quit_driver(self.driver)
            self.rec.finish()

        # 1회차
        failed, aborted = self._pass(units, crawl_unit, label_of, "1회차")

        # 2회차: 실패한 단위 + 건너뛴 사람이 있는 단위 (시간 초과·접속 불가로 멈췄으면 생략)
        skipped = self.rec.given_up_keys()
        if (failed or skipped) and not aborted:
            retry_from = {}
            for key in skipped:
                unit, page = self.where.get(key, (None, None))
                if unit is None:
                    continue
                page = page or 1
                retry_from[unit] = min(retry_from.get(unit, page), page)
            for unit, page in retry_from.items():
                self.progress[unit] = min(self.progress.get(unit, page), page) if unit in failed else page
            wanted = set(failed) | set(retry_from)
            targets = [u for u in units if u in wanted]

            print(f"[{self.name}] 2회차 대상: 실패한 단위 {[label_of(u) for u in failed]}, "
                  f"건너뛴 사람 {len(skipped)}명 {[k[0] for k in skipped]} → "
                  f"{RETRY_PASS_WAIT}초 뒤 새 브라우저로 다시 시도합니다.")
            self.rec.allow_retry(skipped)
            quit_driver(self.driver)
            self.driver = None
            time.sleep(RETRY_PASS_WAIT)

            retry_failed, aborted = self._pass(targets, crawl_unit, label_of, "2회차")
            failed = [u for u in retry_failed if u in failed]  # 1회차에 성공한 단위는 결과가 이미 있음
            for key in skipped:  # 2회차에서 시도도 못 한 사람은 원래대로 '건너뜀'
                if not self.rec.is_done(key) and self.rec.fail[key] == 0:
                    self.rec.fail[key] = MAX_PERSON_FAIL
            recovered = [k[0] for k in skipped if self.rec.is_done(k)]
            if recovered:
                print(f"[{self.name}] 2회차에서 건너뛰었던 사람 {len(recovered)}명을 수집했습니다: {recovered}")

        # 끝까지 실패한 것만 최종 기록
        for u in failed:
            self.rec.unit_failed(label_of(u))
        for reason, left in aborted.items():
            for u in left:
                self.rec.unit_failed(f"{label_of(u)} ({reason})")
        quit_driver(self.driver)
        self.rec.finish()

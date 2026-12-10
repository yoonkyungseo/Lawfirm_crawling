"""
김앤장 구성원 크롤러 (통합본)

사용법:
    python Kim_and_Chang.py --start 1 --end 9 --tag no1      # li[1] ~ li[8]
    python Kim_and_Chang.py --start 86 --tag no10            # li[86] ~ 끝까지

출력:
    data/YYYY-MM-DD/Kim_and_Chang_YYMMDD_{tag}.csv           # 수집 결과 (산업 구분 하나 끝날 때마다 저장)
    data/YYYY-MM-DD/Kim_and_Chang_YYMMDD_{tag}.status.json   # 완료 여부, 실패한 구분/인원

드라이버 생성·오류 판별·저장은 crawl_utils.py 공통 모듈을 사용합니다.
신규(Y) / 퇴사(Out) 판정은 merge_Kim_and_Chang.py에서 전체 결과를 모은 뒤 한 번에 합니다.
"""
import argparse
import time
import warnings

import pandas as pd
import tqdm
from selenium.common.exceptions import NoSuchElementException, StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from crawl_utils import MAX_PERSON_FAIL, Recorder, create_driver, quit_driver, recover

warnings.filterwarnings("ignore")

BASE_URL = "https://www.kimchang.com/ko/professionals/index.kc"
COMPANY = "김앤장"
USER_AGENT = ("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

MAX_CATEGORY_RETRY = 5     # 산업 구분 하나당 재시도 횟수
PAGE_CHANGE_TIMEOUT = 30   # 페이지 번호를 누른 뒤 목록이 바뀔 때까지 기다리는 최대 시간(초)
RETRY_PASS_WAIT = 60       # 1회차가 끝나고 실패한 구분을 다시 돌리기 전 대기 시간(초)

LIST_COUNT = (By.XPATH, '//*[@id="_pro"]/ul[2]/li')
ALL_TAB = (By.XPATH, '//*[@id="form1"]/div[2]/ul/li[4]/a/span')
CATEGORY_ITEMS = (By.XPATH, '//*[@id="keyWordTab4"]/li')

# 항목이 없을 때 나는 "정상적인" 오류. 드라이버가 죽은 오류(urllib3 계열)는 여기 없으므로 위로 올라감
MISSING = (TimeoutException, NoSuchElementException, StaleElementReferenceException, IndexError)


class PageNotUpdated(Exception):
    """다음 페이지를 눌렀는데 목록이 그대로인 경우"""


class DeadlineReached(Exception):
    """Actions job 제한 시간 전에 결과를 저장하고 끝내기 위한 신호"""


def new_driver():
    return create_driver(extra_args=[USER_AGENT])


# ---------------------------------------------------------------- 공통 헬퍼
def wait_one(ctx, locator, timeout=15):
    return WebDriverWait(ctx, timeout).until(EC.presence_of_element_located(locator))


def wait_all(ctx, locator, timeout=15):
    return WebDriverWait(ctx, timeout).until(EC.presence_of_all_elements_located(locator))


def txt(el):
    return el.get_attribute("textContent")


def js_click(driver, el):
    driver.execute_script("arguments[0].click();", el)


def scroll_to(driver, el):
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)


def join_texts(elements, skip_empty=False):
    out = []
    for el in elements:
        t = txt(el).replace('\n', ' ').strip()
        if t or not skip_empty:
            out.append(t)
    return '###'.join(out)


# ---------------------------------------------------------------- 목록 페이지
def open_main(driver):
    driver.get(BASE_URL)
    time.sleep(3)
    js_click(driver, wait_one(driver, ALL_TAB))


def open_category(driver, num):
    open_main(driver)
    practice = wait_one(driver, (By.XPATH, f'//*[@id="keyWordTab4"]/li[{num}]/a'))
    scroll_to(driver, practice)
    name = txt(practice).strip()
    js_click(driver, practice)
    time.sleep(5)
    return name


def read_list_item(driver, j):
    pf = wait_one(driver, (By.CSS_SELECTOR, f'#_pro > ul.lawyer_profile > li:nth-child({j})'))
    scroll_to(driver, pf)
    job = txt(wait_one(pf, (By.XPATH, './/div/span[1]/a/span'))).strip()
    name = txt(wait_one(pf, (By.XPATH, './/div/span[1]/a'))).replace(job, "").strip()
    call = txt(wait_one(pf, (By.XPATH, './/div/span[2]'))).replace('T.', '')
    return name, job, call, pf


def first_item_name(driver):
    """목록 첫 번째 사람 이름 (페이지가 바뀌었는지 확인용)"""
    pf = driver.find_element(By.CSS_SELECTOR, '#_pro > ul.lawyer_profile > li:nth-child(1)')
    job = txt(pf.find_element(By.XPATH, './/div/span[1]/a/span')).strip()
    return txt(pf.find_element(By.XPATH, './/div/span[1]/a')).replace(job, "").strip()


def wait_list_changed(driver, old_name, timeout=PAGE_CHANGE_TIMEOUT):
    """목록 첫 사람이 old_name에서 바뀔 때까지 기다림. 바뀌면 True"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            if first_item_name(driver) != old_name:
                return True
        except MISSING:
            pass  # 목록을 다시 그리는 중
        time.sleep(1)
    return False


def goto_next_page(driver, current_idx):
    """다음 페이지로 이동. 마지막 페이지면 False.
    사이트가 느릴 때 고정 대기(4초)로는 목록이 안 바뀐 채 진행되는 문제가 있어,
    첫 사람 이름이 실제로 바뀔 때까지 최대 30초 기다리고, 안 바뀌면 한 번 더 누름."""
    old_name = first_item_name(driver)
    target = f'//div[@class="paging"]//a[text()="{current_idx + 1}"]'
    btns = driver.find_elements(By.XPATH, target)
    if not btns:
        nxt = driver.find_elements(By.XPATH, '//div[@class="paging"]//a[@class="next hidden_text"]')
        if not nxt:
            return False
        js_click(driver, nxt[0])
        time.sleep(4)
        try:
            btns = [WebDriverWait(driver, 15).until(EC.element_to_be_clickable((By.XPATH, target)))]
        except TimeoutException:
            return False
    js_click(driver, btns[0])
    if not wait_list_changed(driver, old_name):
        print(f"  {current_idx + 1} page 목록이 안 바뀌어 한 번 더 누릅니다.")
        btns = driver.find_elements(By.XPATH, target)
        if btns:
            js_click(driver, btns[0])
        if not wait_list_changed(driver, old_name):
            raise PageNotUpdated(f"{current_idx + 1} page로 넘어가지 않습니다 (첫 사람: {old_name})")
    time.sleep(1)
    return True


# ---------------------------------------------------------------- 상세 페이지
def parse_activity(extra):
    activity_lst = wait_all(extra, (By.CSS_SELECTOR, ' ul.field_history > *'))
    imsi_tit = []
    for plus_act in activity_lst:
        if plus_act.tag_name == "div":
            t = txt(plus_act).strip()
            if t:
                imsi_tit.append(t)
    raw = txt(wait_one(extra, (By.CSS_SELECTOR, ' ul.field_history'))) \
        .replace('\n[', '###').replace(']\n', '@#@').strip()
    if raw and raw[0] == '[' and '@#@' in raw:
        raw = raw[1:]
    activity = ""
    for line in raw.split('\n'):
        act_txt = line.strip()
        if act_txt in imsi_tit:
            title = act_txt[1:-1] if (act_txt[0] == '[' and act_txt[-1] == ']') else act_txt
            activity += f'{title}@#@' if not activity else f'###{title}@#@'
        elif act_txt:
            if not activity or activity[-3:] == '@#@':
                activity += act_txt
            else:
                activity += f'@@@{act_txt}'
    return activity


def parse_awards(extra):
    try:
        return '###'.join(txt(a).strip() for a in wait_all(extra, (By.XPATH, './/div/ul[1]/li')))
    except MISSING:
        texts = (txt(p).strip() for p in wait_all(extra, (By.XPATH, './/div/p')))
        return '###'.join(t for t in texts if t)


def parse_performance(extra):
    perf_lst = wait_all(extra, (By.XPATH, './/div[@class="box_open"]//*'))
    imsi_tit, imsi_cont, imsi_cont_lst = [], "", []
    for perf in perf_lst:
        if perf.tag_name == 'strong':
            t = txt(perf).replace("[", "").replace("]", "").strip()
            if t:
                imsi_tit.append(t)
            if imsi_cont:
                imsi_cont_lst.append(imsi_cont)
                imsi_cont = ""
        elif perf.tag_name == "li":
            t = txt(perf).strip()
            imsi_cont = f'{imsi_cont},{t}' if imsi_cont else t
        elif perf.tag_name == 'p' and txt(perf).strip() != "":
            imsi_cont = txt(perf).replace('\n[', '###').replace(']\n', '@#@').replace('\n', '').replace('[', '').strip()
    if imsi_tit and imsi_cont:
        imsi_cont_lst.append(imsi_cont)
    if imsi_tit:
        return '###'.join(f'{t}@#@{c}' for t, c in zip(imsi_tit, imsi_cont_lst))
    return imsi_cont


def parse_profile(driver):
    row = {}
    # 필수 항목: 없으면 예외 → 이 사람 재시도
    row['email'] = txt(wait_one(driver, (By.XPATH, "//a[contains(@href, 'mailto:')]"))).strip()
    row['related_fields'] = join_texts(wait_all(driver, (By.CSS_SELECTOR, 'div.tag_area.pc > div.left_tag li')))
    row['career'] = join_texts(
        wait_all(driver, (By.XPATH, '//*[@id="career"]/*[@class="bullet_list"][1]//*')), skip_empty=True)

    # 선택 항목: "없음"(MISSING)만 빈칸 처리. 드라이버 오류는 그대로 위로 올라감
    try:
        row['introduction'] = ''.join(
            txt(p).replace('\n', ' ').strip() for p in wait_all(driver, (By.CSS_SELECTOR, '.top_text.hidden_area p')))
    except MISSING:
        row['introduction'] = ""

    try:
        row['education'] = join_texts(
            wait_all(driver, (By.XPATH, '//*[@id="career"]/*[@class="bullet_list"][2]//*')))
    except MISSING:
        row['education'] = ""

    try:
        eli_lst = wait_all(driver, (By.XPATH, '//*[@id="career"]/*[@class="bullet_list"][3]//*'))
        if eli_lst[0].tag_name == "ul":
            eli_lst = wait_all(eli_lst[0], (By.XPATH, './/*'))
        row['eligibility'] = join_texts(eli_lst)
    except MISSING:
        row['eligibility'] = ""

    try:
        row['language'] = join_texts(wait_all(driver, (By.CSS_SELECTOR, '#career > p.lang')))
    except MISSING:
        row['language'] = ""

    row['awards'] = row['activity'] = row['performance'] = ""
    try:
        extra_bullet = wait_all(driver, (By.XPATH, '//*[@id="career"]/div[2]/div'))
    except MISSING:
        extra_bullet = []
    for extra in extra_bullet:
        main_activity = wait_one(extra, (By.XPATH, './/h4/a'))
        title = txt(main_activity).strip()
        if "주요 활동" in title:
            js_click(driver, main_activity)
            for act in wait_all(extra, (By.XPATH, './/div/h5')):
                h5 = txt(act).strip()
                if h5 == "수상":
                    row['awards'] = parse_awards(extra)
                elif h5 == "저서 및 외부활동":
                    row['activity'] = parse_activity(extra)
        elif "주요 실적" in title:
            row['performance'] = parse_performance(extra)

    row['assessment'] = ""
    return row


def scrape_profile(driver, pf):
    img = wait_one(pf, (By.CSS_SELECTOR, "img"))
    anchor = wait_one(pf, (By.CSS_SELECTOR, "p.img a"))
    driver.execute_script("arguments[0].setAttribute('target', '_self');", anchor)
    js_click(driver, img)
    time.sleep(2)
    row = parse_profile(driver)
    row['url'] = driver.current_url
    driver.back()
    time.sleep(2)
    return row


# ---------------------------------------------------------------- 산업 구분 하나
def crawl_category(driver, num, rec, progress, deadline, where):
    """
    progress[num]: 이 구분에서 마지막으로 작업하던 페이지.
    where[key]   : 수집에 실패한 사람이 있던 (구분, 페이지). 2회차에서 그 페이지부터 다시 보기 위함.
    재시도할 때는 그 페이지까지 목록을 읽지 않고 페이지 번호만 눌러 바로 이동하고,
    거기서부터 이미 수집한 사람은 건너뛰며 이어서 진행함.
    """
    cat_name = open_category(driver, num)
    resume_page = progress.get(num, 1)
    print(f"----- [{num}] {cat_name} -----" + (f" ({resume_page} page부터 이어서)" if resume_page > 1 else ""))
    page = 1
    while page < resume_page:  # 이미 끝낸 페이지는 읽지 않고 넘김
        if not goto_next_page(driver, page):
            print("  마지막 페이지")
            return
        page += 1

    while True:
        progress[num] = page
        n = len(wait_all(driver, LIST_COUNT))
        print(f"  {page} page ({n}명)")
        for j in range(1, n + 1):
            if time.time() > deadline:
                raise DeadlineReached()
            name, job, call, pf = read_list_item(driver, j)

            key = (name, job, call)
            if rec.is_done(key) or rec.is_given_up(key):
                continue
            try:
                row = scrape_profile(driver, pf)
            except Exception:
                rec.record_fail(key)
                where.setdefault(key, (num, page))
                raise
            row.update(company=COMPANY, name=name, job=job, call=call, new="")  # new는 merge에서 판정
            rec.add(key, row)  # 수집에 성공한 뒤에만 등록
            print(f"  {name} {job} {call}")

        if not goto_next_page(driver, page):
            print("  마지막 페이지")
            return
        page += 1


# ---------------------------------------------------------------- main
def check_site(driver, tries=4):
    """김앤장 첫 화면이 열리는지 확인. 실패하면 30, 60, 120초 간격으로 다시 시도.
    끝내 안 열리면 (False, driver) — 이 러너에서는 사이트 접속이 안 되는 것"""
    for attempt in range(1, tries + 1):
        try:
            if driver is None:
                driver = new_driver()
            start = time.time()
            open_main(driver)
            wait_all(driver, CATEGORY_ITEMS)
            print(f"사이트 접속 확인 ({time.time() - start:.0f}초)")
            return True, driver
        except Exception as e:
            print(f"사이트 접속 확인 실패 ({attempt}/{tries}): {type(e).__name__}")
            quit_driver(driver)
            driver = None
            if attempt < tries:
                time.sleep(30 * 2 ** (attempt - 1))
    return False, driver


def count_categories():
    driver = None
    for attempt in range(1, 4):
        try:
            if driver is None:
                driver = new_driver()
            open_main(driver)
            return len(wait_all(driver, CATEGORY_ITEMS)), driver
        except Exception as e:
            driver = recover(driver, e, "산업 구분 개수 확인", attempt, 3)
    raise RuntimeError("산업 구분 개수를 확인하지 못했습니다.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=int, required=True, help="시작 li 번호 (포함)")
    parser.add_argument("--end", type=int, default=None, help="끝 li 번호 (미포함). 생략하면 끝까지")
    parser.add_argument("--tag", required=True, help="출력 파일명 꼬리표 (예: no1)")
    parser.add_argument("--time-limit", type=int, default=320,
                        help="이 시간(분)이 지나면 수집을 멈추고 결과를 저장 (Actions job 제한 340분보다 짧게)")
    args = parser.parse_args()
    deadline = time.time() + args.time_limit * 60

    # 이전 명단을 넘기지 않음 → 이 스크립트는 퇴사 판정을 하지 않고, merge에서 전체를 모아 판정
    rec = Recorder("Kim_and_Chang", pd.DataFrame(), suffix=args.tag)

    driver = None
    end = args.end
    if end is None:
        n, driver = count_categories()
        end = n + 1
    print(f"li[{args.start}] ~ li[{end - 1}] 수집 → {rec.csv_path}")

    ok, driver = check_site(driver)
    nums = list(range(args.start, end))
    if not ok:
        print("::error::이 러너에서 김앤장 사이트가 열리지 않습니다. 사이트가 이 IP를 막았거나 응답이 없는 상태입니다. "
              "Actions 화면에서 'Re-run failed jobs'로 다른 러너에서 다시 실행해 주세요.")
        for left in nums:
            rec.unit_failed(f"li[{left}] (사이트 접속 불가)")
        quit_driver(driver)
        rec.finish()

    progress = {}             # 구분별로 작업하던 페이지 (2회차에서도 그 페이지부터 이어서 진행)
    state = {"driver": driver}
    where = {}                # 수집에 실패한 사람 → (구분, 페이지)

    def run_once(num):
        """구분 하나를 최대 MAX_CATEGORY_RETRY번 시도. 성공하면 True"""
        for attempt in range(1, MAX_CATEGORY_RETRY + 1):
            try:
                if state["driver"] is None:
                    state["driver"] = new_driver()
                crawl_category(state["driver"], num, rec, progress, deadline, where)
                return True
            except DeadlineReached:
                raise
            except Exception as e:
                state["driver"] = recover(state["driver"], e, f"li[{num}]", attempt, MAX_CATEGORY_RETRY)
        return False

    def run_pass(targets, label):
        """targets를 차례로 수집.
        반환: (실패한 번호 목록, {중단 사유: 시도하지 못한 번호 목록})"""
        failed, aborted = [], {}
        failed_in_a_row = 0
        for idx, num in enumerate(tqdm.tqdm(targets, desc=label)):
            try:
                if run_once(num):
                    failed_in_a_row = 0
                    continue
                print(f"[li[{num}]] {label} 실패 → 나중에 다시 시도할 목록에 추가")
                failed.append(num)
                failed_in_a_row += 1
                # 구분 2개가 연달아 통째로 실패하면 사이트 접속부터 다시 확인 → 안 되면 남은 구분은 시도하지 않음
                if failed_in_a_row >= 2:
                    ok, state["driver"] = check_site(state["driver"])
                    if not ok:
                        print("::error::수집 도중 김앤장 사이트가 열리지 않게 되었습니다. "
                              "'Re-run failed jobs'로 다시 실행해 주세요.")
                        aborted["사이트 접속 불가"] = targets[idx + 1:]
                        return failed, aborted
                    failed_in_a_row = 0
            except DeadlineReached:
                print(f"::warning::제한 시간 {args.time_limit}분이 지나 수집을 멈추고 결과를 저장합니다.")
                aborted["시간 초과"] = targets[idx:]
                return failed, aborted
            finally:
                rec.save()  # 구분 하나 끝날 때마다 저장 (중간에 죽어도 결과가 남도록)
        return failed, aborted

    # 1회차: 전체 구분을 차례로
    failed, aborted = run_pass(nums, "1회차")

    # 2회차: 1회차에서 실패한 구분 + 건너뛴 사람이 있는 구분을 다시
    # (시간 초과나 접속 불가로 멈춘 경우는 다시 해도 소용없으므로 생략)
    skipped = rec.given_up_keys()
    if (failed or skipped) and not aborted:
        # 건너뛴 사람이 있는 구분은 그 사람이 있던 페이지부터 다시 봄
        retry_from = {}
        for key in skipped:
            num, page = where[key]
            retry_from[num] = min(retry_from.get(num, page), page)
        for num, page in retry_from.items():
            progress[num] = min(progress.get(num, page), page) if num in failed else page
        targets = sorted(set(failed) | set(retry_from))

        print(f"2회차 대상: 실패한 구분 {[f'li[{n}]' for n in failed]}, "
              f"건너뛴 사람 {len(skipped)}명 {[k[0] for k in skipped]} → "
              f"{RETRY_PASS_WAIT}초 뒤 새 브라우저로 다시 시도합니다.")
        rec.allow_retry(skipped)
        quit_driver(state["driver"])
        state["driver"] = None
        time.sleep(RETRY_PASS_WAIT)

        retry_failed, aborted = run_pass(targets, "2회차")
        # 1회차에서 성공한 구분은 2회차에 실패해도 이미 받은 결과가 있으므로 최종 실패는 원래 실패했던 구분만
        failed = [n for n in retry_failed if n in failed]
        # 2회차에서 다시 시도하지 못한 사람(중단 등)은 원래대로 '건너뜀'으로 되돌림
        for key in skipped:
            if not rec.is_done(key) and rec.fail[key] == 0:
                rec.fail[key] = MAX_PERSON_FAIL
        recovered = [k[0] for k in skipped if rec.is_done(k)]
        if recovered:
            print(f"2회차에서 건너뛰었던 사람 {len(recovered)}명을 수집했습니다: {recovered}")
        if not failed and not aborted and not rec.given_up_keys():
            print("2회차에서 남은 대상을 모두 수집했습니다.")

    # 끝까지 실패한 구분만 최종 실패로 기록
    for num in failed:
        rec.unit_failed(f"li[{num}]")
    for reason, left in aborted.items():
        for num in left:
            rec.unit_failed(f"li[{num}] ({reason})")

    quit_driver(state["driver"])
    rec.finish()  # 미완료면 status.json에 기록하고 실패 코드로 종료

if __name__ == "__main__":
    main()

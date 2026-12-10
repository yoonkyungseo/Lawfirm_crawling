import time
import traceback
import warnings
warnings.filterwarnings('ignore')

from selenium.common import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from crawl_utils import (PageNotUpdated, Recorder, Runner, create_driver, is_driver_dead, load_previous,
                         page_opens, quit_driver, wait_until)

# 광장 크롤링 코드
company = "광장"
URL = "https://www.leeko.com/leenko/member/memberList.do?lang=KR"
MAX_ATTEMPTS = 3      # 카테고리 하나당 시도 횟수 (재시도 시 이미 수집한 사람은 건너뜀)
RETRY_WAIT = 60       # 재시도 전 대기 시간 (기존 값)
MEMBER_LINKS = (By.XPATH, "//div[@class='leeko-member']/div[@class='mem-List']//a")  # 펼쳐진 구성원 수 확인용

df_old, old_exist_data = load_previous("Lee_Ko")
rec = Recorder("Lee_Ko", df_old)


def wait_presence_element(driver, locator, timeout=15):
    return WebDriverWait(driver, timeout).until(EC.presence_of_element_located(locator))
def wait_presence_elements(driver, locator, timeout=15):
    return WebDriverWait(driver, timeout).until(EC.presence_of_all_elements_located(locator))
def wait_visibility_element(driver, locator, timeout=15):
    return WebDriverWait(driver, timeout).until(EC.visibility_of_element_located(locator))
def wait_clickable_element(driver, locator, timeout=15):
    return WebDriverWait(driver, timeout).until(EC.element_to_be_clickable(locator))


def new_driver():
    # 실제 유저처럼 보이게 설정 + 로딩 속도 개선 (기존 설정 유지)
    return create_driver(
        extra_args=["user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"],
        page_load_strategy='eager',
    )


def count_categories():
    for attempt in range(1, 4):
        driver = None
        try:
            driver = new_driver()
            driver.get(URL)
            driver.maximize_window()
            time.sleep(1)
            return len(wait_presence_elements(driver, (By.XPATH, '//*[@id="mCSB_2_container"]/li')))
        except Exception:
            print(f"카테고리 개수 확인 실패 ({attempt}/3)")
            traceback.print_exc()
            time.sleep(RETRY_WAIT)
        finally:
            quit_driver(driver)  # 카테고리 갯수를 세기 위해 열었던 드라이버 닫기
    raise RuntimeError("카테고리 개수를 확인하지 못했습니다.")


def parse_detail(driver):
    # 이메일
    email = wait_visibility_element(driver, (By.XPATH, '//*[@id="printDiv"]/div/div/div[1]/div[1]/div[2]/p[1]/a')).text
    # 상세 소개글
    introduction = wait_presence_element(driver, (By.CSS_SELECTOR, '.leeko-member-detail__text')).text.replace('\n', ' ').strip()

    # 관련 분야
    fields_lst = wait_presence_elements(driver, (By.CSS_SELECTOR, '.leeko-tag.leeko-tag--dark a'))
    fields_total = []
    for field in fields_lst:
        fields_total.append(field.text)
    related_fields = '###'.join(fields_total)

    # 경력, 학력, 자격, 수상, 언어
    detail_table = wait_presence_elements(driver, (By.CSS_SELECTOR, '.leeko-member-detail__table'))
    career, education, eligibility, awards, language = "", "", "", "", ""
    for detail in detail_table:
        detail_title = wait_presence_element(detail, (By.XPATH, './/div[1]')).text

        if detail_title in ["경력", "학력", "자격/회원", "수상실적"]:
            detail_contents = wait_presence_elements(detail, (By.XPATH, './/div[2]//tr'))
            box_total = []
            for detail_content in detail_contents:
                period = wait_presence_element(detail_content, (By.XPATH, './/th')).get_attribute("textContent")
                content = wait_presence_element(detail_content, (By.XPATH, './/td')).get_attribute("textContent")
                box_total.append(f'{content} ({period})')

            if detail_title == "경력":
                career = '###'.join(box_total)
            elif detail_title == "학력":
                education = '###'.join(box_total)
            elif detail_title == "자격/회원":
                eligibility = '###'.join(box_total)
            else:
                awards = '###'.join(box_total)
        elif detail_title == "언어":
            language = wait_presence_element(detail, (By.CSS_SELECTOR, ' td')).text

    # 주요업무실적, 외부활동
    performance, activity = "", ""
    try:
        detail_table = wait_presence_elements(driver, (By.CSS_SELECTOR, '.leeko-member-detail__list'))
        for detail in detail_table:
            detail_title = wait_presence_element(detail, (By.XPATH, './/div[1]')).text

            if detail_title in ["주요처리사례", "저서/활동/기타"]:
                dl_element = wait_presence_element(detail, (By.CSS_SELECTOR, 'dl.leeko-more-contents'))
                children = wait_presence_elements(dl_element, (By.XPATH, "./*"))
                detail_results = ""
                for child in children:
                    child_text = child.get_attribute("textContent")
                    if child.tag_name == "dt":
                        if detail_results:
                            detail_results += f'###{child_text.replace("[","").replace("]","")}@#@'
                        else:
                            detail_results += f'{child_text.replace("[","").replace("]","")}@#@'
                    elif child.tag_name == "dd":
                        if detail_results:
                            detail_results += f"@@@{child_text}"
                        else:
                            detail_results += child_text
                if detail_title == "주요처리사례":
                    performance = detail_results
                else:
                    activity = detail_results
    except TimeoutException:
        pass

    return {
        'email': email,
        'introduction': introduction,
        'related_fields': related_fields,
        'career': career,
        'education': education,
        'eligibility': eligibility,
        'awards': awards,
        'assessment': "",
        'performance': performance,
        'language': language,
        'activity': activity,
    }


def count_members(driver):
    return len(driver.find_elements(*MEMBER_LINKS))


def crawl_category(driver, category, runner):
    """카테고리 하나 수집. 더보기로 전부 펼친 뒤 차례로 (재시도 시 이미 수집한 사람은 건너뜀)"""
    driver.get(URL)
    driver.maximize_window()
    time.sleep(1)

    # 카테고리 선택
    category_box = wait_presence_element(driver, (By.XPATH, "//div[@class='leeko-member-search__select']//div[@class='nice-select chosen-select']"))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", category_box)  # 카테고리 박스로 스크롤
    driver.execute_script("arguments[0].click();", category_box)  # 카테고리 박스 클릭
    cate = wait_presence_element(driver, (By.XPATH, f'//*[@id="mCSB_2_container"]/li[{category}]'))
    driver.execute_script("arguments[0].scrollTop = arguments[1].offsetTop;", category_box, cate)
    print("-----", cate.get_attribute("textContent").strip(), "-----")
    driver.execute_script("arguments[0].click();", cate)  # 카테고리 선택
    search_btn = wait_clickable_element(driver, (By.XPATH, "//div[@class='leeko-member-search__form']/button"))
    driver.execute_script("arguments[0].click();", search_btn)  # 검색 버튼 클릭
    time.sleep(3)

    # 모든 더보기 버튼 클릭해서 화면에 pf 정보가 다 뜨도록 설정
    while True:
        try:
            button = wait_clickable_element(driver, (By.XPATH, '/html/body/div[1]/div/div/div[6]/a/strong'))
            driver.execute_script("arguments[0].scrollIntoView({block: 'nearest'});", button)
            time.sleep(1)
            before = count_members(driver)
            driver.execute_script("arguments[0].click();", button)
        except Exception as e:
            if is_driver_dead(e):
                raise  # 드라이버 오류를 '더보기 없음'으로 착각하지 않도록
            break
        # 목록이 실제로 늘어났는지 확인 (느릴 때 최대 30초 대기, 안 늘면 한 번 더 누름)
        if not wait_until(lambda: count_members(driver) > before):
            print("  더보기 후 목록이 늘지 않아 한 번 더 누릅니다.")
            try:
                driver.execute_script("arguments[0].click();", button)
            except Exception as e:
                if is_driver_dead(e):
                    raise
            if not wait_until(lambda: count_members(driver) > before):
                raise PageNotUpdated(f"더보기를 눌러도 목록이 {before}명에서 늘지 않습니다")

    pf_lines = wait_presence_elements(driver, (By.XPATH, "//div[@class='leeko-member']/div[@class='mem-List']/div[@class='leeko-member__list']"))  # 구성원 리스트에서 한 줄씩 뽑기
    pf_lines_num = len(pf_lines)

    for pf_lines_i in range(1, pf_lines_num + 1):
        pf_lst = wait_presence_elements(driver, (By.XPATH, f"//div[@class='leeko-member']/div[@class='mem-List']/div[@class='leeko-member__list'][{pf_lines_i}]//a"))  # 한 줄에서 pf 하나씩 뽑기
        pf_lst_num = len(pf_lst)
        for pf_lst_i in range(1, pf_lst_num + 1):
            runner.check_time()
            pf = wait_presence_element(driver, (By.XPATH, f"//div[@class='leeko-member']/div[@class='mem-List']/div[@class='leeko-member__list'][{pf_lines_i}]//a[{pf_lst_i}]"))
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", pf)  # 크롤링 pf로 화면 스크롤
            name = wait_presence_element(pf, (By.XPATH, './/div[2]/strong/span')).text
            job = wait_presence_element(pf, (By.XPATH, './/div[2]/p')).text
            call = wait_presence_element(pf, (By.XPATH, './/div[3]/p[1]')).text.split('\n')[1]
            print(name, job, call)

            key = (name, job, call)
            if rec.is_done(key) or rec.is_given_up(key):
                continue

            try:
                driver.execute_script("arguments[0].click();", pf)
                time.sleep(3)
                row = parse_detail(driver)

                save_url = driver.current_url
                if old_exist_data:
                    new = "-" if save_url in old_exist_data else "Y"
                else:
                    new = '-'
                row.update(company=company, name=name, job=job, call=call, url=save_url, new=new)
                rec.add(key, row)  # 수집에 성공한 뒤에만 등록

                driver.back()
                time.sleep(3)
            except Exception:
                runner.person_failed(key, category)
                raise  # 카테고리 처음부터 다시 (이미 수집한 사람은 건너뜀)


def main():
    n_categories = count_categories()
    # 재시도·2회차·접속 확인·제한 시간은 공통 엔진(Runner)이 처리
    # 광장은 기존처럼 카테고리마다(재시도마다) 브라우저를 새로 띄우고, 재시도 전 60초 대기
    runner = Runner("광장", rec, factory=new_driver, site_check=page_opens(URL), max_attempts=MAX_ATTEMPTS,
                    retry_wait=RETRY_WAIT, fresh_driver_per_unit=True)
    runner.run(range(2, n_categories + 1), crawl_category, label_of=lambda c: f"카테고리 {c}")

if __name__ == "__main__":
    main()

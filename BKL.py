import time
import warnings
warnings.filterwarnings('ignore')

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from crawl_utils import PageNotUpdated, Recorder, Runner, load_previous, page_opens, reraise_if_dead, wait_until

# 태평양 크롤링 코드
company = "태평양"
URL = "https://www.bkl.co.kr/law/member?searchYn=Y"
MAX_ATTEMPTS = 6       # 구분(관련/주요 구성원)당 시도 횟수 (재시도 시 이미 수집한 사람은 건너뜀)

df_old, old_exist_data = load_previous("BKL")
rec = Recorder("BKL", df_old)


def wait_presence_element(driver, locator, timeout=15):
    return WebDriverWait(driver, timeout).until(EC.presence_of_element_located(locator))
def wait_presence_elements(driver, locator, timeout=15):
    return WebDriverWait(driver, timeout).until(EC.presence_of_all_elements_located(locator))


def parse_detail(driver):
    # 경력, 학력, 자격, 수상, 주요업무실적, 외부활동 없는 경우를 대비하여 기본값 설정
    career, education, eligibility, awards, performance, activity = "", "", "", "", "", ""

    # 이메일
    email = driver.find_element(By.XPATH, '//*[@id="content"]/div[1]/div[1]/div[3]/ul[2]/li[3]/span[2]').text

    # 상세 소개글
    pf_introduction = driver.find_elements(By.XPATH, '//*[@id="content"]/div[3]/div[1]/div[1]/div[2]/p')
    intro_total = []
    for intro in pf_introduction:
        intro_total.append(intro.text)
    introduction = '###'.join(intro_total)

    # 관련 분야
    fields_lst = driver.find_elements(By.CSS_SELECTOR, ' div.prof-business-container ul.prof-business-list > li')
    fields_total = []
    for field in fields_lst:
        field_text = field.find_element(By.XPATH, './/a').get_attribute("textContent")
        fields_total.append(field_text)
    related_fields = '###'.join(fields_total)

    sections = driver.find_elements(By.CSS_SELECTOR, '.prof-section.ui-scroll-spy-section.ui-box')
    for section in sections:
        title_ = section.find_element(By.CLASS_NAME, "prof-title")
        title = title_.text.strip()
        # 경력, 학력, 자격취득
        if title in ["경력", "학력", "자격취득"]:
            box_lst = section.find_elements(By.XPATH, './/div[2]/div/div')
            box_total = []
            for box in box_lst:
                content = box.find_element(By.XPATH, './/span[2]').text
                period = box.find_element(By.XPATH, './/span[1]').text
                box_total.append(f'{content} ({period})')
            if title == "경력":
                # 기타 경력이 있다면 추가로 저장
                try:
                    hidden_career = section.find_elements(By.CSS_SELECTOR, 'div.prof-list-container > div.prof-contents-hidden div')
                    for hidden in hidden_career:
                        hidden_content = hidden.find_element(By.XPATH, './/span[2]').get_attribute("textContent")
                        hidden_period = hidden.find_element(By.XPATH, './/span[1]').get_attribute("textContent")
                        box_total.append(f'{hidden_content} ({hidden_period})')
                except Exception as e:
                    reraise_if_dead(e)
                career = '###'.join(box_total)
            elif title == "학력":
                education = '###'.join(box_total)
            else:
                eligibility = '###'.join(box_total)
        elif "주요활동" in title:
            try:
                main_action_button = title_.find_element(By.XPATH, './/button')
                driver.execute_script("arguments[0].click();", main_action_button)
                time.sleep(0.3)
            except Exception as e:
                reraise_if_dead(e)
            # 수상, 외부 활동
            try:
                contents_total = []
                find_contents = section.find_elements(By.CSS_SELECTOR, " div.prof-list-container")
                for what_contents in find_contents:
                    len_contents = what_contents.find_elements(By.XPATH, './/div')
                    contents_title = len_contents[0].text.strip()
                    contents_imsi = []
                    for cont in len_contents[1:]:
                        contents_imsi.append(cont.text)
                    # 수상
                    if contents_title == "수상":
                        contents_text = '###'.join(contents_imsi)
                        awards = contents_text
                    # 외부활동
                    else:
                        contents_text = '@@@'.join(contents_imsi)
                        contents_total.append(f"{contents_title}@#@{contents_text}")
                activity = '###'.join(contents_total)
            except Exception as e:
                reraise_if_dead(e)

        # 주요 업무 실적
        elif "주요 업무사례" in title:
            performance_lst = section.find_elements(By.CSS_SELECTOR, 'div.prof-contents-full > div.prof-list-container')
            performance_total = []
            for perform in performance_lst:
                # 주요 업무 사례에 세부제목이 있는 경우
                try:
                    perform_title = perform.find_element(By.CSS_SELECTOR, 'div.prof-list-tit01').get_attribute("textContent")
                except Exception as e:
                    reraise_if_dead(e)
                    perform_title = ""
                perform_contents = perform.find_elements(By.CSS_SELECTOR, 'div.prof-list-txt01')
                perform_content_imsi = []
                for perf_con in perform_contents:
                    perform_content_imsi.append(perf_con.get_attribute("textContent"))
                perform_content_text = '@@@'.join(perform_content_imsi)

                if perform_title:
                    performance_total.append(f'{perform_title}@#@{perform_content_text}')
                else:
                    performance_total.append(perform_content_text)
            performance = '###'.join(performance_total)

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
        'language': "",  # 태평양은 사용언어 정보가 없음
        'activity': activity,
    }


def click_more(driver, id, button_id, page):
    """더보기 버튼 클릭. 기존처럼 1회 + 재시도 1회 모두 15초 안에 못 찾으면 마지막으로 판단.
    누른 뒤에는 다음 묶음(ul[page+1])이 실제로 생겼는지 확인 (최대 30초, 안 생기면 한 번 더 누름).
    드라이버 오류(ReadTimeoutError 등)는 여기서 잡지 않고 위로 올려서 드라이버를 재시작함"""
    button_xpath = f'//*[@id="{id}"]/div[{button_id}]/button'
    next_block = f'//*[@id="{id}"]/ul[{page + 1}]/li'
    for attempt in (1, 2):
        try:
            button = WebDriverWait(driver, 15).until(EC.element_to_be_clickable((By.XPATH, button_xpath)))
            driver.execute_script("arguments[0].scrollIntoView({block: 'nearest'});", button)
            driver.execute_script("arguments[0].click();", button)
            time.sleep(6)
            break
        except TimeoutException:
            if attempt == 1:
                print("버튼 클릭을 재시도 합니다.")
    else:
        return False

    if not wait_until(lambda: driver.find_elements(By.XPATH, next_block)):
        print(f"  더보기 후 {page + 1}번째 묶음이 안 보여 한 번 더 누릅니다.")
        buttons = driver.find_elements(By.XPATH, button_xpath)
        if buttons:
            driver.execute_script("arguments[0].click();", buttons[0])
        if not wait_until(lambda: driver.find_elements(By.XPATH, next_block)):
            raise PageNotUpdated(f"더보기를 눌러도 {page + 1}번째 묶음이 나오지 않습니다")
    return True


# 주요 구성원 id = isMainY, button_id = 2
# 관련 구성원 id = isMainN, button_id = 3
# button_id는 "더보기 버튼" 클릭 시 XPATH 내 달라지는 div 리스트 넘버
SECTIONS = [("isMainN", 3, "관련 구성원"), ("isMainY", 2, "주요 구성원")]


def bkl_crawling(driver, section, runner):
    """구분(관련/주요 구성원) 하나 수집. 재시도 때는 runner가 기억한 묶음(page)까지
    더보기만 눌러 바로 이동하고, 이미 수집한 사람은 건너뜀"""
    id, button_id, label = section
    page = 1
    driver.get(URL)
    driver.maximize_window()
    time.sleep(1)

    resume_page = runner.resume_page(section)
    if resume_page > 1:
        print(f"[{label}] {resume_page}번째 묶음부터 이어서 진행합니다.")
    while page < resume_page:  # 이미 끝낸 묶음은 읽지 않고 더보기만 누름
        wait_presence_element(driver, (By.XPATH, f'//*[@id="{id}"]/ul[{page}]/li[1]/a[1]/div[1]'))
        if not click_more(driver, id, button_id, page):
            return
        page += 1

    while True:
        runner.set_page(section, page)
        scroll = wait_presence_element(driver, (By.XPATH, f'//*[@id="{id}"]/ul[{page}]/li[1]/a[1]/div[1]'))
        driver.execute_script("arguments[0].scrollIntoView(true);", scroll)
        time.sleep(1)

        pf_lst = wait_presence_elements(driver, (By.XPATH, f'//*[@id="{id}"]/ul[{page}]/li'))
        for i in range(1, len(pf_lst) + 1):
            runner.check_time()
            pf = wait_presence_element(driver, (By.XPATH, f'//*[@id="{id}"]/ul[{page}]/li[{i}]/a[1]'))
            # 이름, 직업, 전화번호
            name = pf.find_element(By.XPATH, './/div[2]').text
            job = pf.find_element(By.XPATH, './/div[3]').text
            call = pf.find_element(By.XPATH, './/div[5]').text.replace('T.', '')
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
                time.sleep(4)
            except Exception:
                runner.person_failed(key, section, page)
                raise  # 이 구분을 다시 (기억한 묶음부터, 이미 수집한 사람은 건너뜀)

        if not click_more(driver, id, button_id, page):
            print(f"현재 {page} 페이지까지 완료")
            print("더보기 버튼을 찾을 수 없습니다.")
            return
        print(page, "페이지 완료")
        page += 1


def main():
    # 재시도·2회차·접속 확인·제한 시간은 공통 엔진(Runner)이 처리
    # 태평양은 기존처럼 구분마다(재시도마다) 브라우저를 새로 띄움
    runner = Runner("태평양", rec, site_check=page_opens(URL), max_attempts=MAX_ATTEMPTS,
                    fresh_driver_per_unit=True)
    runner.run(SECTIONS, bkl_crawling, label_of=lambda sec: sec[2])

if __name__ == "__main__":
    main()

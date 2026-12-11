import re
import time
import traceback
import warnings
warnings.filterwarnings('ignore')

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from crawl_utils import (PageNotUpdated, Recorder, Runner, create_driver, is_driver_dead, load_previous,
                         recover, reraise_if_dead, wait_until)

# 세종 크롤링 코드
company = "세종"
URL = "https://www.shinkim.com/kor/member"
MAX_ATTEMPTS = 5       # 카테고리 하나당 시도 횟수 (재시도 시 이미 수집한 사람은 건너뜀)
MAX_DETAIL_TRY = 6     # 상세 페이지 새로고침 재시도 횟수 (기존 값)

df_old, old_exist_data = load_previous("Shin_Kim")
rec = Recorder("Shin_Kim", df_old)


def open_member_page(driver):
    print("세종 구성원 페이지 접속 중")
    driver.get(URL)
    driver.maximize_window()
    time.sleep(10)


def site_check(driver):
    """접속 확인: 기존과 같은 방식으로 페이지를 열고(10초 대기) 카테고리 목록이 보이면 성공"""
    open_member_page(driver)
    if not driver.find_elements(By.XPATH, '//*[@id="bizCode"]/option'):
        raise RuntimeError("카테고리 목록이 보이지 않습니다")


def count_categories(driver):
    for attempt in range(1, 4):
        try:
            if driver is None:
                driver = create_driver()
            open_member_page(driver)
            n = len(driver.find_elements(By.XPATH, '//*[@id="bizCode"]/option'))
            if n:
                return n, driver
            print(f"카테고리 목록이 비어 있습니다 ({attempt}/3)")
        except Exception as e:
            driver = recover(driver, e, "카테고리 개수 확인", attempt, 3)
    raise RuntimeError("카테고리 개수를 확인하지 못했습니다.")


def parse_detail(driver, email):
    """기존 상세 수집 코드 그대로. 성공하면 dict 반환, 실패하면 예외"""
    # 상세 소개글, 관련 분야 (항목이 없을 때 이전 사람 값이 남지 않도록 여기서 한 번만 초기화)
    # ※ 기존에는 for문 안에서 introduction을 매번 ""로 초기화해서, "개요" 뒤에 다른 항목이 오면 소개글이 지워졌음
    introduction, related_fields = "", ""
    overviews = driver.find_elements(By.CSS_SELECTOR, 'div#overview div.subsection')
    for overview in overviews:
        title = overview.find_element(By.CSS_SELECTOR, 'h5.subsection-name').get_attribute("textContent").strip()
        if title == "개요":
            introduction = overview.find_element(By.CSS_SELECTOR, ' p.para').text.replace('\n', ' ')
        elif title == "관련 업무분야":
            # 관련 분야
            fields_lst = overview.find_elements(By.CSS_SELECTOR, ' ul.related-work li')
            fields_total = []
            for field in fields_lst:
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", field)
                fields_total.append(field.get_attribute("textContent").replace('\n', ' ').strip())
            related_fields = '###'.join(fields_total)
            time.sleep(2)

    # 경력
    wait = WebDriverWait(driver, 10)
    career_box = wait.until(EC.presence_of_element_located((By.ID, "professionalCareer")))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", career_box)
    title = career_box.find_element(By.CSS_SELECTOR, 'h5.subsection-name').text
    # 경력 더보기 버튼 존재 시 클릭
    while True:
        try:
            career_button = career_box.find_element(By.CSS_SELECTOR, 'button span.open')
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", career_button)
            time.sleep(0.5)
            driver.execute_script("arguments[0].click();", career_button)
            time.sleep(1)
        except Exception as e:
            reraise_if_dead(e)
            break
    career_lst = career_box.find_elements(By.CSS_SELECTOR, 'div.data-list-area li.data-item')
    career_total = []
    for careers in career_lst:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", careers)
        try:
            period = careers.find_element(By.CSS_SELECTOR, 'span.data-head').text
        except Exception as e:
            reraise_if_dead(e)
            period = ""
        content = careers.find_element(By.CSS_SELECTOR, 'span.data-body').text
        if not period:
            career_total.append(content)
        else:
            career_total.append(f'{content} ({period})')
    career = '###'.join(career_total)
    time.sleep(1)

    # 학력, 자격, 수상
    detail_table = driver.find_elements(By.CSS_SELECTOR, 'div#keyExperience div.subsection')
    education, eligibility, awards, assessment, activity, performance, language = "", "", "", "", "", "", ""
    for detail in detail_table:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", detail)
        time.sleep(0.5)
        detail_title = detail.find_element(By.CSS_SELECTOR, 'h5.subsection-name').text
        # 외부 평가
        assessment_flag = False
        if detail_title == "외부 평가" or detail_title == "외부 활동":
            assessment_flag = True

        if detail_title in ["학력", "자격", "수상 내역", "외부 평가", "외부 활동"]:
            while True:
                try:
                    button = detail.find_element(By.CSS_SELECTOR, 'button span.open')
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
                    driver.execute_script("arguments[0].click();", button)
                    time.sleep(2)
                except Exception as e:
                    reraise_if_dead(e)
                    break
            detail_contents = detail.find_elements(By.CSS_SELECTOR, 'div.data-list-area li.data-item')
            box_total = []
            for detail_content in detail_contents:
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", detail_content)
                try:
                    period = detail_content.find_element(By.CSS_SELECTOR, 'span.data-head').text
                except Exception as e:
                    reraise_if_dead(e)
                    period = ""
                content = detail_content.find_element(By.CSS_SELECTOR, 'span.data-body').text
                if assessment_flag or not period:
                    box_total.append(content)
                else:
                    box_total.append(f'{content} ({period})')

            if detail_title == "학력":
                education = '###'.join(box_total)
            elif detail_title == "자격":
                eligibility = '###'.join(box_total)
            elif detail_title == "수상 내역":
                awards = '###'.join(box_total)
            elif detail_title == "외부 평가":
                assessment = '###'.join(box_total)
            else:
                activity = '###'.join(box_total)
        elif detail_title == "주요 업무 실적":
            cont_element = detail.find_element(By.CSS_SELECTOR, 'div.data-list-area > div.inner')
            children = cont_element.find_elements(By.XPATH, "./*")
            detail_results = ""
            for child in children:
                if child.tag_name == "h6":
                    if detail_results:
                        detail_results += f'###{child.get_attribute("textContent")}@#@'
                    else:
                        detail_results += f"{child.get_attribute("textContent")}@#@"
                elif child.tag_name == "ul":
                    for ch in child.find_elements(By.CSS_SELECTOR, 'li'):
                        ch_text = ch.get_attribute("textContent")
                        if detail_results:
                            detail_results += f'@@@{ch_text}'
                        else:
                            detail_results += ch_text
            performance = detail_results
        elif detail_title == "언어":
            language = detail.find_element(By.CSS_SELECTOR, ' p.para').text

    return {
        'email': email,
        'introduction': introduction,
        'related_fields': related_fields,
        'career': career,
        'education': education,
        'eligibility': eligibility,
        'awards': awards,
        'assessment': assessment,
        'performance': performance,
        'language': language,
        'activity': activity,
    }


def select_category(driver, category):
    time.sleep(1)
    category_box = driver.find_element(By.XPATH, f'//*[@id="bizCode"]')
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", category_box)  # 카테고리 박스로 스크롤
    driver.execute_script("arguments[0].click();", category_box)  # 카테고리 박스 클릭
    time.sleep(0.5)
    cate = category_box.find_element(By.XPATH, f'.//option[{category}]')
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", cate)  # 카테고리 요소로 스크롤
    cate.click()
    print("-----", cate.text, "-----")
    time.sleep(0.5)
    search_button = driver.find_element(By.CSS_SELECTOR, "button.btn.theme-b.type-a.rise-03")
    driver.execute_script("arguments[0].click();", search_button)  # 검색 버튼 클릭
    time.sleep(3)


def page_signature(driver):
    """화면에 보이는 모든 구성원 이름 (현재 페이지 표시가 없을 때의 보조 확인용)"""
    return tuple(a.text for a in driver.find_elements(By.CSS_SELECTOR, 'li.data-item a.text'))


def current_page_number(driver):
    """페이지 번호 중 class="current"가 붙은 번호 (없으면 None)"""
    cur = driver.find_elements(By.CSS_SELECTOR, 'span.pagination a.current')
    return cur[0].get_attribute("textContent").strip() if cur else None


def open_link(driver, el):
    """링크면 주소로 바로 이동(가장 확실), 주소가 없으면 기존처럼 자바스크립트 클릭"""
    href = el.get_attribute("href") or ""
    if "page=" in href:
        driver.get(href)
    else:
        driver.execute_script("arguments[0].click();", el)


def wait_page(driver, target, old_sig):
    """target 페이지로 바뀌었는지: 현재 페이지 표시(class="current")가 target이면 성공.
    표시를 못 찾으면 목록 전체가 바뀌었는지로 판단"""
    def changed():
        cur = current_page_number(driver)
        if cur is not None:
            return cur == str(target) and bool(page_signature(driver))
        sig = page_signature(driver)
        return bool(sig) and sig != old_sig
    return wait_until(changed)


def jump_to_page(driver, target):
    """재시도 때 이어서 할 페이지로 바로 이동. 페이지 주소의 page 값(0부터 시작)만 바꿔서 엶.
    성공하면 True, 링크 주소를 못 찾거나 안 열리면 False (그때는 한 장씩 넘김)"""
    links = driver.find_elements(By.CSS_SELECTOR, 'span.pagination a')
    href = links[0].get_attribute("href") if links else ""
    if not href or not re.search(r"[?&]page=\d+", href):
        return False
    old = page_signature(driver)
    driver.get(re.sub(r"([?&]page=)\d+", rf"\g<1>{target - 1}", href, count=1))
    time.sleep(2)
    return wait_page(driver, target, old)


def goto_next_page(driver, page_num):
    """다음 페이지(page_num + 1)로 이동. 더 이상 넘어갈 페이지가 없으면 False.
    - 다음 번호 링크가 보이면 그 주소로 이동 (번호 묶음의 끝이라 안 보이면 '다음' 버튼)
    - 이동 후 현재 페이지 표시가 바뀌었는지 확인 (최대 30초, 안 바뀌면 한 번 더)"""
    target = page_num + 1
    try:
        nexts = driver.find_elements(By.CSS_SELECTOR, 'span.direction a.next')
        if not nexts:  # 다음으로 넘어갈 페이지가 없으면
            return False
        exist_next = nexts[0]
        if "disabled" in (exist_next.get_attribute("class") or ""):
            return False
        pagination = driver.find_element(By.CSS_SELECTOR, 'span.pagination')
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", pagination)
        links = pagination.find_elements(By.XPATH, f'.//a[normalize-space()="{target}"]')
        old = page_signature(driver)
        if links:
            click_target, via_next = links[0], False
            print(f"{links[0].get_attribute("textContent").strip()}페이지를 클릭합니다.")
        else:
            click_target, via_next = exist_next, True
            print(f"{target}페이지 번호가 보이지 않아 '다음' 버튼을 누릅니다.")
        open_link(driver, click_target)
        time.sleep(2)
    except Exception as e:
        reraise_if_dead(e)  # 드라이버 오류를 '마지막 페이지'로 착각하지 않도록
        return False

    if wait_page(driver, target, old):
        return True

    print(f"  {target}페이지로 안 바뀌어 한 번 더 시도합니다. (현재 표시: {current_page_number(driver)})")
    try:
        links = driver.find_elements(By.XPATH, f'//span[contains(@class,"pagination")]//a[normalize-space()="{target}"]')
        if links:
            open_link(driver, links[0])
        elif not jump_to_page(driver, target) and via_next:
            # 번호도 없고 주소로도 못 가고 '다음' 버튼으로도 그대로면 마지막 페이지로 판단 (기존 코드와 같은 결론)
            print(f"  '다음' 버튼을 눌러도 그대로라 {page_num}페이지를 마지막으로 봅니다.")
            return False
    except Exception as e:
        reraise_if_dead(e)
    if wait_page(driver, target, old):
        return True
    raise PageNotUpdated(f"{target}페이지로 넘어가지 않습니다 (현재 표시: {current_page_number(driver)})")


def crawl_category(driver, category, runner):
    """카테고리 하나 수집. 재시도 때는 runner가 기억한 페이지부터 이어서 진행"""
    if runner.needs_reload:  # 재시도이거나 새 브라우저일 때만 페이지를 새로 열어 깨끗한 상태에서 시작
        open_member_page(driver)
    print(f"{category - 1}번째 카테고리를 크롤링합니다.")
    page_num = 1  # 뒤에서 page 넘길 때 사용하는 page_number
    select_category(driver, category)

    resume_page = runner.resume_page(category)
    if resume_page > 1:
        print(f"  {resume_page}페이지부터 이어서 진행합니다.")
        if jump_to_page(driver, resume_page):  # 페이지 주소로 바로 이동
            page_num = resume_page
    while page_num < resume_page:  # 주소로 못 갔으면 한 장씩 넘김 (목록은 읽지 않음)
        if not goto_next_page(driver, page_num):
            return
        page_num += 1

    while True:
        runner.set_page(category, page_num)
        # 주요구성원, 구성원 상관없이 화면에 뜨는 모든 pf 정보 가져옴
        pf_lst = driver.find_elements(By.CSS_SELECTOR, 'li.data-item')  # 구성원 리스트
        for pf in pf_lst:
            runner.check_time()
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", pf)  # 크롤링 pf로 화면 스크롤
            time.sleep(0.5)
            pf_name = pf.find_element(By.CSS_SELECTOR, 'a.text')
            name = pf_name.text
            job = pf.find_element(By.CSS_SELECTOR, 'span.sort').text
            call = pf.find_element(By.CSS_SELECTOR, 'span.info-item.telephone').text
            email = pf.find_element(By.CSS_SELECTOR, 'span.info-item.email').text

            key = (name, job, call)
            if rec.is_done(key) or rec.is_given_up(key):
                continue

            print(name, job, call)
            driver.execute_script("arguments[0].click();", pf_name)
            time.sleep(3)

            for try_cnt in range(1, MAX_DETAIL_TRY + 1):
                try:
                    row = parse_detail(driver, email)
                    save_url = driver.current_url
                    if old_exist_data:
                        new = "-" if save_url in old_exist_data else "Y"
                    else:
                        new = '-'
                    row.update(company=company, name=name, job=job, call=call, url=save_url, new=new)
                    rec.add(key, row)  # 수집에 성공한 뒤에만 등록
                    driver.back()
                    time.sleep(3)
                    break
                except Exception as e:
                    if is_driver_dead(e):
                        runner.person_failed(key, category, page_num)
                        raise  # 새로고침으로 해결 안 됨 → 드라이버 재시작
                    print(f"오류 발생: {type(e).__name__} ({try_cnt}/{MAX_DETAIL_TRY})")
                    print("-" * 30)
                    traceback.print_exc()
                    print("-" * 30)
                    print("새로고침 후 재시도 합니다.")
                    driver.refresh()
                    time.sleep(4)
            else:
                # 6번 모두 실패: 이 사람은 건너뛰고(2회차에 다시 시도), 상세 페이지에 남아 있으므로 카테고리를 다시 엶
                runner.person_failed(key, category, page_num)
                rec.give_up(key)
                raise RuntimeError(f"{name} 상세 수집 {MAX_DETAIL_TRY}회 실패 → 카테고리 재진입")

        # 페이지가 넘어갈 수 있으면 다음 페이지로 이동, 더이상 넘어갈 페이지가 없으면 끝
        if not goto_next_page(driver, page_num):
            break
        page_num += 1


def main():
    n_categories, driver = count_categories(None)
    # 재시도·2회차·접속 확인·제한 시간은 공통 엔진(Runner)이 처리
    runner = Runner("세종", rec, site_check=site_check, max_attempts=MAX_ATTEMPTS)
    runner.driver = driver  # 카테고리 개수를 셀 때 연 페이지를 그대로 이어서 사용 (기존 흐름)
    runner.run(range(2, n_categories + 1), crawl_category, label_of=lambda c: f"카테고리 {c}")

if __name__ == "__main__":
    main()

import time
import warnings
warnings.filterwarnings('ignore')

import tqdm
from selenium.webdriver.common.by import By

from crawl_utils import PageNotUpdated, Recorder, Runner, load_previous, page_opens, reraise_if_dead, wait_until

# 화우 크롤링 코드
company = "화우"
URL = "https://www.hwawoo.com/kor/professionals/members?lang=ko"
MAX_ATTEMPTS = 5      # 목록 전체 시도 횟수 (재시도 시 이미 수집한 사람은 건너뜀)
MAX_MORE_CLICK = 300  # 더보기 무한 반복 방지

df_old, old_exist_data = load_previous("Hwawoo")
rec = Recorder("Hwawoo", df_old)


def count_items(driver):
    return len(driver.find_elements(By.XPATH, '//*[@id="contentsList"]/div'))


def open_list(driver):
    driver.get(URL)
    driver.maximize_window()
    time.sleep(3)
    search_button = driver.find_element(By.CSS_SELECTOR, '#container > div.lawyer-search-wrap > div > div.box-input-wrap.with-select > div.box-input.ty-search > button.icon-search-big')
    driver.execute_script("arguments[0].click();", search_button)
    time.sleep(1)

    # 더보기 버튼 모두 클릭
    for _ in range(MAX_MORE_CLICK):
        buttons = driver.find_elements(By.XPATH, '//*[@id="moreButton"]/button')
        if not buttons:
            break
        button = buttons[0]
        driver.execute_script("arguments[0].scrollIntoView({block: 'nearest'});", button)
        time.sleep(2)
        if button.is_displayed():
            before = count_items(driver)
            driver.execute_script("arguments[0].click();", button)
            time.sleep(3)
            # 목록이 실제로 늘어났는지 확인 (느릴 때 최대 30초 대기, 안 늘면 한 번 더 누름)
            if not wait_until(lambda: count_items(driver) > before):
                print("  더보기 후 목록이 늘지 않아 한 번 더 누릅니다.")
                if button.is_displayed():
                    driver.execute_script("arguments[0].click();", button)
                if not wait_until(lambda: count_items(driver) > before) and button.is_displayed():
                    raise PageNotUpdated(f"더보기를 눌러도 목록이 {before}명에서 늘지 않습니다")
        else:
            # 로딩 중이라 잠깐 안 보이는 경우가 있어 한 번 더 확인
            time.sleep(3)
            if not button.is_displayed():
                break
    else:
        raise RuntimeError(f"더보기 버튼을 {MAX_MORE_CLICK}번 넘게 눌렀습니다.")


def parse_detail(driver):
    # 이메일
    email = driver.find_element(By.CSS_SELECTOR, ' span.email').text

    # 관련분야, 경력, 학력, 자격, 수상, 주요업무실적
    detail_table = driver.find_elements(By.CSS_SELECTOR, ' div.tab-wrap.box-detail-contents.tab-ctrl > article[class^="dtail"]')
    introduction, related_fields, career, education, eligibility, awards, performance, language, activity = "", "", "", "", "", "", "", "", ""
    for detail in detail_table:
        detail_title = detail.find_element(By.CSS_SELECTOR, 'h3').get_attribute("textContent").strip()

        if detail_title == "소개":
            introduction = detail.find_element(By.CSS_SELECTOR, 'div.intro-wrap').text.replace('\n', ' ').strip()
        elif detail_title in ["업무분야", "경력", "학력", "자격", "수상"]:
            while True:
                try:
                    button = detail.find_element(By.XPATH, './/div[2]/button')
                    if button.is_displayed() and button.text == "더보기":
                        button.click()
                    else:
                        break
                except Exception as e:
                    reraise_if_dead(e)
                    break
            detail_contents = detail.find_elements(By.CSS_SELECTOR, 'ul.dot-list li')
            box_total = []
            for detail_content in detail_contents:
                content = detail_content.text
                if detail_title in ["경력", "학력"]:
                    try:
                        period, cont = content.split('\n')
                        box_total.append(f'{cont} ({period})')
                    except ValueError:
                        box_total.append(content)
                else:
                    box_total.append(content)
            # 자격의 경우, 리스트 형식일 때도 있고 아닐 때도 있어서
            # 리스트 형식이 아니어서 저장이 안되었을 경우에 대한 if문
            if detail_title == "자격" and not len(detail_contents):
                content = detail.find_element(By.XPATH, './/div[2]/div').text
                box_total.append(content)

            if detail_title == "업무분야":
                related_fields = '###'.join(box_total)
            elif detail_title == "경력":
                career = '###'.join(box_total)
            elif detail_title == "학력":
                education = '###'.join(box_total)
            elif detail_title == "자격":
                eligibility = '###'.join(box_total)
            else:
                awards = '###'.join(box_total)
        elif detail_title in ["주요업무사례", "기고"]:
            added_result = ""  # 내용이 없을 때 이전 사람 값이 남지 않도록
            added_total = []
            perf = detail.find_element(By.CSS_SELECTOR, 'div.box-fold-wrap.short > div')
            added_content = perf.find_elements(By.CSS_SELECTOR, 'ul')
            added_title = perf.find_elements(By.CSS_SELECTOR, 'p')
            if added_title:
                for tits, conts in zip(added_title, added_content):
                    conts_elements = conts.find_elements(By.CSS_SELECTOR, 'li')
                    cts = '@@@'.join([el.get_attribute("textContent") for el in conts_elements])
                    added_total.append(f'{tits.get_attribute("textContent")[1:-1]}@#@{cts}')
                added_result = '###'.join(added_total)
            else:
                # 소제목 없이 ul이 여러 개인 경우 모든 ul의 항목을 이어 붙임
                # ※ 기존에는 ul마다 덮어써서 마지막 ul만 남았음 (ul이 하나면 결과는 기존과 같음)
                all_items = []
                for conts in added_content:
                    conts_elements = conts.find_elements(By.CSS_SELECTOR, 'li')
                    all_items.extend([el.get_attribute("textContent") for el in conts_elements])
                added_result = '###'.join(all_items)
            if detail_title == "주요업무사례":
                performance = added_result
            else:
                activity = added_result
        elif detail_title == "언어":
            language = detail.find_element(By.XPATH, './/div[2]/div').text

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


def crawl(driver, unit, runner):
    """화우는 목록 전체가 한 단위 (더보기로 전부 펼친 뒤 차례로 수집)"""
    open_list(driver)
    pf_lst = driver.find_elements(By.XPATH, '//*[@id="contentsList"]/div')
    print(f"목록 {len(pf_lst)}명")
    for i in tqdm.tqdm(range(1, len(pf_lst) + 1)):
        runner.check_time()
        pf = driver.find_element(By.XPATH, f'//*[@id="contentsList"]/div[{i}]')
        driver.execute_script("arguments[0].scrollIntoView({block: 'nearest'});", pf)  # 크롤링 pf로 화면 스크롤
        time.sleep(1)
        name = pf.find_element(By.CSS_SELECTOR, 'strong.name').text
        job = pf.find_element(By.CSS_SELECTOR, 'span.grade').text
        call = '-'.join(pf.find_element(By.CSS_SELECTOR, 'span.tel').text.split())

        key = (name, job, call)
        if rec.is_done(key):
            continue
        if rec.is_given_up(key):
            continue

        print(i, "번째 PF", name, job, call)
        try:
            pf.click()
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
            runner.person_failed(key, unit)
            raise  # 화면 상태를 알 수 없으므로 목록부터 다시 (이미 수집한 사람은 건너뜀)


def main():
    # 재시도·2회차·접속 확인·제한 시간은 공통 엔진(Runner)이 처리
    runner = Runner("화우", rec, site_check=page_opens(URL), max_attempts=MAX_ATTEMPTS)
    runner.run(["전체 목록"], crawl)

if __name__ == "__main__":
    main()

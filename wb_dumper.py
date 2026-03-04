import json
import time
import urllib.parse
from curl_cffi import requests

# Selenium Imports
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from webdriver_manager.chrome import ChromeDriverManager

# Импорт конфигурации
from config import Config


def dump_search_api(query: str):
    """
    Выполняет запрос к API поиска WB и сохраняет ответ.
    Возвращает первый найденный товар или None.
    """
    print(f"\n--- 1. ДАМП API ПОИСКА ('{query}') ---")

    session = requests.Session(impersonate=Config.IMPERSONATE)
    encoded_query = urllib.parse.quote(query)

    # Формируем полный URL используя шаблон из конфига
    params_str = Config.SEARCH_PARAMS_TEMPLATE.format(page=1, query=encoded_query)
    url = f"{Config.SEARCH_API_URL}?{params_str}"

    print(f"📡 GET: {Config.SEARCH_API_URL}...")

    try:
        resp = session.get(url, timeout=10)

        if resp.status_code == 200:
            try:
                data = resp.json()
            except json.JSONDecodeError:
                print("❌ Ошибка: Ответ не является JSON.")
                return None

            # Ищем продукты в разных структурах ответа (common v18/v4/v5 отличаются)
            products = data.get('data', {}).get('products') or data.get('products', [])

            if products:
                # Сохраняем первые 2 товара
                dump_data = products[:2]
                with open(Config.DUMP_FILE_JSON, "w", encoding="utf-8") as f:
                    json.dump(dump_data, f, ensure_ascii=False, indent=4)

                print(f"✅ УСПЕХ! Данные (2 товара) сохранены в '{Config.DUMP_FILE_JSON}'")
                return dump_data[0]
            else:
                print("⚠️ Товары не найдены в ответе API.")
        else:
            print(f"❌ Ошибка API: Status Code {resp.status_code}")

    except Exception as e:
        print(f"❌ Сбой запроса API: {e}")

    return None


def check_selenium_extraction(item: dict):
    """
    Открывает страницу товара через Selenium и проверяет CSS-селекторы.
    """
    if not item:
        print("⏭️ Пропуск этапа Selenium (нет входных данных).")
        return

    nm_id = item.get('id')
    # Формируем ссылку через шаблон
    url = Config.LINK_PRODUCT_TEMPLATE.format(nm_id=nm_id)

    print(f"\n--- 2. SELENIUM ДИАГНОСТИКА ---")
    print(f"🌍 Открываем: {url}")

    # Настройка драйвера
    chrome_options = webdriver.ChromeOptions()
    for arg in Config.Selenium.ARGUMENTS:
        chrome_options.add_argument(arg)

    if Config.Selenium.HEADLESS:
        chrome_options.add_argument('--headless')

    driver = None
    try:
        driver = webdriver.Chrome(
            service=Service(ChromeDriverManager().install()),
            options=chrome_options
        )

        driver.get(url)
        print(f"⏳ Ожидание загрузки JS ({Config.Selenium.PAGE_LOAD_TIMEOUT} сек)...")
        time.sleep(Config.Selenium.PAGE_LOAD_TIMEOUT)

        # 1. Дамп HTML
        html = driver.page_source
        with open(Config.DUMP_FILE_HTML, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"✅ HTML сохранен в '{Config.DUMP_FILE_HTML}'")

        # 2. Проверка селекторов из конфига
        print("\n--- РЕЗУЛЬТАТЫ ПАРСИНГА DOM ---")

        _check_element(driver, "Цена", Config.SELECTORS['price'])
        _check_element(driver, "Название", Config.SELECTORS['title'])
        _check_element(driver, "Продавец", Config.SELECTORS['seller'])

        # Специфичная проверка для таблицы (считаем элементы)
        try:
            params = driver.find_elements(By.CSS_SELECTOR, Config.SELECTORS['params_table_rows'])
            if params:
                print(f"📊 Характеристики: Найдено {len(params)} строк")
            else:
                print("📊 Характеристики: [Не найдены]")
        except Exception:
            print("📊 Характеристики: [Ошибка поиска]")

    except Exception as e:
        print(f"❌ Критическая ошибка Selenium: {e}")
    finally:
        if driver:
            driver.quit()
            print("\n✅ Браузер закрыт.")


def _check_element(driver, name, selector):
    """Вспомогательная функция для проверки одного элемента."""
    try:
        element = driver.find_element(By.CSS_SELECTOR, selector)
        value = element.text.strip()
        # Обрезаем слишком длинный текст для вывода в консоль
        display_value = (value[:50] + '...') if len(value) > 50 else value
        print(f"🔎 {name}: {display_value}")
    except Exception:
        print(f"🔎 {name}: [Элемент не найден]")


if __name__ == "__main__":
    # Запуск
    item = dump_search_api(Config.DEFAULT_QUERY)
    check_selenium_extraction(item)
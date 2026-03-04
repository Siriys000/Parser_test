import requests as std_requests
import pandas as pd
import time
import urllib.parse
import random
from concurrent.futures import ThreadPoolExecutor
from curl_cffi import requests as cffi_requests
from config import Config


def get_basket_index(vol: int) -> int:
    """
    Определяет индекс корзины (basket) на основе volume id.
    Использует пороговые значения из конфигурации.
    """
    for limit, index in Config.BASKET_THRESHOLDS:
        if vol <= limit:
            return index
    return Config.DEFAULT_BASKET


def get_possible_hosts(vol: int) -> list:
    """
    Генерирует список вероятных хостов CDN для данного volume.
    Включает основной индекс, соседние индексы (для надежности) и региональные зеркала.
    """
    b_index = get_basket_index(vol)
    hosts = []

    # Генерация основных и соседних хостов (+/- 2 индекса)
    # Это необходимо, так как WB периодически меняет распределение томов
    for offset in [0, -1, 1, -2, 2]:
        current_b = b_index + offset
        if 1 <= current_b <= 65:  # Валидация диапазона индексов
            basket_str = str(current_b).zfill(2)
            for template in Config.BASKET_TEMPLATES:
                hosts.append(template.replace("{vol}", basket_str))

    # Добавление статических региональных хостов
    hosts.extend(Config.REGIONAL_CDN)

    # Удаление дубликатов с сохранением порядка
    return list(dict.fromkeys(hosts))


def fetch_static_data(nm_id: int) -> dict:
    """
    Асинхронно запрашивает метаданные (JSON) с CDN.
    Возвращает JSON и рабочий хост для формирования ссылок на изображения.
    """
    vol = nm_id // 100000
    part = nm_id // 1000
    hosts = get_possible_hosts(vol)

    def check_host(host):
        path = Config.PATH_CARD_JSON.format(vol=vol, part=part, nm_id=nm_id)
        url = f"https://{host}{path}"
        try:
            r = std_requests.get(url, timeout=Config.TIMEOUT_STATIC)
            if r.status_code == 200:
                return {"json": r.json(), "host": host}
        except:
            pass
        return None

    # Параллельная проверка хостов для ускорения ответа
    with ThreadPoolExecutor(max_workers=Config.MAX_WORKERS) as executor:
        for result in executor.map(check_host, hosts):
            if result:
                return result

    # Fallback, если данные не найдены
    return {"json": {}, "host": "basket-01.wbbasket.ru"}


def search_wb_page(query: str, page: int, session: cffi_requests.Session) -> list:
    """
    Выполняет поиск товаров на указанной странице, перебирая доступные API эндпоинты.
    Обрабатывает коды ошибок 429 (Rate Limit).
    """
    encoded_query = urllib.parse.quote(query)
    params = Config.SEARCH_PARAMS_TEMPLATE.format(page=page, query=encoded_query)

    for base_url in Config.SEARCH_ENDPOINTS:
        url = f"{base_url}?{params}"
        print(f"   [Поиск] 📡 Запрос к: {base_url.split('/')[-2]} (стр. {page})")

        try:
            resp = session.get(url, timeout=Config.TIMEOUT_REQUEST)
            if resp.status_code == 200:
                data = resp.json()
                products = data.get('data', {}).get('products') or data.get('products', [])
                if products:
                    return products
                else:
                    print(f"   [Инфо] ⚠️ Пустой ответ (200 OK) на странице {page}.")
            elif resp.status_code == 429:
                print(f"   [Блок] 🚫 429 Too Many Requests.")
            else:
                print(f"   [Ошибка] ❌ HTTP {resp.status_code}")
        except Exception as e:
            print(f"   [Сбой] ❌ Ошибка соединения: {e}")

        time.sleep(1)  # Пауза перед переключением на резервный API
    return []


def parse_wildberries(query: str, total_max: int) -> list:
    """
    Основная функция оркестрации парсинга.
    1. Собирает ID товаров через Search API.
    2. Обогащает данные через CDN (описание, характеристики).
    3. Формирует итоговую структуру.
    """
    print(f"🚀 СТАРТ: Поиск '{query}', цель {total_max} шт.")

    session = cffi_requests.Session(impersonate="chrome131")
    session.headers.update(Config.HEADERS)

    all_raw_items = []

    # 1. Сбор артикулов (пагинация)
    for p in range(1, Config.MAX_PAGES_TO_SEARCH + 1):
        items = search_wb_page(query, p, session)
        if not items:
            break
        all_raw_items.extend(items)
        if len(all_raw_items) >= total_max:
            break
        time.sleep(random.uniform(Config.SLEEP_PAGE_MIN, Config.SLEEP_PAGE_MAX))

    all_raw_items = all_raw_items[:total_max]
    if not all_raw_items:
        return []

    print(f"✅ Найдено артикулов: {len(all_raw_items)}. Сбор детальной информации...")
    results = []

    # 2. Обогащение данных
    for idx, item in enumerate(all_raw_items):
        nm_id = item['id']
        vol, part = nm_id // 100000, nm_id // 1000

        # Извлечение цены
        price = 0
        for size in item.get('sizes', []):
            if price == 0 and 'price' in size:
                price = (size['price'].get('product') or size['price'].get('basic') or 0) / 100

        # Получение статики (описание, характеристики)
        static_data = fetch_static_data(nm_id)
        info_json = static_data["json"]
        host = static_data["host"]

        # Формирование ссылок на изображения
        pic_count = item.get('pics', 1)
        image_urls = []
        for i in range(1, pic_count + 1):
            url = f"https://{host}" + Config.PATH_IMAGE.format(vol=vol, part=part, nm_id=nm_id, index=i)
            image_urls.append(url)

        # Парсинг характеристик и поиск страны
        country = "Не указана"
        char_list = []
        for group in info_json.get('grouped_options', []):
            for opt in group.get('options', []):
                name, val = opt.get('name', ''), opt.get('value', '')
                char_list.append(f"{name}: {val}")
                if "Страна" in name:
                    country = val

        results.append({
            "Ссылка на товар": Config.LINK_PRODUCT.format(nm_id=nm_id),
            "Артикул": nm_id,
            "Название": item.get('name', ''),
            "Цена": price,
            "Описание": info_json.get('description', ''),
            "Ссылки на изображения": ", ".join(image_urls),
            "Характеристики": "\n".join(char_list),
            "Название селлера": item.get('supplier', item.get('brand', 'Неизвестно')),
            "Ссылка на селлера": Config.LINK_SELLER.format(id=item.get('supplierId')) if item.get('supplierId') else "",
            "Остатки по товару": item.get('totalQuantity', 0),
            "Рейтинг": item.get('reviewRating', 0),
            "Количество отзывов": item.get('feedbacks', 0),
            "Страна производства": country
        })

        if (idx + 1) % 50 == 0:
            print(f"📦 Обработано: {idx + 1}/{len(all_raw_items)}...")
        time.sleep(Config.SLEEP_ITEM)

    return results


def main():
    query = Config.DEFAULT_QUERY
    data = parse_wildberries(query, total_max=Config.MAX_ITEMS)

    if not data:
        print("\n❌ ОШИБКА: Данные не получены.")
        return

    df = pd.DataFrame(data)

    # Сохранение полного каталога
    filename_full = f"wb_full_{len(df)}.xlsx"
    df.to_excel(filename_full, index=False)

    # Фильтрация данных
    df['Цена'] = pd.to_numeric(df['Цена'], errors='coerce').fillna(0)
    df['Рейтинг'] = pd.to_numeric(df['Рейтинг'], errors='coerce').fillna(0)

    filtered = df[
        (df['Рейтинг'] >= 4.5) &
        (df['Цена'] <= 10000) &
        (df['Страна производства'].str.contains('Россия', case=False, na=False))
        ]

    filename_filtered = f"wb_filtered_{len(filtered)}.xlsx"
    filtered.to_excel(filename_filtered, index=False)

    print(f"\n🎉 Работа завершена!")
    print(f"📁 Полный отчет: {filename_full}")
    print(f"📁 Фильтр (Россия, >4.5, <10k): {filename_filtered}")


if __name__ == "__main__":
    main()
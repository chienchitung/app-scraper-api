from typing import List, Optional
from datetime import datetime
import re
import os
from google_play_scraper import reviews, Sort
import emoji
from langdetect import detect, LangDetectException
import requests
import urllib.parse

SERPAPI_KEY = os.getenv('SERPAPI_KEY')
SERPAPI_URL = 'https://serpapi.com/search.json'
MAX_PAGES = 10  # 最大抓取頁數，也作為 total_page_count 缺失時的預設值
_session = requests.Session()  # 重用連線，減少每次請求的 TLS/TCP 握手開銷

def detect_language(text):
    if not text or not isinstance(text, str):
        return 'unknown'
    
    text = emoji.replace_emoji(text, replace='')
    
    # 檢查中文字符
    if re.search(r'[\u4e00-\u9fff]', text):
        return 'zh'
    
    # 新增：檢查文本是否只包含英文字母、數字和常見標點
    if re.match(r'^[a-zA-Z0-9\s\.,!?\'"-]+$', text):
        return 'en'
    
    # 如果上述條件都不符合，才使用 langdetect
    try:
        lang = detect(text)
        return 'en' if lang == 'en' else 'unknown'
    except LangDetectException:
        return 'unknown'

def parse_apple_url(url: str) -> tuple[str, str]:
    """解析 Apple Store URL，取得國家代碼與 App ID"""
    try:
        # 解碼 URL
        decoded_url = urllib.parse.unquote(url)

        # 使用更精確的正則表達式
        pattern = r'apps\.apple\.com/(\w+)/app/[^/]+/id(\d+)'
        match = re.search(pattern, decoded_url)

        if not match:
            raise ValueError(f"Invalid Apple Store URL format: {url}")

        country_code = match.group(1)
        app_id = match.group(2)

        return country_code, app_id
    except Exception as e:
        print(f"Error parsing Apple Store URL: {str(e)}")
        raise

def fetch_apple_reviews_page(country: str, app_id: str, page_num: int) -> tuple:
    """透過 SerpApi Apple Reviews Engine 取得單頁 App Store 評論"""
    if not SERPAPI_KEY:
        print("未設定 SERPAPI_KEY 環境變數，無法抓取 App Store 評論")
        return [], 0

    params = {
        'engine': 'apple_reviews',
        'product_id': app_id,
        'country': country,
        'page': page_num,
        'api_key': SERPAPI_KEY
    }

    try:
        response = _session.get(SERPAPI_URL, params=params, timeout=30)

        if response.status_code != 200:
            print(f"第 {page_num} 頁請求失敗：狀態碼 {response.status_code}")
            return [], 0

        data = response.json()

        if data.get('error'):
            print(f"第 {page_num} 頁 SerpApi 回傳錯誤：{data['error']}")
            return [], 0

        total_pages = data.get('search_information', {}).get('total_page_count', MAX_PAGES)
        return data.get('reviews', []), total_pages

    except Exception as e:
        print(f"抓取第 {page_num} 頁時發生錯誤：{e}")
        return [], 0

def parse_apple_review_date(date_str: str) -> Optional[str]:
    """解析 SerpApi 回傳的評論日期（例如「2023年02月24日」），轉為 %Y-%m-%d"""
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, '%Y年%m月%d日').strftime('%Y-%m-%d')
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(date_str).strftime('%Y-%m-%d')
    except ValueError:
        print(f"無法解析評論日期格式，略過該筆評論：{date_str!r}")
        return None

def fetch_ios_reviews(url: str) -> List[dict]:
    try:
        print(f"Starting iOS review fetch for URL: {url}")
        country_code, app_id = parse_apple_url(url)

        all_reviews = []
        REVIEWS_PER_PLATFORM = 150  # 每個平台抓取 150 則評論

        for page_num in range(1, MAX_PAGES + 1):
            if len(all_reviews) >= REVIEWS_PER_PLATFORM:
                break

            print(f"Fetching reviews page: {page_num}")
            entries, total_pages = fetch_apple_reviews_page(country_code, app_id, page_num)

            if not entries:
                print(f"第 {page_num} 頁無評論，停止抓取")
                break

            for entry in entries:
                review_date = parse_apple_review_date(entry.get('review_date', ''))
                if not review_date:
                    continue

                review_text = entry.get('text', '')
                raw_version = entry.get('reviewed_version', '') or ''
                developer_response = entry.get('developer_response')

                all_reviews.append({
                    'date': review_date,
                    'username': entry.get('author', {}).get('name', ''),
                    'review': review_text,
                    'rating': int(entry.get('rating', 0) or 0),
                    'platform': 'iOS',
                    'developerResponse': developer_response.get('body', '') if developer_response else '',
                    'language': detect_language(review_text),
                    'appVersion': re.sub(r'^版本\s*', '', raw_version)
                })

            print(f"已處理累計 {len(all_reviews)} 筆評論")

            if page_num >= total_pages:
                print("已抓取所有頁面")
                break

        print(f"Total iOS reviews collected: {len(all_reviews)}")

        # 按日期排序（從新到舊）
        all_reviews.sort(key=lambda x: x['date'], reverse=True)

        return all_reviews[:REVIEWS_PER_PLATFORM]

    except Exception as e:
        print(f"Error fetching iOS reviews: {str(e)}")
        import traceback
        print(traceback.format_exc())
        return []

def parse_android_url(url: str) -> str:
    """解析 Google Play URL"""
    try:
        pattern = r'id=([^&]+)'
        match = re.search(pattern, url)
        if not match:
            raise ValueError(f"Invalid Google Play URL format: {url}")
        return match.group(1)
    except Exception as e:
        print(f"Error parsing Google Play URL: {str(e)}")
        raise

def fetch_android_reviews(url: str) -> List[dict]:
    try:
        REVIEWS_PER_PLATFORM = 150  # 每個平台抓取 150 則評論
        reviews_per_language = REVIEWS_PER_PLATFORM 
        android_id = parse_android_url(url)
        print(f"Fetching Android reviews for app ID: {android_id}")
        
        # 取得中文評論
        reviews_zh, continuation_token_zh = reviews(
            android_id,
            lang='zh_TW',
            country='tw',
            sort=Sort.NEWEST,
            count=reviews_per_language
        )
        
        # 取得英文評論
        reviews_en, continuation_token_en = reviews(
            android_id,
            lang='en',
            country='tw',
            sort=Sort.NEWEST,
            count=reviews_per_language
        )
        
        # 合併並處理評論
        all_reviews = []
        combined_reviews = reviews_zh + reviews_en
        
        for review in combined_reviews:
            all_reviews.append({
                'date': review['at'].strftime('%Y-%m-%d'),
                'username': review['userName'],
                'review': review['content'],
                'rating': review['score'],
                'platform': 'Android',
                'developerResponse': review.get('replyContent', ''),
                'language': detect_language(review['content']),
                'appVersion': review.get('appVersion', '')
            })
        
        # 按日期排序（從新到舊）
        all_reviews.sort(key=lambda x: x['date'], reverse=True)
        
        print(f"Total Android reviews collected: {len(all_reviews)}")
        return all_reviews[:REVIEWS_PER_PLATFORM]
        
    except Exception as e:
        print(f"Error fetching Android reviews: {str(e)}")
        import traceback
        print(traceback.format_exc())
        return []

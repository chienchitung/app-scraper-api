from typing import List, Optional
from datetime import datetime
import re
import os
from google_play_scraper import reviews, Sort
import emoji
from langdetect import detect, LangDetectException
import requests
import json
import time
from tqdm import tqdm
import urllib.parse

SERPAPI_KEY = os.getenv('SERPAPI_KEY')
SERPAPI_URL = 'https://serpapi.com/search.json'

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

def fetch_apple_reviews_page(country: str, app_id: str, page_num: int) -> list:
    """透過 iTunes RSS Feed 取得單頁 App Store 評論的原始 entry 列表"""
    url = (f"https://itunes.apple.com/{country}/rss/customerreviews/"
           f"page={page_num}/id={app_id}/sortBy=mostRecent/json")

    try:
        response = requests.get(url)

        if response.status_code == 200:
            data = response.json()
            if 'feed' in data and 'entry' in data['feed']:
                return data['feed']['entry']
        else:
            print(f"無法從第 {page_num} 頁抓取資料：狀態碼 {response.status_code}")

    except Exception as e:
        print(f"抓取第 {page_num} 頁時發生錯誤：{e}")

    return []

def fetch_ios_reviews_rss(country_code: str, app_id: str) -> List[dict]:
    """透過 iTunes RSS Feed 抓取 App Store 評論"""
    all_reviews = []
    MAX_PAGES = 10  # RSS Feed 頁碼範圍 1 ~ 9

    for page_num in range(1, MAX_PAGES):
        print(f"[RSS] Fetching reviews page: {page_num}")
        entries = fetch_apple_reviews_page(country_code, app_id, page_num)

        for entry in entries:
            try:
                review_date = datetime.strptime(
                    entry['updated']['label'], '%Y-%m-%dT%H:%M:%S%z'
                ).strftime('%Y-%m-%d')
                review_text = entry['content']['label']
                all_reviews.append({
                    'date': review_date,
                    'username': entry['author']['name']['label'],
                    'review': review_text,
                    'rating': int(entry['im:rating']['label']),
                    'platform': 'iOS',
                    'developerResponse': '',
                    'language': detect_language(review_text),
                    'appVersion': entry.get('im:version', {}).get('label', '')
                })
            except (KeyError, ValueError) as e:
                print(f"[RSS] 略過格式不正確的評論：{e}")
                continue

    print(f"[RSS] Total reviews collected: {len(all_reviews)}")
    return all_reviews

def fetch_apple_reviews_page_serpapi(country: str, app_id: str, page_num: int) -> tuple:
    """透過 SerpApi Apple Reviews Engine 取得單頁 App Store 評論"""
    if not SERPAPI_KEY:
        print("[SerpApi] 未設定 SERPAPI_KEY 環境變數，無法抓取")
        return [], 0

    params = {
        'engine': 'apple_reviews',
        'product_id': app_id,
        'country': country,
        'page': page_num,
        'api_key': SERPAPI_KEY
    }

    try:
        response = requests.get(SERPAPI_URL, params=params, timeout=30)

        if response.status_code != 200:
            print(f"[SerpApi] 第 {page_num} 頁請求失敗：狀態碼 {response.status_code}")
            return [], 0

        data = response.json()
        total_pages = data.get('search_information', {}).get('total_page_count', 1)
        return data.get('reviews', []), total_pages

    except Exception as e:
        print(f"[SerpApi] 抓取第 {page_num} 頁時發生錯誤：{e}")
        return [], 0

def parse_serpapi_review_date(date_str: str) -> Optional[str]:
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
        return None

def fetch_ios_reviews_serpapi(country_code: str, app_id: str) -> List[dict]:
    """透過 SerpApi 抓取 App Store 評論（RSS Feed 抓不到資料時的備援方案）"""
    all_reviews = []
    MAX_PAGES = 10

    for page_num in range(1, MAX_PAGES + 1):
        print(f"[SerpApi] Fetching reviews page: {page_num}")
        entries, total_pages = fetch_apple_reviews_page_serpapi(country_code, app_id, page_num)

        if not entries:
            print(f"[SerpApi] 第 {page_num} 頁無評論，停止抓取")
            break

        for entry in entries:
            review_date = parse_serpapi_review_date(entry.get('review_date', ''))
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

        print(f"[SerpApi] 已處理累計 {len(all_reviews)} 筆評論")

        if page_num >= total_pages:
            print("[SerpApi] 已抓取所有頁面")
            break

    print(f"[SerpApi] Total reviews collected: {len(all_reviews)}")
    return all_reviews

def fetch_ios_reviews(url: str) -> List[dict]:
    try:
        print(f"Starting iOS review fetch for URL: {url}")
        country_code, app_id = parse_apple_url(url)

        REVIEWS_PER_PLATFORM = 150  # 每個平台抓取 150 則評論

        all_reviews = fetch_ios_reviews_rss(country_code, app_id)

        if not all_reviews:
            print("RSS Feed 未抓到任何評論，改用 SerpApi 備援方案")
            all_reviews = fetch_ios_reviews_serpapi(country_code, app_id)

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

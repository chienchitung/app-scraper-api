from typing import List, Optional
from datetime import datetime
import re
from google_play_scraper import reviews, Sort
import emoji
from langdetect import detect, LangDetectException
import requests
import json
import random
import time
from tqdm import tqdm
import urllib.parse

# 定義 User-Agents
user_agents = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
]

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

def fetch_apple_reviews_page(country: str, app_id: str, page: int) -> list:
    """透過 iTunes RSS Feed 取得單頁 App Store 評論"""
    url = (f"https://itunes.apple.com/{country}/rss/customerreviews/"
           f"page={page}/id={app_id}/sortBy=mostRecent/json")

    retry_count = 0
    MAX_RETRIES = 3
    BASE_DELAY_SECS = 5

    while retry_count < MAX_RETRIES:
        try:
            response = requests.get(
                url,
                headers={'User-Agent': random.choice(user_agents)},
                timeout=30
            )

            if response.status_code == 200:
                data = response.json()
                entries = data.get('feed', {}).get('entry', [])
                # RSS Feed 內若無評分欄位代表非評論項目，需濾除
                return [entry for entry in entries if 'im:rating' in entry]

            elif response.status_code == 429:
                retry_count += 1
                backoff_time = BASE_DELAY_SECS * retry_count
                print(f"達到請求限制! 重試 ({retry_count}/{MAX_RETRIES}) 等待 {backoff_time} 秒...")
                time.sleep(backoff_time)
                continue

            else:
                print(f"無法從第 {page} 頁抓取資料：狀態碼 {response.status_code}")
                return []

        except requests.exceptions.RequestException as e:
            retry_count += 1
            print(f"請求異常: {str(e)}, 重試 {retry_count}/{MAX_RETRIES}")
            if retry_count == MAX_RETRIES:
                return []
            time.sleep(BASE_DELAY_SECS)
            continue

    return []

def fetch_ios_reviews(url: str) -> List[dict]:
    try:
        print(f"Starting iOS review fetch for URL: {url}")
        country_code, app_id = parse_apple_url(url)

        all_reviews = []
        REVIEWS_PER_PLATFORM = 150  # 每個平台抓取 150 則評論
        MAX_PAGES = 10  # App Store RSS Feed 最多提供約 10 頁評論

        for page in range(1, MAX_PAGES + 1):
            if len(all_reviews) >= REVIEWS_PER_PLATFORM:
                break

            print(f"Fetching reviews page: {page}")
            entries = fetch_apple_reviews_page(country_code, app_id, page)

            if not entries:
                print(f"No more reviews found at page {page}, stopping")
                break

            for entry in entries:
                updated_label = entry.get('updated', {}).get('label')
                if not updated_label:
                    continue
                try:
                    review_date = datetime.strptime(
                        updated_label, '%Y-%m-%dT%H:%M:%S%z'
                    ).strftime('%Y-%m-%d')
                except ValueError:
                    continue

                review_text = entry.get('content', {}).get('label', '')
                all_reviews.append({
                    'date': review_date,
                    'username': entry.get('author', {}).get('name', {}).get('label', ''),
                    'review': review_text,
                    'rating': int(entry.get('im:rating', {}).get('label', 0) or 0),
                    'platform': 'iOS',
                    'developerResponse': '',
                    'language': detect_language(review_text)
                })

                if len(all_reviews) >= REVIEWS_PER_PLATFORM:
                    break

            print(f"Total collected so far: {len(all_reviews)}")

            if len(all_reviews) >= REVIEWS_PER_PLATFORM:
                break

            time.sleep(0.5)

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
                'language': detect_language(review['content'])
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

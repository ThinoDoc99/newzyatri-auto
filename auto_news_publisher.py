import os
import re
import json
import time
import html
import hashlib
import datetime
import requests
import xml.etree.ElementTree as ET
from io import BytesIO
from urllib.parse import urljoin, quote_plus
from PIL import Image
from bs4 import BeautifulSoup
from ddgs import DDGS
from playwright.sync_api import sync_playwright
from google import genai
from google.genai import types
from fb_scheduler import publish_facebook_single_post, publish_facebook_carousel_post

# ================= CONFIGURATION =================
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID_FILE = "my_chat_id.txt"

BRAND_NAME = "NewzYatri.com"

# Reach-Optimized Daily Mix (16 High-Engagement Posts/Day)
DAILY_SINGLE_LIMIT = 6      # Trending News Cards
DAILY_QUOTE_LIMIT = 4       # Famous Personality Statement Cards
DAILY_CAROUSEL_LIMIT = 4    # 4-Slide Explainer Carousels
DAILY_MEME_LIMIT = 2        # Hinglish Relatable News Memes

ACTIVE_START_HOUR = 7
ACTIVE_END_HOUR = 23

MIN_SINGLE_GAP_MINS = 120
QUOTE_HOURS = [10, 14, 18, 22]      # 4 Statement Cards at 10 AM, 2 PM, 6 PM, 10 PM
CAROUSEL_HOURS = [9, 13, 17, 21]    # 4 Carousels at 9 AM, 1 PM, 5 PM, 9 PM
MEME_HOURS = [12, 20]               # 2 Hinglish News Memes at 12 PM & 8 PM

# 1. Custom High-Engagement Topics
CUSTOM_FOCUS_TOPICS = [
    "India Trending & Viral National Debates",
    "Middle Class Money, Tax, RBI, Stock Market & Economy",
    "India Geopolitics, Defence & Global Power",
    "Cricket, IPL, Team India & Major Sports",
    "AI, Smartphones, Big Tech & Startups",
    "Major Govt Policies, Railways, Automobiles & EVs"
]

# 2. Famous Personalities Watchlist
PERSONALITY_WATCHLIST = [
    "Narendra Modi",
    "S Jaishankar",
    "Virat Kohli",
    "Rohit Sharma",
    "Anand Mahindra",
    "Elon Musk",
    "Sundar Pichai",
    "Nitin Gadkari",
    "Yogi Adityanath",
    "Rahul Gandhi",
    "Ratan Tata",
    "Nikhil Kamath",
    "Shah Rukh Khan",
    "MS Dhoni"
]

GOOGLE_NEWS_FEEDS = [
    ("TRENDING_IN", "https://trends.google.com/trending/rss?geo=IN"),
    ("TOP_INDIA",   "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"),
    ("NATION",      "https://news.google.com/rss/headlines/section/topic/NATION?hl=en-IN&gl=IN&ceid=IN:en"),
    ("BUSINESS",    "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-IN&gl=IN&ceid=IN:en"),
    ("SPORTS",      "https://news.google.com/rss/headlines/section/topic/SPORTS?hl=en-IN&gl=IN&ceid=IN:en"),
    ("TECH",        "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-IN&gl=IN&ceid=IN:en"),
]

OUTPUT_DIR = "output_news"
TEMP_DIR = "temp_news"
MEME_TEMPLATES_DIR = "meme_templates"
STATE_FILE = "news_auto_state.json"

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)
os.makedirs(MEME_TEMPLATES_DIR, exist_ok=True)

client = genai.Client(api_key=GEMINI_API_KEY)

# ================= STATE & QUOTA TRACKING =================
def load_state():
    today_str = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).date().isoformat()
    default_state = {
        "date": today_str,
        "single_count": 0,
        "quote_count": 0,
        "carousel_count": 0,
        "meme_count": 0,
        "last_single_ts": 0,
        "quote_hours_done": [],
        "carousel_hours_done": [],
        "meme_hours_done": [],
        "posted_hashes": []
    }
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("date") != today_str:
                default_state["posted_hashes"] = data.get("posted_hashes", [])[-400:]
                return default_state
            data.setdefault("quote_count", 0)
            data.setdefault("quote_hours_done", [])
            data.setdefault("meme_count", 0)
            data.setdefault("meme_hours_done", [])
            return data
        except Exception:
            pass
    return default_state

def save_state(state):
    state["posted_hashes"] = state.get("posted_hashes", [])[-500:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

def send_telegram_alert(text, photo_path=None):
    env_cid = os.environ.get('TELEGRAM_CHAT_ID', '').strip()
    if not env_cid and not os.path.exists(CHAT_ID_FILE):
        return
    try:
        if env_cid:`n            chat_id = env_cid`n        else:`n            with open(CHAT_ID_FILE, "r") as f:
                chat_id = f.read().strip()
        if not chat_id:
            return
        if photo_path and os.path.exists(photo_path):
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
            with open(photo_path, "rb") as img:
                requests.post(url, data={"chat_id": chat_id, "caption": text, "parse_mode": "HTML"}, files={"photo": img}, timeout=20)
        else:
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
            requests.post(url, data={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=15)
    except Exception as e:
        print(f"Telegram alert warning: {e}")

# ================= GEMINI AUTO-MODEL FALLBACK =================
def get_flash_models():
    preferred = ["gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"]
    try:
        for m in client.models.list():
            short = (getattr(m, "name", "") or "").replace("models/", "")
            if "flash" in short.lower() and short not in preferred:
                preferred.append(short)
    except Exception:
        pass
    return preferred

def call_gemini_json(prompt):
    models = get_flash_models()
    last_err = None
    for attempt in range(3):
        for m_name in models:
            try:
                resp = client.models.generate_content(
                    model=m_name,
                    contents=[prompt],
                    config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.45)
                )
                return json.loads(resp.text)
            except Exception as e:
                last_err = e
                if any(k in str(e) for k in ("404", "429", "503", "UNAVAILABLE", "NOT_FOUND", "no longer available")):
                    continue
                raise
        time.sleep(4 * (attempt + 1))
    raise last_err

# ================= 1. LIVE INDIA TRENDS & NEWS FETCHER =================
def fetch_google_news_candidates(posted_hashes):
    candidates = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    ht_ns = {"ht": "https://trends.google.com/trending/rss"}

    for category, feed_url in GOOGLE_NEWS_FEEDS:
        try:
            resp = requests.get(feed_url, headers=headers, timeout=15)
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:8]:
                raw_title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc_html = item.findtext("description") or ""
                desc_text = BeautifulSoup(desc_html, "html.parser").get_text(" ").strip()
                trend_pic = ""

                if category == "TRENDING_IN":
                    news_item_el = item.find("ht:news_item", ht_ns)
                    if news_item_el is not None:
                        t_news = (news_item_el.findtext("ht:news_item_title", default="", namespaces=ht_ns) or "").strip()
                        t_url = (news_item_el.findtext("ht:news_item_url", default="", namespaces=ht_ns) or "").strip()
                        t_pic = (news_item_el.findtext("ht:news_item_picture", default="", namespaces=ht_ns) or "").strip()
                        if t_news:
                            desc_text = f"Trending in India: {raw_title}. {t_news}"
                            raw_title = t_news
                        if t_url:
                            link = t_url
                        if t_pic:
                            trend_pic = t_pic

                clean_title = re.sub(r"\s+-\s+[^-]+$", "", raw_title).strip()
                news_hash = hashlib.md5(clean_title.lower().encode("utf-8")).hexdigest()[:12]

                if not clean_title or news_hash in posted_hashes:
                    continue

                candidates.append({
                    "hash": news_hash,
                    "category": category,
                    "title": clean_title,
                    "summary": desc_text[:1000],
                    "link": link,
                    "trend_pic": trend_pic
                })
        except Exception as e:
            print(f"RSS fetch warning ({category}): {e}")
    return candidates

def fetch_personality_statement_candidates(posted_hashes):
    candidates = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for i in range(0, len(PERSONALITY_WATCHLIST), 4):
        batch = PERSONALITY_WATCHLIST[i:i+4]
        query = " OR ".join([f'"{p}"' for p in batch]) + " (says OR said OR statement OR slams OR reacts OR warns)"
        rss_url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            resp = requests.get(rss_url, headers=headers, timeout=15)
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:5]:
                raw_title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc_html = item.findtext("description") or ""
                desc_text = BeautifulSoup(desc_html, "html.parser").get_text(" ").strip()

                clean_title = re.sub(r"\s+-\s+[^-]+$", "", raw_title).strip()
                news_hash = hashlib.md5(("quote_" + clean_title.lower()).encode("utf-8")).hexdigest()[:12]
                if not clean_title or news_hash in posted_hashes:
                    continue

                candidates.append({
                    "hash": news_hash,
                    "category": "STATEMENT",
                    "title": clean_title,
                    "summary": desc_text[:1000],
                    "link": link
                })
        except Exception as e:
            print(f"Personality RSS warning: {e}")
    return candidates

def rank_high_engagement_stories(candidates):
    if len(candidates) <= 2:
        return candidates

    sample = candidates[:24]
    listing = "\n".join([f"{i}. [{c['category']}] {c['title']}" for i, c in enumerate(sample)])
    topics_str = "\n".join([f"- {t}" for t in CUSTOM_FOCUS_TOPICS])

    prompt = f"""
    You are the viral growth editor for '{BRAND_NAME}' on Facebook India.
    Pick the TOP 8 MOST VIRAL, HIGH-ENGAGEMENT stories from the list below that will get maximum shares, comments, and clicks from Indian users right now.

    PRIORITIZE stories matching these focus topics:
    {topics_str}

    STRICTLY REJECT boring administrative transfers, routine municipal notices, or dry press releases.

    Candidates:
    {listing}

    Return ONLY valid JSON:
    {{"selected_indices": [0, 3, 5, 1, 8, 2, 4, 6]}}
    """
    try:
        res = call_gemini_json(prompt)
        indices = res.get("selected_indices", [])
        ranked = [sample[i] for i in indices if isinstance(i, int) and 0 <= i < len(sample)]
        if ranked:
            return ranked
    except Exception as e:
        print(f"Topic ranking fallback: {e}")
    return sample[:8]

# ================= 2. STRICT PHOTO EXTRACTOR (NEVER BLANK/TEXT-ONLY) =================
def try_download_valid_image(img_url, out_path, headers, min_w=450, min_h=300):
    if not img_url or any(bad in img_url.lower() for bad in ("gstatic.com", "googleusercontent.com", "logo", "favicon", "default", "placeholder", ".svg")):
        return False
    try:
        r = requests.get(img_url, headers=headers, timeout=10)
        if r.status_code == 200:
            img = Image.open(BytesIO(r.content)).convert("RGB")
            if img.width >= min_w and img.height >= min_h:
                img.save(out_path, "JPEG", quality=92)
                return True
    except Exception:
        pass
    return False

def extract_article_og_image(article_url, out_path):
    if not article_url:
        return False
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-IN,en;q=0.9"
    }
    try:
        resp = requests.get(article_url, headers=headers, timeout=10, allow_redirects=True)
        if resp.status_code != 200 or "news.google.com" in resp.url:
            return False
        soup = BeautifulSoup(resp.text, "html.parser")
        for prop in [("property", "og:image"), ("name", "twitter:image"), ("property", "og:image:secure_url")]:
            tag = soup.find("meta", attrs={prop[0]: prop[1]})
            if tag and tag.get("content"):
                img_url = urljoin(resp.url, tag["content"].strip())
                if try_download_valid_image(img_url, out_path, headers):
                    return True
    except Exception:
        pass
    return False

def fetch_news_photo(queries, save_name, article_url=None, trend_pic=None, min_w=450, min_h=300):
    """Returns image path ONLY if a real photo is found; returns None if all fail."""
    out_path = os.path.abspath(os.path.join(TEMP_DIR, save_name))
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    if trend_pic and try_download_valid_image(trend_pic, out_path, headers, min_w, min_h):
        return out_path

    if article_url and extract_article_og_image(article_url, out_path):
        return out_path

    if isinstance(queries, str):
        queries = [queries]

    for q in queries:
        if not q:
            continue
        try:
            with DDGS() as ddgs:
                results = list(ddgs.images(q, max_results=6))
            for res in results:
                if try_download_valid_image(res.get("image"), out_path, headers, min_w, min_h):
                    return out_path
        except Exception as e:
            print(f"Photo search warning ({q}): {e}")

    return None

# ================= 3. AI SCRIPTS (NEWS, QUOTES, CAROUSELS & HINGLISH MEMES) =================
def build_single_news_data(news_item):
    prompt = f"""
    You are the chief social media editor for '{BRAND_NAME}' (an Indian digital news page).
    Convert this trending Indian news story into a high-engagement viral Facebook news card.

    News Category: {news_item['category']}
    Headline: {news_item['title']}
    Context: {news_item['summary']}

    Return ONLY valid JSON:
    {{
      "tag": "⚡ {news_item['category']}",
      "headline_html": "Punchy ALL-CAPS headline (10 to 16 words) with the 2-3 most impactful words wrapped in <span class=\\"hl\\">...</span>",
      "sub_caption": "1 crisp factual context sentence (max 18 words).",
      "image_query": "Specific news photo search query (person/event/place in news, no text/logos)",
      "backup_image_query": "Broader 2-3 word photo query",
      "fb_caption": "2 crisp factual lines summarizing the news + a 3rd line with a strong debate/opinion question for readers to comment + 4 relevant hashtags including #NewzYatri #IndiaNews"
    }}
    """
    return call_gemini_json(prompt)

def build_personality_quote_data(news_item):
    prompt = f"""
    You are the chief editor for '{BRAND_NAME}'.
    Extract the viral statement / quote from a famous personality in this news item and turn it into a The Tatva / Brut style Statement Card.

    Headline: {news_item['title']}
    Context: {news_item['summary']}

    Return ONLY valid JSON:
    {{
      "is_valid_statement": true,
      "speaker_name": "Full Name of Famous Personality (e.g. S. Jaishankar, Virat Kohli, Anand Mahindra)",
      "speaker_role": "Short Role/Title (max 5 words, e.g. External Affairs Minister of India)",
      "quote_html": "Punchy 12 to 22 word statement/quote (accurate to the news, NOT all caps, natural readable casing) with 2-4 key impactful words wrapped in <span class=\\"hl\\">...</span>",
      "portrait_query": "Full Name portrait press conference photo high resolution",
      "backup_portrait_query": "Full Name latest photo",
      "fb_caption": "2 lines giving context of what they said + 1 strong question asking followers whether they agree or disagree 👇 + 4 hashtags including #NewzYatri"
    }}
    """
    return call_gemini_json(prompt)

def build_carousel_news_data(news_item):
    prompt = f"""
    You are the chief social media editor for '{BRAND_NAME}'.
    Turn this major trending Indian story into a 4-SLIDE viral swipeable news carousel.

    News Category: {news_item['category']}
    Headline: {news_item['title']}
    Context: {news_item['summary']}

    Return ONLY valid JSON:
    {{
      "tag": "🔥 {news_item['category']} EXPLAINED",
      "fb_caption": "2 crisp summary lines + 'Swipe through all 4 slides ➡️' + an engaging opinion question encouraging readers to comment + 5 relevant hashtags including #NewzYatri #TrendingIndia",
      "slides": [
        {{"badge": "BREAKING", "headline_html": "...", "subtext": "Swipe left to read full story ➡️", "image_query": "...", "backup_query": "..."}},
        {{"badge": "01 • THE DETAILS", "headline_html": "...", "subtext": "...", "image_query": "...", "backup_query": "..."}},
        {{"badge": "02 • BIG IMPACT", "headline_html": "...", "subtext": "...", "image_query": "...", "backup_query": "..."}},
        {{"badge": "03 • TAKEAWAY", "headline_html": "...", "subtext": "Follow {BRAND_NAME} for daily verified news", "image_query": "...", "backup_query": "..."}}
      ]
    }}
    """
    return call_gemini_json(prompt)

def build_hinglish_meme_data(news_item):
    prompt = f"""
    You are a viral Indian meme creator for '{BRAND_NAME}' (like RVCJ / Sarcasm / Desi Humor pages).
    Check if this news item is SAFE and RELATABLE for a light-hearted Hinglish news meme.

    News Category: {news_item['category']}
    Headline: {news_item['title']}
    Context: {news_item['summary']}

    STRICT SAFETY RULE:
    - Set "is_meme_safe": false if the news involves ANY death, accident, rape/crime, communal/religious conflict, terrorism, army casualties, natural disaster, or severe tragedy.
    - Set "is_meme_safe": true ONLY for relatable topics like cricket, gold/petrol/tax/EMI/stock market, AI/tech/smartphones, office/corporate life, exams, traffic, or light viral trends.

    LANGUAGE RULE:
    - Write "meme_top_caption" and "fb_caption" in natural everyday conversational HINGLISH (Hindi written in Roman/English script, just like young Indians chat on WhatsApp/Instagram).
    - Example style: "Shaadi ki date fix karne ke baad gold ka rate dekhte hue middle-class Papa:" or "18th over mein haar maan kar TV band karne wale Indian fans 10 minute baad:"

    Return ONLY valid JSON:
    {{
      "is_meme_safe": true,
      "meme_top_caption": "1-2 punchy relatable Hinglish lines setting up the joke (max 20 words, ends with a colon ':')",
      "news_mini_headline": "Short 5-8 word English news tag for the left news photo (e.g. GOLD HITS NEW ALL-TIME HIGH)",
      "news_image_query": "Real news photo query for the left panel (e.g. gold jewellery India)",
      "reaction_meme_query": "Popular clean Indian comedy reaction meme template query (e.g. 'Babu Rao Hera Pheri shocked meme' or 'Panchayat Binod meme' or 'Jethalal happy dance meme' or 'Mirzapur Kaleen Bhaiya reaction meme')",
      "backup_reaction_query": "Hera Pheri comedy scene reaction",
      "fb_caption": "2 funny conversational Hinglish lines reacting to the news + a tag-a-friend call-to-action with emojis 😂👇 + 4 hashtags including #DesiMemes #NewzYatri"
    }}
    """
    return call_gemini_json(prompt)

# ================= 4. HTML RENDERERS (NEWS + QUOTE + HINGLISH SPLIT MEME) =================
def render_news_card_html(bg_img_path, tag, headline_html, subtext, out_filename, slide_indicator=""):
    W, H = 1080, 1350
    img_uri = f"file:///{bg_img_path.replace(os.sep, '/')}"
    slide_pill = f'<div class="slide-pill">{slide_indicator}</div>' if slide_indicator else ""

    html_doc = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8">
    <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@600;700;800;900&display=swap" rel="stylesheet">
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{
        width: {W}px; height: {H}px; font-family: 'Montserrat', sans-serif;
        background: #070709; color: #FFFFFF; position: relative; overflow: hidden;
      }}
      .bg-photo {{
        position: absolute; top: 0; left: 0; width: 100%; height: 74%;
        object-fit: cover; object-position: center top; z-index: 1;
      }}
      .gradient-overlay {{
        position: absolute; top: 0; left: 0; width: 100%; height: 100%;
        background: linear-gradient(
          to bottom,
          rgba(0,0,0,0.45) 0%,
          rgba(0,0,0,0.05) 35%,
          rgba(7,7,9,0.88) 62%,
          rgba(7,7,9,0.99) 76%,
          #070709 100%
        );
        z-index: 2;
      }}
      .top-bar {{
        position: absolute; top: 38px; left: 45px; right: 45px;
        display: flex; justify-content: space-between; align-items: center; z-index: 4;
      }}
      .brand-pill {{
        background: #E5FF00; color: #000000;
        font-size: 24px; font-weight: 900; letter-spacing: 1px;
        padding: 10px 22px; border-radius: 6px;
        box-shadow: 0 6px 20px rgba(0,0,0,0.5);
      }}
      .slide-pill {{
        background: rgba(0,0,0,0.75); border: 2px solid #E5FF00; color: #FFFFFF;
        font-size: 22px; font-weight: 800; padding: 8px 18px; border-radius: 50px;
      }}
      .content-box {{
        position: absolute; bottom: 0; left: 0; width: 100%;
        padding: 30px 52px 46px 52px; z-index: 4;
        display: flex; flex-direction: column; justify-content: flex-end;
      }}
      .cat-tag {{
        align-self: flex-start;
        background: #D90429; color: #FFFFFF;
        font-size: 22px; font-weight: 900; letter-spacing: 1.5px;
        padding: 8px 18px; border-radius: 4px; margin-bottom: 18px;
        text-transform: uppercase;
      }}
      .headline {{
        font-size: 46px; font-weight: 900; line-height: 1.18;
        color: #FFFFFF; text-transform: uppercase; letter-spacing: -0.5px;
        margin-bottom: 18px;
      }}
      .headline .hl {{ color: #E5FF00; }}
      .subtext {{
        font-size: 24px; font-weight: 600; line-height: 1.38;
        color: #D0D0D5; border-left: 5px solid #E5FF00; padding-left: 16px;
      }}
    </style></head><body>
      <img class="bg-photo" src="{img_uri}" />
      <div class="gradient-overlay"></div>
      <div class="top-bar">
        <div class="brand-pill">{BRAND_NAME}</div>
        {slide_pill}
      </div>
      <div class="content-box">
        <div class="cat-tag">{tag}</div>
        <div class="headline">{headline_html}</div>
        <div class="subtext">{subtext}</div>
      </div>
    </body></html>
    """

    html_path = os.path.abspath(os.path.join(TEMP_DIR, "news_slide.html"))
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_doc)

    final_img = os.path.abspath(os.path.join(OUTPUT_DIR, out_filename))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        page.goto(f"file:///{html_path.replace(os.sep, '/')}")
        page.wait_for_timeout(1200)
        page.screenshot(path=final_img)
        browser.close()
    return final_img

def render_quote_card_html(bg_img_path, speaker_name, speaker_role, quote_html, out_filename):
    W, H = 1080, 1350
    img_uri = f"file:///{bg_img_path.replace(os.sep, '/')}"

    html_doc = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8">
    <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@600;700;800;900&display=swap" rel="stylesheet">
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{
        width: {W}px; height: {H}px; font-family: 'Montserrat', sans-serif;
        background: #08090D; color: #FFFFFF; position: relative; overflow: hidden;
      }}
      .bg-photo {{
        position: absolute; top: 0; left: 0; width: 100%; height: 70%;
        object-fit: cover; object-position: center 18%; z-index: 1;
      }}
      .gradient-overlay {{
        position: absolute; top: 0; left: 0; width: 100%; height: 100%;
        background: linear-gradient(
          to bottom,
          rgba(0,0,0,0.40) 0%,
          rgba(0,0,0,0.05) 32%,
          rgba(8,9,13,0.90) 58%,
          rgba(8,9,13,0.99) 72%,
          #08090D 100%
        );
        z-index: 2;
      }}
      .top-bar {{
        position: absolute; top: 38px; left: 45px; right: 45px;
        display: flex; justify-content: space-between; align-items: center; z-index: 4;
      }}
      .brand-pill {{
        background: #E5FF00; color: #000000;
        font-size: 24px; font-weight: 900; letter-spacing: 1px;
        padding: 10px 22px; border-radius: 6px;
      }}
      .quote-badge {{
        background: #D90429; color: #FFFFFF;
        font-size: 20px; font-weight: 900; letter-spacing: 1.5px;
        padding: 9px 18px; border-radius: 6px; text-transform: uppercase;
      }}
      .content-box {{
        position: absolute; bottom: 0; left: 0; width: 100%;
        padding: 25px 54px 48px 54px; z-index: 4;
        display: flex; flex-direction: column; justify-content: flex-end;
      }}
      .quote-mark {{
        font-size: 110px; font-weight: 900; line-height: 0.65;
        color: #E5FF00; margin-bottom: 14px;
      }}
      .quote-text {{
        font-size: 42px; font-weight: 800; line-height: 1.24;
        color: #FFFFFF; margin-bottom: 26px;
      }}
      .quote-text .hl {{ color: #E5FF00; }}
      .speaker-box {{
        border-left: 6px solid #E5FF00; padding-left: 18px;
      }}
      .speaker-name {{
        font-size: 30px; font-weight: 900; color: #E5FF00;
        text-transform: uppercase; letter-spacing: 0.5px;
      }}
      .speaker-role {{
        font-size: 21px; font-weight: 600; color: #C8C8D0; margin-top: 4px;
      }}
    </style></head><body>
      <img class="bg-photo" src="{img_uri}" />
      <div class="gradient-overlay"></div>
      <div class="top-bar">
        <div class="brand-pill">{BRAND_NAME}</div>
        <div class="quote-badge">🎙️ IN FOCUS</div>
      </div>
      <div class="content-box">
        <div class="quote-mark">“</div>
        <div class="quote-text">{quote_html}”</div>
        <div class="speaker-box">
          <div class="speaker-name">{speaker_name}</div>
          <div class="speaker-role">{speaker_role}</div>
        </div>
      </div>
    </body></html>
    """

    html_path = os.path.abspath(os.path.join(TEMP_DIR, "quote_slide.html"))
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_doc)

    final_img = os.path.abspath(os.path.join(OUTPUT_DIR, out_filename))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        page.goto(f"file:///{html_path.replace(os.sep, '/')}")
        page.wait_for_timeout(1200)
        page.screenshot(path=final_img)
        browser.close()
    return final_img

def render_hinglish_meme_html(news_img_path, reaction_img_path, top_caption, mini_headline, out_filename):
    W, H = 1080, 1350
    news_uri = f"file:///{news_img_path.replace(os.sep, '/')}"
    react_uri = f"file:///{reaction_img_path.replace(os.sep, '/')}"

    html_doc = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8">
    <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@700;800;900&display=swap" rel="stylesheet">
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{
        width: {W}px; height: {H}px; font-family: 'Montserrat', sans-serif;
        background: #FFFFFF; color: #111111; display: flex; flex-direction: column; overflow: hidden;
      }}
      .header-area {{
        padding: 44px 48px 34px 48px;
        background: #FFFFFF;
        display: flex; flex-direction: column; justify-content: center;
        min-height: 330px;
      }}
      .meme-caption {{
        font-size: 42px; font-weight: 800; line-height: 1.26;
        color: #111115; letter-spacing: -0.4px;
      }}
      .visual-grid {{
        flex: 1; display: flex; flex-direction: column;
        background: #0B0B0E; padding: 14px; gap: 14px;
      }}
      .top-news-panel {{
        position: relative; height: 46%; width: 100%; border-radius: 12px; overflow: hidden;
      }}
      .top-news-panel img {{
        width: 100%; height: 100%; object-fit: cover; object-position: center;
      }}
      .news-overlay {{
        position: absolute; bottom: 0; left: 0; right: 0;
        background: linear-gradient(to top, rgba(0,0,0,0.92), rgba(0,0,0,0.1));
        padding: 18px 22px; display: flex; align-items: center; gap: 12px;
      }}
      .breaking-chip {{
        background: #D90429; color: #FFFFFF; font-size: 18px; font-weight: 900;
        padding: 6px 12px; border-radius: 4px; text-transform: uppercase; white-space: nowrap;
      }}
      .mini-head {{
        color: #FFFFFF; font-size: 22px; font-weight: 800; text-transform: uppercase;
      }}
      .bottom-react-panel {{
        position: relative; flex: 1; width: 100%; border-radius: 12px; overflow: hidden;
      }}
      .bottom-react-panel img {{
        width: 100%; height: 100%; object-fit: cover; object-position: center top;
      }}
      .brand-footer {{
        position: absolute; bottom: 16px; right: 18px;
        background: #E5FF00; color: #000000;
        font-size: 21px; font-weight: 900; padding: 7px 16px; border-radius: 6px;
        box-shadow: 0 4px 14px rgba(0,0,0,0.45);
      }}
    </style></head><body>
      <div class="header-area">
        <div class="meme-caption">{html.escape(top_caption)}</div>
      </div>
      <div class="visual-grid">
        <div class="top-news-panel">
          <img src="{news_uri}" />
          <div class="news-overlay">
            <span class="breaking-chip">NEWS</span>
            <span class="mini-head">{html.escape(mini_headline)}</span>
          </div>
        </div>
        <div class="bottom-react-panel">
          <img src="{react_uri}" />
          <div class="brand-footer">{BRAND_NAME}</div>
        </div>
      </div>
    </body></html>
    """

    html_path = os.path.abspath(os.path.join(TEMP_DIR, "meme_slide.html"))
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_doc)

    final_img = os.path.abspath(os.path.join(OUTPUT_DIR, out_filename))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        page.goto(f"file:///{html_path.replace(os.sep, '/')}")
        page.wait_for_timeout(1200)
        page.screenshot(path=final_img)
        browser.close()
    return final_img

# ================= 5. MAIN AUTOMATION CYCLE =================
def run_news_cycle():
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    if not (ACTIVE_START_HOUR <= now.hour < ACTIVE_END_HOUR):
        print(f"Outside active hours ({now.strftime('%I:%M %p')}). Sleeping...")
        return

    state = load_state()
    need_carousel = (
        state["carousel_count"] < DAILY_CAROUSEL_LIMIT
        and now.hour in CAROUSEL_HOURS
        and now.hour not in state["carousel_hours_done"]
    )
    need_quote = (
        state["quote_count"] < DAILY_QUOTE_LIMIT
        and now.hour in QUOTE_HOURS
        and now.hour not in state["quote_hours_done"]
    )
    need_meme = (
        state["meme_count"] < DAILY_MEME_LIMIT
        and now.hour in MEME_HOURS
        and now.hour not in state["meme_hours_done"]
    )
    need_single = (
        state["single_count"] < DAILY_SINGLE_LIMIT
        and (time.time() - state["last_single_ts"]) >= (MIN_SINGLE_GAP_MINS * 60)
    )

    if not any([need_carousel, need_quote, need_meme, need_single]):
        print(f"Quota paced ({state['single_count']}/{DAILY_SINGLE_LIMIT} news, {state['quote_count']}/{DAILY_QUOTE_LIMIT} quotes, {state['meme_count']}/{DAILY_MEME_LIMIT} memes, {state['carousel_count']}/{DAILY_CAROUSEL_LIMIT} carousels).")
        return

    # 1. Famous Personality Statement Card
    if need_quote:
        q_candidates = fetch_personality_statement_candidates(state["posted_hashes"])
        for story in q_candidates[:6]:
            print(f"Building Personality Quote Card: {story['title']}")
            try:
                q_data = build_personality_quote_data(story)
                state["posted_hashes"].append(story["hash"])
                if not q_data.get("is_valid_statement") or not q_data.get("speaker_name"):
                    save_state(state)
                    continue

                ts = int(time.time())
                bg_path = fetch_news_photo(
                    [q_data.get("portrait_query"), q_data.get("backup_portrait_query")],
                    f"q_bg_{ts}.jpg",
                    article_url=story["link"]
                )
                if not bg_path:
                    save_state(state)
                    continue

                out_png = render_quote_card_html(
                    bg_img_path=bg_path,
                    speaker_name=q_data["speaker_name"],
                    speaker_role=q_data.get("speaker_role", ""),
                    quote_html=q_data["quote_html"],
                    out_filename=f"news_quote_{ts}.png"
                )
                ok, status = publish_facebook_single_post(out_png, q_data["fb_caption"])
                if ok:
                    state["quote_count"] += 1
                    state["quote_hours_done"].append(now.hour)
                    save_state(state)
                    send_telegram_alert(
                        f"🎙️ <b>NewzYatri.com Statement Card ({state['quote_count']}/{DAILY_QUOTE_LIMIT})</b>\n"
                        f"👤 <b>{html.escape(q_data['speaker_name'])}</b>\n✅ {html.escape(status)}",
                        photo_path=out_png
                    )
                    break
                else:
                    save_state(state)
            except Exception as e:
                print(f"Quote generation error: {e}")

    # Fetch & rank trending news for Carousels, Memes & Single News Cards
    if need_carousel or need_meme or need_single:
        raw_candidates = fetch_google_news_candidates(state["posted_hashes"])
        candidates = rank_high_engagement_stories(raw_candidates) if raw_candidates else []
    else:
        candidates = []

    # 2. Hinglish News Meme Card (12 PM & 8 PM)
    if need_meme and candidates:
        for story in list(candidates):
            print(f"Checking Hinglish Meme candidate: {story['title']}")
            try:
                m_data = build_hinglish_meme_data(story)
                state["posted_hashes"].append(story["hash"])
                candidates.remove(story)
                if not m_data.get("is_meme_safe"):
                    print(f"Skipped unsafe/serious topic for meme: {story['title']}")
                    save_state(state)
                    continue

                ts = int(time.time())
                news_bg = fetch_news_photo(
                    [m_data.get("news_image_query")],
                    f"m_news_{ts}.jpg",
                    article_url=story["link"],
                    trend_pic=story.get("trend_pic"),
                    min_w=400, min_h=250
                )
                react_bg = fetch_news_photo(
                    [m_data.get("reaction_meme_query"), m_data.get("backup_reaction_query")],
                    f"m_react_{ts}.jpg",
                    min_w=400, min_h=250
                )
                if not news_bg or not react_bg:
                    save_state(state)
                    continue

                out_png = render_hinglish_meme_html(
                    news_img_path=news_bg,
                    reaction_img_path=react_bg,
                    top_caption=m_data["meme_top_caption"],
                    mini_headline=m_data.get("news_mini_headline", story["category"]),
                    out_filename=f"news_meme_{ts}.png"
                )
                ok, status = publish_facebook_single_post(out_png, m_data["fb_caption"])
                if ok:
                    state["meme_count"] += 1
                    state["meme_hours_done"].append(now.hour)
                    save_state(state)
                    send_telegram_alert(
                        f"😂 <b>NewzYatri.com Hinglish Meme ({state['meme_count']}/{DAILY_MEME_LIMIT})</b>\n"
                        f"🗞️ {html.escape(story['title'])}\n✅ {html.escape(status)}",
                        photo_path=out_png
                    )
                    break
                else:
                    save_state(state)
            except Exception as e:
                print(f"Meme generation error: {e}")

    # 3. 4-Slide Trending Carousel
    if need_carousel and candidates:
        for story in list(candidates):
            print(f"Building 4-Slide Carousel: {story['title']}")
            try:
                c_data = build_carousel_news_data(story)
                slide_paths = []
                ts = int(time.time())
                all_photos_ok = True

                for idx, sl in enumerate(c_data["slides"][:4], start=1):
                    art_url = story["link"] if idx == 1 else None
                    t_pic = story.get("trend_pic") if idx == 1 else None
                    bg_path = fetch_news_photo(
                        [sl.get("image_query"), sl.get("backup_query")],
                        f"c_bg_{ts}_{idx}.jpg",
                        article_url=art_url,
                        trend_pic=t_pic
                    )
                    if not bg_path:
                        all_photos_ok = False
                        break

                    out_png = render_news_card_html(
                        bg_img_path=bg_path,
                        tag=sl.get("badge", c_data["tag"]),
                        headline_html=sl["headline_html"],
                        subtext=sl["subtext"],
                        out_filename=f"news_carousel_{ts}_s{idx}.png",
                        slide_indicator=f"{idx}/4"
                    )
                    slide_paths.append(out_png)

                state["posted_hashes"].append(story["hash"])
                candidates.remove(story)
                if not all_photos_ok:
                    save_state(state)
                    continue

                ok, status = publish_facebook_carousel_post(slide_paths, c_data["fb_caption"])
                if ok:
                    state["carousel_count"] += 1
                    state["carousel_hours_done"].append(now.hour)
                    save_state(state)
                    send_telegram_alert(
                        f"🎠 <b>NewzYatri.com Trending Carousel ({state['carousel_count']}/{DAILY_CAROUSEL_LIMIT})</b>\n"
                        f"📰 {html.escape(story['title'])}\n✅ {html.escape(status)}",
                        photo_path=slide_paths[0]
                    )
                    break
                else:
                    save_state(state)
            except Exception as e:
                print(f"Carousel generation error: {e}")

    # 4. Single Trending News Post
    if need_single and candidates:
        for story in list(candidates):
            print(f"Building Single News Post: {story['title']}")
            try:
                s_data = build_single_news_data(story)
                ts = int(time.time())
                bg_path = fetch_news_photo(
                    [s_data.get("image_query"), s_data.get("backup_image_query")],
                    f"s_bg_{ts}.jpg",
                    article_url=story["link"],
                    trend_pic=story.get("trend_pic")
                )
                state["posted_hashes"].append(story["hash"])
                if not bg_path:
                    save_state(state)
                    continue

                out_png = render_news_card_html(
                    bg_img_path=bg_path,
                    tag=s_data.get("tag", story["category"]),
                    headline_html=s_data["headline_html"],
                    subtext=s_data["sub_caption"],
                    out_filename=f"news_single_{ts}.png"
                )

                ok, status = publish_facebook_single_post(out_png, s_data["fb_caption"])
                if ok:
                    state["single_count"] += 1
                    state["last_single_ts"] = time.time()
                    save_state(state)
                    send_telegram_alert(
                        f"📰 <b>NewzYatri.com Trending Post ({state['single_count']}/{DAILY_SINGLE_LIMIT})</b>\n"
                        f"🗞️ {html.escape(story['title'])}\n✅ {html.escape(status)}",
                        photo_path=out_png
                    )
                    break
                else:
                    save_state(state)
            except Exception as e:
                print(f"Single news generation error: {e}")

if __name__ == "__main__":
    print(f"{BRAND_NAME} Cloud Cycle Started (IST)...")
    run_news_cycle()


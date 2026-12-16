import os
import re
import math
import time
import shutil
import smtplib
import requests
import cloudscraper
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from collections import Counter, defaultdict
from email.message import EmailMessage
from fpdf import FPDF
from fpdf.fonts import FontFace
from playwright.sync_api import sync_playwright
from srilanka_lottery import (
    scrape_nlb_result,
    scrape_dlb_result,
)

# ================= CONFIGURATION =================
SL_TZ = ZoneInfo("Asia/Colombo")
LOOKBACK_DAYS = 210  # ~7 months of historical data
CACHE_VERSION = "v9_lagna_and_mint"
DATA_DIR = "lottery_history"
PDF_DIR = "reports"
FONT_DIR = "fonts"

LATIN_FONT_REGULAR = os.path.join(FONT_DIR, "NotoSans-Regular.ttf")
LATIN_FONT_BOLD = os.path.join(FONT_DIR, "NotoSans-Bold.ttf")
SINHALA_FONT_PATH = os.path.join(FONT_DIR, "NotoSansSinhala-Regular.ttf")

RECIPIENT_EMAIL = "naveenchalaka96@gmail.com"
SENDER_EMAIL = os.getenv("GMAIL_SENDER", "naveenchalaka96@gmail.com")
SENDER_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")

DAYS_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Game schema: (expected_number_count, is_single_digit_positional, draw_type)
GAME_SCHEMAS = {
    # NLB Games
    "Govisetha": (4, False, "letter"),
    "Mahajana Sampatha": (6, True, "letter"),
    "Dhana Nidhanaya": (4, False, "letter"),
    "Mega Power": (5, False, "letter"),       # 4 main + 1 super number
    "Handahana": (4, False, "zodiac"),
    "Suba Dawasak": (3, False, "zodiac"),     # Strictly 3 main balls (excludes promo digits)
    "NLB Jaya": (4, True, "letter"),
    "Ada Sampatha": (9, True, "letter"),
    "Ayubo": (4, True, "letter"),
    # DLB Games
    "Ada Kotipathi": (4, False, "letter"),
    "Lagna Wasana": (4, False, "zodiac"),
    "Shanida": (4, False, "letter"),
    "Super Ball": (4, False, "letter"),
    "Supiri Dhana Sampatha": (6, True, "letter"),
    "Kapruka": (5, False, "letter"),          # 4 main + 1 super number
    "Jaya Sampatha": (4, True, "letter"),
    "Sasiri": (3, False, "none"),
}

# Games with a separate super number: (position in the stored result, highest valid number or None)
SUPER_NUMBER = {
    "Mega Power": (0, 26),    # letter, SUPER, then 4 main numbers
    "Kapruka": (4, None),     # letter, 4 main numbers, then SUPER
}

# These games reuse another game's draw, so they are not an independent chance
SAME_DRAW_AS = {
    "Ada Sampatha": ("Mahajana Sampatha", "last 2, 3 and 4 digits"),
    "Jaya Sampatha": ("Supiri Dhana Sampatha", "last 4 digits"),
}

WEEKDAY_WEIGHT = 3.0   # same-weekday draws count this many times more
STALE_AFTER_DAYS = 4   # warn when a game's newest result is older than this

NLB_GAMES = {
    "Govisetha": "govisetha",
    "Mahajana Sampatha": "mahajana-sampatha",
    "Dhana Nidhanaya": "dhana-nidhanaya",
    "Mega Power": "mega-power",
    "Handahana": "handahana",
    "Suba Dawasak": "suba-dawasak",
    "NLB Jaya": "nlb-jaya",
    "Ada Sampatha": "ada-sampatha",
    "Ayubo": "ayubo",
}

DLB_GAMES = {
    "Ada Kotipathi": "11",
    "Lagna Wasana": "2",
    "Shanida": "1",
    "Super Ball": "3",
    "Supiri Dhana Sampatha": "17",
    "Kapruka": "12",
    "Jaya Sampatha": "18",
    "Sasiri": "13",
}

ZODIAC_NORMALIZE = {
    "aries": "Aries", "mesha": "Aries", "මේෂ": "Aries",
    "taurus": "Taurus", "vrishabha": "Taurus", "wushabha": "Taurus", "වෘෂභ": "Taurus",
    "gemini": "Gemini", "mithuna": "Gemini", "මිථුන": "Gemini",
    "cancer": "Cancer", "kataka": "Cancer", "කටක": "Cancer",
    "leo": "Leo", "simha": "Leo", "sinha": "Leo", "සිංහ": "Leo",
    "virgo": "Virgo", "kanya": "Virgo", "කන්‍යා": "Virgo", "කන්යා": "Virgo",
    "libra": "Libra", "thula": "Libra", "tula": "Libra", "තුලා": "Libra",
    "scorpio": "Scorpio", "vrishchika": "Scorpio", "wushchika": "Scorpio", "වෘශ්චික": "Scorpio",
    "sagittarius": "Sagittarius", "dhanu": "Sagittarius", "ධනු": "Sagittarius",
    "capricorn": "Capricorn", "makara": "Capricorn", "මකර": "Capricorn",
    "aquarius": "Aquarius", "kumbha": "Aquarius", "කුම්භ": "Aquarius",
    "pisces": "Pisces", "meena": "Pisces", "mina": "Pisces", "මීන": "Pisces",
}

ZODIAC_BILINGUAL = {
    "Aries": "Aries (මේෂ)",
    "Taurus": "Taurus (වෘෂභ)",
    "Gemini": "Gemini (මිථුන)",
    "Cancer": "Cancer (කටක)",
    "Leo": "Leo (සිංහ)",
    "Virgo": "Virgo (කන්‍යා)",
    "Libra": "Libra (තුලා)",
    "Scorpio": "Scorpio (වෘශ්චික)",
    "Sagittarius": "Sagittarius (ධනු)",
    "Capricorn": "Capricorn (මකර)",
    "Aquarius": "Aquarius (කුම්භ)",
    "Pisces": "Pisces (මීන)",
}

LAGNA_INDEX_MAP = {
    "1": "Aries", "2": "Taurus", "3": "Gemini", "4": "Cancer",
    "5": "Leo", "6": "Virgo", "7": "Libra", "8": "Scorpio",
    "9": "Sagittarius", "10": "Capricorn", "11": "Aquarius", "12": "Pisces",
}

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PDF_DIR, exist_ok=True)
os.makedirs(FONT_DIR, exist_ok=True)

scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "mobile": False})


def download_file_if_missing(dest_path: str, urls: list) -> bool:
    if os.path.exists(dest_path) and os.path.getsize(dest_path) > 10000:
        return True
    for url in urls:
        try:
            resp = scraper.get(url, timeout=20)
            if resp.status_code == 200 and len(resp.content) > 10000:
                with open(dest_path, "wb") as f:
                    f.write(resp.content)
                return True
        except Exception:
            continue
    return False


def ensure_unicode_fonts() -> tuple[bool, bool]:
    latin_reg_ok = download_file_if_missing(
        LATIN_FONT_REGULAR,
        [
            "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSans/NotoSans-Regular.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/notosans/NotoSans%5Bwdth%2Cwght%5D.ttf",
        ],
    )
    latin_bold_ok = download_file_if_missing(
        LATIN_FONT_BOLD,
        [
            "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSans/NotoSans-Bold.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/notosans/NotoSans%5Bwdth%2Cwght%5D.ttf",
        ],
    )
    sinhala_ok = download_file_if_missing(
        SINHALA_FONT_PATH,
        [
            "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSansSinhala/NotoSansSinhala-Regular.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/notosanssinhala/NotoSansSinhala%5Bwdth%2Cwght%5D.ttf",
        ],
    )
    has_unicode_latin = latin_reg_ok and latin_bold_ok
    has_bilingual_sinhala = has_unicode_latin and sinhala_ok
    print(f"Fonts ready -> Unicode Latin: {has_unicode_latin}, Sinhala Fallback: {has_bilingual_sinhala}")
    return has_unicode_latin, has_bilingual_sinhala


def get_sl_now() -> datetime:
    return datetime.now(SL_TZ)


def get_date_range(days: int):
    today = get_sl_now()
    return [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, days + 1)]


def clean_stale_cache(min_date: str):
    """Keep all 16 working CSVs intact and reset only dlb_lagna-wasana.csv once."""
    version_file = os.path.join(DATA_DIR, ".cache_version")
    current_version = ""
    if os.path.exists(version_file):
        with open(version_file, "r", encoding="utf-8") as f:
            current_version = f.read().strip()

    if current_version != CACHE_VERSION:
        print(f"Upgrading cache to {CACHE_VERSION}: resetting Lagna Wasana CSV...")
        zpath = os.path.join(DATA_DIR, "dlb_lagna-wasana.csv")
        if os.path.exists(zpath):
            os.remove(zpath)
        with open(version_file, "w", encoding="utf-8") as f:
            f.write(CACHE_VERSION)

    for fname in os.listdir(DATA_DIR):
        if fname.endswith(".csv"):
            fpath = os.path.join(DATA_DIR, fname)
            try:
                df = pd.read_csv(fpath)
                if not df.empty and "date" in df.columns:
                    df = df[df["date"].astype(str) >= min_date]
                    df.to_csv(fpath, index=False)
            except Exception:
                os.remove(fpath)

    if os.path.exists(PDF_DIR):
        for fname in os.listdir(PDF_DIR):
            if fname.endswith(".pdf"):
                try:
                    os.remove(os.path.join(PDF_DIR, fname))
                except Exception:
                    pass


def normalize_token(val: str, draw_type: str) -> str:
    if draw_type == "none" or not val:
        return ""
    s = str(val).strip()
    if s.lower() in {"nan", "none", "null", ""}:
        return ""

    if draw_type == "zodiac":
        low_s = s.lower()
        for sin_key, eng_val in ZODIAC_NORMALIZE.items():
            if sin_key in low_s:
                return eng_val
        for token in re.findall(r"[A-Za-z]+", s):
            low = token.lower()
            if low in ZODIAC_NORMALIZE:
                return ZODIAC_NORMALIZE[low]
        return ""

    if draw_type == "letter":
        s_up = s.upper()
        if re.fullmatch(r"[A-Z]", s_up):
            return s_up
        letters = re.findall(r"\b([A-Z])\b", s_up)
        return letters[0] if letters else ""

    return ""


def extract_zodiac_from_element(soup_el) -> str:
    """Extract English Zodiac sign from text, Sinhala labels, or <img> icon filename/index."""
    if soup_el is None:
        return ""

    raw_text = soup_el.get_text(" ", strip=True).lower()
    for key, eng_val in ZODIAC_NORMALIZE.items():
        if re.search(rf"\b{re.escape(key)}\b", raw_text) or key in raw_text:
            return eng_val

    for tag in soup_el.find_all(["img", "li", "span", "div", "i"]):
        src = str(tag.get("src") or "").lower()
        attrs_text = " ".join([
            str(tag.get("alt") or ""),
            str(tag.get("title") or ""),
            src,
            " ".join(tag.get("class") or []),
        ]).lower()

        for key, eng_val in ZODIAC_NORMALIZE.items():
            if key in attrs_text:
                return eng_val

        # Match numeric icon filenames like .../1.png through .../12.png or lagna_06.png
        m = re.search(r"(?:^|[/_\-])0?(\d{1,2})\.(?:png|jpg|jpeg|svg|webp)(?:\?.*)?$", src)
        if m and m.group(1) in LAGNA_INDEX_MAP:
            return LAGNA_INDEX_MAP[m.group(1)]

    return ""


def parse_flexible_date(text: str) -> str:
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m_iso:
        return m_iso.group(0)

    m_dlb = re.search(r"(\d{4})-([A-Za-z]{3})-(\d{2})", text)
    if m_dlb:
        try:
            dt = datetime.strptime(m_dlb.group(0), "%Y-%b-%d")
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass

    m_nlb = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})", text)
    if m_nlb:
        try:
            dt = datetime.strptime(f"{m_nlb.group(1)} {m_nlb.group(2)} {m_nlb.group(3)}", "%B %d %Y")
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass

    return ""


def clean_and_enforce_schema(raw_nums: list, lottery_name: str) -> list:
    expected_count, is_single_digit, _ = GAME_SCHEMAS[lottery_name]
    cleaned = []

    for item in raw_nums:
        parts = re.split(r"[\s,\-]+", str(item).strip())
        for part in parts:
            digits = re.sub(r"\D", "", part)
            if not digits:
                continue
            if is_single_digit:
                cleaned.extend(list(digits))
            else:
                if len(digits) > 2 and len(digits) % 2 == 0:
                    cleaned.extend([digits[i:i+2].zfill(2) for i in range(0, len(digits), 2)])
                elif len(digits) <= 2:
                    cleaned.append(digits.zfill(2))

    if len(cleaned) >= expected_count:
        return cleaned[:expected_count]
    return cleaned


# ================= PLAYWRIGHT ZODIAC BROWSER SCRAPER =================
def scrape_zodiac_games_with_playwright(min_date: str) -> dict:
    """
    Use headless Chromium via Playwright to fetch recent Zodiac draws for
    Handahana, Suba Dawasak, and DLB Lagna Wasana.
    """
    results = {
        "Handahana": {},
        "Suba Dawasak": {},
        "Lagna Wasana": {},
    }

    print("Launching Playwright headless Chromium for Zodiac games...")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 900},
            )
            page = context.new_page()

            # 1. Scrape NLB Handahana & Suba Dawasak (only page 1-2 needed for daily incremental sync)
            for game_name, slug in [("Handahana", "handahana"), ("Suba Dawasak", "suba-dawasak")]:
                csv_path = os.path.join(DATA_DIR, f"nlb_{slug}.csv")
                max_pages = 2 if os.path.exists(csv_path) else 15
                expected_count = GAME_SCHEMAS[game_name][0]

                for page_num in range(1, max_pages + 1):
                    url = f"https://www.nlb.lk/results/{slug}" if page_num == 1 else f"https://www.nlb.lk/results/{slug}?page={page_num}"
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=25000)
                        page.wait_for_timeout(1000)
                        soup = BeautifulSoup(page.content(), "html.parser")
                        tr_list = soup.select("table tr")
                        if not tr_list:
                            break

                        oldest_on_page = None
                        found_any = False

                        for tr in tr_list:
                            row_text = tr.get_text(" ", strip=True)
                            date_str = parse_flexible_date(row_text)
                            if not date_str:
                                continue

                            found_any = True
                            oldest_on_page = date_str
                            if date_str < min_date:
                                continue

                            zodiac = extract_zodiac_from_element(tr)
                            balls = [li.get_text(strip=True) for li in tr.select("ol li, ul li, .ball, .number")]
                            num_tokens = [b for b in balls if re.fullmatch(r"\d{1,2}", b)]
                            if not num_tokens:
                                after_year = re.split(r"\b20\d{2}\b", row_text, maxsplit=1)[-1]
                                num_tokens = re.findall(r"\b\d{2}\b", after_year)

                            nums = clean_and_enforce_schema(num_tokens, game_name)
                            if len(nums) == expected_count:
                                results[game_name][date_str] = {
                                    "date": date_str,
                                    "letter": zodiac,
                                    "numbers": ",".join(nums),
                                }

                        if not found_any or (oldest_on_page and oldest_on_page < min_date):
                            break
                    except Exception as e:
                        print(f"  [Playwright NLB {game_name} p{page_num}] {e}")
                        break

                distinct_z = sorted({v["letter"] for v in results[game_name].values() if v["letter"]})
                print(f"  -> Playwright {game_name}: {len(results[game_name])} rows | Zodiacs: {distinct_z}")

            # 2. Scrape DLB Lagna Wasana (lottery_id=2) from dlb.lk/result/2 (card/row containers)
            try:
                page.goto("https://www.dlb.lk/result/2", wait_until="networkidle", timeout=30000)
                page.wait_for_timeout(1500)

                # Click Load More button repeatedly to load ~210 days of Lagna Wasana draws
                for _ in range(18):
                    load_btn = page.locator("button:has-text('Load More'), a:has-text('Load More'), #load_more, .load-more, button:has-text('MORE')").first
                    if load_btn.count() > 0 and load_btn.is_visible():
                        try:
                            load_btn.click()
                            page.wait_for_timeout(1000)
                        except Exception:
                            break
                    else:
                        break

                soup = BeautifulSoup(page.content(), "html.parser")
                # DLB renders each draw inside either <tr> or card containers (.row / .result-item / div)
                containers = soup.select("table tr")
                if not containers:
                    containers = [
                        div for div in soup.find_all(["div", "li"])
                        if parse_flexible_date(div.get_text(" ", strip=True))
                        and len(div.find_all("img")) >= 1
                        and len(div.get_text(" ", strip=True)) < 350
                    ]

                sample_logged = False
                for box in containers:
                    box_text = box.get_text(" ", strip=True)
                    date_str = parse_flexible_date(box_text)
                    if not date_str or date_str < min_date:
                        continue

                    zodiac = extract_zodiac_from_element(box)

                    if not sample_logged:
                        imgs = [(img.get("src"), img.get("alt")) for img in box.find_all("img")]
                        print(f"  [Debug Lagna Wasana {date_str}] imgs={imgs} -> zodiac='{zodiac}'")
                        sample_logged = True

                    # Extract 4 two-digit numbers appearing after the date
                    after_date = re.split(r"\d{4}-[A-Za-z]{3}-\d{2}|\d{4}-\d{2}-\d{2}", box_text, maxsplit=1)[-1]
                    num_tokens = re.findall(r"\b\d{2}\b", after_date)
                    nums = clean_and_enforce_schema(num_tokens, "Lagna Wasana")

                    if len(nums) == 4 and (date_str not in results["Lagna Wasana"] or zodiac):
                        results["Lagna Wasana"][date_str] = {
                            "date": date_str,
                            "letter": zodiac,
                            "numbers": ",".join(nums),
                        }

                distinct_z = sorted({v["letter"] for v in results["Lagna Wasana"].values() if v["letter"]})
                print(f"  -> Playwright Lagna Wasana: {len(results['Lagna Wasana'])} rows | Zodiacs: {distinct_z}")
            except Exception as e:
                print(f"  [Playwright DLB Lagna Wasana] {e}")

            browser.close()
    except Exception as e:
        print(f"Playwright browser launch error: {e}")

    return results


# ================= HISTORY CACHE UPDATERS =================
def merge_and_save_df(csv_path: str, df_existing: pd.DataFrame, new_rows: list) -> pd.DataFrame:
    if new_rows:
        df_new = pd.DataFrame(new_rows)
        df_combined = pd.concat([df_existing, df_new], ignore_index=True)
        df_combined.drop_duplicates(subset=["date"], keep="last", inplace=True)
        df_combined.sort_values(by="date", ascending=False, inplace=True)
        df_combined.to_csv(csv_path, index=False)
        return df_combined
    return df_existing


def update_nlb_history(lottery_name: str, slug: str, dates: list, pw_rows: dict) -> pd.DataFrame:
    csv_path = os.path.join(DATA_DIR, f"nlb_{slug}.csv")
    expected_count, _, draw_type = GAME_SCHEMAS[lottery_name]

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "letter", "numbers"])
        fetched_dates = set()

    if draw_type == "zodiac":
        new_rows = list(pw_rows.values())
        known_dates = fetched_dates | set(pw_rows.keys())
        for d in dates:
            if d in known_dates:
                continue
            try:
                res = scrape_nlb_result(slug, d)
                if res and res.get("numbers"):
                    nums = clean_and_enforce_schema(res["numbers"], lottery_name)
                    if len(nums) == expected_count:
                        new_rows.append({"date": d, "letter": "", "numbers": ",".join(nums)})
                time.sleep(0.12)
            except Exception:
                continue

        df_out = merge_and_save_df(csv_path, df_existing, new_rows)
        sample_z = sorted(df_out["letter"].dropna().unique().tolist()) if not df_out.empty else []
        print(f"  -> {lottery_name}: {len(df_out)} total draws | Zodiacs: {sample_z}")
        return df_out

    new_rows = []
    for d in dates:
        if d in fetched_dates:
            continue
        try:
            res = scrape_nlb_result(slug, d)
            if res and res.get("numbers"):
                token = normalize_token(res.get("letter") or "", "letter")
                nums = clean_and_enforce_schema(res["numbers"], lottery_name)
                if len(nums) == expected_count:
                    new_rows.append({"date": d, "letter": token, "numbers": ",".join(nums)})
            time.sleep(0.15)
        except Exception:
            continue

    df_out = merge_and_save_df(csv_path, df_existing, new_rows)
    print(f"  -> {lottery_name}: {len(df_out)} total draws.")
    return df_out


def fetch_shanida_result(date_str: str) -> dict:
    """srilanka_lottery asks dlb.lk for Shanida with ID 5; the site's own links use ID 1."""
    resp = requests.post(
        "https://www.dlb.lk/home/popup",
        data={"lottery": DLB_GAMES["Shanida"], "lotteryNo": "", "datepicker1": date_str, "lastsegment": "en"},
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:138.0) Gecko/20100101 Firefox/138.0",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://www.dlb.lk/home/en",
        },
        timeout=10,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    heading = soup.find("h2", class_="lot_m_re_heading")
    title = heading.get_text(" ", strip=True) if heading else ""
    if any(g.lower() in title.lower() for g in DLB_GAMES if g != "Shanida"):
        return {"error": f"Asked for Shanida but the site returned '{title}'"}
    numbers = [t.get_text(strip=True) for t in soup.select("h6.number_shanida.number_circle")]
    if not numbers:
        return {"error": f"No Shanida numbers in the response for {date_str} (title: '{title}')"}
    letter = soup.find("h6", class_="eng_letter")
    return {"letter": letter.get_text(strip=True) if letter else "", "numbers": numbers}


def update_dlb_history(lottery_name: str, dates: list, pw_rows: dict) -> pd.DataFrame:
    slug = lottery_name.strip().lower().replace(" ", "-")
    csv_path = os.path.join(DATA_DIR, f"dlb_{slug}.csv")
    expected_count, _, draw_type = GAME_SCHEMAS[lottery_name]

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "letter", "numbers"])
        fetched_dates = set()

    if lottery_name == "Lagna Wasana":
        new_rows = list(pw_rows.values())
        known_dates = fetched_dates | set(pw_rows.keys())
        for d in dates:
            if d in known_dates:
                continue
            try:
                res = scrape_dlb_result(lottery_name, d)
                if res and res.get("numbers"):
                    nums = clean_and_enforce_schema(res["numbers"], lottery_name)
                    if len(nums) == expected_count:
                        new_rows.append({"date": d, "letter": "", "numbers": ",".join(nums)})
                time.sleep(0.12)
            except Exception:
                continue

        df_out = merge_and_save_df(csv_path, df_existing, new_rows)
        sample_z = sorted(df_out["letter"].dropna().unique().tolist()) if not df_out.empty else []
        print(f"  -> {lottery_name}: {len(df_out)} total draws | Zodiacs: {sample_z}")
        return df_out

    new_rows = []
    last_error = ""
    for d in dates:
        if d in fetched_dates:
            continue
        try:
            res = fetch_shanida_result(d) if lottery_name == "Shanida" else scrape_dlb_result(lottery_name, d)
            if res and res.get("error"):
                last_error = res["error"]
            if res and res.get("numbers"):
                token = normalize_token(res.get("letter") or "", draw_type)
                nums = clean_and_enforce_schema(res["numbers"], lottery_name)
                if len(nums) == expected_count:
                    new_rows.append({"date": d, "letter": token, "numbers": ",".join(nums)})
            time.sleep(0.15)
        except Exception as e:
            last_error = str(e)
            continue

    df_out = merge_and_save_df(csv_path, df_existing, new_rows)
    print(f"  -> {lottery_name}: {len(df_out)} total draws.")
    if df_out.empty:
        print(f"  WARNING: {lottery_name} returned no results. Last error: {last_error or 'none reported'}")
    return df_out


# ================= WEIGHTED STATISTICAL ENGINE =================
def score_items_recency_and_gap(series_list: list, decay: float = 0.03, boosts: list = None):
    """series_list must hold each draw once, newest first. boosts are optional per-draw multipliers."""
    n_draws = len(series_list)
    if n_draws == 0:
        return "-", "-", []

    weighted_freq = defaultdict(float)
    raw_freq = Counter()
    last_seen = {}

    for idx, items in enumerate(series_list):
        w = math.exp(-decay * idx) * (boosts[idx] if boosts else 1.0)
        for item in items:
            if not item:
                continue
            weighted_freq[item] += w
            raw_freq[item] += 1
            if item not in last_seen:
                last_seen[item] = idx

    if not weighted_freq:
        return "-", "-", []

    max_wf = max(weighted_freq.values()) or 1.0
    composite_scores = {}
    overdue_scores = {}

    for item, wf in weighted_freq.items():
        gap = last_seen[item]
        expected_interval = max(1.0, n_draws / raw_freq[item])
        due_ratio = min(2.5, gap / expected_interval)
        overdue_scores[item] = due_ratio * math.log1p(raw_freq[item])
        composite_scores[item] = 0.65 * (wf / max_wf) + 0.35 * (due_ratio / 2.5)

    ranked_hot = [k for k, _ in sorted(composite_scores.items(), key=lambda x: x[1], reverse=True)]
    ranked_due = [k for k, _ in sorted(overdue_scores.items(), key=lambda x: x[1], reverse=True)]

    hot_pick = ranked_hot[0]
    due_pick = next((x for x in ranked_due if x != hot_pick), ranked_due[0])

    return hot_pick, due_pick, ranked_hot


def format_bilingual_token(token: str, has_bilingual_sinhala: bool) -> str:
    if has_bilingual_sinhala and token in ZODIAC_BILINGUAL:
        return ZODIAC_BILINGUAL[token]
    return token


def compute_stats_for_subset(df_sub: pd.DataFrame, df_full: pd.DataFrame, lottery_name: str, has_bilingual_sinhala: bool) -> dict:
    expected_count, is_single_digit, draw_type = GAME_SCHEMAS[lottery_name]
    if df_full.empty:
        return None

    # Every draw appears once, in true date order. Same-weekday draws get extra weight
    # instead of being copied to the top, so "recent" and "overdue" mean what they say.
    df_full = df_full.sort_values(by="date", ascending=False).reset_index(drop=True)
    same_day_dates = set(df_sub["date"].astype(str))
    boosts = [WEEKDAY_WEIGHT if str(d) in same_day_dates else 1.0 for d in df_full["date"]]
    rows = [[n.strip() for n in str(x).split(",") if n.strip()] for x in df_full["numbers"]]

    if draw_type == "none":
        hot_token, due_token = "-", "-"
    else:
        tokens = [normalize_token(t, draw_type) for t in df_full["letter"]]
        raw_hot, raw_due, _ = score_items_recency_and_gap([[t] if t else [] for t in tokens], boosts=boosts)
        hot_token = format_bilingual_token(raw_hot, has_bilingual_sinhala)
        due_token = format_bilingual_token(raw_due, has_bilingual_sinhala)

    super_pick = None
    if is_single_digit:
        picks = []
        for pos in range(expected_count):
            pos_series = [[r[pos]] if len(r) > pos else [] for r in rows]
            best_digit, _, _ = score_items_recency_and_gap(pos_series, boosts=boosts)
            picks.append(best_digit if best_digit != "-" else "0")
        if lottery_name == "Ada Sampatha":
            predicted_str = " | ".join(" ".join(part) for part in (picks[:2], picks[2:5], picks[5:]))
        else:
            predicted_str = " - ".join(picks)
    else:
        rows = [[n.zfill(2) for n in r[:expected_count]] for r in rows]
        main_count = expected_count
        if lottery_name in SUPER_NUMBER:
            # The super number comes from its own pool, so score it separately
            super_pos, super_max = SUPER_NUMBER[lottery_name]
            main_count -= 1
            super_series = [
                [r[super_pos]] if len(r) == expected_count and (super_max is None or 1 <= int(r[super_pos]) <= super_max) else []
                for r in rows
            ]
            super_pick, _, _ = score_items_recency_and_gap(super_series, boosts=boosts)
            rows = [r[:super_pos] + r[super_pos + 1:] if len(r) == expected_count else [] for r in rows]

        _, _, ranked_nums = score_items_recency_and_gap(rows, boosts=boosts)
        picks = sorted(ranked_nums[:main_count])
        predicted_str = " - ".join(picks)
        if super_pick is not None:
            predicted_str += f" | Super {super_pick}"

    return {
        "draws": len(df_sub),
        "hot_letter": hot_token,
        "overdue_letter": due_token,
        "predicted_numbers": predicted_str,
        "picks": picks,
        "super_pick": super_pick,
    }


def find_data_warnings(datasets: list, sl_now: datetime) -> list:
    """List games with no results, or whose newest result is old, so nothing disappears silently."""
    warnings = []
    cutoff = (sl_now - timedelta(days=STALE_AFTER_DAYS)).strftime("%Y-%m-%d")
    for item in datasets:
        df = item["df"]
        if df.empty:
            warnings.append(f"{item['board']} {item['name']}: no results could be fetched, so it is not in this report.")
            continue
        newest = str(df["date"].astype(str).max())
        if newest < cutoff:
            warnings.append(f"{item['board']} {item['name']}: newest result is from {newest}.")
    return warnings


def analyze_all_days(datasets: list, has_bilingual_sinhala: bool) -> dict:
    day_predictions = {day: [] for day in DAYS_ORDER}

    for item in datasets:
        board = item["board"]
        name = item["name"]
        df = item["df"].copy()
        if df.empty:
            continue

        df["parsed_date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.dropna(subset=["parsed_date"])
        df["day_name"] = df["parsed_date"].dt.day_name()

        for day in DAYS_ORDER:
            df_day = df[df["day_name"] == day]
            if len(df_day) == 0:
                continue

            stats = compute_stats_for_subset(df_day, df, name, has_bilingual_sinhala)
            if stats:
                day_predictions[day].append({
                    "board": board,
                    "lottery": name,
                    "draws": stats["draws"],
                    "hot_letter": stats["hot_letter"],
                    "overdue_letter": stats["overdue_letter"],
                    "predicted_numbers": stats["predicted_numbers"],
                })

    return day_predictions


# ================= PDF GENERATOR =================
def clean_punctuation(val) -> str:
    return str(val).replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')


class LotteryPDF(FPDF):
    def __init__(self, has_unicode_latin: bool, has_bilingual_sinhala: bool, sl_now: datetime, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sl_now = sl_now
        self.base_font = "Helvetica"

        if has_unicode_latin:
            if has_bilingual_sinhala:
                try:
                    self.set_text_shaping(True)
                except Exception:
                    pass
            self.add_font("NotoSans", "", LATIN_FONT_REGULAR)
            self.add_font("NotoSans", "B", LATIN_FONT_BOLD)
            self.base_font = "NotoSans"
            if has_bilingual_sinhala:
                self.add_font("NotoSansSinhala", "", SINHALA_FONT_PATH)
                self.set_fallback_fonts(["NotoSansSinhala"])

    def header(self):
        self.set_font(self.base_font, "B", 14)
        self.set_text_color(20, 60, 110)
        self.cell(0, 8, "Sri Lanka Lottery Statistical Predictions (NLB & DLB)", new_x="LMARGIN", new_y="NEXT", align="C")
        self.set_font(self.base_font, "", 9)
        self.set_text_color(90, 90, 90)
        self.cell(
            0, 5,
            clean_punctuation(f"Generated on {self.sl_now.strftime('%A, %B %d, %Y')} | Lookback Window: Past {LOOKBACK_DAYS} Days (~7 Months)"),
            new_x="LMARGIN", new_y="NEXT", align="C"
        )
        self.ln(4)

    def footer(self):
        self.set_y(-12)
        self.set_font(self.base_font, "", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}} | Recency-weighted statistical trend report - lottery draws are random.", align="C")


def generate_pdf_report(day_predictions: dict, today_name: str, has_unicode_latin: bool, has_bilingual_sinhala: bool, sl_now: datetime, data_warnings: list = None) -> str:
    pdf = LotteryPDF(
        has_unicode_latin=has_unicode_latin,
        has_bilingual_sinhala=has_bilingual_sinhala,
        sl_now=sl_now,
        orientation="P",
        unit="mm",
        format="A4",
    )
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    if data_warnings:
        pdf.set_font(pdf.base_font, "", 9)
        pdf.set_text_color(150, 60, 20)
        for w in data_warnings:
            pdf.multi_cell(0, 5, clean_punctuation(f"Data warning - {w}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    today_idx = DAYS_ORDER.index(today_name)
    ordered_days = [DAYS_ORDER[(today_idx + i) % 7] for i in range(7)]

    total_sections = 0
    for idx, day in enumerate(ordered_days):
        rows = day_predictions.get(day, [])
        if not rows:
            continue

        total_sections += 1
        is_today = (idx == 0)

        if is_today:
            # Soft mint/sage green fill with dark slate-green text for easy readability
            pdf.set_fill_color(212, 237, 224)
            pdf.set_text_color(18, 68, 48)
            title_text = clean_punctuation(f"  PRIORITY: TODAY'S PREDICTIONS ({day.upper()})")
        else:
            if pdf.get_y() > 235:
                pdf.add_page()
            pdf.set_fill_color(230, 236, 245)
            pdf.set_text_color(25, 45, 75)
            title_text = clean_punctuation(f"  {day.upper()} DRAWS - UPCOMING SCHEDULE")

        pdf.set_font(pdf.base_font, "B", 11)
        pdf.cell(0, 8, title_text, new_x="LMARGIN", new_y="NEXT", fill=True)
        pdf.ln(2)

        header_style = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(40, 65, 100))
        pdf.set_font(pdf.base_font, "", 8.5)
        pdf.set_text_color(20, 20, 20)

        col_widths = (13, 41, 14, 35, 35, 52)
        with pdf.table(
            col_widths=col_widths,
            headings_style=header_style,
            line_height=6.5,
            padding=1.5,
            text_align=("CENTER", "LEFT", "CENTER", "CENTER", "CENTER", "CENTER"),
        ) as table:
            hdr = table.row()
            for h in ["Board", "Lottery Name", "Draws", "Hot Letter/Sign", "Due Letter/Sign", "Predicted Numbers"]:
                hdr.cell(clean_punctuation(h))

            for r in rows:
                row = table.row()
                row.cell(clean_punctuation(r["board"]))
                row.cell(clean_punctuation(r["lottery"] + ("*" if r["lottery"] in SAME_DRAW_AS else "")))
                row.cell(clean_punctuation(r["draws"]))
                row.cell(clean_punctuation(r["hot_letter"]))
                row.cell(clean_punctuation(r["overdue_letter"]))
                row.cell(clean_punctuation(r["predicted_numbers"]))

        pdf.ln(6)

    if total_sections == 0:
        raise RuntimeError("No lottery draws were fetched for any game. Check network/scraper logs above.")

    pdf.set_font(pdf.base_font, "", 8.5)
    pdf.set_text_color(70, 70, 70)
    for game, (parent, part) in SAME_DRAW_AS.items():
        pdf.multi_cell(0, 5, f"* {game} uses the {part} of the {parent} draw. It is not a separate chance.",
                       new_x="LMARGIN", new_y="NEXT")

    filename = f"Sri_Lanka_Lottery_Predictions_{sl_now.strftime('%Y-%m-%d')}.pdf"
    filepath = os.path.join(PDF_DIR, filename)
    pdf.output(filepath)
    return filepath


def send_email_with_pdf(pdf_path: str, today_name: str, sl_now: datetime, data_warnings: list = None):
    if not SENDER_APP_PASSWORD:
        raise ValueError("GMAIL_APP_PASSWORD environment variable is missing.")

    msg = EmailMessage()
    msg["Subject"] = f"Daily Sri Lanka Lottery Predictions ({today_name} Priority) - {sl_now.strftime('%Y-%m-%d')}"
    msg["From"] = SENDER_EMAIL
    msg["To"] = RECIPIENT_EMAIL

    warning_text = ""
    if data_warnings:
        warning_text = "Data warnings:\n" + "\n".join(f"- {w}" for w in data_warnings) + "\n\n"

    body = (
        f"Hi Naveen,\n\n"
        f"Attached is your daily Sri Lanka NLB & DLB statistical lottery prediction report for {today_name}, "
        f"{sl_now.strftime('%B %d, %Y')}.\n\n"
        f"Highlights in today's PDF:\n"
        f"- Priority Section: Today's ({today_name}) NLB & DLB draws with letters, bilingual Zodiac signs (English & Sinhala), and numbers.\n"
        f"- Upcoming Schedule: Predictions for all other days of the week.\n\n"
        f"{warning_text}"
        f"Best regards,\n"
        f"Automated Lottery Analyzer"
    )
    msg.set_content(body)

    with open(pdf_path, "rb") as f:
        pdf_data = f.read()

    msg.add_attachment(
        pdf_data,
        maintype="application",
        subtype="pdf",
        filename=os.path.basename(pdf_path),
    )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(SENDER_EMAIL, SENDER_APP_PASSWORD)
        smtp.send_message(msg)

    print(f"Email with PDF sent successfully to {RECIPIENT_EMAIL}!")


def main():
    sl_now = get_sl_now()
    print(f"[{sl_now}] Syncing 7-month historical lottery archive (NLB & DLB)...")
    has_unicode_latin, has_bilingual_sinhala = ensure_unicode_fonts()
    dates = get_date_range(LOOKBACK_DAYS)
    min_date = dates[-1]
    clean_stale_cache(min_date)

    # Fetch Zodiac games using real Chromium browser (Playwright)
    pw_zodiac_data = scrape_zodiac_games_with_playwright(min_date)

    datasets = []
    for game_name, slug in NLB_GAMES.items():
        print(f"Syncing NLB: {game_name}")
        df = update_nlb_history(game_name, slug, dates, pw_zodiac_data.get(game_name, {}))
        datasets.append({"board": "NLB", "name": game_name, "df": df})

    for game_name in DLB_GAMES:
        print(f"Syncing DLB: {game_name}")
        df = update_dlb_history(game_name, dates, pw_zodiac_data.get(game_name, {}))
        datasets.append({"board": "DLB", "name": game_name, "df": df})

    today_name = sl_now.strftime("%A")
    day_predictions = analyze_all_days(datasets, has_bilingual_sinhala)
    data_warnings = find_data_warnings(datasets, sl_now)
    for w in data_warnings:
        print(f"DATA WARNING: {w}")
    pdf_path = generate_pdf_report(day_predictions, today_name, has_unicode_latin, has_bilingual_sinhala, sl_now, data_warnings)
    print(f"PDF generated: {pdf_path}")

    send_email_with_pdf(pdf_path, today_name, sl_now, data_warnings)


if __name__ == "__main__":
    main()

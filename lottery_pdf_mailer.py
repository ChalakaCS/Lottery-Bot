import os
import re
import math
import time
import shutil
import smtplib
import cloudscraper
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from collections import Counter, defaultdict
from email.message import EmailMessage
from fpdf import FPDF
from fpdf.fonts import FontFace
from srilanka_lottery import (
    scrape_nlb_result,
    scrape_dlb_result,
)

# ================= CONFIGURATION =================
SL_TZ = ZoneInfo("Asia/Colombo")
LOOKBACK_DAYS = 210  # ~7 months of historical data
CACHE_VERSION = "v6_zodiac_heal"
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
    "Ada Kotipathi": "1",
    "Lagna Wasana": "2",
    "Shanida": "3",
    "Super Ball": "6",
    "Supiri Dhana Sampatha": "11",
    "Kapruka": "12",
    "Jaya Sampatha": "13",
    "Sasiri": "14",
}

# English + Romanized Sinhala + Sinhala Unicode Zodiac mapping -> Clean English Name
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
DLB_SESSION_INITIALIZED = False


def init_dlb_session():
    global DLB_SESSION_INITIALIZED
    if DLB_SESSION_INITIALIZED:
        return
    try:
        scraper.get("https://www.dlb.lk/result/", timeout=15)
        DLB_SESSION_INITIALIZED = True
    except Exception:
        pass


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
    """
    When upgrading to v6_zodiac_heal, keep all non-zodiac CSVs intact and only
    reset the 3 zodiac CSVs (Handahana, Suba Dawasak, Lagna Wasana) so they heal fast.
    """
    version_file = os.path.join(DATA_DIR, ".cache_version")
    current_version = ""
    if os.path.exists(version_file):
        with open(version_file, "r", encoding="utf-8") as f:
            current_version = f.read().strip()

    if current_version != CACHE_VERSION:
        print(f"Upgrading cache to {CACHE_VERSION}: refreshing Zodiac CSVs...")
        zodiac_files = ["nlb_handahana.csv", "nlb_suba-dawasak.csv", "dlb_lagna-wasana.csv"]
        for zf in zodiac_files:
            zpath = os.path.join(DATA_DIR, zf)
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


def scan_dict_for_token(res: dict, draw_type: str) -> str:
    """Scan every key and value in srilanka-lottery result dict for a valid letter or Zodiac."""
    if not isinstance(res, dict) or draw_type == "none":
        return ""
    priority_keys = ["zodiac", "zodiac_sign", "lagna", "sign", "letter", "special", "extra"]
    for k in priority_keys:
        if k in res and res[k]:
            tok = normalize_token(res[k], draw_type)
            if tok:
                return tok
    if draw_type == "zodiac":
        for k, v in res.items():
            if k == "numbers":
                continue
            tok = normalize_token(str(v), "zodiac")
            if tok:
                return tok
    return ""


def extract_zodiac_from_html(html_text: str) -> str:
    """Extract English Zodiac name from HTML text, Sinhala labels, CSS classes, or <img alt/src>."""
    soup = BeautifulSoup(html_text, "html.parser")
    raw_text = soup.get_text(" ", strip=True).lower()

    for key, eng_val in ZODIAC_NORMALIZE.items():
        if key in raw_text:
            return eng_val

    for tag in soup.find_all(["img", "li", "span", "div", "td", "i"]):
        attrs_text = " ".join([
            str(tag.get("alt") or ""),
            str(tag.get("title") or ""),
            str(tag.get("src") or ""),
            " ".join(tag.get("class") or []),
        ]).lower()

        for key, eng_val in ZODIAC_NORMALIZE.items():
            if key in attrs_text:
                return eng_val

        # Match icon filenames like lagna_6.png, zodiac-06.png, sign_6.jpg, l6.png
        m = re.search(r"(?:lagna|zodiac|sign|z)[_-]?0?(\d{1,2})\.(?:png|jpg|jpeg|svg|webp)", attrs_text)
        if m and m.group(1) in LAGNA_INDEX_MAP:
            return LAGNA_INDEX_MAP[m.group(1)]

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


# ================= NLB HYBRID SCRAPER =================
def scrape_nlb_single_date(lottery_name: str, slug: str, date_str: str):
    expected_count, _, draw_type = GAME_SCHEMAS[lottery_name]

    # 1. Library attempt
    try:
        res = scrape_nlb_result(slug, date_str)
        if res and res.get("numbers"):
            token = scan_dict_for_token(res, draw_type)

            # For Zodiac games (Handahana / Suba Dawasak), fetch HTML directly if Zodiac is missing
            if draw_type == "zodiac" and not token:
                for url in [f"https://www.nlb.lk/results/{slug}/{date_str}", f"https://www.nlb.lk/results/{slug}"]:
                    try:
                        page = scraper.get(url, timeout=12)
                        if page.status_code == 200:
                            token = extract_zodiac_from_html(page.text)
                            if token:
                                break
                    except Exception:
                        continue

            nums = clean_and_enforce_schema(res["numbers"], lottery_name)
            if len(nums) == expected_count:
                return {"date": date_str, "letter": token, "numbers": ",".join(nums)}
    except Exception:
        pass

    # 2. Direct HTML fallback via cloudscraper
    try:
        url = f"https://www.nlb.lk/results/{slug}/{date_str}"
        resp = scraper.get(url, timeout=15)
        if resp.status_code == 200 and "No Results" not in resp.text:
            soup = BeautifulSoup(resp.text, "html.parser")
            token = extract_zodiac_from_html(resp.text) if draw_type == "zodiac" else ""

            balls = [li.get_text(strip=True) for li in soup.select("ol li, ul.balls li, .ball, .number, .zodiac")]
            num_tokens = []
            for b in balls:
                b_clean = b.strip()
                if draw_type == "letter" and not token and re.fullmatch(r"[A-Za-z]", b_clean):
                    token = b_clean.upper()
                elif draw_type == "zodiac" and not token:
                    z = normalize_token(b_clean, "zodiac")
                    if z:
                        token = z
                elif re.fullmatch(r"\d+", b_clean):
                    num_tokens.append(b_clean)

            nums = clean_and_enforce_schema(num_tokens, lottery_name)
            if len(nums) == expected_count:
                return {"date": date_str, "letter": token, "numbers": ",".join(nums)}
    except Exception:
        pass

    return None


def update_nlb_history(lottery_name: str, slug: str, dates: list) -> pd.DataFrame:
    csv_path = os.path.join(DATA_DIR, f"nlb_{slug}.csv")
    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "letter", "numbers"])
        fetched_dates = set()

    new_rows = []
    for d in dates:
        if d in fetched_dates:
            continue
        row = scrape_nlb_single_date(lottery_name, slug, d)
        if row:
            new_rows.append(row)
        time.sleep(0.18)

    if new_rows:
        df_new = pd.DataFrame(new_rows)
        df_combined = pd.concat([df_existing, df_new], ignore_index=True)
        df_combined.drop_duplicates(subset=["date"], keep="last", inplace=True)
        df_combined.sort_values(by="date", ascending=False, inplace=True)
        df_combined.to_csv(csv_path, index=False)
        print(f"  -> {lottery_name}: {len(df_combined)} total draws saved.")
        return df_combined

    print(f"  -> {lottery_name}: {len(df_existing)} total draws in cache.")
    return df_existing


# ================= DLB HYBRID SCRAPER =================
def fetch_dlb_zodiac(lottery_id: str, date_str: str) -> str:
    init_dlb_session()
    try:
        resp = scraper.post(
            "https://www.dlb.lk/result/pagination_re",
            data={"lottery_id": lottery_id, "date": date_str, "last_id": 0},
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": "https://www.dlb.lk/result/"},
            timeout=12,
        )
        if resp.status_code == 200 and resp.text.strip():
            z = extract_zodiac_from_html(resp.text)
            if z:
                return z
    except Exception:
        pass

    try:
        resp = scraper.get(f"https://www.dlb.lk/result/{lottery_id}/{date_str}", timeout=12)
        if resp.status_code == 200 and resp.text.strip():
            return extract_zodiac_from_html(resp.text)
    except Exception:
        pass

    return ""


def update_dlb_history(lottery_name: str, lottery_id: str, dates: list) -> pd.DataFrame:
    slug = lottery_name.strip().lower().replace(" ", "-")
    csv_path = os.path.join(DATA_DIR, f"dlb_{slug}.csv")
    expected_count, _, draw_type = GAME_SCHEMAS[lottery_name]

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "letter", "numbers"])
        fetched_dates = set()

    new_rows = []
    for d in dates:
        if d in fetched_dates:
            continue
        try:
            res = scrape_dlb_result(lottery_name, d)
            if res and res.get("numbers"):
                token = scan_dict_for_token(res, draw_type)

                if draw_type == "zodiac" and not token:
                    token = fetch_dlb_zodiac(lottery_id, d)

                nums = clean_and_enforce_schema(res["numbers"], lottery_name)
                if len(nums) == expected_count:
                    new_rows.append({
                        "date": d,
                        "letter": token,
                        "numbers": ",".join(nums),
                    })
            time.sleep(0.18)
        except Exception:
            continue

    if new_rows:
        df_new = pd.DataFrame(new_rows)
        df_combined = pd.concat([df_existing, df_new], ignore_index=True)
        df_combined.drop_duplicates(subset=["date"], keep="last", inplace=True)
        df_combined.sort_values(by="date", ascending=False, inplace=True)
        df_combined.to_csv(csv_path, index=False)
        print(f"  -> {lottery_name}: {len(df_combined)} total draws saved.")
        return df_combined

    print(f"  -> {lottery_name}: {len(df_existing)} total draws in cache.")
    return df_existing


# ================= WEIGHTED STATISTICAL ENGINE =================
def score_items_recency_and_gap(series_list: list, decay: float = 0.03):
    n_draws = len(series_list)
    if n_draws == 0:
        return "-", "-", []

    weighted_freq = defaultdict(float)
    raw_freq = Counter()
    last_seen = {}

    for idx, items in enumerate(series_list):
        w = math.exp(-decay * idx)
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

    df_sub = df_sub.sort_values(by="date", ascending=False).reset_index(drop=True)
    df_full = df_full.sort_values(by="date", ascending=False).reset_index(drop=True)

    if len(df_sub) >= 3:
        df_blended = pd.concat([df_sub, df_sub, df_full.head(60)], ignore_index=True)
    else:
        df_blended = df_full

    if draw_type == "none":
        hot_token, due_token = "-", "-"
    else:
        token_series = []
        for _, row in df_blended.iterrows():
            tok = normalize_token(row["letter"], draw_type)
            token_series.append([tok] if tok else [])
        raw_hot, raw_due, _ = score_items_recency_and_gap(token_series)
        hot_token = format_bilingual_token(raw_hot, has_bilingual_sinhala)
        due_token = format_bilingual_token(raw_due, has_bilingual_sinhala)

    if is_single_digit:
        predicted_digits = []
        for pos in range(expected_count):
            pos_series = []
            for _, row in df_blended.iterrows():
                nums = [n.strip() for n in str(row["numbers"]).split(",") if n.strip()]
                if len(nums) > pos:
                    pos_series.append([nums[pos]])
            best_digit, _, _ = score_items_recency_and_gap(pos_series)
            predicted_digits.append(best_digit if best_digit != "-" else "0")
        predicted_str = " - ".join(predicted_digits)
    else:
        num_series = []
        for _, row in df_blended.iterrows():
            nums = [n.strip().zfill(2) for n in str(row["numbers"]).split(",") if n.strip()]
            num_series.append(nums[:expected_count])
        _, _, ranked_nums = score_items_recency_and_gap(num_series)
        selected = ranked_nums[:expected_count]
        if expected_count == 5 and len(selected) == 5:
            main_balls = sorted(selected[:4])
            selected = main_balls + [selected[4]]
        else:
            selected = sorted(selected)
        predicted_str = " - ".join(selected)

    return {
        "draws": len(df_sub),
        "hot_letter": hot_token,
        "overdue_letter": due_token,
        "predicted_numbers": predicted_str,
    }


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


def generate_pdf_report(day_predictions: dict, today_name: str, has_unicode_latin: bool, has_bilingual_sinhala: bool, sl_now: datetime) -> str:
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
            pdf.set_fill_color(18, 92, 64)
            pdf.set_text_color(255, 255, 255)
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
                row.cell(clean_punctuation(r["lottery"]))
                row.cell(clean_punctuation(r["draws"]))
                row.cell(clean_punctuation(r["hot_letter"]))
                row.cell(clean_punctuation(r["overdue_letter"]))
                row.cell(clean_punctuation(r["predicted_numbers"]))

        pdf.ln(6)

    if total_sections == 0:
        raise RuntimeError("No lottery draws were fetched for any game. Check network/scraper logs above.")

    filename = f"Sri_Lanka_Lottery_Predictions_{sl_now.strftime('%Y-%m-%d')}.pdf"
    filepath = os.path.join(PDF_DIR, filename)
    pdf.output(filepath)
    return filepath


def send_email_with_pdf(pdf_path: str, today_name: str, sl_now: datetime):
    if not SENDER_APP_PASSWORD:
        raise ValueError("GMAIL_APP_PASSWORD environment variable is missing.")

    msg = EmailMessage()
    msg["Subject"] = f"Daily Sri Lanka Lottery Predictions ({today_name} Priority) - {sl_now.strftime('%Y-%m-%d')}"
    msg["From"] = SENDER_EMAIL
    msg["To"] = RECIPIENT_EMAIL

    body = (
        f"Hi Naveen,\n\n"
        f"Attached is your daily Sri Lanka NLB & DLB statistical lottery prediction report for {today_name}, "
        f"{sl_now.strftime('%B %d, %Y')}.\n\n"
        f"Highlights in today's PDF:\n"
        f"- Priority Section: Today's ({today_name}) NLB & DLB draws with letters, bilingual Zodiac signs (English & Sinhala), and numbers.\n"
        f"- Upcoming Schedule: Predictions for all other days of the week.\n\n"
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
    datasets = []

    for game_name, slug in NLB_GAMES.items():
        print(f"Syncing NLB: {game_name}")
        df = update_nlb_history(game_name, slug, dates)
        datasets.append({"board": "NLB", "name": game_name, "df": df})

    for game_name, lottery_id in DLB_GAMES.items():
        print(f"Syncing DLB: {game_name}")
        df = update_dlb_history(game_name, lottery_id, dates)
        datasets.append({"board": "DLB", "name": game_name, "df": df})

    today_name = sl_now.strftime("%A")
    day_predictions = analyze_all_days(datasets, has_bilingual_sinhala)
    pdf_path = generate_pdf_report(day_predictions, today_name, has_unicode_latin, has_bilingual_sinhala, sl_now)
    print(f"PDF generated: {pdf_path}")

    send_email_with_pdf(pdf_path, today_name, sl_now)


if __name__ == "__main__":
    main()

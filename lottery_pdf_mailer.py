import os
import re
import time
import shutil
import smtplib
import cloudscraper
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from collections import Counter
from email.message import EmailMessage
from fpdf import FPDF
from fpdf.fonts import FontFace
from srilanka_lottery import (
    scrape_nlb_result,
    scrape_dlb_result,
)

# ================= CONFIGURATION =================
LOOKBACK_DAYS = 210  # ~7 months of historical data
CACHE_VERSION = "v4_zodiac_text"
DATA_DIR = "lottery_history"
PDF_DIR = "reports"

RECIPIENT_EMAIL = "naveenchalaka96@gmail.com"
SENDER_EMAIL = os.getenv("GMAIL_SENDER", "naveenchalaka96@gmail.com")
SENDER_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")

DAYS_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# English + Sinhala Romanized Zodiac normalization -> Clean English Name
ZODIAC_NORMALIZE = {
    "aries": "Aries", "mesha": "Aries",
    "taurus": "Taurus", "vrishabha": "Taurus", "wushabha": "Taurus",
    "gemini": "Gemini", "mithuna": "Gemini",
    "cancer": "Cancer", "kataka": "Cancer",
    "leo": "Leo", "simha": "Leo", "sinha": "Leo",
    "virgo": "Virgo", "kanya": "Virgo",
    "libra": "Libra", "thula": "Libra", "tula": "Libra",
    "scorpio": "Scorpio", "vrishchika": "Scorpio", "wushchika": "Scorpio",
    "sagittarius": "Sagittarius", "dhanu": "Sagittarius",
    "capricorn": "Capricorn", "makara": "Capricorn",
    "aquarius": "Aquarius", "kumbha": "Aquarius",
    "pisces": "Pisces", "meena": "Pisces", "mina": "Pisces",
}

# DLB Lagna Wasana icon index mapping (1 = Aries ... 12 = Pisces)
LAGNA_INDEX_MAP = {
    "1": "Aries", "2": "Taurus", "3": "Gemini", "4": "Cancer",
    "5": "Leo", "6": "Virgo", "7": "Libra", "8": "Scorpio",
    "9": "Sagittarius", "10": "Capricorn", "11": "Aquarius", "12": "Pisces",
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

DLB_GAMES = [
    "Ada Kotipathi",
    "Lagna Wasana",
    "Shanida",
    "Super Ball",
    "Supiri Dhana Sampatha",
    "Kapruka",
    "Jaya Sampatha",
    "Sasiri",
]

ZODIAC_GAMES = {"Handahana", "Suba Dawasak", "Lagna Wasana"}

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PDF_DIR, exist_ok=True)

scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "mobile": False})


def get_date_range(days: int):
    today = datetime.now()
    return [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, days + 1)]


def clean_stale_cache(min_date: str):
    """Delete old CSVs once when CACHE_VERSION changes, and prune rows older than LOOKBACK_DAYS."""
    version_file = os.path.join(DATA_DIR, ".cache_version")
    current_version = ""
    if os.path.exists(version_file):
        with open(version_file, "r", encoding="utf-8") as f:
            current_version = f.read().strip()

    if current_version != CACHE_VERSION:
        print(f"Upgrading cache to {CACHE_VERSION}: resetting {DATA_DIR}...")
        if os.path.exists(DATA_DIR):
            shutil.rmtree(DATA_DIR)
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(version_file, "w", encoding="utf-8") as f:
            f.write(CACHE_VERSION)
    else:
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


def normalize_zodiac_or_letter(val: str) -> str:
    """Convert any letter or English/Sinhala Zodiac string into clean English text."""
    if not val:
        return ""
    s = str(val).strip()
    if s.lower() in {"nan", "none", "null", ""}:
        return ""
    for token in re.findall(r"[A-Za-z]+", s):
        low = token.lower()
        if low in ZODIAC_NORMALIZE:
            return ZODIAC_NORMALIZE[low]
    if re.fullmatch(r"[A-Za-z]", s):
        return s.upper()
    return ""


def extract_zodiac_from_dict(res: dict) -> str:
    """Check all possible dictionary keys in srilanka-lottery response."""
    if not isinstance(res, dict):
        return ""
    for key in ["zodiac", "zodiac_sign", "lagna", "sign", "letter", "special", "extra"]:
        if key in res and res[key]:
            norm = normalize_zodiac_or_letter(res[key])
            if norm:
                return norm
    # Scan all values in case it's stored under an unexpected key
    for v in res.values():
        if isinstance(v, str):
            norm = normalize_zodiac_or_letter(v)
            if norm in ZODIAC_NORMALIZE.values():
                return norm
    return ""


def extract_zodiac_from_html(html_text: str) -> str:
    """Extract English Zodiac sign name from HTML text, class names, or <img alt/src> tags."""
    soup = BeautifulSoup(html_text, "html.parser")

    # 1. Check visible text tokens
    raw_text = soup.get_text(" ", strip=True)
    for token in re.findall(r"[A-Za-z]+", raw_text):
        low = token.lower()
        if low in ZODIAC_NORMALIZE:
            return ZODIAC_NORMALIZE[low]

    # 2. Check image alt/title/src and element classes (e.g., class="zodiac virgo" or lagna_6.png)
    for tag in soup.find_all(["img", "li", "span", "div"]):
        attrs_text = " ".join([
            str(tag.get("alt") or ""),
            str(tag.get("title") or ""),
            str(tag.get("src") or ""),
            " ".join(tag.get("class") or []),
        ]).lower()

        for z_key, z_eng in ZODIAC_NORMALIZE.items():
            if re.search(rf"\b{z_key}\b", attrs_text) or z_key in attrs_text:
                return z_eng

        m = re.search(r"lagna[_-]?(\d{1,2})", attrs_text)
        if m and m.group(1) in LAGNA_INDEX_MAP:
            return LAGNA_INDEX_MAP[m.group(1)]

    return ""


def clean_number_list(raw_nums: list, is_single_digit_game: bool = False) -> list:
    """Split concatenated numbers like '0235' or '391216' into ['02', '35'] / ['39', '12', '16']."""
    cleaned = []
    for item in raw_nums:
        # First split on spaces or hyphens if multiple numbers are inside one string
        parts = re.split(r"[\s\-]+", str(item).strip())
        for part in parts:
            digits = re.sub(r"\D", "", part)
            if not digits:
                continue
            if is_single_digit_game:
                cleaned.extend(list(digits))
            elif len(digits) > 2 and len(digits) % 2 == 0:
                cleaned.extend([digits[i:i+2] for i in range(0, len(digits), 2)])
            else:
                cleaned.append(digits)
    return cleaned


# ================= NLB HYBRID SCRAPER =================
def scrape_nlb_single_date(lottery_name: str, slug: str, date_str: str, is_single_digit: bool):
    is_zodiac = lottery_name in ZODIAC_GAMES

    # 1. Library attempt
    try:
        res = scrape_nlb_result(slug, date_str)
        if res and res.get("numbers"):
            ltr = extract_zodiac_from_dict(res)
            # If Zodiac lottery returned numbers without Zodiac text, fetch HTML page directly
            if is_zodiac and ltr not in ZODIAC_NORMALIZE.values():
                try:
                    page = scraper.get(f"https://www.nlb.lk/results/{slug}/{date_str}", timeout=12)
                    if page.status_code == 200:
                        z_html = extract_zodiac_from_html(page.text)
                        if z_html:
                            ltr = z_html
                except Exception:
                    pass
            nums = clean_number_list(res["numbers"], is_single_digit_game=is_single_digit)
            if nums:
                return {"date": date_str, "letter": ltr, "numbers": ",".join(nums)}
    except Exception:
        pass

    # 2. Cloudscraper direct fallback
    try:
        url = f"https://www.nlb.lk/results/{slug}/{date_str}"
        resp = scraper.get(url, timeout=15)
        if resp.status_code == 200 and "No Results" not in resp.text:
            soup = BeautifulSoup(resp.text, "html.parser")
            ltr = extract_zodiac_from_html(resp.text)
            balls = [li.get_text(strip=True) for li in soup.select("ol li, ul.balls li, .ball, .number")]
            num_tokens = []
            for b in balls:
                b_clean = b.strip()
                norm = normalize_zodiac_or_letter(b_clean)
                if norm in ZODIAC_NORMALIZE.values():
                    ltr = norm
                elif len(norm) == 1 and not ltr:
                    ltr = norm
                elif re.fullmatch(r"\d{1,2}", b_clean):
                    num_tokens.append(b_clean)
            nums = clean_number_list(num_tokens, is_single_digit_game=is_single_digit)
            if nums:
                return {"date": date_str, "letter": ltr, "numbers": ",".join(nums)}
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

    is_single_digit = slug in {"mahajana-sampatha", "nlb-jaya", "ada-sampatha", "ayubo"}
    new_rows = []

    for d in dates:
        if d in fetched_dates:
            continue
        row = scrape_nlb_single_date(lottery_name, slug, d, is_single_digit)
        if row:
            new_rows.append(row)
        time.sleep(0.2)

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
def fetch_dlb_lagna_zodiac(date_str: str) -> str:
    """Fetch English Zodiac sign name for Lagna Wasana from DLB result endpoints."""
    for url in [f"https://www.dlb.lk/result/2/{date_str}", "https://www.dlb.lk/result/pagination_re"]:
        try:
            if "pagination_re" in url:
                resp = scraper.post(url, data={"lottery_id": "2", "date": date_str, "last_id": 0}, timeout=12)
            else:
                resp = scraper.get(url, timeout=12)
            if resp.status_code == 200 and resp.text.strip():
                z = extract_zodiac_from_html(resp.text)
                if z:
                    return z
        except Exception:
            continue
    return ""


def update_dlb_history(lottery_name: str, dates: list) -> pd.DataFrame:
    slug = lottery_name.strip().lower().replace(" ", "-")
    csv_path = os.path.join(DATA_DIR, f"dlb_{slug}.csv")

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "letter", "numbers"])
        fetched_dates = set()

    is_single_digit = lottery_name in {"Jaya Sampatha", "Supiri Dhana Sampatha"}
    new_rows = []

    for d in dates:
        if d in fetched_dates:
            continue
        try:
            res = scrape_dlb_result(lottery_name, d)
            if res and res.get("numbers"):
                ltr = extract_zodiac_from_dict(res)

                if lottery_name == "Lagna Wasana" and ltr not in ZODIAC_NORMALIZE.values():
                    ltr = fetch_dlb_lagna_zodiac(d)

                nums = clean_number_list(res["numbers"], is_single_digit_game=is_single_digit)
                if nums:
                    new_rows.append({
                        "date": d,
                        "letter": ltr,
                        "numbers": ",".join(nums),
                    })
            time.sleep(0.2)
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


# ================= STATISTICAL ANALYSIS =================
def compute_stats_for_subset(df_sub: pd.DataFrame, df_full: pd.DataFrame) -> dict:
    source_df = df_sub if len(df_sub) >= 3 else df_full
    if source_df.empty:
        return None

    source_df = source_df.sort_values(by="date", ascending=False).reset_index(drop=True)
    sample_nums = [n.strip() for n in str(source_df.iloc[0]["numbers"]).split(",") if n.strip()]
    num_count = len(sample_nums)

    letter_counts = Counter()
    number_counts = Counter()
    last_seen_letter = {}
    last_seen_number = {}

    for idx, row in source_df.iterrows():
        ltr = str(row["letter"]).strip()
        if ltr and ltr.lower() not in {"nan", "none", ""}:
            letter_counts[ltr] += 1
            if ltr not in last_seen_letter:
                last_seen_letter[ltr] = idx

        nums = [n.strip() for n in str(row["numbers"]).split(",") if n.strip()]
        for n in nums:
            number_counts[n] += 1
            if n not in last_seen_number:
                last_seen_number[n] = idx

    hot_letter = letter_counts.most_common(1)[0][0] if letter_counts else "-"
    overdue_letter = max(last_seen_letter.items(), key=lambda x: x[1])[0] if last_seen_letter else "-"

    hot_nums = [n for n, _ in number_counts.most_common(num_count)]
    overdue_nums = [
        n for n, _ in sorted(last_seen_number.items(), key=lambda x: x[1], reverse=True)
        if n not in hot_nums
    ]

    split_idx = max(1, num_count - 1)
    predicted_nums = hot_nums[:split_idx] + overdue_nums[: (num_count - split_idx)]

    return {
        "draws": len(df_sub),
        "hot_letter": hot_letter,
        "overdue_letter": overdue_letter,
        "predicted_numbers": " - ".join(predicted_nums),
    }


def analyze_all_days(datasets: list) -> dict:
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

            stats = compute_stats_for_subset(df_day, df)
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
def safe_text(val) -> str:
    s = str(val).replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')
    return s.encode("latin-1", errors="replace").decode("latin-1")


class LotteryPDF(FPDF):
    def header(self):
        self.set_font("Helvetica", "B", 14)
        self.set_text_color(20, 60, 110)
        self.cell(0, 8, "Sri Lanka Lottery Statistical Predictions (NLB & DLB)", new_x="LMARGIN", new_y="NEXT", align="C")
        self.set_font("Helvetica", "I", 9)
        self.set_text_color(90, 90, 90)
        self.cell(
            0, 5,
            safe_text(f"Generated on {datetime.now().strftime('%A, %B %d, %Y')} | Lookback Window: Past {LOOKBACK_DAYS} Days (~7 Months)"),
            new_x="LMARGIN", new_y="NEXT", align="C"
        )
        self.ln(4)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}} | Statistical trend report only - lottery draws are random.", align="C")


def generate_pdf_report(day_predictions: dict, today_name: str) -> str:
    pdf = LotteryPDF(orientation="P", unit="mm", format="A4")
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
            title_text = safe_text(f"  PRIORITY: TODAY'S PREDICTIONS ({day.upper()})")
        else:
            if pdf.get_y() > 235:
                pdf.add_page()
            pdf.set_fill_color(230, 236, 245)
            pdf.set_text_color(25, 45, 75)
            title_text = safe_text(f"  {day.upper()} DRAWS - UPCOMING SCHEDULE")

        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 8, title_text, new_x="LMARGIN", new_y="NEXT", fill=True)
        pdf.ln(2)

        header_style = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(40, 65, 100))
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(20, 20, 20)

        col_widths = (14, 44, 16, 31, 31, 54)
        with pdf.table(
            col_widths=col_widths,
            headings_style=header_style,
            line_height=6,
            padding=1.5,
            text_align=("CENTER", "LEFT", "CENTER", "CENTER", "CENTER", "CENTER"),
        ) as table:
            hdr = table.row()
            for h in ["Board", "Lottery Name", "Draws", "Hot Letter/Sign", "Due Letter/Sign", "Predicted Numbers"]:
                hdr.cell(safe_text(h))

            for r in rows:
                row = table.row()
                row.cell(safe_text(r["board"]))
                row.cell(safe_text(r["lottery"]))
                row.cell(safe_text(r["draws"]))
                row.cell(safe_text(r["hot_letter"]))
                row.cell(safe_text(r["overdue_letter"]))
                row.cell(safe_text(r["predicted_numbers"]))

        pdf.ln(6)

    if total_sections == 0:
        raise RuntimeError("No lottery draws were fetched for any game. Check network/scraper logs above.")

    filename = f"Sri_Lanka_Lottery_Predictions_{datetime.now().strftime('%Y-%m-%d')}.pdf"
    filepath = os.path.join(PDF_DIR, filename)
    pdf.output(filepath)
    return filepath


def send_email_with_pdf(pdf_path: str, today_name: str):
    if not SENDER_APP_PASSWORD:
        raise ValueError("GMAIL_APP_PASSWORD environment variable is missing.")

    msg = EmailMessage()
    msg["Subject"] = f"Daily Sri Lanka Lottery Predictions ({today_name} Priority) - {datetime.now().strftime('%Y-%m-%d')}"
    msg["From"] = SENDER_EMAIL
    msg["To"] = RECIPIENT_EMAIL

    body = (
        f"Hi Naveen,\n\n"
        f"Attached is your daily Sri Lanka NLB & DLB statistical lottery prediction report for {today_name}, "
        f"{datetime.now().strftime('%B %d, %Y')}.\n\n"
        f"Highlights in today's PDF:\n"
        f"- Priority Section: Today's ({today_name}) NLB & DLB draws with English letters, Zodiac signs, and numbers.\n"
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
    print(f"[{datetime.now()}] Syncing 7-month historical lottery archive (NLB & DLB)...")
    dates = get_date_range(LOOKBACK_DAYS)
    min_date = dates[-1]
    clean_stale_cache(min_date)
    datasets = []

    for game_name, slug in NLB_GAMES.items():
        print(f"Syncing NLB: {game_name}")
        df = update_nlb_history(game_name, slug, dates)
        datasets.append({"board": "NLB", "name": game_name, "df": df})

    for game_name in DLB_GAMES:
        print(f"Syncing DLB: {game_name}")
        df = update_dlb_history(game_name, dates)
        datasets.append({"board": "DLB", "name": game_name, "df": df})

    today_name = datetime.now().strftime("%A")
    day_predictions = analyze_all_days(datasets)
    pdf_path = generate_pdf_report(day_predictions, today_name)
    print(f"PDF generated: {pdf_path}")

    send_email_with_pdf(pdf_path, today_name)


if __name__ == "__main__":
    main()

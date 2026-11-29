import os
import re
import time
import shutil
import smtplib
import requests
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from collections import Counter
from email.message import EmailMessage
from fpdf import FPDF
from fpdf.fonts import FontFace

# ================= CONFIGURATION =================
LOOKBACK_DAYS = 210  # ~7 months of historical data
CACHE_VERSION = "v2_zodiac"
DATA_DIR = "lottery_history"
PDF_DIR = "reports"

RECIPIENT_EMAIL = "naveenchalaka96@gmail.com"
SENDER_EMAIL = os.getenv("GMAIL_SENDER", "naveenchalaka96@gmail.com")
SENDER_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")

DAYS_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

ZODIAC_SIGNS = {
    "aries", "taurus", "gemini", "cancer", "leo", "virgo",
    "libra", "scorpio", "sagittarius", "capricorn", "aquarius", "pisces"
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

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PDF_DIR, exist_ok=True)


def get_date_range(days: int):
    today = datetime.now()
    return [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, days + 1)]


def clean_stale_cache(min_date: str):
    """Delete legacy v1 CSVs once, prune rows older than LOOKBACK_DAYS, and remove old PDFs."""
    version_file = os.path.join(DATA_DIR, ".cache_version")
    current_version = ""
    if os.path.exists(version_file):
        with open(version_file, "r", encoding="utf-8") as f:
            current_version = f.read().strip()

    # 1. Wipe old v1 CSVs completely when upgrading cache version
    if current_version != CACHE_VERSION:
        print(f"Upgrading cache to {CACHE_VERSION}: deleting old CSV files...")
        if os.path.exists(DATA_DIR):
            shutil.rmtree(DATA_DIR)
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(version_file, "w", encoding="utf-8") as f:
            f.write(CACHE_VERSION)
    else:
        # 2. Prune rows older than the 210-day lookback window from existing CSVs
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

    # 3. Clean up previously generated local PDFs so disk/repo stays tidy
    if os.path.exists(PDF_DIR):
        for fname in os.listdir(PDF_DIR):
            if fname.endswith(".pdf"):
                try:
                    os.remove(os.path.join(PDF_DIR, fname))
                except Exception:
                    pass


def extract_zodiac_or_letter(container) -> str:
    """Extract single letter OR Zodiac sign from text, img alt/title, or icon src."""
    if container is None:
        return ""

    raw_text = container.get_text(" ", strip=True)
    for token in re.findall(r"[A-Za-z]+", raw_text):
        if token.lower() in ZODIAC_SIGNS:
            return token.capitalize()

    for img in container.find_all("img"):
        alt = (img.get("alt") or img.get("title") or "").strip()
        for token in re.findall(r"[A-Za-z]+", alt):
            if token.lower() in ZODIAC_SIGNS:
                return token.capitalize()

        src = (img.get("src") or "").lower()
        for z in ZODIAC_SIGNS:
            if z in src:
                return z.capitalize()

        m = re.search(r"lagna[_-]?(\d{1,2})", src)
        if m and m.group(1) in LAGNA_INDEX_MAP:
            return LAGNA_INDEX_MAP[m.group(1)]

    single_letters = re.findall(r"\b([A-Z])\b", raw_text)
    if single_letters:
        return single_letters[0]

    return ""


def clean_number_list(raw_nums: list, is_single_digit_game: bool = False) -> list:
    """Split accidentally concatenated numbers like '391216' into ['39', '12', '16']."""
    cleaned = []
    for item in raw_nums:
        digits = re.sub(r"\D", "", str(item))
        if not digits:
            continue
        if is_single_digit_game:
            cleaned.extend(list(digits))
        elif len(digits) > 2 and len(digits) % 2 == 0:
            cleaned.extend([digits[i:i+2] for i in range(0, len(digits), 2)])
        else:
            cleaned.append(digits)
    return cleaned


# ================= NLB DIRECT SCRAPER =================
def scrape_nlb_game_history(lottery_name: str, slug: str, min_date: str) -> pd.DataFrame:
    """Fetch NLB historical draws directly from nlb.lk/results/<slug>."""
    csv_path = os.path.join(DATA_DIR, f"nlb_{slug}.csv")
    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        if not df_existing.empty:
            fetched_dates = set(df_existing["date"].astype(str))
        else:
            df_existing = pd.DataFrame(columns=["date", "draw_number", "letter", "numbers"])
            fetched_dates = set()
    else:
        df_existing = pd.DataFrame(columns=["date", "draw_number", "letter", "numbers"])
        fetched_dates = set()

    single_digit_games = {"mahajana-sampatha", "nlb-jaya", "ada-sampatha", "ayubo"}
    is_single_digit = slug in single_digit_games

    new_rows = []
    url = f"https://www.nlb.lk/results/{slug}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for row in soup.select("table tr, .result-row, .lottery-result"):
                text = row.get_text(" ", strip=True)
                date_match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
                if not date_match:
                    alt_date = re.search(r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", text)
                    if alt_date:
                        try:
                            d_str = datetime.strptime(alt_date.group(1), "%d %b %Y").strftime("%Y-%m-%d")
                        except ValueError:
                            try:
                                d_str = datetime.strptime(alt_date.group(1), "%d %B %Y").strftime("%Y-%m-%d")
                            except ValueError:
                                continue
                    else:
                        continue
                else:
                    d_str = date_match.group(1)

                if d_str < min_date or d_str in fetched_dates:
                    continue

                balls = [li.get_text(strip=True) for li in row.select("ol li, ul.balls li, .ball, .number")]
                if not balls:
                    after_date = text.split(date_match.group(0))[-1] if date_match else text
                    balls = re.findall(r"\b\d{1,2}\b", after_date)

                letter_or_zodiac = extract_zodiac_or_letter(row)
                num_tokens = []
                for b in balls:
                    b_clean = b.strip()
                    if b_clean.lower() in ZODIAC_SIGNS:
                        letter_or_zodiac = b_clean.capitalize()
                    elif re.fullmatch(r"[A-Za-z]", b_clean):
                        letter_or_zodiac = b_clean.upper()
                    elif re.fullmatch(r"\d+", b_clean):
                        num_tokens.append(b_clean)

                cleaned_nums = clean_number_list(num_tokens, is_single_digit_game=is_single_digit)
                if cleaned_nums:
                    new_rows.append({
                        "date": d_str,
                        "draw_number": "",
                        "letter": letter_or_zodiac,
                        "numbers": ",".join(cleaned_nums),
                    })
    except Exception as e:
        print(f"Warning scraping NLB {lottery_name}: {e}")

    if new_rows:
        df_new = pd.DataFrame(new_rows)
        df_combined = pd.concat([df_existing, df_new], ignore_index=True)
        df_combined.drop_duplicates(subset=["date"], keep="last", inplace=True)
        df_combined.sort_values(by="date", ascending=False, inplace=True)
        df_combined.to_csv(csv_path, index=False)
        return df_combined

    return df_existing


# ================= DLB DIRECT SCRAPER =================
def scrape_dlb_game_history(lottery_name: str, lottery_id: str, dates: list) -> pd.DataFrame:
    """Fetch DLB historical draws directly from dlb.lk with Zodiac sign support."""
    slug = lottery_name.strip().lower().replace(" ", "-")
    csv_path = os.path.join(DATA_DIR, f"dlb_{slug}.csv")

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "draw_info", "letter", "numbers"])
        fetched_dates = set()

    single_digit_games = {"Jaya Sampatha", "Supiri Dhana Sampatha"}
    is_single_digit = lottery_name in single_digit_games

    new_rows = []
    session = requests.Session()
    session.headers.update(HEADERS)

    for d in dates:
        if d in fetched_dates:
            continue
        try:
            resp = session.post(
                "https://www.dlb.lk/result/pagination_re",
                data={"lottery_id": lottery_id, "date": d, "last_id": 0},
                timeout=15,
            )
            if resp.status_code != 200 or not resp.text.strip():
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            zodiac_or_ltr = extract_zodiac_or_letter(soup)

            raw_balls = [
                el.get_text(strip=True)
                for el in soup.select(".number_circle, .ball, .result_number, h3, li")
            ]
            num_tokens = []
            for b in raw_balls:
                b_clean = b.strip()
                if b_clean.lower() in ZODIAC_SIGNS:
                    zodiac_or_ltr = b_clean.capitalize()
                elif re.fullmatch(r"[A-Za-z]", b_clean) and not zodiac_or_ltr:
                    zodiac_or_ltr = b_clean.upper()
                elif re.fullmatch(r"\d{1,2}", b_clean):
                    num_tokens.append(b_clean)

            cleaned_nums = clean_number_list(num_tokens, is_single_digit_game=is_single_digit)
            if cleaned_nums:
                new_rows.append({
                    "date": d,
                    "draw_info": "",
                    "letter": zodiac_or_ltr,
                    "numbers": ",".join(cleaned_nums),
                })
            time.sleep(0.25)
        except Exception:
            continue

    if new_rows:
        df_new = pd.DataFrame(new_rows)
        df_combined = pd.concat([df_existing, df_new], ignore_index=True)
        df_combined.drop_duplicates(subset=["date"], keep="last", inplace=True)
        df_combined.sort_values(by="date", ascending=False, inplace=True)
        df_combined.to_csv(csv_path, index=False)
        return df_combined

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

    for idx, day in enumerate(ordered_days):
        rows = day_predictions.get(day, [])
        if not rows:
            continue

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
        f"- Priority Section: Today's ({today_name}) NLB & DLB draws with letters, Zodiac signs, and numbers.\n"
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
        df = scrape_nlb_game_history(game_name, slug, min_date)
        datasets.append({"board": "NLB", "name": game_name, "df": df})

    for game_name, lottery_id in DLB_GAMES.items():
        print(f"Syncing DLB: {game_name}")
        df = scrape_dlb_game_history(game_name, lottery_id, dates)
        datasets.append({"board": "DLB", "name": game_name, "df": df})

    today_name = datetime.now().strftime("%A")
    day_predictions = analyze_all_days(datasets)
    pdf_path = generate_pdf_report(day_predictions, today_name)
    print(f"PDF generated: {pdf_path}")

    send_email_with_pdf(pdf_path, today_name)


if __name__ == "__main__":
    main()

import os
import time
import smtplib
import pandas as pd
from datetime import datetime, timedelta
from collections import Counter
from email.message import EmailMessage
from fpdf import FPDF
from fpdf.fonts import FontFace
from srilanka_lottery import (
    scrape_nlb_active_lottery_names,
    scrape_nlb_result,
    scrape_dlb_lottery_names,
    scrape_dlb_result,
)

# ================= CONFIGURATION =================
LOOKBACK_DAYS = 210  # ~7 months of historical data (180–240 days)
DATA_DIR = "lottery_history"
PDF_DIR = "reports"

RECIPIENT_EMAIL = "naveenchalaka96@gmail.com"
SENDER_EMAIL = os.getenv("GMAIL_SENDER", "naveenchalaka96@gmail.com")
SENDER_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")  # 16-char Google App Password

DAYS_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PDF_DIR, exist_ok=True)


def get_date_range(days: int):
    today = datetime.now()
    return [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, days + 1)]


def normalize_slug(name: str) -> str:
    return name.strip().lower().replace(" ", "-")


def update_nlb_history(lottery_name: str, dates: list) -> pd.DataFrame:
    slug = normalize_slug(lottery_name)
    csv_path = os.path.join(DATA_DIR, f"nlb_{slug}.csv")

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "draw_number", "letter", "numbers"])
        fetched_dates = set()

    new_rows = []
    for d in dates:
        if d in fetched_dates:
            continue
        try:
            res = scrape_nlb_result(slug, d)
            if res and "numbers" in res and res["numbers"]:
                new_rows.append({
                    "date": res.get("date", d),
                    "draw_number": res.get("draw_number", ""),
                    "letter": str(res.get("letter", "")).strip(),
                    "numbers": ",".join(map(str, res["numbers"])),
                })
            time.sleep(0.3)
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


def update_dlb_history(lottery_name: str, dates: list) -> pd.DataFrame:
    slug = normalize_slug(lottery_name)
    csv_path = os.path.join(DATA_DIR, f"dlb_{slug}.csv")

    if os.path.exists(csv_path):
        df_existing = pd.read_csv(csv_path)
        fetched_dates = set(df_existing["date"].astype(str))
    else:
        df_existing = pd.DataFrame(columns=["date", "draw_info", "letter", "numbers"])
        fetched_dates = set()

    new_rows = []
    for d in dates:
        if d in fetched_dates:
            continue
        try:
            res = scrape_dlb_result(lottery_name, d)
            if res and "numbers" in res and res["numbers"]:
                new_rows.append({
                    "date": d,
                    "draw_info": res.get("draw_info", ""),
                    "letter": str(res.get("letter", "")).strip(),
                    "numbers": ",".join(map(str, res["numbers"])),
                })
            time.sleep(0.3)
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


def compute_stats_for_subset(df_sub: pd.DataFrame, df_full: pd.DataFrame) -> dict:
    """Compute hot/overdue predictions for a specific weekday, falling back to full history if sparse."""
    source_df = df_sub if len(df_sub) >= 4 else df_full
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
        if ltr and ltr.lower() != "nan":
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
    """Organize predictions by weekday across all NLB & DLB games."""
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
            # Only include lotteries that actually draw on this weekday (or daily games)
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


class LotteryPDF(FPDF):
    def header(self):
        self.set_font("Helvetica", "B", 14)
        self.set_text_color(20, 60, 110)
        self.cell(0, 8, "Sri Lanka Lottery Statistical Predictions (NLB & DLB)", new_x="LMARGIN", new_y="NEXT", align="C")
        self.set_font("Helvetica", "I", 9)
        self.set_text_color(90, 90, 90)
        self.cell(
            0, 5,
            f"Generated on {datetime.now().strftime('%A, %B %d, %Y')} | Lookback Window: Past {LOOKBACK_DAYS} Days (~7 Months)",
            new_x="LMARGIN", new_y="NEXT", align="C"
        )
        self.ln(4)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}} | Statistical trend report only - lottery draws are random.", align="C")


def safe_text(val) -> str:
    """Replace non-Latin-1 punctuation with ASCII equivalents so Helvetica never crashes."""
    s = str(val).replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')
    return s.encode("latin-1", errors="replace").decode("latin-1")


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
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(20, 20, 20)

        col_widths = (16, 48, 22, 26, 28, 50)
        with pdf.table(
            col_widths=col_widths,
            headings_style=header_style,
            line_height=6,
            padding=1.5,
            text_align=("CENTER", "LEFT", "CENTER", "CENTER", "CENTER", "CENTER"),
        ) as table:
            hdr = table.row()
            for h in ["Board", "Lottery Name", "Draws", "Hot Letter", "Due Letter", "Predicted Numbers"]:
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
        f"- Page 1 Priority Section: Today's ({today_name}) active draws analyzed over the past {LOOKBACK_DAYS} days.\n"
        f"- Subsequent Sections: Predictions for all other days of the week.\n\n"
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
    print(f"[{datetime.now()}] Syncing 7-month historical lottery archive...")
    dates = get_date_range(LOOKBACK_DAYS)
    datasets = []

    nlb_info, _ = scrape_nlb_active_lottery_names()
    for game in nlb_info.get("NLB_Active", []):
        print(f"Syncing NLB: {game}")
        df = update_nlb_history(game, dates)
        datasets.append({"board": "NLB", "name": game, "df": df})

    dlb_info = scrape_dlb_lottery_names()
    for game in dlb_info.get("DLB", []):
        print(f"Syncing DLB: {game}")
        df = update_dlb_history(game, dates)
        datasets.append({"board": "DLB", "name": game, "df": df})

    today_name = datetime.now().strftime("%A")
    day_predictions = analyze_all_days(datasets)
    pdf_path = generate_pdf_report(day_predictions, today_name)
    print(f"PDF generated: {pdf_path}")

    send_email_with_pdf(pdf_path, today_name)


if __name__ == "__main__":
    main()

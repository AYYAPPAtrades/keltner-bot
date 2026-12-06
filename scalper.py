import os
import sys
import json
import time
import smtplib
import calendar
import requests
import numpy as np
import pandas as pd
import yfinance as yf
from datetime import datetime, date, timedelta, time as dtime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
import pytz

# ReportLab for PDF generation
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors

# ================= 1. CREDENTIALS & CONSTANTS =================
BOT_TOKEN = "8804327561:AAGbzOL9nF6X2gkLAX5fdHVXyDLFGJAVHaU"

# Admin Chat IDs (Primary Admin + Secondary) & Channel ID
ADMIN_CHAT_IDS = ["8996427731", "6789591588"]
CHANNEL_CHAT_ID = "-1004416495917"

ADMIN_EMAIL = "shinos99@gmail.com"
GMAIL_APP_PASS = "wgms etgl eklv cdja"

STATE_FILE = "sas_bot_state.json"
HISTORY_FILE = "sas_expiry_cycle_trades.json"
IST = pytz.timezone("Asia/Kolkata")

# NSE Holidays with Reason
NSE_HOLIDAYS_2026 = {
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Ram Navami",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day / Labour Day",
    "2026-08-15": "Independence Day",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Balipratipada",
    "2026-12-25": "Christmas"
}

# ================= 2. MONTHLY EXPIRY CALCULATOR =================
def get_monthly_expiry_date(year, month):
    last_day = calendar.monthrange(year, month)[1]
    d = date(year, month, last_day)

    target_weekday = 3  # Thursday
    while d.weekday() != target_weekday:
        d -= timedelta(days=1)

    while d.strftime("%Y-%m-%d") in NSE_HOLIDAYS_2026 or d.weekday() >= 5:
        d -= timedelta(days=1)

    return d

def is_today_monthly_expiry():
    today = datetime.now(IST).date()
    expiry_date = get_monthly_expiry_date(today.year, today.month)
    return today == expiry_date

# ================= 3. DATA FETCH (YAHOO FINANCE - 2 MIN SCALPING) =================
def get_nifty_candle_data():
    try:
        ticker = yf.Ticker("^NSEI")
        df = ticker.history(period="5d", interval="2m")
        if df is not None and not df.empty:
            df = df.reset_index()
            time_col = "Datetime" if "Datetime" in df.columns else "Date"
            df = df.rename(columns={
                time_col: "Timestamp",
                "Open": "Open",
                "High": "High",
                "Low": "Low",
                "Close": "Close",
                "Volume": "Volume"
            })
            df["Timestamp"] = pd.to_datetime(df["Timestamp"])
            if df["Timestamp"].dt.tz is not None:
                df["Timestamp"] = df["Timestamp"].dt.tz_convert(IST)
            else:
                df["Timestamp"] = df["Timestamp"].dt.tz_localize("UTC").dt.tz_convert(IST)

            df.set_index("Timestamp", inplace=True)
            df.index = df.index.tz_localize(None)
            return df[['Open', 'High', 'Low', 'Close', 'Volume']]
        return None
    except Exception as e:
        print(f"Data Fetch Exception: {e}")
        return None

# ================= 4. TELEGRAM UTILS =================
def send_telegram(text: str, target="admin"):
    header = "⚡ *SAS LEVEL TRACKER* ⚡\n"
    full_text = f"{header}\n{text}"
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    for admin_id in ADMIN_CHAT_IDS:
        try:
            res = requests.post(
                url,
                json={"chat_id": admin_id, "text": full_text, "parse_mode": "Markdown"},
                timeout=12
            )
            data = res.json()
            if not data.get("ok"):
                print(f"Telegram Admin Error [{admin_id}]: {data.get('description')}")
            else:
                print(f"Telegram alert sent to Admin [{admin_id}]")
        except Exception as e:
            print(f"Telegram Admin Connection Error [{admin_id}]: {e}")

    if target == "all" and CHANNEL_CHAT_ID and not CHANNEL_CHAT_ID.startswith("-100XX"):
        try:
            res = requests.post(
                url,
                json={"chat_id": CHANNEL_CHAT_ID, "text": full_text, "parse_mode": "Markdown"},
                timeout=12
            )
            data = res.json()
            if not data.get("ok"):
                print(f"Telegram Channel Error: {data.get('description')}")
            else:
                print(f"Telegram alert sent to Channel [{CHANNEL_CHAT_ID}]")
        except Exception as e:
            print(f"Telegram Channel Connection Error: {e}")

def send_telegram_file(file_path, caption):
    caption_text = f"⚡ *SAS LEVEL TRACKER* ⚡\n\n📊 {caption}"
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    recipients = ADMIN_CHAT_IDS + ([CHANNEL_CHAT_ID] if CHANNEL_CHAT_ID and not CHANNEL_CHAT_ID.startswith("-100XX") else [])

    for cid in recipients:
        try:
            with open(file_path, 'rb') as f:
                res = requests.post(
                    url,
                    data={"chat_id": cid, "caption": caption_text, "parse_mode": "Markdown"},
                    files={'document': f},
                    timeout=25
                )
                data = res.json()
                if not data.get("ok"):
                    print(f"Telegram File Send Error [{cid}]: {data.get('description')}")
                else:
                    print(f"Telegram PDF sent successfully to [{cid}]")
        except Exception as e:
            print(f"Telegram File Send Exception for {cid}: {e}")

# ================= 5. STATE & CRASH BACKUP =================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "last_run_date": "",
        "active_trade": None,
        "support_sent_today": False,
        "daily_report_sent_today": False,
        "monthly_report_sent_today": False,
        "startup_alert_sent": False,
        "last_hourly_alert_hour": None,
        "last_exit_timestamp": None,
        "last_exit_reason": None
    }

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=4)

def log_trade(trade_record):
    trades = []
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r") as f:
                trades = json.load(f)
        except Exception:
            trades = []
    trades.append(trade_record)
    with open(HISTORY_FILE, "w") as f:
        json.dump(trades, f, indent=4)

def clear_expiry_cycle_trades():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "w") as f:
            json.dump([], f)

# ================= 6. PDF & EMAIL REPORT =================
def generate_pdf_report(filename, title, subtitle, trades):
    doc = SimpleDocTemplate(filename, pagesize=letter, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
    styles = getSampleStyleSheet()
    elements = []

    title_style = ParagraphStyle("TitleStyle", parent=styles["Heading1"], fontSize=16, textColor=colors.HexColor("#1A365D"), spaceAfter=10)
    elements.append(Paragraph(title, title_style))
    elements.append(Paragraph(subtitle, styles["Normal"]))
    elements.append(Spacer(1, 15))

    table_data = [["Date", "Time", "Signal", "Entry Price", "Exit Price", "P&L Points"]]
    total_points = 0.0

    if not trades:
        table_data.append(["-", "-", "No Trades", "-", "-", "-"])
    else:
        for t in trades:
            pts = round(t["pnl_points"], 2)
            total_points += pts
            table_data.append([
                t.get("date", "-"),
                t["exit_time"],
                t["action"],
                f"{t['entry']}",
                f"{t['exit']}",
                f"{'+' if pts > 0 else ''}{pts}"
            ])

    t = Table(table_data, colWidths=[85, 70, 75, 95, 95, 95])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2B6CB0")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 1, colors.HexColor("#CBD5E0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7FAFC")]),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 20))

    summary_text = f"<b>Net Cumulative P&L:</b> {'+' if total_points > 0 else ''}{round(total_points, 2)} Points"
    elements.append(Paragraph(summary_text, styles["Heading2"]))
    doc.build(elements)
    return filename

def send_email_with_attachment(pdf_path, subject, body_text):
    try:
        msg = MIMEMultipart()
        msg["From"] = ADMIN_EMAIL
        msg["To"] = ADMIN_EMAIL
        msg["Subject"] = subject
        msg.attach(MIMEText(body_text, "plain"))

        with open(pdf_path, "rb") as attachment:
            p = MIMEBase("application", "octet-stream")
            p.set_payload(attachment.read())
            encoders.encode_base64(p)
            p.add_header("Content-Disposition", f"attachment; filename= {os.path.basename(pdf_path)}")
            msg.attach(p)

        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(ADMIN_EMAIL, GMAIL_APP_PASS.replace(" ", ""))
        server.sendmail(ADMIN_EMAIL, ADMIN_EMAIL, msg.as_string())
        server.quit()
        print(f"Email sent successfully: {subject}")
    except Exception as e:
        print(f"Failed to send email: {e}")

# ================= 7. STRATEGY INDICATORS (Supertrend + EMA + RSI + ATR) =================
def calculate_indicators(df):
    df["EMA9"] = df["Close"].ewm(span=9, adjust=False).mean()
    df["EMA21"] = df["Close"].ewm(span=21, adjust=False).mean()

    delta = df["Close"].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df["RSI"] = 100 - (100 / (1 + rs))

    high_low = df["High"] - df["Low"]
    high_close = np.abs(df["High"] - df["Close"].shift())
    low_close = np.abs(df["Low"] - df["Close"].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["ATR"] = tr.rolling(10).mean()
    df["ATR_AVG"] = df["ATR"].rolling(20).mean()

    hl2 = (df["High"] + df["Low"]) / 2
    atr = df["ATR"]
    upper_basic = hl2 + (3 * atr)
    lower_basic = hl2 - (3 * atr)

    upper_band = [0.0] * len(df)
    lower_band = [0.0] * len(df)
    supertrend = [True] * len(df)

    for i in range(10, len(df)):
        if upper_basic.iloc[i] < upper_band[i-1] or df["Close"].iloc[i-1] > upper_band[i-1]:
            upper_band[i] = upper_basic.iloc[i]
        else:
            upper_band[i] = upper_band[i-1]

        if lower_basic.iloc[i] > lower_band[i-1] or df["Close"].iloc[i-1] < lower_band[i-1]:
            lower_band[i] = lower_basic.iloc[i]
        else:
            lower_band[i] = lower_band[i-1]

        if i == 10:
            supertrend[i] = True if df["Close"].iloc[i] > upper_basic.iloc[i] else False
        else:
            if supertrend[i-1]:
                supertrend[i] = False if df["Close"].iloc[i] < lower_band[i] else True
            else:
                supertrend[i] = True if df["Close"].iloc[i] > upper_basic.iloc[i] else False

    df["Supertrend"] = supertrend
    return df

# ================= 8. INTRADAY SCALPING SCANNER =================
def process_market_cycle(state):
    now_ist = datetime.now(IST)
    curr_time = now_ist.time()
    today_str = now_ist.strftime("%Y-%m-%d")

    # Reset daily flags automatically on a new trading date
    if state.get("last_run_date") != today_str:
        state["last_run_date"] = today_str
        state["support_sent_today"] = False
        state["daily_report_sent_today"] = False
        state["monthly_report_sent_today"] = False
        state["startup_alert_sent"] = False
        state["last_hourly_alert_hour"] = None
        save_state(state)

    # 09:15 AM Startup Alert
    if dtime(9, 15) <= curr_time < dtime(9, 20):
        if not state.get("startup_alert_sent"):
            send_telegram("🚀 *MARKET SESSION START (09:15 AM):*\nBot Initialized. 2-Min Scalping Active (09:15 AM - 02:55 PM).", target="admin")
            state["startup_alert_sent"] = True
            save_state(state)

    df = get_nifty_candle_data()
    if df is None or len(df) < 35:
        return

    df = calculate_indicators(df)

    if 10 <= now_ist.hour <= 14:
        if state.get("last_hourly_alert_hour") != now_ist.hour:
            c_spot = round(float(df.iloc[-1]["Close"]), 2)
            active = state.get("active_trade")
            if active:
                trade_info = f"`{active['action']}` (Entry: {active['entry']} | {'T1 Secured 🎯' if active['t1_hit'] else 'Active SL: ' + str(active['spot_sl'])})"
            else:
                trade_info = "None (Scanning 2-Min Setup)"

            trades_cnt = 0
            if os.path.exists(HISTORY_FILE):
                try:
                    with open(HISTORY_FILE, "r") as f:
                        h_trades = json.load(f)
                        trades_cnt = len([t for t in h_trades if t.get("date") == today_str])
                except Exception:
                    pass

            hourly_msg = (
                f"⏱ *HOURLY SCALPING UPDATE ({now_ist.strftime('%I:00 %p')})*\n\n"
                f"🟢 *Bot Health:* Active\n"
                f"📈 *Nifty Spot:* {c_spot}\n"
                f"🔄 *Active Trade:* {trade_info}\n"
                f"📑 *Today's Scalps Closed:* {trades_cnt}"
            )
            send_telegram(hourly_msg, target="admin")
            state["last_hourly_alert_hour"] = now_ist.hour
            save_state(state)

    # Position Monitoring: 9:15 AM to 3:00 PM
    if dtime(9, 15) <= curr_time <= dtime(15, 0):
        candle = df.iloc[-1]
        c_close = float(candle["Close"])
        c_high = float(candle["High"])
        c_low = float(candle["Low"])
        c_atr = float(candle["ATR"]) if not np.isnan(candle["ATR"]) else 15.0
        c_atr_avg = float(candle["ATR_AVG"]) if not np.isnan(candle["ATR_AVG"]) else c_atr
        c_ema9 = float(candle["EMA9"])
        c_ema21 = float(candle["EMA21"])
        c_rsi = float(candle["RSI"]) if not np.isnan(candle["RSI"]) else 50.0
        c_st = bool(candle["Supertrend"])

        active = state.get("active_trade")

        if active is not None:
            if not active["t1_hit"]:
                if (active["action"] == "BUY" and c_high >= active["spot_t1"]) or (active["action"] == "SELL" and c_low <= active["spot_t1"]):
                    active["t1_hit"] = True
                    active["sl_active"] = False
                    msg = (
                        f"🎯 *TARGET 1 (T1) ACHIEVED!*\n"
                        f"• Spot T1 Hit ({active['spot_t1']})\n"
                        f"• Trade Secured: *Stop Loss Removed*."
                    )
                    send_telegram(msg, target="all")
                    save_state(state)

            if active["t1_hit"] and not active["t2_hit"]:
                if (active["action"] == "BUY" and c_high >= active["spot_t2"]) or (active["action"] == "SELL" and c_low <= active["spot_t2"]):
                    active["t2_hit"] = True
                    send_telegram(f"🚀 *TARGET 2 (T2) ACHIEVED!*\n• Spot T2 Hit ({active['spot_t2']})", target="all")
                    save_state(state)

            if active["t2_hit"] and not active["t3_hit"]:
                if (active["action"] == "BUY" and c_high >= active["spot_t3"]) or (active["action"] == "SELL" and c_low <= active["spot_t3"]):
                    active["t3_hit"] = True
                    exit_price = active["spot_t3"]
                    pnl = (exit_price - active["entry"]) if active["action"] == "BUY" else (active["entry"] - exit_price)
                    send_telegram(f"🏆 *FINAL TARGET 3 (T3) HIT!*\n• Spot T3 Hit ({active['spot_t3']})", target="all")

                    state["last_exit_timestamp"] = now_ist.strftime("%Y-%m-%d %H:%M:%S")
                    state["last_exit_reason"] = "T3"

                    log_trade({
                        "date": today_str, "action": active["action"],
                        "entry": active["entry"], "exit": exit_price,
                        "pnl_points": pnl, "reason": "ATR Target 3 Achieved",
                        "exit_time": now_ist.strftime("%H:%M")
                    })
                    state["active_trade"] = None
                    save_state(state)
                    return

            if active["sl_active"]:
                sl_hit = (active["action"] == "BUY" and c_low <= active["spot_sl"]) or (active["action"] == "SELL" and c_high >= active["spot_sl"])
                if sl_hit:
                    exit_price = active["spot_sl"]
                    pnl = (exit_price - active["entry"]) if active["action"] == "BUY" else (active["entry"] - exit_price)
                    send_telegram(f"🛑 *STOP LOSS HIT!*\n• Spot SL Hit ({active['spot_sl']})", target="all")

                    state["last_exit_timestamp"] = now_ist.strftime("%Y-%m-%d %H:%M:%S")
                    state["last_exit_reason"] = "SL"

                    log_trade({
                        "date": today_str, "action": active["action"],
                        "entry": active["entry"], "exit": exit_price,
                        "pnl_points": pnl, "reason": "ATR Stop Loss Hit",
                        "exit_time": now_ist.strftime("%H:%M")
                    })
                    state["active_trade"] = None
                    save_state(state)
                    return

            # Trend reversal exit if T1 or T2 already achieved
            if active.get("t1_hit") or active.get("t2_hit"):
                reversal_sell = (active["action"] == "BUY") and (not c_st) and (c_close < c_ema9) and (c_close < c_ema21) and (c_rsi < 48)
                reversal_buy = (active["action"] == "SELL") and c_st and (c_close > c_ema9) and (c_close > c_ema21) and (c_rsi > 52)

                if reversal_sell or reversal_buy:
                    if active.get("t2_hit"):
                        exit_price = active["spot_t2"]
                        reason_str = "Trend Reversal (T2 Secured)"
                    else:
                        exit_price = active["spot_t1"]
                        reason_str = "Trend Reversal (T1 Secured)"

                    pnl = (exit_price - active["entry"]) if active["action"] == "BUY" else (active["entry"] - exit_price)
                    send_telegram(
                        f"🔄 *TREND REVERSAL EXIT!*\n• Closed {active['action']} at {exit_price} ({reason_str})\n• PnL: {'+' if pnl > 0 else ''}{round(pnl, 2)} pts",
                        target="all"
                    )

                    log_trade({
                        "date": today_str, "action": active["action"],
                        "entry": active["entry"], "exit": exit_price,
                        "pnl_points": pnl, "reason": reason_str,
                        "exit_time": now_ist.strftime("%H:%M")
                    })

                    state["active_trade"] = None
                    state["last_exit_timestamp"] = None
                    state["last_exit_reason"] = None
                    if curr_time <= dtime(14, 55):
                        next_action = "SELL" if reversal_sell else "BUY"
                        trigger_entry(next_action, c_close, c_atr, c_atr_avg, c_ema9, c_ema21, now_ist, state)
                    else:
                        save_state(state)
                    return

        # Cooldown check (1 minute cooldown: 60 seconds after SL or T3)
        in_cooldown = False
        if state.get("last_exit_timestamp") and state.get("last_exit_reason") in ["SL", "T3"]:
            try:
                last_exit_dt = datetime.strptime(state["last_exit_timestamp"], "%Y-%m-%d %H:%M:%S")
                last_exit_dt = IST.localize(last_exit_dt)
                if (now_ist - last_exit_dt).total_seconds() < 60:
                    in_cooldown = True
            except Exception:
                pass

        # New Signal Window: 9:15 AM to 2:55 PM
        if dtime(9, 15) <= curr_time <= dtime(14, 55) and active is None and not in_cooldown:
            buy_trigger = c_st and (c_close > c_ema9) and (c_close > c_ema21) and (c_rsi > 52)
            sell_trigger = (not c_st) and (c_close < c_ema9) and (c_close < c_ema21) and (c_rsi < 48)

            new_signal = "BUY" if buy_trigger else ("SELL" if sell_trigger else None)

            if new_signal:
                trigger_entry(new_signal, c_close, c_atr, c_atr_avg, c_ema9, c_ema21, now_ist, state)

    # 3:00 PM Auto Square Off Open Positions
    if dtime(15, 0) <= curr_time < dtime(15, 5):
        if state.get("active_trade") is not None:
            active = state["active_trade"]
            if active.get("t2_hit"):
                exit_price = active["spot_t2"]
                reason_str = "Intraday Close (T2 Reached)"
            elif active.get("t1_hit"):
                exit_price = active["spot_t1"]
                reason_str = "Intraday Close (T1 Reached)"
            else:
                exit_price = round(float(df.iloc[-1]["Close"]), 2)
                reason_str = "Intraday Close (3:00 PM)"

            pnl = (exit_price - active["entry"]) if active["action"] == "BUY" else (active["entry"] - exit_price)

            sq_msg = (
                f"⏰ *INTRADAY AUTO-SQUARE OFF (3:00 PM)*\n\n"
                f"• *Position:* {active['action']} NIFTY SPOT\n"
                f"• *Entry Price:* {active['entry']}\n"
                f"• *Exit Price:* {exit_price}\n"
                f"• *PnL:* {'+' if pnl > 0 else ''}{round(pnl, 2)} pts"
            )
            send_telegram(sq_msg, target="all")

            log_trade({
                "date": today_str, "action": active["action"],
                "entry": active["entry"], "exit": exit_price,
                "pnl_points": pnl, "reason": reason_str,
                "exit_time": now_ist.strftime("%H:%M")
            })
            state["active_trade"] = None
            save_state(state)

    # 3:05 PM Daily P&L PDF Report & Email (Runs reliably between 3:05 PM and 3:07 PM)
    if curr_time >= dtime(15, 5) and not state.get("daily_report_sent_today"):
        all_trades = []
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r") as f:
                    all_trades = json.load(f)
            except Exception:
                pass
        today_trades = [t for t in all_trades if t.get("date") == today_str]

        pdf_filename = f"SAS_Daily_Report_{today_str}.pdf"
        generate_pdf_report(
            pdf_filename,
            "SAS LEVEL TRACKER - DAILY NIFTY SPOT REPORT",
            f"<b>Date:</b> {today_str} | <b>Calculation:</b> Target/Exit Based P&L",
            today_trades
        )
        send_email_with_attachment(
            pdf_filename,
            f"SAS LEVEL TRACKER: Daily P&L Report ({today_str})",
            f"Hello Admin,\n\nPlease find attached the Daily Nifty Spot P&L Report for {today_str}."
        )
        net_pts = sum(t["pnl_points"] for t in today_trades)

        send_telegram_file(
            pdf_filename,
            f"Daily Trading Performance Report ({today_str})\n• Total Trades: {len(today_trades)}\n• Net P&L: {'+' if net_pts > 0 else ''}{round(net_pts, 2)} Pts"
        )

        # Monthly Expiry Detailed Report on Expiry Day
        if is_today_monthly_expiry() and not state.get("monthly_report_sent_today"):
            month_str = now_ist.strftime("%B_%Y")
            monthly_pdf = f"SAS_Monthly_Expiry_Report_{month_str}.pdf"
            generate_pdf_report(
                monthly_pdf,
                "SAS LEVEL TRACKER - MONTHLY EXPIRY DETAILED REPORT",
                f"<b>Expiry Date:</b> {today_str} | <b>Cycle:</b> Expiry to Expiry Detailed P&L",
                all_trades
            )
            send_email_with_attachment(
                monthly_pdf,
                f"SAS LEVEL TRACKER: Monthly Expiry-to-Expiry Report ({month_str})",
                f"Hello Admin,\n\nToday is Monthly Expiry Day. Attached is the complete Expiry-to-Expiry performance log."
            )
            send_telegram_file(monthly_pdf, f"Monthly Expiry Detailed P&L Report ({month_str})")
            clear_expiry_cycle_trades()
            state["monthly_report_sent_today"] = True

        state["daily_report_sent_today"] = True
        save_state(state)

def trigger_entry(action, price, atr, atr_avg, ema9, ema21, now_ist, state):
    sl_dist = max(round(1.5 * atr, 1), 25.0)
    ema_spread_pct = abs(ema9 - ema21) / max(price, 1.0) * 100

    if atr_avg > 0 and atr > (atr_avg * 1.15) and ema_spread_pct >= 0.08:
        condition_label = "High Volatility / Strong Trend"
        t1_dist = max(round(sl_dist * 1.2, 1), 30.0)
        t2_dist = round(sl_dist * 2.4, 1)
        t3_dist = round(sl_dist * 3.6, 1)
    elif atr_avg > 0 and atr < (atr_avg * 0.85):
        condition_label = "Low Volatility / Quiet Market"
        t1_dist = max(round(sl_dist * 0.9, 1), 30.0)
        t2_dist = round(sl_dist * 1.8, 1)
        t3_dist = round(sl_dist * 2.7, 1)
    else:
        condition_label = "Normal Market"
        t1_dist = max(round(sl_dist * 1.0, 1), 30.0)
        t2_dist = round(sl_dist * 2.0, 1)
        t3_dist = round(sl_dist * 3.0, 1)

    entry = round(price, 2)

    if action == "BUY":
        spot_sl = round(entry - sl_dist, 2)
        spot_t1 = round(entry + t1_dist, 2)
        spot_t2 = round(entry + t2_dist, 2)
        spot_t3 = round(entry + t3_dist, 2)
    else:
        spot_sl = round(entry + sl_dist, 2)
        spot_t1 = round(entry - t1_dist, 2)
        spot_t2 = round(entry - t2_dist, 2)
        spot_t3 = round(entry - t3_dist, 2)

    msg = (
        f"⚡ *NEW SIGNAL: {action} NIFTY SPOT*\n\n"
        f"• *Spot Entry:* {entry}\n"
        f"• *Market Mode:* {condition_label}\n"
        f"• *Target 1 (T1):* {spot_t1} (+{t1_dist} pts)\n"
        f"• *Target 2 (T2):* {spot_t2} (+{t2_dist} pts)\n"
        f"• *Target 3 (T3):* {spot_t3} (+{t3_dist} pts)\n"
        f"• *Stop Loss (SL):* {spot_sl} (-{sl_dist} pts)\n"
        f"• *Time:* {now_ist.strftime('%H:%M:%S')} IST"
    )
    send_telegram(msg, target="all")

    state["active_trade"] = {
        "action": action, "entry": entry,
        "spot_t1": spot_t1, "spot_t2": spot_t2, "spot_t3": spot_t3, "spot_sl": spot_sl,
        "t1_hit": False, "t2_hit": False, "t3_hit": False,
        "sl_active": True, "entry_time": now_ist.strftime("%H:%M")
    }
    save_state(state)

def main():
    print("Starting SAS LEVEL TRACKER Scalping Service...")

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    curr_time = now_ist.time()
    weekday = now_ist.weekday()

    if weekday >= 5:
        day_name = "Saturday" if weekday == 5 else "Sunday"
        send_telegram(
            f"🏖️ *WEEKEND PAUSE ({day_name})*\n\n"
            f"Market is closed today. Bot stopped immediately.",
            target="admin"
        )
        print("Weekend detected. Bot exited.")
        sys.exit(0)

    if today_str in NSE_HOLIDAYS_2026:
        reason = NSE_HOLIDAYS_2026[today_str]
        holiday_msg = (
            f"🏖️ *MARKET HOLIDAY ALERT (NSE/BSE)*\n\n"
            f"• *Date:* {today_str}\n"
            f"• *Occasion:* *{reason}*\n"
            f"• *Status:* Market is officially closed today. Bot stopped immediately."
        )
        send_telegram(holiday_msg, target="admin")
        print(f"Holiday today: {reason}. Exiting.")
        sys.exit(0)

    # Outside market hours (before 9:15 AM or after 3:07 PM): notify admin and shut down immediately
    if not (dtime(9, 15) <= curr_time <= dtime(15, 7)):
        outside_msg = (
            f"🛑 *OUTSIDE MARKET HOURS SHUTDOWN*\n\n"
            f"• *Current IST Time:* {now_ist.strftime('%I:%M:%S %p')}\n"
            f"• *Active Window:* 09:15 AM - 03:07 PM\n"
            f"• *Status:* Bot run triggered outside market hours; shutting down immediately."
        )
        send_telegram(outside_msg, target="admin")
        print("Outside market hours (09:15 AM - 03:07 PM). Admin notified and shutting down.")
        sys.exit(0)

    send_telegram("🚀 *BOT RUNNING:* 2-Min Scalping Service Initialized (09:15 AM - 03:07 PM).", target="admin")

    state = load_state()

    # Continuous Auto Run Loop (09:15 AM to 03:07 PM)
    while True:
        try:
            now_ist = datetime.now(IST)
            curr_time = now_ist.time()

            if curr_time >= dtime(15, 7):
                print("Market session & 3:05 PM report completed at 3:07 PM. Shutting down bot.")
                send_telegram("🛑 *SYSTEM SHUTDOWN (3:07 PM):* Daily market session & P&L report completed.", target="admin")
                break

            if dtime(9, 15) <= curr_time < dtime(15, 7):
                process_market_cycle(state)
                time.sleep(5)
            else:
                break

        except Exception as e:
            print(f"Engine Loop Error: {e}")
            time.sleep(10)

    print("Workflow completed successfully.")
    sys.exit(0)

if __name__ == "__main__":
    main()

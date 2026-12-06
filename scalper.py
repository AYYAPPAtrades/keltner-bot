import os
import sys
import json
import time
import smtplib
from datetime import datetime, date, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders

import pytz
import yfinance as yf
import pandas as pd
import numpy as np
import ta
import requests
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors

STATE_FILE = "trade_state.json"
DATA_LOG_FILE = "trade_history.json"

ADMIN_EMAIL_ADDRESS = "Shinos99@gmail.com"
ADMIN_EMAIL_PASSWORD = "Qm1mu8xU"

# Updated Active Bot Token (@sasleveltracker_bot)
TELEGRAM_TOKENS = [
    "8804327561:AAGbzOL9nF6X2gkLAX5fdHVXyDLFGJAVHaU"
]

# Admin, Secondary & SAS VIP ALERTS Group
TELEGRAM_CHAT_IDS = [
    "8996427731",
    "6789591588",
    "-1004399032148"
]

IST = pytz.timezone('Asia/Kolkata')

def send_telegram(message, admin_only=False):
    target_chats = [TELEGRAM_CHAT_IDS[0]] if admin_only else TELEGRAM_CHAT_IDS
    formatted_msg = f"⚡ *SAS VIP ALERT* ⚡\n\n{message}"
    for token in TELEGRAM_TOKENS:
        for cid in target_chats:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            payload = {
                "chat_id": cid,
                "text": formatted_msg,
                "parse_mode": "Markdown"
            }
            try:
                res = requests.post(url, json=payload, timeout=12)
                res_data = res.json()
                if not res_data.get("ok"):
                    print(f"Telegram dispatch failed for {cid}: {res_data.get('description')}")
                else:
                    print(f"Telegram alert sent to {cid}")
            except Exception as e:
                print(f"Telegram Error for {cid}: {e}")

def send_telegram_file(file_path, caption):
    caption_text = f"📊 *SAS VIP ALERT*\n{caption}"
    for token in TELEGRAM_TOKENS:
        for cid in TELEGRAM_CHAT_IDS:
            url = f"https://api.telegram.org/bot{token}/sendDocument"
            post_data = {
                "chat_id": cid,
                "caption": caption_text,
                "parse_mode": "Markdown"
            }
            try:
                with open(file_path, 'rb') as f:
                    requests.post(url, data=post_data, files={'document': f}, timeout=25)
            except Exception as e:
                print(f"Telegram File Send Error: {e}")

def send_email_with_pdf(file_path, subject):
    msg = MIMEMultipart()
    msg['From'] = ADMIN_EMAIL_ADDRESS
    msg['To'] = ADMIN_EMAIL_ADDRESS
    msg['Subject'] = f"SAS VIP ALERT - {subject}"
    msg.attach(MIMEText("Please find attached the trading performance report.", 'plain'))
    try:
        with open(file_path, 'rb') as attachment:
            part = MIMEBase('application', 'octet-stream')
            part.set_payload(attachment.read())
            encoders.encode_base64(part)
            part.add_header('Content-Disposition', f'attachment; filename="{os.path.basename(file_path)}"')
            msg.attach(part)
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(ADMIN_EMAIL_ADDRESS, ADMIN_EMAIL_PASSWORD)
        server.sendmail(ADMIN_EMAIL_ADDRESS, ADMIN_EMAIL_ADDRESS, msg.as_string())
        server.quit()
    except Exception as e:
        print(f"Email Dispatch Error: {e}")

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "trade": None,
        "sr_sent": False,
        "heartbeat_sent": False,
        "last_signal_time": "",
        "today_trade_count": 0,
        "last_trade_date": ""
    }

def save_state(state):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=4)
    except Exception as e:
        print(f"State Save Error: {e}")

def log_trade(trade_record):
    trades = []
    if os.path.exists(DATA_LOG_FILE):
        try:
            with open(DATA_LOG_FILE, "r") as f:
                trades = json.load(f)
        except Exception:
            trades = []
    trades.append(trade_record)
    try:
        with open(DATA_LOG_FILE, "w") as f:
            json.dump(trades, f, indent=4)
    except Exception as e:
        print(f"Log Save Error: {e}")

def get_daily_levels():
    try:
        df = yf.download('^NSEI', period='5d', interval='1d', progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        prev = df.iloc[-2]
        h, l, c = prev['High'], prev['Low'], prev['Close']
        pivot = (h + l + c) / 3
        r1 = (2 * pivot) - l
        s1 = (2 * pivot) - h
        r2 = pivot + (h - l)
        s2 = pivot - (h - l)
        return round(pivot, 2), round(r1, 2), round(r2, 2), round(s1, 2), round(s2, 2)
    except Exception as e:
        print(f"Pivot calculation error: {e}")
        return 0.0, 0.0, 0.0, 0.0, 0.0

def get_3min_candles():
    """Fetches 1m Nifty data and resamples cleanly into 3-minute OHLC candles."""
    df_1m = yf.download('^NSEI', period='5d', interval='1m', progress=False)
    if df_1m.empty:
        return pd.DataFrame(), 0.0

    if isinstance(df_1m.columns, pd.MultiIndex):
        df_1m.columns = df_1m.columns.get_level_values(0)

    if df_1m.index.tz is None:
        df_1m.index = df_1m.index.tz_localize('UTC').tz_convert(IST)
    else:
        df_1m.index = df_1m.index.tz_convert(IST)

    # Resample 1m into 3m candles aligned to market open (09:15)
    df_3m = df_1m.resample('3min', origin='start_day', offset='15min').agg({
        'Open': 'first',
        'High': 'max',
        'Low': 'min',
        'Close': 'last'
    }).dropna()

    return df_3m, round(float(df_1m['Close'].iloc[-1]), 2)

def generate_pdf(report_type="Daily"):
    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    pdf_filename = f"{report_type}_Report_{today_str}.pdf"
    trades = []
    if os.path.exists(DATA_LOG_FILE):
        with open(DATA_LOG_FILE, "r") as f:
            all_trades = json.load(f)
            if report_type == "Daily":
                trades = [t for t in all_trades if t.get('date') == today_str]
            else:
                curr_month = datetime.now(IST).strftime("%Y-%m")
                trades = [t for t in all_trades if str(t.get('date', '')).startswith(curr_month)]

    doc = SimpleDocTemplate(pdf_filename, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph("<b>SAS VIP ALERT</b>", styles['Title']),
        Paragraph(f"<b>{report_type} Performance Report ({today_str})</b>", styles['Heading2']),
        Spacer(1, 15)
    ]

    table_data = [["Time", "Type", "Entry", "Exit", "Status / Reason", "P&L (Pts)"]]
    total_pts = 0.0
    for t in trades:
        entry = float(t.get('entry', 0.0))
        exit_p = float(t.get('exit', 0.0))
        pnl = round(exit_p - entry if t.get('type') == 'BUY' else entry - exit_p, 2)
        total_pts += pnl
        table_data.append([
            t.get('time', ''),
            t.get('type', ''),
            f"{entry:.2f}",
            f"{exit_p:.2f}",
            t.get('reason', ''),
            f"{pnl:+} pts"
        ])

    table_data.append(["", "", "", "", "Net Points P&L", f"{round(total_pts, 2):+} pts"])
    table = Table(table_data, colWidths=[55, 50, 65, 65, 175, 75])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#2C3E50")),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor("#ECF0F1")),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold')
    ]))
    elements.append(table)
    doc.build(elements)
    return pdf_filename

def is_monthly_expiry_today():
    today = datetime.now(IST).date()
    days_left = 31 - today.day
    if days_left <= 7:
        for d in range(1, days_left + 1):
            future_day = today + timedelta(days=d)
            if future_day.month == today.month and future_day.weekday() == 3:
                return False
        if today.weekday() in [1, 2, 3]:
            return True
    return False

def run_trading_bot():
    state = load_state()
    now_ist = datetime.now(IST)
    today_date_str = now_ist.strftime("%Y-%m-%d")
    current_time_str = now_ist.strftime("%H:%M")
    start_time_display = now_ist.strftime("%I:%M %p")

    # 1. Admin Startup Alert
    start_msg = f"""🤖 *SAS VIP ALERT STARTED*
Time: `{start_time_display}` IST
Date: `{today_date_str}`
Checking Market Session Hours..."""
    send_telegram(start_msg, admin_only=True)
    print(f"Startup alert dispatched to Admin at {start_time_display}...")

    # 2. Weekend Auto Shutdown
    if now_ist.weekday() >= 5:
        weekend_msg = f"""🏖️ *WEEKEND EXIT*
Time: `{start_time_display}` IST
Today is market holiday (Weekend). Bot automatically shutting down."""
        send_telegram(weekend_msg, admin_only=True)
        print("Weekend detected. Shutting down bot.")
        time.sleep(5)
        sys.exit(0)

    # 3. Off-Hours Auto Shutdown (Outside 09:10 AM - 03:10 PM)
    if not ("09:10" <= current_time_str <= "15:10"):
        off_time_msg = f"""⏰ *OFF-HOURS AUTO SHUTDOWN*
Current Time: `{start_time_display}` IST
Trading Session: `09:15 AM - 03:07 PM`
Market session time allathathinaal bot automatically exit aavunnu."""
        send_telegram(off_time_msg, admin_only=True)
        print("Out of trading window (09:10 - 15:10). Bot exited successfully.")
        time.sleep(5)
        sys.exit(0)

    # Session active confirmation alert
    active_msg = f"""🟢 *TRADING SESSION ACTIVE*
Strategy: SAS VIP ALERT (3-Min Trend Engine)
Scanning signals from 09:30 AM till 03:00 PM."""
    send_telegram(active_msg, admin_only=True)

    if state.get("last_trade_date") != today_date_str:
        state["today_trade_count"] = 0
        state["last_trade_date"] = today_date_str
        state["sr_sent"] = False
        save_state(state)

    report_sent_today = False

    while True:
        now = datetime.now(IST)
        current_time_str = now.strftime("%H:%M")

        if now.weekday() >= 5:
            time.sleep(60)
            continue

        # 09:25 AM Support & Resistance Levels
        if current_time_str >= "09:25" and not state.get("sr_sent"):
            p, r1, r2, s1, s2 = get_daily_levels()
            if p > 0:
                msg = f"""📈 *NIFTY 50 DAILY LEVELS*

🔴 Resistance 2 (R2): `{r2}`
🔴 Resistance 1 (R1): `{r1}`
⚪ Pivot Point: `{p}`
🟢 Support 1 (S1): `{s1}`
🟢 Support 2 (S2): `{s2}`"""
                send_telegram(msg, admin_only=False)
                state["sr_sent"] = True
                save_state(state)

        # Strict 09:30 AM to 03:00 PM - Signal tracking window
        if "09:30" <= current_time_str < "15:00":
            try:
                df_3m, ltp = get_3min_candles()
                if not df_3m.empty and len(df_3m) >= 30:
                    # Calculate 9 EMA, 21 EMA, RSI (14), and ATR (14)
                    df_3m['ema_9'] = ta.trend.ema_indicator(df_3m['Close'], window=9)
                    df_3m['ema_21'] = ta.trend.ema_indicator(df_3m['Close'], window=21)
                    df_3m['rsi'] = ta.momentum.rsi(df_3m['Close'], window=14)
                    df_3m['atr'] = ta.volatility.average_true_range(
                        df_3m['High'], df_3m['Low'], df_3m['Close'], window=14
                    )

                    # Use completed 3-min candle (-2) vs previous completed candle (-3)
                    curr_bar = df_3m.iloc[-2]
                    prev_bar = df_3m.iloc[-3]
                    candle_dt = df_3m.index[-2]

                    candle_date_str = candle_dt.strftime("%Y-%m-%d")
                    candle_time_str = candle_dt.strftime("%H:%M")
                    bar_time = str(candle_dt)

                    atr_val = float(curr_bar['atr']) if not np.isnan(curr_bar['atr']) else 15.0
                    # Dynamic SL = 1.5x ATR (clamped between 15 and 35 pts), Target = 2x SL (1:2 RR)
                    sl_pts = round(min(max(atr_val * 1.5, 15.0), 35.0), 2)
                    target_pts = round(sl_pts * 2.0, 2)

                    trade = state.get("trade")

                    # Strict check: Both current IST clock & actual candle time must be >= 09:30 today
                    is_valid_signal_time = (
                        "09:30" <= current_time_str < "15:00"
                        and candle_date_str == today_date_str
                        and "09:30" <= candle_time_str < "15:00"
                    )

                    buy_trigger = (
                        is_valid_signal_time
                        and prev_bar['ema_9'] <= prev_bar['ema_21']
                        and curr_bar['ema_9'] > curr_bar['ema_21']
                        and curr_bar['rsi'] > 55.0
                        and ltp > curr_bar['ema_9']
                        and state.get("last_signal_time") != bar_time
                    )

                    sell_trigger = (
                        is_valid_signal_time
                        and prev_bar['ema_9'] >= prev_bar['ema_21']
                        and curr_bar['ema_9'] < curr_bar['ema_21']
                        and curr_bar['rsi'] < 45.0
                        and ltp < curr_bar['ema_9']
                        and state.get("last_signal_time") != bar_time
                    )

                    # ----- ACTIVE TRADE MONITORING -----
                    if trade:
                        t_pts = trade.get('target_pts', 30.0)
                        s_pts = trade.get('sl_pts', 15.0)

                        if trade['type'] == "BUY":
                            if ltp >= trade['target']:
                                pnl = round(ltp - trade['entry'], 2)
                                log_trade({"date": today_date_str, "time": current_time_str, "type": "BUY", "entry": trade['entry'], "exit": ltp, "reason": f"Target (+{t_pts} pts) Hit", "pnl": pnl})
                                state['trade'] = None
                                save_state(state)
                                target_msg = f"""🎯 *TARGET HIT (+{t_pts} PTS) (BUY)*

💰 Exit Price: `{ltp}`
📈 PnL: `+{pnl} pts` 🚀"""
                                send_telegram(target_msg)

                            elif ltp <= trade['sl']:
                                pnl = round(ltp - trade['entry'], 2)
                                log_trade({"date": today_date_str, "time": current_time_str, "type": "BUY", "entry": trade['entry'], "exit": ltp, "reason": f"Stop Loss (-{s_pts} pts) Hit", "pnl": pnl})
                                state['trade'] = None
                                save_state(state)
                                sl_msg = f"""🛑 *STOP LOSS HIT (-{s_pts} PTS) (BUY)*

Exit Price: `{ltp}`
📉 PnL: `{pnl} pts`"""
                                send_telegram(sl_msg)

                        elif trade['type'] == "SELL":
                            if ltp <= trade['target']:
                                pnl = round(trade['entry'] - ltp, 2)
                                log_trade({"date": today_date_str, "time": current_time_str, "type": "SELL", "entry": trade['entry'], "exit": ltp, "reason": f"Target (+{t_pts} pts) Hit", "pnl": pnl})
                                state['trade'] = None
                                save_state(state)
                                target_msg = f"""🎯 *TARGET HIT (+{t_pts} PTS) (SELL)*

💰 Exit Price: `{ltp}`
📈 PnL: `+{pnl} pts` 🚀"""
                                send_telegram(target_msg)

                            elif ltp >= trade['sl']:
                                pnl = round(trade['entry'] - ltp, 2)
                                log_trade({"date": today_date_str, "time": current_time_str, "type": "SELL", "entry": trade['entry'], "exit": ltp, "reason": f"Stop Loss (-{s_pts} pts) Hit", "pnl": pnl})
                                state['trade'] = None
                                save_state(state)
                                sl_msg = f"""🛑 *STOP LOSS HIT (-{s_pts} PTS) (SELL)*

Exit Price: `{ltp}`
📉 PnL: `{pnl} pts`"""
                                send_telegram(sl_msg)

                    # ----- ENTRY TRIGGER -----
                    if state.get("trade") is None and is_valid_signal_time:
                        if buy_trigger:
                            target = round(ltp + target_pts, 2)
                            sl = round(ltp - sl_pts, 2)
                            state['trade'] = {
                                "type": "BUY",
                                "entry": ltp,
                                "target": target,
                                "sl": sl,
                                "target_pts": target_pts,
                                "sl_pts": sl_pts
                            }
                            state['last_signal_time'] = bar_time
                            state['today_trade_count'] = state.get("today_trade_count", 0) + 1
                            save_state(state)
                            trade_no = state['today_trade_count']
                            b_msg = f"""🟢 *NEW SIGNAL: BUY NIFTY (Trade #{trade_no})*

🔹 Entry Price: `{ltp}`
🎯 Target (+{target_pts} pts): `{target}`
🛑 Stop Loss (-{sl_pts} pts): `{sl}`
📊 Strategy: SAS VIP ALERT"""
                            send_telegram(b_msg)

                        elif sell_trigger:
                            target = round(ltp - target_pts, 2)
                            sl = round(ltp + sl_pts, 2)
                            state['trade'] = {
                                "type": "SELL",
                                "entry": ltp,
                                "target": target,
                                "sl": sl,
                                "target_pts": target_pts,
                                "sl_pts": sl_pts
                            }
                            state['last_signal_time'] = bar_time
                            state['today_trade_count'] = state.get("today_trade_count", 0) + 1
                            save_state(state)
                            trade_no = state['today_trade_count']
                            s_msg = f"""🔴 *NEW SIGNAL: SELL NIFTY (Trade #{trade_no})*

🔹 Entry Price: `{ltp}`
🎯 Target (-{target_pts} pts): `{target}`
🛑 Stop Loss (+{sl_pts} pts): `{sl}`
📊 Strategy: SAS VIP ALERT"""
                            send_telegram(s_msg)

            except Exception as e:
                print(f"Loop runtime error: {e}")

        # 03:00 PM - Open Positions Auto Square-off Alert
        if current_time_str >= "15:00" and state.get("trade"):
            try:
                df = yf.download('^NSEI', period='1d', interval='1m', progress=False)
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                ltp = round(df.iloc[-1]['Close'], 2)
            except Exception:
                ltp = state['trade']['entry']

            trade = state['trade']
            pnl = round((ltp - trade['entry']) if trade['type'] == "BUY" else (trade['entry'] - ltp), 2)
            log_trade({
                "date": today_date_str,
                "time": current_time_str,
                "type": trade['type'],
                "entry": trade['entry'],
                "exit": ltp,
                "reason": "Intraday Auto Square-off (3:00 PM)",
                "pnl": pnl
            })
            sq_msg = f"""⏰ *INTRADAY AUTO-SQUARE OFF (3:00 PM)*

📊 Position: `{trade['type']} NIFTY`
🔹 Entry Price: `{trade['entry']}`
💰 Exit Price: `{ltp}`
📈 PnL: `{pnl:+} pts`"""
            send_telegram(sq_msg)
            state['trade'] = None
            save_state(state)

        # 03:05 PM - Today's Trade P&L PDF Telegram & Email Alert
        if current_time_str >= "15:05" and not report_sent_today:
            daily_pdf = generate_pdf("Daily")
            send_telegram_file(daily_pdf, "Daily Trading Performance Report (3:05 PM)")
            send_email_with_pdf(daily_pdf, "Daily P&L Report")

            if is_monthly_expiry_today():
                monthly_pdf = generate_pdf("Monthly")
                send_telegram_file(monthly_pdf, "Monthly Expiry Detailed P&L Report")
                send_email_with_pdf(monthly_pdf, "Monthly Expiry Detailed Report")

            report_sent_today = True
            save_state(state)
            print("3:05 PM PDF reports dispatched.")

        # 03:07 PM - Market Closing Shutdown (Safe within GitHub 6-hour limit)
        if current_time_str >= "15:07":
            save_state(state)
            closing_msg = f"🛑 *MARKET CLOSE SHUTDOWN (3:07 PM):* Bot operations & daily report completed."
            send_telegram(closing_msg, admin_only=True)
            print("Today's operations completed at 03:07 PM.")
            break

        time.sleep(15)

if __name__ == "__main__":
    run_trading_bot()

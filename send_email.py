#!/usr/bin/env python3
"""Email one completed screener CSV through an SMTP account.

All connection values are supplied as environment variables so credentials never
enter the repository or the generated report.
"""
from __future__ import annotations

import argparse
import os
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import pandas as pd


def required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Required environment variable {name} is not set.")
    return value


TABLE_STYLE = """
<style>
  table.report-table { border-collapse: collapse; width: 100%; font-family: -apple-system, Helvetica, Arial, sans-serif; font-size: 13px; }
  table.report-table th { background: #1e293b; color: #ffffff; text-align: left; padding: 8px 10px; white-space: nowrap; }
  table.report-table td { padding: 7px 10px; border-bottom: 1px solid #e2e8f0; white-space: nowrap; }
  table.report-table tr:nth-child(even) td { background: #f8fafc; }
</style>
"""

COLUMN_LABELS = {
    "ticker": "Ticker", "strategy": "Strategy", "stock_price": "Stock Price",
    "strike": "Strike", "expiration": "Expiration", "dte": "DTE",
    "estimated_abs_delta": "Est. |Delta|", "mid_credit": "Mid Credit",
    "premium_per_contract": "Premium/Contract", "assignment_cash": "Assignment Cash",
    "open_interest": "Open Interest", "option_volume": "Option Volume",
    "spread_pct": "Bid-Ask Spread", "earnings_date": "Next Earnings",
}


def html_summary(frame: pd.DataFrame) -> str:
    if frame.empty:
        return "<p>No contracts met every configured rule today. No trade is suggested.</p>"
    columns = list(COLUMN_LABELS.keys())
    display = frame[[c for c in columns if c in frame.columns]].copy()
    for col in ("stock_price", "strike", "mid_credit"):
        if col in display:
            display[col] = display[col].map(lambda n: f"${n:,.2f}")
    for col in ("premium_per_contract", "assignment_cash"):
        if col in display:
            display[col] = display[col].map(lambda n: f"${n:,.0f}")
    for col in ("estimated_abs_delta", "spread_pct"):
        if col in display:
            display[col] = display[col].map(lambda n: f"{n:.3f}" if col == "estimated_abs_delta" else f"{n:.1f}%")
    display = display.rename(columns=COLUMN_LABELS)
    table_html = display.to_html(index=False, border=0, justify="left", classes="report-table")
    return TABLE_STYLE + table_html


def main() -> None:
    parser = argparse.ArgumentParser(description="Email a completed put-screener CSV.")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    if not args.csv.is_file():
        raise FileNotFoundError(f"CSV report not found: {args.csv}")

    host = required("SMTP_HOST")
    port = int(required("SMTP_PORT"))
    username = required("SMTP_USERNAME")
    password = required("SMTP_PASSWORD")
    sender = required("FROM_EMAIL")
    recipients = [address.strip() for address in required("TO_EMAIL").split(",") if address.strip()]
    if not recipients:
        raise RuntimeError("TO_EMAIL must contain at least one recipient.")

    frame = pd.read_csv(args.csv)
    today = datetime.now().astimezone().strftime("%Y-%m-%d")
    message = EmailMessage()
    message["Subject"] = f"Cash-secured put screen — {today} ({len(frame)} candidates)"
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    text = (
        f"The {today} screen found {len(frame)} candidates. The CSV is attached.\n\n"
        "Educational screening only; verify live quotes, Greeks, and earnings at your broker. "
        "A candidate is not a trade recommendation."
    )
    message.set_content(text)
    message.add_alternative(
        "<p>Educational screening only; verify live quotes, Greeks, and earnings at your broker. "
        "A candidate is not a trade recommendation.</p>" + html_summary(frame),
        subtype="html",
    )
    message.add_attachment(args.csv.read_bytes(), maintype="text", subtype="csv", filename=args.csv.name)

    security = os.getenv("SMTP_SECURITY", "ssl").lower()
    if security == "ssl":
        client = smtplib.SMTP_SSL(host, port, timeout=30)
    elif security == "starttls":
        client = smtplib.SMTP(host, port, timeout=30)
        client.starttls()
    else:
        raise RuntimeError("SMTP_SECURITY must be 'ssl' or 'starttls'.")
    with client:
        client.login(username, password)
        client.send_message(message)
    print(f"Emailed {len(frame)} candidates to {len(recipients)} recipient(s).")


if __name__ == "__main__":
    main()

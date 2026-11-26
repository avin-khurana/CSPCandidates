#!/usr/bin/env python3
"""Email one completed screener CSV through an SMTP account.

All connection values are supplied as environment variables so credentials never
enter the repository or the generated report.
"""
from __future__ import annotations

import argparse
import json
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


FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"

TABLE_STYLE = f"""
<style>
  table.report-table {{ border-collapse: collapse; width: 100%; font-family: {FONT}; font-size: 13px; }}
  table.report-table th {{ background: #0f172a; color: #ffffff; text-align: left; padding: 9px 10px; white-space: nowrap; font-weight: 600; }}
  table.report-table td {{ padding: 8px 10px; border-bottom: 1px solid #e2e8f0; white-space: nowrap; }}
  table.report-table tr:nth-child(even) td {{ background: #f8fafc; }}
  table.report-table tr:hover td {{ background: #eff6ff; }}
</style>
"""

COLUMN_LABELS = {
    "ticker": "Ticker", "strategy": "Strategy", "stock_price": "Stock Price",
    "strike": "Strike", "expiration": "Expiration", "dte": "DTE",
    "estimated_abs_delta": "Est. |Delta|", "mid_credit": "Mid Credit",
    "premium_per_contract": "Premium/Contract", "annualized_premium_yield_pct": "Annualized Yield",
    "assignment_cash": "Assignment Cash", "open_interest": "Open Interest",
    "option_volume": "Option Volume", "spread_pct": "Bid-Ask Spread",
    "earnings_date": "Next Earnings", "earnings_risk": "Earnings Risk", "score": "Score",
}


def score_badge(score: float) -> str:
    if score >= 75:
        bg, fg = "#dcfce7", "#15803d"
    elif score >= 60:
        bg, fg = "#fef9c3", "#a16207"
    else:
        bg, fg = "#fee2e2", "#b91c1c"
    return (f'<span style="background:{bg}; color:{fg}; padding:3px 9px; border-radius:12px; '
            f'font-weight:700; font-size:12px;">{score:.0f}</span>')


def earnings_risk_badge(earnings_date, expiration) -> str:
    if pd.isna(earnings_date) or str(earnings_date).strip() in ("", "nan", "NaT"):
        return '<span style="color:#94a3b8;">—</span>'
    if str(earnings_date) <= str(expiration):
        return ('<span style="background:#fee2e2; color:#b91c1c; padding:3px 9px; border-radius:12px; '
                'font-weight:700; font-size:12px;">⚠ Before exp.</span>')
    return ('<span style="background:#f0fdf4; color:#15803d; padding:3px 9px; border-radius:12px; '
            'font-weight:700; font-size:12px;">Clear</span>')


def spread_flag(pct: float) -> str:
    color = "#b91c1c" if pct > 10 else ("#a16207" if pct > 5 else "#15803d")
    return f'<span style="color:{color}; font-weight:600;">{pct:.1f}%</span>'


def stat_box(value: str, label: str, accent: str = "#0f172a") -> str:
    return (
        '<td style="text-align:center; padding:14px 6px;">'
        f'<div style="font-size:21px; font-weight:800; color:{accent};">{value}</div>'
        f'<div style="font-size:10px; font-weight:600; letter-spacing:.4px; color:#64748b; '
        'text-transform:uppercase; margin-top:2px;">' + label + '</div></td>'
    )


def top_pick_card(row: pd.Series) -> str:
    earnings = earnings_risk_badge(row.get("earnings_date"), row.get("expiration"))
    metrics = [
        ("Premium / Contract", f"${row['premium_per_contract']:,.0f}"),
        ("Annualized Yield", f"{row['annualized_premium_yield_pct']:.1f}%"),
        ("Est. |Delta|", f"{row['estimated_abs_delta']:.2f}"),
        ("DTE", f"{int(row['dte'])}"),
        ("Score", f"{row['score']:.0f} / 100"),
    ]
    cells = "".join(
        '<td style="padding:6px 14px 0 0; white-space:nowrap;">'
        f'<div style="font-size:10px; font-weight:600; color:#166534; text-transform:uppercase; letter-spacing:.3px;">{label}</div>'
        f'<div style="font-size:15px; font-weight:700; color:#0f172a;">{value}</div></td>'
        for label, value in metrics
    )
    return f"""
    <div style="border:1px solid #bbf7d0; background:#f0fdf4; border-radius:12px; padding:18px 20px; margin-top:20px;">
      <div style="font-size:11px; font-weight:800; color:#16a34a; text-transform:uppercase; letter-spacing:.6px;">🏆 Today's Top Pick</div>
      <div style="font-size:22px; font-weight:800; color:#0f172a; margin-top:4px;">
        {row['ticker']} — ${row['strike']:.2f} put · {row['expiration']} ({int(row['dte'])} DTE)
      </div>
      <div style="font-size:13px; color:#475569; margin-top:2px;">{row['strategy']} &nbsp;·&nbsp; Earnings risk: {earnings}</div>
      <table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:10px;"><tr>{cells}</tr></table>
    </div>
    """


def watchouts(frame: pd.DataFrame) -> str:
    risky = frame[frame.apply(
        lambda r: pd.notna(r.get("earnings_date")) and str(r["earnings_date"]) <= str(r["expiration"]), axis=1
    )]
    wide = frame[frame["spread_pct"] > 10] if "spread_pct" in frame else frame.iloc[0:0]
    items = []
    if not risky.empty:
        tickers = ", ".join(sorted(set(risky["ticker"])))
        items.append(f"⚠ <b>Earnings fall before expiration</b> for {tickers} — a surprise move could blow through your strike.")
    if not wide.empty:
        tickers = ", ".join(sorted(set(wide["ticker"])))
        items.append(f"↔ <b>Wide bid-ask spread (&gt;10%)</b> on {tickers} — expect slippage versus the mid, use limit orders.")
    if not items:
        return ""
    rows = "".join(f'<div style="padding:6px 0; border-bottom:1px solid #fde68a; font-size:13px; color:#78350f;">{i}</div>' for i in items)
    return f"""
    <div style="border:1px solid #fde68a; background:#fffbeb; border-radius:12px; padding:14px 18px; margin-top:16px;">
      <div style="font-size:11px; font-weight:800; color:#b45309; text-transform:uppercase; letter-spacing:.6px; margin-bottom:4px;">Heads Up</div>
      {rows}
    </div>
    """


STAGE_LABELS = {
    "stocks_rejected_insufficient_history": "Stocks with too little price history",
    "stocks_rejected_price_floor": "Stocks below the minimum share price",
    "stocks_rejected_trend_or_volatility": "Stocks failing the trend / volatility gate",
    "stocks_rejected_bad_data": "Stocks with unusable price data",
    "stocks_rejected_earnings_unknown": "Stocks with no verifiable earnings date",
    "stocks_rejected_earnings_blackout": "Stocks inside the earnings blackout",
    "stocks_rejected_no_options_data": "Stocks with no option data",
    "chains_no_expiry_in_window": "Option chains with no expiry in the DTE window",
    "chains_fetch_failed": "Option chains that failed to load / were empty",
    "contracts_rejected_not_otm_or_too_much_cash": "Puts not out-of-the-money or over the cash limit",
    "contracts_rejected_open_interest": "Puts below minimum open interest",
    "contracts_rejected_volume": "Puts below minimum volume",
    "contracts_rejected_no_bid": "Puts with no bid",
    "contracts_rejected_wide_spread": "Puts with a bid-ask spread too wide",
    "contracts_rejected_delta_uncomputable": "Puts where delta could not be computed",
    "contracts_rejected_delta_out_of_range": "Puts outside the target delta range",
}


def funnel_html(stats: dict) -> str:
    """Explain an empty report: the stocks/contracts funnel and the biggest drop-off."""
    drops = sorted(((stats.get(k, 0), label) for k, label in STAGE_LABELS.items() if stats.get(k, 0) > 0), reverse=True)
    if not drops:
        return ""
    top_count, top_label = drops[0]
    summary = (
        f'{stats.get("stocks_in_universe", 0)} stocks scanned → {stats.get("stocks_passed_trend", 0)} passed trend/liquidity → '
        f'{stats.get("stocks_passed_earnings", 0)} passed earnings → {stats.get("contracts_total", 0)} put contracts examined → '
        f'{stats.get("strategies_with_a_pick", 0)} survived every filter.'
    )
    rows = "".join(
        f'<tr><td style="padding:4px 12px 4px 0; color:#334155;">{label}</td>'
        f'<td style="padding:4px 0; text-align:right; font-weight:{700 if i == 0 else 400}; color:#0f172a;">{count}</td></tr>'
        for i, (count, label) in enumerate(drops)
    )
    return (
        '<div style="text-align:left; border:1px solid #e2e8f0; background:#f8fafc; border-radius:10px; padding:14px 18px; margin-top:18px;">'
        f'<div style="font-size:12px; font-weight:800; color:#b45309; text-transform:uppercase; letter-spacing:.5px;">Biggest filter: {top_label} ({top_count})</div>'
        f'<div style="font-size:12.5px; color:#475569; margin:6px 0 10px;">{summary}</div>'
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:12.5px; width:100%;">{rows}</table>'
        '</div>'
    )


def html_summary(frame: pd.DataFrame, stats: dict | None = None) -> str:
    if frame.empty:
        return (
            '<div style="text-align:center; padding:40px 20px; color:#475569; font-family:' + FONT + ';">'
            '<div style="font-size:32px;">🔍</div>'
            '<div style="font-size:16px; font-weight:700; color:#0f172a; margin-top:8px;">No contracts cleared every rule today</div>'
            '<div style="font-size:13px; margin-top:4px;">The screen came up empty — no trade is suggested. Check back tomorrow.</div>'
            + funnel_html(stats or {}) +
            '</div>'
        )
    display = frame.copy()
    display["earnings_risk"] = display.apply(
        lambda r: earnings_risk_badge(r.get("earnings_date"), r.get("expiration")), axis=1
    )
    display["score"] = display["score"].map(score_badge)
    if "spread_pct" in display:
        display["spread_pct"] = display["spread_pct"].map(spread_flag)
    columns = list(COLUMN_LABELS.keys())
    display = display[[c for c in columns if c in display.columns]]
    for col in ("stock_price", "strike", "mid_credit"):
        if col in display:
            display[col] = display[col].map(lambda n: f"${n:,.2f}")
    for col in ("premium_per_contract", "assignment_cash"):
        if col in display:
            display[col] = display[col].map(lambda n: f"${n:,.0f}")
    if "annualized_premium_yield_pct" in display:
        display["annualized_premium_yield_pct"] = display["annualized_premium_yield_pct"].map(lambda n: f"{n:.1f}%")
    if "estimated_abs_delta" in display:
        display["estimated_abs_delta"] = display["estimated_abs_delta"].map(lambda n: f"{n:.3f}")
    display = display.rename(columns=COLUMN_LABELS)
    table_html = display.to_html(index=False, border=0, justify="left", classes="report-table", escape=False)
    return TABLE_STYLE + table_html


def build_email_html(frame: pd.DataFrame, today: str, stats: dict | None = None) -> str:
    disclaimer = (
        "Educational screening only; verify live quotes, Greeks, and earnings at your broker. "
        "A candidate is not a trade recommendation."
    )
    if frame.empty:
        body = html_summary(frame, stats)
        stats_row = ""
        top_pick = ""
        heads_up = ""
    else:
        n_tickers = frame["ticker"].nunique()
        n_sectors = frame["sector"].nunique() if "sector" in frame else None
        best_yield = frame["annualized_premium_yield_pct"].max()
        top_score = frame["score"].max()
        boxes = [
            stat_box(str(len(frame)), "Candidates"),
            stat_box(str(n_tickers), "Unique Tickers"),
            stat_box(f"{best_yield:.0f}%", "Best Ann. Yield", accent="#15803d"),
            stat_box(f"{top_score:.0f}", "Top Score", accent="#1d4ed8"),
        ]
        stats_row = f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:18px; border-top:1px solid #e2e8f0; border-bottom:1px solid #e2e8f0;">
          <tr>{''.join(boxes)}</tr>
        </table>
        """
        top_pick = top_pick_card(frame.iloc[0])
        heads_up = watchouts(frame)
        body = html_summary(frame)
        sector_note = f" across {n_sectors} sectors" if n_sectors else ""

    subtitle = (
        f"{len(frame)} candidate{'s' if len(frame) != 1 else ''} cleared every rule{sector_note if not frame.empty else ''} today"
        if not frame.empty else "No candidates cleared every rule today"
    )

    return f"""
    <div style="background:#f1f5f9; padding:24px 12px; font-family:{FONT};">
      <div style="max-width:680px; margin:0 auto; background:#ffffff; border-radius:14px; box-shadow:0 1px 3px rgba(0,0,0,0.12);">
        <div style="background:linear-gradient(135deg,#0f172a,#1e3a8a); padding:26px 28px; border-radius:14px 14px 0 0;">
          <div style="color:#93c5fd; font-size:12px; font-weight:700; letter-spacing:1.2px; text-transform:uppercase;">Cash-Secured Put Screener</div>
          <div style="color:#ffffff; font-size:23px; font-weight:800; margin-top:6px;">{today} Report</div>
          <div style="color:#cbd5e1; font-size:13px; margin-top:6px;">{subtitle}</div>
        </div>
        <div style="padding:0 28px;">
          {stats_row}
          {top_pick}
          {heads_up}
          <div style="font-size:12px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:.5px; margin-top:24px; margin-bottom:8px;">
            All Candidates{'' if frame.empty else '  <span style="font-weight:400; text-transform:none; color:#94a3b8;">(scroll right for more &rarr;)</span>'}
          </div>
          <div style="overflow-x:auto; -webkit-overflow-scrolling:touch; border-radius:8px;">
            {body}
          </div>
        </div>
        <div style="padding:18px 28px 26px; margin-top:8px; border-top:1px solid #e2e8f0; border-radius:0 0 14px 14px;">
          <div style="font-size:11.5px; color:#94a3b8; line-height:1.5;">{disclaimer} Full data is attached as CSV.</div>
        </div>
      </div>
    </div>
    """


def main() -> None:
    parser = argparse.ArgumentParser(description="Email a completed put-screener CSV.")
    parser.add_argument("csv", type=Path)
    parser.add_argument("--diagnostics", type=Path, default=None,
                        help="Filter-funnel JSON written by screener.py (default: latest_diagnostics.json next to the CSV).")
    parser.add_argument("--dry-run", type=Path, default=None, metavar="HTML_OUT",
                        help="Write the email HTML to this path and exit without sending.")
    args = parser.parse_args()
    if not args.csv.is_file():
        raise FileNotFoundError(f"CSV report not found: {args.csv}")

    diag_path = args.diagnostics or args.csv.parent / "latest_diagnostics.json"
    stats: dict = {}
    if diag_path.is_file():
        try:
            stats = json.loads(diag_path.read_text()).get("stats", {})
        except (OSError, ValueError):
            stats = {}

    if args.dry_run:
        frame = pd.read_csv(args.csv)
        today = datetime.now().astimezone().strftime("%Y-%m-%d")
        args.dry_run.write_text(build_email_html(frame, today, stats))
        print(f"Wrote email preview to {args.dry_run}")
        return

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
    message.add_alternative(build_email_html(frame, today, stats), subtype="html")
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

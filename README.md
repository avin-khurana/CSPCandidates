# Weekly cash-secured-put screener

This is an educational **research** tool for US S&P 500 stocks. It does not recommend trades, guarantee income, or replace checking your broker's live option chain. A cash-secured put can be assigned after a large price decline; do not sell a put unless you are willing and able to own 100 shares at its strike.

## What it screens

- Refreshes S&P 500 constituents from Wikipedia, excluding the Health Care sector. If that public page is unavailable, it falls back to the bundled list of 80 large, liquid, non-healthcare names and tells you in the terminal.
- Requires stock price of at least $20 and assignment cash of no more than $30,000 per contract.
- Keeps stable-to-upward technical conditions: price above 50-day average, modestly positive/restrained short-term returns, and limited realized volatility. These are filters, **not forecasts**.
- Starts with the 35 most dollar-liquid stocks after those stock rules, then requires option volume, open interest, and a tight bid–ask spread.
- Strictly rejects a ticker if Yahoo Finance reports earnings within 14 days **or cannot supply a future earnings date**.
- Evaluates two approaches: 0.10 delta at 7–14 DTE (within ±0.05) and 0.20 delta at 24–37 DTE (within ±0.07). It produces up to three per strategy; a short list is preferable to accepting a contract at a materially different delta.

`estimated_abs_delta` is computed from the quoted implied volatility with Black–Scholes because the free source does not reliably supply option Greeks. Confirm the broker's actual delta, bid/ask, and earnings date before any order.

## Install and run

From this folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python screener.py
streamlit run dashboard.py
```

The scan writes a dated CSV and `output/latest.csv`. Open the dashboard URL shown by Streamlit to inspect it and download the displayed CSV.

## Tune deliberately

Copy the configuration and pass it to the scanner:

```bash
cp config.example.json config.json
python screener.py --config config.json
```

Useful controls include `min_option_open_interest`, `min_option_volume`, `max_bid_ask_spread_pct`, candidate universe size, DTE windows, delta targets, and the earnings blackout. More permissive values can increase false liquidity signals and risk.

## Daily GitHub email

The included workflow at `.github/workflows/daily-put-screener.yml` runs on weekdays at **6:00 AM Central time, year-round**. GitHub Actions cron is fixed to UTC and does not shift for US daylight saving, so the workflow schedules both UTC offsets (11:00 and 12:00 UTC) and a guard step skips whichever trigger does not land on the real Chicago 06:00 hour — only one of the two actually runs the screener and sends an email on any given day. Manual runs from the Actions tab always execute regardless of the time. The workflow retains the CSV artifact for 30 days.

Before pushing it to GitHub, add these **repository Actions secrets** under **Settings → Secrets and variables → Actions**:

| Secret | Value |
| --- | --- |
| `SMTP_HOST` | Your mail provider’s SMTP hostname, e.g. `smtp.gmail.com` |
| `SMTP_PORT` | `465` for SSL or `587` for STARTTLS |
| `SMTP_USERNAME` | SMTP login username |
| `SMTP_PASSWORD` | SMTP app password/API password—not your normal mail password |
| `SMTP_SECURITY` | `ssl` or `starttls` |
| `FROM_EMAIL` | Approved sender address |
| `TO_EMAIL` | Recipient address; comma-separate multiple recipients |

Use a dedicated mail account or provider-issued app password with only the access needed to send this report. The workflow deliberately has read-only repository permissions. After the secrets are set, push the files, open **Actions → Daily cash-secured put screen → Run workflow** once, and confirm the email arrives. Scheduled GitHub workflows use UTC cron timing and do not run on US market holidays.

## Important limitations

Free Yahoo Finance data can be delayed, missing, rate-limited, or revised. The tool only screens earnings because that is the requested event rule; it does not know about unscheduled company news, guidance, macro releases, dividend adjustments, halts, mergers, or market-wide shocks. Never treat its output as assurance that a price will stay flat or rise.

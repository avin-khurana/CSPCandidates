#!/usr/bin/env python3
"""Weekly educational cash-secured-put candidate screener.

Uses Yahoo Finance data through yfinance.  Prices, option chains, and earnings
dates may be delayed, incomplete, or unavailable; this is a research tool, not
trade advice or an execution system.
"""
from __future__ import annotations

import argparse
import json
import math
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from typing import Any

import pandas as pd
import requests
import yfinance as yf

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config.example.json"
FALLBACK_UNIVERSE = ROOT / "fallback_universe.csv"

# Funnel counters: how many tickers/contracts survive (or die at) each filter.
# Written to output/latest_diagnostics.json so an empty report can say why.
STATS: Counter = Counter()
_STATS_LOCK = threading.Lock()


def bump(key: str, n: int = 1) -> None:
    with _STATS_LOCK:
        STATS[key] += n


def stage(frame: pd.DataFrame, mask: pd.Series, key: str) -> pd.DataFrame:
    """Filter a frame by mask and record how many rows were removed under key."""
    kept = frame[mask]
    bump(key, len(frame) - len(kept))
    return kept


def load_config(path: Path) -> dict[str, Any]:
    with path.open() as f:
        return json.load(f)


def sp500_universe(excluded: set[str]) -> pd.DataFrame:
    """Read the current S&P 500 constituents and their GICS sectors."""
    try:
        response = requests.get(
            "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", timeout=20,
            headers={"User-Agent": "weekly-put-screener/1.0 (personal research)"},
        )
        response.raise_for_status()
        tables = pd.read_html(StringIO(response.text))
        frame = tables[0][["Symbol", "GICS Sector"]].copy()
        frame["Symbol"] = frame["Symbol"].str.replace(".", "-", regex=False)
        frame = frame.rename(columns={"Symbol": "ticker", "GICS Sector": "sector"})
    except Exception as exc:
        print(f"Could not refresh S&P 500 constituents ({exc}); using bundled liquid-stock fallback.")
        frame = pd.read_csv(FALLBACK_UNIVERSE)
    return frame.loc[~frame["sector"].isin(excluded)].reset_index(drop=True)


def stock_metrics(universe: pd.DataFrame, config: dict[str, Any]) -> pd.DataFrame:
    tickers = universe["ticker"].tolist()
    raw = yf.download(tickers, period="4mo", interval="1d", group_by="ticker",
                      auto_adjust=True, threads=True, progress=False)
    rows: list[dict[str, Any]] = []
    bump("stocks_in_universe", len(tickers))
    for ticker in tickers:
        try:
            h = raw[ticker].dropna() if isinstance(raw.columns, pd.MultiIndex) else raw.dropna()
            if len(h) < 55:
                bump("stocks_rejected_insufficient_history")
                continue
            close, volume = h["Close"], h["Volume"]
            price = float(close.iloc[-1])
            ma20, ma50 = float(close.tail(20).mean()), float(close.tail(50).mean())
            ret5 = (price / float(close.iloc[-6]) - 1) * 100
            ret20 = (price / float(close.iloc[-21]) - 1) * 100
            realized_vol = float(close.pct_change().tail(20).std() * math.sqrt(252) * 100)
            avg_dollar_volume = float((close.tail(20) * volume.tail(20)).mean())
            # The trend gate targets stable-to-upward names, not a price forecast.
            if price < config["min_share_price"]:
                bump("stocks_rejected_price_floor")
                continue
            if price < ma50 or ret20 < -5 or ret5 < -4 or realized_vol > 75:
                bump("stocks_rejected_trend_or_volatility")
                continue
            rows.append({"ticker": ticker, "stock_price": price, "ma20": ma20, "ma50": ma50,
                         "return_5d_pct": ret5, "return_20d_pct": ret20,
                         "realized_vol_20d_pct": realized_vol,
                         "avg_dollar_volume_20d": avg_dollar_volume})
        except (KeyError, IndexError, TypeError):
            bump("stocks_rejected_bad_data")
            continue
    bump("stocks_passed_trend", len(rows))
    out = pd.DataFrame(rows).merge(universe, on="ticker", how="left")
    return out.sort_values("avg_dollar_volume_20d", ascending=False).head(
        config["universe_size_after_stock_liquidity_filter"]
    )


def next_earnings_date(ticker: yf.Ticker, today: pd.Timestamp) -> pd.Timestamp | None:
    """Return a future reported earnings date, if Yahoo supplies one."""
    try:
        earnings = ticker.get_earnings_dates(limit=12)
        if earnings is None or earnings.empty:
            return None
        future = pd.to_datetime(earnings.index, utc=True).tz_convert(None)
        future = future[future.normalize() >= today.normalize()]
        if len(future):
            return future.min()
    except Exception:
        pass
    try:
        calendar = ticker.calendar
        if calendar is not None and not calendar.empty and "Earnings Date" in calendar.index:
            values = pd.to_datetime(calendar.loc["Earnings Date"].dropna(), utc=True)
            values = values.tz_convert(None)
            values = values[values.normalize() >= today.normalize()]
            return values.min() if len(values) else None
    except Exception:
        pass
    return None


def contract_delta(spot: float, strike: float, dte: int, iv: float) -> float:
    """Black-Scholes absolute put delta; used when free data has no Greeks."""
    if spot <= 0 or strike <= 0 or dte <= 0 or iv <= 0:
        return float("nan")
    t = dte / 365
    d1 = (math.log(spot / strike) + (0.045 + iv * iv / 2) * t) / (iv * math.sqrt(t))
    normal_cdf = 0.5 * (1 + math.erf(d1 / math.sqrt(2)))
    return 1 - normal_cdf


def choose_expiration(expirations: tuple[str, ...], min_dte: int, max_dte: int, today: date) -> tuple[str, int] | None:
    usable = []
    target = (min_dte + max_dte) / 2
    for expiry in expirations:
        dte = (datetime.strptime(expiry, "%Y-%m-%d").date() - today).days
        if min_dte <= dte <= max_dte:
            usable.append((expiry, dte))
    return min(usable, key=lambda x: abs(x[1] - target)) if usable else None


def scan_ticker(row: dict[str, Any], config: dict[str, Any]) -> list[dict[str, Any]]:
    symbol, today = row["ticker"], pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    ticker = yf.Ticker(symbol)
    earnings = next_earnings_date(ticker, today)
    # Strict mode: do not recommend a name when the free source cannot verify earnings.
    if earnings is None:
        bump("stocks_rejected_earnings_unknown")
        return []
    if (earnings.normalize() - today).days <= config["earnings_blackout_days"]:
        bump("stocks_rejected_earnings_blackout")
        return []
    bump("stocks_passed_earnings")
    try:
        expirations = ticker.options
    except Exception:
        bump("stocks_rejected_no_options_data")
        return []
    results: list[dict[str, Any]] = []
    for strategy in config["strategies"]:
        chosen = choose_expiration(expirations, strategy["min_dte"], strategy["max_dte"], today.date())
        if not chosen:
            bump("chains_no_expiry_in_window")
            continue
        expiry, dte = chosen
        try:
            puts = ticker.option_chain(expiry).puts.copy()
        except Exception:
            bump("chains_fetch_failed")
            continue
        if puts.empty:
            bump("chains_fetch_failed")
            continue
        bump("contracts_total", len(puts))
        puts["openInterest"] = puts["openInterest"].fillna(0)
        puts["volume"] = puts["volume"].fillna(0)
        puts["bid"] = puts["bid"].fillna(0.0)
        puts["ask"] = puts["ask"].fillna(0.0)
        puts["mid"] = (puts["bid"] + puts["ask"]) / 2
        puts["spread_pct"] = (puts["ask"] - puts["bid"]) / puts["mid"].replace(0, pd.NA)
        # Apply each filter in turn, recording how many contracts it removes.
        puts = stage(puts, (puts["strike"] * 100 <= config["max_assignment_per_contract"])
                     & (puts["strike"] < row["stock_price"]), "contracts_rejected_not_otm_or_too_much_cash")
        puts = stage(puts, puts["openInterest"] >= config["min_option_open_interest"], "contracts_rejected_open_interest")
        puts = stage(puts, puts["volume"] >= config["min_option_volume"], "contracts_rejected_volume")
        puts = stage(puts, puts["bid"] > 0, "contracts_rejected_no_bid")
        puts = stage(puts, puts["spread_pct"] <= config["max_bid_ask_spread_pct"], "contracts_rejected_wide_spread")
        if puts.empty:
            continue
        puts["abs_delta"] = puts.apply(lambda x: contract_delta(row["stock_price"], x["strike"], dte, x["impliedVolatility"]), axis=1)
        puts = stage(puts, puts["abs_delta"].notna(), "contracts_rejected_delta_uncomputable")
        puts = stage(puts, (puts["abs_delta"] - strategy["target_delta"]).abs() <= strategy["max_delta_deviation"],
                     "contracts_rejected_delta_out_of_range")
        if puts.empty:
            continue
        bump("strategies_with_a_pick")
        pick = puts.iloc[(puts["abs_delta"] - strategy["target_delta"]).abs().argsort().iloc[0]]
        collateral = float(pick["strike"] * 100)
        premium = float(pick["mid"] * 100)
        annualized_yield = (premium / collateral) * (365 / dte) * 100
        # A transparent heuristic score: premium efficiency, contract liquidity, tightness, trend.
        liquidity = min(math.log10(float(pick["openInterest"]) + float(pick["volume"]) + 1) / 4, 1)
        spread_score = max(0, 1 - float(pick["spread_pct"]) / config["max_bid_ask_spread_pct"])
        trend_score = min(max((row["return_20d_pct"] + 5) / 15, 0), 1)
        score = 100 * (0.35 * min(annualized_yield / 25, 1) + 0.30 * liquidity + 0.20 * spread_score + 0.15 * trend_score)
        results.append({**row, "strategy": strategy["name"], "expiration": expiry, "dte": dte,
                        "earnings_date": earnings.date().isoformat(), "strike": float(pick["strike"]),
                        "bid": float(pick["bid"]), "ask": float(pick["ask"]), "mid_credit": float(pick["mid"]),
                        "option_volume": int(pick["volume"]), "open_interest": int(pick["openInterest"]),
                        "spread_pct": float(pick["spread_pct"] * 100), "implied_vol_pct": float(pick["impliedVolatility"] * 100),
                        "estimated_abs_delta": float(pick["abs_delta"]), "assignment_cash": collateral,
                        "premium_per_contract": premium, "annualized_premium_yield_pct": annualized_yield,
                        "score": score})
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Screen liquid cash-secured puts using free market data.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    args = parser.parse_args()
    config = load_config(args.config)
    args.output.mkdir(parents=True, exist_ok=True)
    universe = sp500_universe(set(config["excluded_sectors"]))
    candidates = stock_metrics(universe, config)
    print(f"Checking earnings and option liquidity for {len(candidates)} liquid non-healthcare stocks...")
    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(scan_ticker, row, config) for row in candidates.to_dict("records")]
        for future in as_completed(futures):
            try:
                rows.extend(future.result())
            except Exception as exc:
                print(f"Skipped a ticker: {exc}")
    result = pd.DataFrame(rows)
    timestamp = pd.Timestamp.now().strftime("%Y%m%d_%H%M")
    out = args.output / f"put_candidates_{timestamp}.csv"
    if result.empty:
        result = pd.DataFrame(columns=["ticker", "strategy", "score"])
    else:
        result = (result.sort_values(["strategy", "score"], ascending=[True, False])
                        .groupby("strategy", group_keys=False).head(3)
                        .sort_values("score", ascending=False))
    result.to_csv(out, index=False)
    result.to_csv(args.output / "latest.csv", index=False)
    diagnostics = {"candidates": int(len(result)), "stats": dict(STATS)}
    (args.output / "latest_diagnostics.json").write_text(json.dumps(diagnostics, indent=2))
    print("Filter funnel:")
    for key in sorted(STATS):
        print(f"  {key}: {STATS[key]}")
    print(f"Wrote {len(result)} screened candidates to {out}")
    print("Verify quotes and earnings at your broker before placing any order.")


if __name__ == "__main__":
    main()

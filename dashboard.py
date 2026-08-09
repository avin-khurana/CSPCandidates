from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"

st.set_page_config(page_title="Cash-Secured Put Screener", layout="wide")
st.title("Cash-Secured Put Screener")
st.caption("Educational screening output only. It does not predict returns or replace broker quotes, earnings verification, or risk management.")

files = sorted(OUTPUT.glob("put_candidates_*.csv"), reverse=True)
if not files:
    st.warning("No scan found. Run `python screener.py` first.")
    st.stop()
selected = st.selectbox("Scan", files, format_func=lambda p: p.name)
df = pd.read_csv(selected)
if df.empty:
    st.warning("This strict scan found no contracts meeting every rule. Try a later run or adjust config thresholds deliberately.")
    st.stop()

strategies = st.multiselect("Strategy", df["strategy"].unique(), default=list(df["strategy"].unique()))
view = df[df["strategy"].isin(strategies)].copy()
st.metric("Candidates shown", len(view))
display = ["ticker", "strategy", "score", "stock_price", "strike", "expiration", "dte", "estimated_abs_delta", "mid_credit", "premium_per_contract", "assignment_cash", "annualized_premium_yield_pct", "open_interest", "option_volume", "spread_pct", "earnings_date", "return_20d_pct"]
st.dataframe(view[display].style.format({
    "score": "{:.1f}", "stock_price": "${:,.2f}", "strike": "${:,.2f}", "estimated_abs_delta": "{:.3f}",
    "mid_credit": "${:.2f}", "premium_per_contract": "${:,.0f}", "assignment_cash": "${:,.0f}",
    "annualized_premium_yield_pct": "{:.1f}%", "spread_pct": "{:.1f}%", "return_20d_pct": "{:.1f}%"
}), use_container_width=True, hide_index=True)
st.download_button("Download displayed CSV", view.to_csv(index=False).encode("utf-8"), "put_candidates.csv", "text/csv")
st.info("The score favors premium yield, option liquidity, bid–ask tightness, and recent trend. It is not a probability of profit.")

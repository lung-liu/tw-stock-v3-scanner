# -*- coding: utf-8 -*-
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "reports"
REPORT_DIR.mkdir(exist_ok=True)

TWSE_BASE = "https://openapi.twse.com.tw/v1"
TPEX_BASE = "https://www.tpex.org.tw/openapi/v1"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=6mo&interval=1d"

HEADERS = {"User-Agent": "Mozilla/5.0"}

MAX_CANDIDATES = 3
MIN_PRICE = 10.0
MAX_PRICE = 200.0
MIN_TRADE_VALUE = 30000000
MAX_SINGLE_LOSS = 4000


def safe_float(value):
    try:
        if value is None or value == "":
            return np.nan
        return float(str(value).replace(",", "").strip())
    except Exception:
        return np.nan


def get_json(url, retries=3, timeout=30):
    last_error = None
    for attempt in range(retries):
        try:
            response = requests.get(url, headers=HEADERS, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except Exception as error:
            last_error = error
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("Request failed: " + url + " | " + str(last_error))


def norm_code(value):
    if value is None:
        return ""
    return str(value).strip()

def format_market_date(value):
    """Normalize TWSE/TPEx ROC or Gregorian date strings for report transparency."""
    if value is None or pd.isna(value):
        return ""
    raw = re.sub(r"\\D", "", str(value))
    if len(raw) == 7:  # ROC yyyMMdd
        year = int(raw[:3]) + 1911
        return f"{year:04d}-{raw[3:5]}-{raw[5:7]}"
    if len(raw) == 8:  # Gregorian yyyyMMdd
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
    return str(value).strip()


def fetch_twse_quotes():
    raw = get_json(TWSE_BASE + "/exchangeReport/STOCK_DAY_ALL")
    rows = []
    for item in raw:
        code = norm_code(item.get("Code"))
        if not re.fullmatch(r"\d{4}", code):
            continue
        rows.append({
            "market": "TWSE",
            "code": code,
            "name": item.get("Name", ""),
            "date": item.get("Date", ""),
            "open": safe_float(item.get("OpeningPrice")),
            "high": safe_float(item.get("HighestPrice")),
            "low": safe_float(item.get("LowestPrice")),
            "close": safe_float(item.get("ClosingPrice")),
            "change": safe_float(item.get("Change")),
            "volume": safe_float(item.get("TradeVolume")),
            "trade_value": safe_float(item.get("TradeValue")),
        })
    return pd.DataFrame(rows)


def fetch_tpex_quotes():
    raw = get_json(TPEX_BASE + "/tpex_mainboard_daily_close_quotes")
    rows = []
    for item in raw:
        code = norm_code(
            item.get("SecuritiesCompanyCode")
            or item.get("Code")
        )
        if not re.fullmatch(r"\d{4}", code):
            continue
        rows.append({
            "market": "TPEx",
            "code": code,
            "name": item.get("CompanyName") or item.get("Name") or "",
            "date": item.get("Date") or "",
            "open": safe_float(item.get("Open")),
            "high": safe_float(item.get("High")),
            "low": safe_float(item.get("Low")),
            "close": safe_float(item.get("Close")),
            "change": safe_float(item.get("Change")),
            "volume": safe_float(item.get("TradingShares")),
            "trade_value": safe_float(item.get("TransactionAmount")),
        })
    return pd.DataFrame(rows)
def fetch_history(symbol):
    url = YAHOO_CHART.format(symbol=quote(symbol))
    raw = get_json(url)
    result = raw.get("chart", {}).get("result")
    if not result:
        return pd.DataFrame()

    meta = result[0].get("meta", {})
    timestamps = result[0].get("timestamp", [])
    quote = result[0].get("indicators", {}).get("quote", [{}])[0]
    close = quote.get("close", [])
    high = quote.get("high", [])
    low = quote.get("low", [])
    volume = quote.get("volume", [])
    rows = []
    for i, timestamp in enumerate(timestamps):
        if i >= len(close) or close[i] is None:
            continue
        rows.append({
            "date": datetime.fromtimestamp(timestamp).date(),
            "close": safe_float(close[i]),
            "high": safe_float(high[i]) if i < len(high) else np.nan,
            "low": safe_float(low[i]) if i < len(low) else np.nan,
            "volume": safe_float(volume[i]) if i < len(volume) else np.nan,
        })

    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame

    frame["sma20"] = frame["close"].rolling(20).mean()
    frame["sma60"] = frame["close"].rolling(60).mean()
    frame["sma120"] = frame["close"].rolling(120).mean()
    delta = frame["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    frame["rsi14"] = 100 - (100 / (1 + rs))

    ema12 = frame["close"].ewm(span=12, adjust=False).mean()
    ema26 = frame["close"].ewm(span=26, adjust=False).mean()
    frame["macd"] = ema12 - ema26
    frame["signal"] = frame["macd"].ewm(span=9, adjust=False).mean()
    frame["hist"] = frame["macd"] - frame["signal"]

    rolling_mean = frame["close"].rolling(20).mean()
    rolling_std = frame["close"].rolling(20).std()
    frame["bb_upper"] = rolling_mean + 2 * rolling_std
    frame["bb_lower"] = rolling_mean - 2 * rolling_std

    return frame
def add_technical_signals(frame):
    if frame.empty:
        return frame

    frame["trend_up"] = (
        frame["close"] > frame["sma20"]
    ) & (
        frame["sma20"] > frame["sma60"]
    )

    frame["volume_surge"] = (
        frame["volume"]
        > frame["volume"].rolling(20).mean() * 1.5
    )

    frame["breakout"] = (
        frame["close"]
        >= frame["close"].rolling(20).max().shift(1)
    )

    frame["macd_cross_up"] = (
        (frame["macd"] > frame["signal"])
        & (frame["macd"].shift(1) <= frame["signal"].shift(1))
    )

    frame["bb_squeeze"] = (
        (frame["bb_upper"] - frame["bb_lower"])
        < (
            (frame["bb_upper"] - frame["bb_lower"]).rolling(20).mean()
            * 0.8
        )
    )

    frame["pullback_to_ma20"] = (
        (frame["low"] <= frame["sma20"] * 1.02)
        & (frame["close"] > frame["sma20"])
    )

    return frame


def load_stock_pool():
    """Load the user's exact 178-stock watchlist; codes are the unique keys."""
    path = ROOT / "data" / "stock_pool.csv"
    pool = pd.read_csv(path, dtype={"code": str})
    pool["code"] = pool["code"].str.strip().str.zfill(4)
    pool["name"] = pool["name"].astype(str).str.strip()
    if len(pool) != 178 or pool["code"].nunique() != 178:
        raise ValueError(f"股池檔案應為178檔且代碼不可重複；實際 {len(pool)} rows / {pool['code'].nunique()} unique")
    return pool


def build_report():
    """Scan only the user's 178 stocks; missing P v2.0 evidence never passes."""
    errors = []
    frames = []
    pool = load_stock_pool()
    for label, loader in (("TWSE", fetch_twse_quotes), ("TPEx", fetch_tpex_quotes)):
        try:
            data = loader()
            if not data.empty:
                frames.append(data)
        except Exception as exc:
            errors.append(f"{label}: {type(exc).__name__}: {exc}")

    if not frames:
        raise RuntimeError("Both exchange quote sources failed: " + " | ".join(errors))

    all_quotes = pd.concat(frames, ignore_index=True)
    all_quotes["code"] = all_quotes["code"].astype(str).str.zfill(4)
    all_quotes["close"] = pd.to_numeric(all_quotes["close"], errors="coerce")
    all_quotes["trade_value"] = pd.to_numeric(all_quotes["trade_value"], errors="coerce")
    all_quotes["volume"] = pd.to_numeric(all_quotes["volume"], errors="coerce")

    quotes = pool.merge(all_quotes, on="code", how="left", suffixes=("_pool", ""))
    quotes["name"] = quotes["name"].fillna(quotes["name_pool"])
    quotes["quote_available"] = quotes["close"].notna()
    quotes["price_range_ok"] = quotes["close"].between(MIN_PRICE, MAX_PRICE)
    # This is a one-day turnover proxy only; it is NOT the required 5-day average.
    quotes["single_day_trade_value_ok"] = quotes["trade_value"] >= MIN_TRADE_VALUE
    quotes["basic_filter_pass"] = quotes["quote_available"] & quotes["price_range_ok"] & quotes["single_day_trade_value_ok"]

    # P v2.0 weights are recorded explicitly. Scores requiring verified fundamentals,
    # institutional/margin data, market/sector context and execution levels remain NA.
    # This avoids turning unavailable evidence into a passing score.
    score_columns = {
        "market_sector_score_15": np.nan,
        "fundamentals_drop_reason_score_15": np.nan,
        "chips_score_20": np.nan,
        "price_volume_score_25": np.nan,
        "technical_score_10": np.nan,
        "risk_reward_execution_score_15": np.nan,
        "total_score_100": np.nan,
    }
    for col, value in score_columns.items():
        quotes[col] = value

    quotes["hard_veto"] = "未完成：重大利空/財報事件/處置股/指數系統風險/壓力位風報比需核驗"
    quotes["missing_data"] = (
        "法人買賣超5/10日、融資融券5日、主力/大戶、EPS近四季、"
        "基本面下跌原因、產業強弱、事件日曆、壓力位/停損與成本後風報比未完成"
    )
    quotes["decision"] = "資料不足，不列正式候選"
    quotes["data_status"] = np.where(
        quotes["basic_filter_pass"],
        "僅通過股池行情/價格/流動性初篩，非P v2.0合格",
        "未通過行情/價格/流動性初篩或報價缺失"
    )
    quotes = quotes.sort_values(["basic_filter_pass", "trade_value"], ascending=[False, False], na_position="last")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    quotes.to_csv(REPORT_DIR / "market_snapshot.csv", index=False, encoding="utf-8-sig")
    quotes.to_csv(REPORT_DIR / "candidates.csv", index=False, encoding="utf-8-sig")

    quote_count = int(quotes["quote_available"].sum())
    basic_count = int(quotes["basic_filter_pass"].sum())
    quote_dates = sorted({format_market_date(v) for v in quotes.loc[quotes["quote_available"], "date"] if format_market_date(v)})
    latest_quote_date = quote_dates[-1] if quote_dates else "無可用日期"
    lines = [
        "# 台股178檔股池掃描報告（P v2.0資料接線版）", "",
        f"- 報告產生時間：{datetime.now().isoformat(timespec='seconds')}",
        f"- 行情資料日期：{latest_quote_date}",
        f"- 報價日期分布：{', '.join(quote_dates) if quote_dates else '無'}",
        f"- 股池筆數：{len(pool)}；唯一代碼：{pool['code'].nunique()}",
        f"- 成功取得報價：{quote_count}/178",
        f"- 通過價格10–200元及單日成交金額至少3,000萬元初篩：{basic_count}",
        "- P v2.0正式評分：暫不產生總分/買進名單；缺少的籌碼、基本面及風報比資料不以猜測補值。",
        "- P v2.0權重：市場/產業15、基本面與下跌原因15、籌碼20、價量25、技術10、風險報酬與執行15。",
        "- 注意：本次初篩只檢查最近交易日單日成交金額至少3,000萬元；尚未計算5日平均成交金額，不能視為P v2.0流動性正式通過。",
        "- 不輸出買進指令；正式合格數目前為0（資料尚未齊備）。", "",
        "## 資料來源與限制",
        "- 即時/最近交易日快照：TWSE OpenAPI、TPEx OpenAPI。",
        "- 目前程式尚未接入完整法人5/10日、融資5日、主力/大戶、EPS近四季、產業強弱、重大事件與成本後風報比資料。",
        "- Yahoo Finance歷史K線尚未納入本輪正式評分；技術10分暫留空，不以缺值當通過。",
        *([f"- API錯誤：{e}" for e in errors] if errors else ["- 本次行情端點請求未回報錯誤。"]),
        "", "## 股池行情初篩清單", "",
        "|代碼|名稱|收盤|成交金額(元)|初篩|總分|判定|",
        "|---:|---|---:|---:|---|---:|---|"
    ]
    for _, row in quotes.iterrows():
        def fmt(v):
            return "" if pd.isna(v) else str(v)
        lines.append(
            f"|{row['code']}|{row['name']}|{fmt(row.get('close'))}|"
            f"{fmt(row.get('trade_value'))}|{'通過' if row['basic_filter_pass'] else '未通過/缺資料'}||{row['decision']}|"
        )
    (REPORT_DIR / "latest_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    coverage = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "latest_quote_date": latest_quote_date,
        "quote_dates": quote_dates,
        "stock_pool_rows": int(len(pool)),
        "stock_pool_unique_codes": int(pool["code"].nunique()),
        "quote_rows": quote_count,
        "basic_filter_pass": basic_count,
        "single_day_trade_value_threshold": MIN_TRADE_VALUE,
        "five_day_average_trade_value_verified": False,
        "formal_pv2_pass": 0,
        "formal_pv2_enabled": False,
        "score_weights": {"market_sector": 15, "fundamentals_drop_reason": 15, "chips": 20, "price_volume": 25, "technical": 10, "risk_reward_execution": 15},
        "missing_modules": ["institutional_5d_10d", "margin_5d", "major_holders", "eps_4q", "fundamental_drop_reason", "sector_strength", "event_calendar", "resistance_stop_cost_adjusted_rr"],
        "errors": errors,
        "note": "178-stock pool is wired. Basic liquidity screen uses single-day turnover only; 5-day average is not verified. Full P v2.0 scores remain disabled until missing evidence modules are implemented and validated."
    }
    (REPORT_DIR / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(coverage, ensure_ascii=False))
    return coverage

if __name__ == "__main__":
    build_report()

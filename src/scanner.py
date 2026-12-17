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
MIN_TRADE_VALUE = 300000000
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


def build_report():
    """Run a conservative market snapshot scan and write auditable reports."""
    errors = []
    frames = []
    for label, loader in (("TWSE", fetch_twse_quotes), ("TPEx", fetch_tpex_quotes)):
        try:
            data = loader()
            if not data.empty:
                frames.append(data)
        except Exception as exc:
            errors.append(f"{label}: {type(exc).__name__}: {exc}")

    if not frames:
        raise RuntimeError("Both exchange quote sources failed: " + " | ".join(errors))

    quotes = pd.concat(frames, ignore_index=True)
    quotes["code"] = quotes["code"].astype(str).str.zfill(4)
    quotes["close"] = pd.to_numeric(quotes["close"], errors="coerce")
    quotes["trade_value"] = pd.to_numeric(quotes["trade_value"], errors="coerce")
    quotes["volume"] = pd.to_numeric(quotes["volume"], errors="coerce")
    quotes["data_status"] = "資料不足：尚未整合178檔股池及P v2.0完整籌碼資料"
    quotes["score"] = np.nan
    quotes["decision"] = "不列入正式候選"

    # Only label basic quote eligibility; never represent this as the user's full score.
    eligible = (
        quotes["close"].between(MIN_PRICE, MAX_PRICE)
        & (quotes["trade_value"] >= MIN_TRADE_VALUE)
    )
    quotes.loc[eligible, "data_status"] = "僅通過價格與成交金額初篩；非P v2.0合格"
    quotes = quotes.sort_values(["trade_value"], ascending=False, na_position="last")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = REPORT_DIR / "market_snapshot.csv"
    quotes.to_csv(csv_path, index=False, encoding="utf-8-sig")

    summary = [
        "# 台股市場快照掃描報告",
        "",
        f"- 執行時間：{datetime.now().isoformat(timespec='seconds')}",
        f"- 成功取得行情筆數：{len(quotes)}",
        f"- 價格及成交金額初篩筆數：{int(eligible.sum())}",
        "- 正式P v2.0候選：0（股池及完整籌碼評分尚未整合，禁止誤報）",
        "- 本報告不是買進建議。",
        "",
        "## 資料來源狀態",
        *([f"- 錯誤：{e}" for e in errors] if errors else ["- TWSE/TPEx 行情端點均回應成功。"]),
        "",
        "## 前20筆成交金額快照",
        "",
        "|市場|代碼|名稱|收盤|成交金額|資料狀態|",
        "|---|---:|---|---:|---:|---|",
    ]
    for _, row in quotes.head(20).iterrows():
        def fmt(v):
            return "" if pd.isna(v) else str(v)
        summary.append(
            f"|{row.get('market','')}|{row.get('code','')}|{row.get('name','')}|"
            f"{fmt(row.get('close'))}|{fmt(row.get('trade_value'))}|{row.get('data_status','')}|"
        )
    (REPORT_DIR / "latest_report.md").write_text("\\n".join(summary) + "\\n", encoding="utf-8")
    coverage = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "quote_rows": int(len(quotes)),
        "basic_filter_pass": int(eligible.sum()),
        "formal_pv2_pass": 0,
        "formal_pv2_enabled": False,
        "errors": errors,
        "note": "178-stock pool and complete P v2.0 scoring are not yet wired; no formal picks are emitted."
    }
    (REPORT_DIR / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(coverage, ensure_ascii=False))
    return coverage


if __name__ == "__main__":
    build_report()

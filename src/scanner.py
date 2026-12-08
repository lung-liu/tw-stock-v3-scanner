# -*- coding: utf-8 -*-
"""
台股 V4.0 全市場掃描器
- GitHub Actions 每日自動執行
- TWSE / TPEx 官方 OpenAPI 為主要資料來源
- Yahoo Finance 僅作歷史 K 線輔助來源
- 只輸出觀察候選，不自動下單
"""

import json
import os
import re
import time
from datetime import datetime, timedelta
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

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
    )
}

MAX_CANDIDATES = 3
MIN_PRICE = 10.0
MAX_PRICE = 200.0
MIN_TRADE_VALUE = 300_000_000  # 3 億元
MAX_SINGLE_POSITION = 60_000
MAX_SINGLE_LOSS = 4_000

RISK_KEYWORDS = [
    "現金增資", "現增", "私募", "減資", "重編", "重述",
    "重大訊息", "訴訟", "假處分", "停牌", "停止買賣",
    "財務報告", "內部控制", "違約交割"
]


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
            response = requests.get(
                url,
                headers=REQUEST_HEADERS,
                timeout=timeout,
            )
            response.raise_for_status()
            return response.json()
        except Exception as error:
            last_error = error
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Request failed: {url} | {last_error}")


def normalize_stock_code(value):
    if value is None:
        return ""
    return str(value).strip().zfill(4)


def fetch_twse_daily_quotes():
    url = f"{TWSE_BASE}/exchangeReport/STOCK_DAY_ALL"
    raw = get_json(url)
    rows = []

    for item in raw:
        code = normalize_stock_code(item.get("Code"))
        if not code or not re.fullmatch(r"\d{4}", code):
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


def fetch_tpex_daily_quotes():
    url = f"{TPEX_BASE}/tpex_mainboard_daily_close_quotes"
    raw = get_json(url)
    rows = []

    for item in raw:
        code = normalize_stock_code(item.get("SecuritiesCompanyOrForeignBondCode")
                                    or item.get("SecuritiesCode")
                                    or item.get("Code"))

        if not code or not re.fullmatch(r"\d{4}", code):
            continue

        rows.append({
            "market": "TPEx",
            "code": code,
            "name": item.get("CompanyName") or item.get("Name") or "",
            "date": item.get("Date") or item.get("TradeDate") or "",
            "open": safe_float(item.get("Open") or item.get("OpeningPrice")),
            "high": safe_float(item.get("High") or item.get("HighestPrice")),
            "low": safe_float(item.get("Low") or item.get("LowestPrice")),
            "close": safe_float(item.get("Close") or item.get("ClosingPrice")),
            "change": safe_float(item.get("Change")),
            "volume": safe_float(item.get("TradeVolume") or item.get("TradingVolume")),
            "trade_value": safe_float(item.get("TradeValue") or item.get("TradingValue")),
        })

    return pd.DataFrame(rows)


def fetch_twse_institutional():
    """
    TWSE 上市股票三大法人買賣超。
    官方 OpenAPI 未提供與 T86 完全一致的單一 JSON 端點時，
    程式會記錄為資料不足，而不是虛構資料。
    """
    candidates = [
        f"{TWSE_BASE}/exchangeReport/FMTQIK",
        "https://data.twse.com.tw/rapist/20260101/fund/T86.json",
    ]

    for url in candidates:
        try:
            raw = get_json(url)
            if not raw:
                continue

            rows = []
            for item in raw:
                code = normalize_stock_code(
                    item.get("股票代號")
                    or item.get("Code")
                    or item.get("stockNo")
                )
                if not code:
                    continue

                foreign = safe_float(
                    item.get("外資及陸資買賣超股數")
                    or item.get("ForeignInvestorNetBuySell")
                )
                trust = safe_float(
                    item.get("投信買賣超股數")
                    

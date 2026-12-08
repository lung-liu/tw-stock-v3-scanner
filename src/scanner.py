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

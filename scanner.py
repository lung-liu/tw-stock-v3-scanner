#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Taiwan Stock V3 scanner - conservative starter.
Official snapshots: TWSE/TPEx. Historical technicals: Yahoo Finance.
Missing or unverified fields remain missing and fail the strict pass.
"""
from __future__ import annotations
import os, re, json, time, math, traceback
from datetime import datetime, timezone, timedelta
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import pandas as pd
import numpy as np

TWSE = "https://openapi.twse.com.tw/v1"
TPEX = "https://www.tpex.org.tw/openapi/v1"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart"
OUT = Path("reports")
OUT.mkdir(exist_ok=True)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 TaiwanStockV3Scanner/1.0 contact: public-data-user"})

def get_json(url, timeout=25):
    r = SESSION.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()

def first(row, aliases):
    for k in aliases:
        if k in row and row[k] not in (None, "", "-", "－", "N/A"):
            return row[k]
    # fuzzy key lookup
    keys = {str(k).replace(" ", "").lower(): k for k in row}
    for a in aliases:
        ak = a.replace(" ", "").lower()
        for nk, original in keys.items():
            if ak == nk or ak in nk:
                v = row[original]
                if v not in (None, "", "-", "－", "N/A"):
                    return v
    return None

def num(v):
    if v is None: return None
    s = str(v).replace(",", "").replace("%", "").replace("％", "").strip()
    if s in ("", "-", "－", "N/A", "None"): return None
    try: return float(s)
    except: return None

def normalize_code(v):
    if v is None: return None
    s = str(v).strip()
    m = re.search(r"\b(\d{4,6})\b", s)
    return m.group(1) if m else None

def fetch_endpoint(url, label, errors):
    try:
        data = get_json(url)
        if isinstance(data, dict):
            # Some endpoints wrap rows
            for k in ("data", "result", "aaData", "rows"):
                if isinstance(data.get(k), list):
                    data = data[k]; break
        if not isinstance(data, list):
            raise ValueError(f"unexpected response: {type(data).__name__}")
        return data
    except Exception as e:
        errors.append(f"{label}: {type(e).__name__}: {e}")
        return []

def parse_universe(rows, market):
    out = {}
    for r in rows:
        code = normalize_code(first(r, ["公司代號","SecuritiesCompanyCode","Code","代號","股票代號"]))
        name = first(r, ["公司名稱","CompanyName","Name","名稱"])
        if code and name:
            out[code] = {"code":code, "name":str(name).strip(), "market":market}
    return out

def parse_quotes(rows, market):
    out = {}
    for r in rows:
        code = normalize_code(first(r, [
            "Code", "SecuritiesCompanyCode", "股票代號",
            "代號", "公司代號", "證券代號"
        ]))
        if not code:
            continue

        close = num(first(r, [
            "ClosingPrice", "Close", "收盤價", "收盤"
        ]))
        high = num(first(r, [
            "HighestPrice", "High", "最高價", "最高"
        ]))
        low = num(first(r, [
            "LowestPrice", "Low", "最低價", "最低"
        ]))
        opn = num(first(r, [
            "OpeningPrice", "Open", "開盤價", "開盤"
        ]))
        vol = num(first(r, [
            "TradeVolume", "TradingShares", "成交股數",
            "成交股數(股)", "成交量", "Volume"
        ]))
        value = num(first(r, [
            "TradeValue", "TransactionAmount",
            "成交金額(元)", "成交金額", "成交值"
        ]))
        name = first(r, [
            "Name", "CompanyName", "公司名稱", "名稱"
        ])

        if close and close > 0:
            out[code] = {
                "code": code,
                "name": str(name or code),
                "market": market,
                "close": close,
                "open": opn,
                "high": high,
                "low": low,
                "volume": vol,
                "trade_value": value
            }
    return out

def parse_valuation(rows):
    out = {}
    for r in rows:
        code = normalize_code(first(r, [
            "Code", "公司代號", "證券代號", "代號",
            "SecuritiesCompanyCode"
        ]))
        if not code:
            continue

        pe = num(first(r, [
            "PEratio", "PERatio", "本益比", "益本比",
            "PriceEarningRatio"
        ]))

        dy = num(first(r, [
            "DividendYield", "殖利率", "現金殖利率",
            "YieldRatio"
        ]))

        out[code] = {
            "pe": pe,
            "dividend_yield": dy
        }
    return out

def parse_revenue(rows):
    out = {}
    for r in rows:
        code = normalize_code(first(r, ["公司代號","SecuritiesCompanyCode","Code","公司代碼"]))
        if not code: continue
        yoy = num(first(r, ["去年同月增減(%)","營業收入-去年同月增減(%)","年增率","YoY","yoy","去年同月增減"]))
        mom = num(first(r, ["上月比較增減(%)","營業收入-上月比較增減(%)","月增率","MoM","mom","上月比較增減"]))
        month = first(r, ["資料年月","年月","營業收入-月份","Month","月份"])
        # If official table provides current/last-year revenue but no percentage, calculate.
        cur = num(first(r, ["當月營收","營業收入-當月營收","本月營收"]))
        prev_year = num(first(r, ["去年同月營收","營業收入-去年同月營收"]))
        prev_month = num(first(r, ["上月營收","營業收入-上月營收"]))
        if yoy is None and cur is not None and prev_year not in (None,0):
            yoy = (cur / prev_year - 1) * 100
        if mom is None and cur is not None and prev_month not in (None,0):
            mom = (cur / prev_month - 1) * 100
        out[code] = {"revenue_yoy":yoy,"revenue_mom":mom,"revenue_month":str(month or "")}
    return out

def yahoo_history(code, market):
    suffix = ".TW" if market == "上市" else ".TWO"
    url = f"{YAHOO}/{code}{suffix}?range=1y&interval=1d"
    try:
        j = get_json(url, timeout=20)
        result = j["chart"]["result"][0]
        q = result["indicators"]["quote"][0]
        df = pd.DataFrame({"close":q.get("close",[]),"high":q.get("high",[]),"low":q.get("low",[])})
        df = df.dropna()
        if len(df) < 60: return None
        return df
    except:
        return None

def technical(df, current):
    c = df["close"].astype(float)
    h = df["high"].astype(float)
    l = df["low"].astype(float)

    ma20 = c.tail(20).mean() if len(c) >= 20 else None
    ma60 = c.tail(60).mean() if len(c) >= 60 else None
    ma240 = c.tail(240).mean() if len(c) >= 240 else None

    if len(df) >= 6:
        previous5_low = float(l.iloc[-6:-1].min())
        today_low = float(l.iloc[-1])
        no_new_low = today_low >= previous5_low
    else:
        previous5_low = None
        no_new_low = None

    prev_close = c.shift(1)
    tr = pd.concat([
        h - l,
        (h - prev_close).abs(),
        (l - prev_close).abs()
    ], axis=1).max(axis=1)

    atr14 = tr.tail(14).mean() if len(tr) >= 14 else None

    below20 = (
        (ma20 - current) / ma20 * 100
        if ma20 is not None and ma20 > 0
        else None
    )

    return {
        "ma20": ma20,
        "ma60": ma60,
        "ma240": ma240,
        "atr14": atr14,
        "recent5_low": previous5_low,
        "below_ma20_pct": below20,
        "no_new_low_5d": no_new_low
    }
def main():
    errors=[]
    # Official public endpoints (no API key)
    tw_univ = fetch_endpoint(f"{TWSE}/opendata/t187ap03_L","TWSE company master",errors)
    tp_univ = fetch_endpoint(f"{TPEX}/mopsfin_t187ap03_O","TPEx company master",errors)
    tw_quote = fetch_endpoint(f"{TWSE}/exchangeReport/STOCK_DAY_ALL","TWSE daily quotes",errors)
    tp_quote = fetch_endpoint(f"{TPEX}/tpex_mainboard_daily_close_quotes","TPEx daily quotes",errors)
    tw_pe = fetch_endpoint(f"{TWSE}/exchangeReport/BWIBBU_ALL","TWSE PE/yield",errors)
    tp_pe = fetch_endpoint(f"{TPEX}/tpex_mainboard_peratio_analysis","TPEx PE/yield",errors)
    tw_rev = fetch_endpoint(f"{TWSE}/opendata/t187ap05_L","TWSE monthly revenue",errors)
    tp_rev = fetch_endpoint(f"{TPEX}/mopsfin_t187ap05_O","TPEx monthly revenue",errors)

    universe={}
    universe.update(parse_universe(tw_univ,"上市"))
    universe.update(parse_universe(tp_univ,"上櫃"))
    quotes={}
    quotes.update(parse_quotes(tw_quote,"上市"))
    quotes.update(parse_quotes(tp_quote,"上櫃"))
    vals=parse_valuation(tw_pe); vals.update(parse_valuation(tp_pe))
    revs=parse_revenue(tw_rev); revs.update(parse_revenue(tp_rev))

    # Prefer actual quote names; universe is the authoritative ordinary-company master.
        rows=[]
    for code, u in universe.items():
        q=quotes.get(code)
        if not q: continue
        q["name"]=u["name"]; q["market"]=u["market"]
        q.update(vals.get(code,{})); q.update(revs.get(code,{}))
        rows.append(q)
    base=pd.DataFrame(rows)
    if base.empty:
        raise RuntimeError("No joined quote rows. Check API endpoints/field mappings.")

    # Liquidity/price/value hard gates.
    base["turnover_ok"] = base["close"].between(10,200) & (base["trade_value"].fillna(0)>=300_000_000)
    base["pe_ok"] = base["pe"].between(0.01,18)
    base["yield_ok"] = base["dividend_yield"]>=3
    base["revenue_ok"] = base["revenue_yoy"]>0
    pre = base[base["turnover_ok"] & base["pe_ok"] & base["yield_ok"] & base["revenue_ok"]].copy()

    # Pull one-year technical history only for the pre-screened pool to keep free endpoints reasonable.
    tech_by_code={}
    with ThreadPoolExecutor(max_workers=6) as ex:
        fut={ex.submit(yahoo_history,r.code,r.market):r.code for r in pre.itertuples()}
        for f in as_completed(fut):
            code=fut[f]
            try:
                df=f.result()
                if df is not None:
                    current=float(pre.loc[pre.code==code,"close"].iloc[0])
                    tech_by_code[code]=technical(df,current)
            except: pass

    enriched=[]
    for r in pre.to_dict("records"):
        t=tech_by_code.get(r["code"],{})
        r.update(t)
        price=r["close"]
        # V3 pattern classification; missing institutional/fundamental verification is not assumed.
        pattern=[]
        if t.get("ma60") and price>t["ma60"] and t.get("no_new_low_5d"):
            pattern.append("初步止跌觀察")
        if t.get("ma20") and t.get("below_ma20_pct") is not None and t["below_ma20_pct"]>=6:
            pattern.append("乖離超跌觀察")
        r["pattern"]="、".join(pattern) if pattern else "未確認"
        # EPS/inst/margin/odd-lot checks are intentionally pending until source adapters are verified.
        r["eps_verified"]=False
        r["institutional_5d_verified"]=False
        r["margin_5d_verified"]=False
        r["strict_pass"]=False
        r["missing"]="EPS四季、法人5日/10日、融資5日、零股量尚未完成官方歷史資料核對"
        enriched.append(r)

    cand=pd.DataFrame(enriched)
    if not cand.empty:
        cand=cand.sort_values(["trade_value","dividend_yield"],ascending=[False,False])
    # Coverage and explicit data-quality disclosure
    tw_count=len(parse_universe(tw_univ,"上市"))
    tp_count=len(parse_universe(tp_univ,"上櫃"))
    coverage={
        "run_time_taipei":datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "universe_listed":tw_count,"universe_otc":tp_count,"universe_total":tw_count+tp_count,
        "joined_quote_rows":len(base),"quote_coverage_pct":round(100*len(base)/max(1,tw_count+tp_count),2),
        "first_screen_rows":len(pre),"technical_history_rows":len(tech_by_code),
        "strict_pass_rows":0,
        "strict_pass_reason":"目前 EPS 四季、法人5/10日、融資5日及零股量未全部完成來源核對；不把缺值當通過。",
        "api_errors":errors
    }
    (OUT/"coverage.json").write_text(json.dumps(coverage,ensure_ascii=False,indent=2),encoding="utf-8")
    base.to_csv(OUT/"universe_joined.csv",index=False,encoding="utf-8-sig")
    if not cand.empty:
        cand.to_csv(OUT/"candidates.csv",index=False,encoding="utf-8-sig")
    else:
        pd.DataFrame().to_csv(OUT/"candidates.csv",index=False,encoding="utf-8-sig")

    lines=[]
    lines += ["# 台股 V3.0 每日全市場掃描報告","",
      f"- 執行時間（台北）：{coverage['run_time_taipei']}",
      f"- 上市公司主檔筆數：{tw_count}",
      f"- 上櫃公司主檔筆數：{tp_count}",
      f"- 合計主檔筆數：{tw_count+tp_count}",
      f"- 成功合併最新行情：{len(base)}（覆蓋率 {coverage['quote_coverage_pct']}%）",
      f"- 第一輪基本條件候選：{len(pre)}",
      f"- 成功取得至少60日技術資料：{len(tech_by_code)}",
      "- **V3.0正式合格：0 檔（保守規則；不是代表市場沒有機會）**",
      "",
      "## 為何目前不會給正式買進名單",
      "EPS近四季、法人5/10日累計、融資5日變化、零股日均量尚未全部完成官方歷史資料適配。缺資料一律不視為通過。",
      "",
      "## 第一輪候選（僅供人工核實，不是買進名單）"]
    if not cand.empty:
        for r in cand.head(20).to_dict("records"):
            lines.append(f"- **{r['code']} {r['name']}**（{r['market']}）：收盤 {r['close']}, 成交金額 {r.get('trade_value')}, PE {r.get('pe')}, 殖利率 {r.get('dividend_yield')}%, 營收YoY {r.get('revenue_yoy')}%, 型態：{r.get('pattern')}")
    else:
        lines.append("- 無候選或官方資料欄位尚未成功對應。")
    lines += ["","## API錯誤 / 缺漏"]
    lines += [f"- {e}" for e in errors] if errors else ["- 本次端點請求未回報錯誤。"]
    lines += ["","## 重要限制",
      "- 最新官方快照可能不是同一資料日期；需以各端點出表日期再核對。",
      "- Yahoo Finance 歷史K線為第三方資料，與官方成交資料可能有差異。",
      "- 本報告不是投資建議；正式下單前須人工確認交易日、價格、停牌/處置狀態及成本。"]
    (OUT/"latest_report.md").write_text("\n".join(lines),encoding="utf-8")
    print("\n".join(lines[:18]))
    print("Coverage:",json.dumps(coverage,ensure_ascii=False))

if __name__=="__main__":
    main()

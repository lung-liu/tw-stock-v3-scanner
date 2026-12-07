# 台股 V3.0 全市場掃描器（Android + 免費方案）

這是一個可放在 GitHub 上由 GitHub Actions 每個交易日自動執行的掃描器模板。
你只需要用 Android 手機的瀏覽器查看 GitHub 報告；不必每天下載 CSV。

## 重要：目前版本的能力邊界

本專案採「官方快照 + Yahoo Finance 歷史K線」：
- 股票名單、最新行情、PE/殖利率、月營收：優先使用 TWSE / TPEx 官方免費 OpenAPI。
- 歷史日K、均線、ATR：使用 Yahoo Finance 公開行情介面（非交易所官方來源）。
- 融資、法人多日累計、EPS跨產業完整覆蓋：官方資料端點欄位與歷史查詢方式尚需逐項驗證；目前會把缺漏標成 `資料不足`，不會假裝通過。
- 因此它是可自動執行的 **V3.0 掃描器起始版**，不是已經驗證所有硬條件的最終量化系統。第一次部署後，必須看 `coverage.json` 的資料覆蓋率。

## Android 使用方式（一次性設定）

1. 用 Android Chrome 開啟 https://github.com 並登入/註冊免費帳號。
2. 點右上角 `+` → `New repository`。
3. Repository name 輸入 `tw-stock-v3-scanner`，選 `Public`，勾選 `Add a README file`，建立。
4. 進入新 repository，點 `Add file` → `Upload files`。
5. 把本 ZIP 解壓縮後，將裡面的所有檔案/資料夾上傳到 repository 根目錄（注意要包含 `.github/workflows/daily.yml`）。
6. 點 `Commit changes`。
7. 到 repository 的 `Actions` 頁籤，若出現 workflow disabled，按 `Enable workflow`。
8. 到 `Actions` → `台股 V3.0 每日掃描` → `Run workflow`，手動跑第一次。
9. 執行完成後，到 repository 的 `reports/` 資料夾看 `latest_report.md`、`candidates.csv`、`coverage.json`。

GitHub Actions 排程設為台灣時間平日 18:45 左右（UTC 10:45）。GitHub 排程可能延遲，不保證準時。
免費 GitHub 帳號的公開 repository Actions 有免費額度；若遇到額度或排程限制，以 GitHub 當下政策為準。

## 每日查看

手機開啟你的 repository → `reports/latest_report.md`。
也可以在 Actions 頁籤查看最近一次執行成功/失敗。

## V3.0 目前的保守規則

- 價格 10–200 元、成交金額至少 3 億。
- PE 0–18、殖利率至少 3%。
- 月營收年增率大於 0。
- 技術型態需符合抗跌、超跌或初步止跌其中之一。
- 未驗證 EPS、法人5日/10日、融資5日、零股量等資料，不視為正式通過。
- 每檔上限 60,000 元、單筆最大風險 4,000 元；停損與目標價供研究參考，需人工確認。
- 最多輸出兩檔「待核實觀察候選」，不是自動買進指令。

## 資料來源

- TWSE OpenAPI: https://openapi.twse.com.tw/
- TPEx OpenAPI: https://www.tpex.org.tw/openapi/
- MOPS: https://mops.twse.com.tw/
- Yahoo Finance chart data: https://query1.finance.yahoo.com/

## 注意

1. 官方 OpenAPI 欄位名稱或路徑變動時，程式會把錯誤記錄在報告中。
2. 首次執行需確認上市/上櫃筆數是否合理、日期是否相同、報價是否與官方網站一致。
3. 不能把缺漏欄位當作 0，也不能把未公告股利當成已確認股利。
4. 本程式不會下單，也不會連接券商帳戶。

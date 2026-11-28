# 主動式 ETF 買賣追蹤

每天抓取各投信官網公告的主動式 ETF 持股,比對前後兩日推算經理人的買入與賣出,並產生網頁。

- `python app.py`:在本機開啟介面(可按「更新資料」)
- `python run.py daily`:抓最新持股與股價,產生 `site/index.html`
- `python run.py backfill`:回補歷史持股
- `python run.py prices`:回補各 ETF 歷史收盤價

GitHub Actions 每個交易日晚上自動執行 `daily` 並發佈到 GitHub Pages;資料庫存放在 `data` 分支。

資料來源:各投信官網每日公告之投資組合、臺灣證券交易所與櫃買中心公開行情。
持股異動為推算結果,金額為估計值;僅供研究參考,不構成投資建議。

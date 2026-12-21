# 智慧股票分析與投資決策系統（網站版）

常規網站架構：Python 後端（僅用標準函式庫，不需安裝任何套件）+ HTML/CSS/JavaScript 前端。
後端在伺服器端擷取行情（Yahoo Finance 為主、Stooq 為備援），訪客輸入任意股票代號即可查詢：
台股數字代號（如 2330、6689、0050）、上櫃加 .TWO（如 6488.TWO）、美股英文代號（如 AAPL、NVDA）。

功能：5/20/60/250 日漲跌幅、量比、MA5/20/60、RSI(14)、MACD、布林通道、
年化波動率、最大回撤、規則式趨勢評分與判斷依據、風險提示、四張圖表、文字報告複製/下載。
僅供學習與資訊參考，不構成投資建議。

## 本機執行

```bash
python app.py
# 開啟 http://localhost:8000
```

## 部署到 Render（免費方案）

1. 把這個資料夾推上 GitHub（repo 內容就是本資料夾的檔案）。
2. 到 https://render.com 用 GitHub 帳號登入 → New → Web Service → 選該 repo。
3. 設定：Runtime 選 Python 3；Build Command 留空（或 `echo ok`）；
   Start Command 填 `python app.py`；Instance Type 選 Free。
4. 按 Create Web Service，等部署完成後會得到 `https://<名稱>.onrender.com` 公開連結，
   任何人點開即可使用。免費方案閒置後會休眠，第一次開啟約需等 30–60 秒喚醒。

本資料夾已附 `render.yaml`，也可以在 Render 選 New → Blueprint 直接匯入。

## 部署到 Railway

1. 到 https://railway.app 用 GitHub 登入 → New Project → Deploy from GitHub repo。
2. Start Command 填 `python app.py`（平台自動注入 PORT 環境變數）。
3. 在 Settings → Networking → Generate Domain 取得公開連結。

## 檔案

- `app.py`：後端伺服器與分析邏輯（標準函式庫 only）
- `index.html`：前端頁面（Chart.js 圖表）
- `render.yaml`：Render Blueprint 設定

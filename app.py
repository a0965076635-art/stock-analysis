# -*- coding: utf-8 -*-
"""
智慧股票分析與投資決策系統（網站版）
====================================
常規網站架構：Python 後端（僅用標準函式庫）+ HTML/CSS/JavaScript 前端。
後端在伺服器端擷取行情（Yahoo Finance 為主、Stooq 為備援），
所以訪客在瀏覽器輸入任意股票代號都能查詢，不受瀏覽器跨來源限制。

本機執行：
    python app.py
    開啟 http://localhost:8000

部署（Render / Railway 等平台）：
    Start command: python app.py
    平台會透過環境變數 PORT 指定埠號，本程式會自動讀取。
"""

import csv
import io
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PERIOD_DAYS = {"6mo": 126, "1y": 252, "2y": 504, "5y": 1260}
_cache = {}  # symbol -> (timestamp, rows, source)
CACHE_SECONDS = 600


# ---------------------------------------------------------------- 資料擷取
def normalize_ticker(ticker: str) -> str:
    """台股代號（數字開頭，如 2330、0050、00679B）自動補 .TW；美股原樣保留。"""
    t = ticker.strip().upper()
    if re.fullmatch(r"[0-9][0-9A-Z]*", t):
        return f"{t}.TW"
    return t


def _get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept": "application/json,text/csv,*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_yahoo(symbol: str):
    """Yahoo Finance chart API（伺服器端擷取，無跨來源限制）。抓 5 年供指標暖身。"""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol)
           + "?range=5y&interval=1d&includePrePost=false")
    data = json.loads(_get(url).decode("utf-8"))
    result = (data.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError("Yahoo 查無此代號")
    r = result[0]
    ts = r.get("timestamp") or []
    quote = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    rows = []
    for i, t in enumerate(ts):
        close = (quote.get("close") or [None] * len(ts))[i]
        if close is None:
            continue
        rows.append({
            "date": datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d"),
            "open": (quote.get("open") or [None] * len(ts))[i],
            "high": (quote.get("high") or [None] * len(ts))[i],
            "low": (quote.get("low") or [None] * len(ts))[i],
            "close": close,
            "volume": (quote.get("volume") or [0] * len(ts))[i] or 0,
        })
    if len(rows) < 65:
        raise ValueError("Yahoo 資料筆數不足")
    return rows, "Yahoo Finance"


def fetch_stooq(symbol: str):
    """備援資料源 Stooq（免金鑰 CSV）。"""
    if symbol.endswith(".TW") or symbol.endswith(".TWO"):
        s = symbol.split(".")[0].lower() + ".tw"
    else:
        s = symbol.lower() + ".us"
    text = _get(f"https://stooq.com/q/d/l/?s={s}&i=d", timeout=8).decode("utf-8", "ignore")
    rows = []
    for rec in csv.DictReader(io.StringIO(text)):
        try:
            rows.append({
                "date": rec["Date"], "open": float(rec["Open"]),
                "high": float(rec["High"]), "low": float(rec["Low"]),
                "close": float(rec["Close"]), "volume": float(rec["Volume"] or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    if len(rows) < 65:
        raise ValueError("Stooq 查無此代號")
    return rows[-1400:], "Stooq"


def fetch_rows(symbol: str):
    now = time.time()
    hit = _cache.get(symbol)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1], hit[2]
    errors = []
    for fn in (fetch_yahoo, fetch_stooq):
        try:
            rows, source = fn(symbol)
            rows.sort(key=lambda r: r["date"])
            _cache[symbol] = (now, rows, source)
            return rows, source
        except Exception as e:  # noqa: BLE001 - 備援鏈需要吞掉單一來源錯誤
            errors.append(f"{fn.__name__}: {e}")
    raise ValueError("；".join(errors))


# ---------------------------------------------------------------- 技術指標
def sma(values, n):
    out = [None] * len(values)
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(values, span):
    alpha = 2 / (span + 1)
    out, cur = [], None
    for v in values:
        cur = v if cur is None else alpha * v + (1 - alpha) * cur
        out.append(cur)
    return out


def rsi14(closes):
    out = [None] * len(closes)
    gain = loss = None
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, l = max(d, 0.0), max(-d, 0.0)
        if gain is None:
            gain, loss = g, l
        else:
            gain = gain + (g - gain) / 14
            loss = loss + (l - loss) / 14
        out[i] = 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
    return out


def bollinger(closes, n=20, k=2):
    mid = sma(closes, n)
    upper, lower = [None] * len(closes), [None] * len(closes)
    for i in range(n - 1, len(closes)):
        window = closes[i - n + 1:i + 1]
        var = sum((x - mid[i]) ** 2 for x in window) / (n - 1)  # 樣本標準差，同 pandas
        sd = math.sqrt(var)
        upper[i], lower[i] = mid[i] + k * sd, mid[i] - k * sd
    return upper, lower


def analyze(symbol: str, period: str) -> dict:
    rows, source = fetch_rows(symbol)
    closes = [r["close"] for r in rows]
    volumes = [float(r["volume"] or 0) for r in rows]
    ma5, ma20, ma60 = sma(closes, 5), sma(closes, 20), sma(closes, 60)
    vol_ma20 = sma(volumes, 20)
    rsi = rsi14(closes)
    ema12, ema26 = ema(closes, 12), ema(closes, 26)
    macd = [a - b for a, b in zip(ema12, ema26)]
    macd_signal = ema(macd, 9)
    macd_hist = [a - b for a, b in zip(macd, macd_signal)]
    bb_upper, bb_lower = bollinger(closes)
    returns = [None] + [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]

    i, p = len(rows) - 1, len(rows) - 2
    last = rows[i]
    vol_ratio = volumes[i] / vol_ma20[i] if vol_ma20[i] else None

    score, signals = 0, []

    def add(cond, points, text):
        nonlocal score
        if cond:
            score += points
            signals.append({"points": points, "text": text})

    add(closes[i] > ma20[i], 2, "股價站上 MA20（中期趨勢偏多）")
    add(closes[i] <= ma20[i], -2, "股價跌破 MA20（中期趨勢偏空）")
    add(ma5[i] > ma20[i], 2, "MA5 > MA20（短期均線多頭排列）")
    add(ma5[i] <= ma20[i], -2, "MA5 <= MA20（短期均線空頭排列）")
    add(ma20[i] > ma60[i], 2, "MA20 > MA60（中長期趨勢向上）")
    add(ma20[i] <= ma60[i], -2, "MA20 <= MA60（中長期趨勢向下）")
    add(ma5[p] <= ma20[p] and ma5[i] > ma20[i], 1, "MA5 剛上穿 MA20（黃金交叉）")
    add(ma5[p] >= ma20[p] and ma5[i] < ma20[i], -1, "MA5 剛下穿 MA20（死亡交叉）")
    add(macd[i] > macd_signal[i], 1, "MACD 在訊號線之上（動能偏多）")
    add(macd[i] <= macd_signal[i], -1, "MACD 在訊號線之下（動能偏空）")
    add(50 <= rsi[i] < 70, 1, "RSI 位於 50–70（強勢但未過熱）")
    add(rsi[i] >= 70, -1, "RSI >= 70（短線過熱，留意回檔）")
    add(rsi[i] <= 30, 1, "RSI <= 30（超賣區，可能反彈，但也可能續跌）")
    add(30 < rsi[i] < 50, -1, "RSI 位於 30–50（動能偏弱）")
    if vol_ratio and vol_ratio >= 1.5 and returns[i] > 0:
        add(True, 1, "放量上漲（成交量為均量 1.5 倍以上）")
    if vol_ratio and vol_ratio >= 1.5 and returns[i] < 0:
        add(True, -1, "放量下跌（賣壓沉重）")

    if score >= 5:
        trend = "偏多（上升趨勢明確）"
    elif score >= 2:
        trend = "略偏多"
    elif score <= -5:
        trend = "偏空（下降趨勢明確）"
    elif score <= -2:
        trend = "略偏空"
    else:
        trend = "中性（盤整）"

    valid_returns = [r for r in returns[1:] if r is not None]
    mean_r = sum(valid_returns) / len(valid_returns)
    ann_vol = math.sqrt(sum((r - mean_r) ** 2 for r in valid_returns)
                        / (len(valid_returns) - 1)) * math.sqrt(252)
    peak, max_dd = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        max_dd = min(max_dd, c / peak - 1)

    changes = {}
    for days in (5, 20, 60, 250):
        changes[f"d{days}"] = (closes[i] / closes[i - days] - 1) if i >= days else None

    risks = [f"年化波動率約 {ann_vol:.1%}；期間最大回撤 {max_dd:.1%}。"]
    if ann_vol > 0.4:
        risks.append("波動率偏高，價格起伏大，請留意部位大小與停損。")
    if rsi[i] >= 70:
        risks.append("RSI 過熱，追高風險較高。")
    if closes[i] > bb_upper[i]:
        risks.append("股價突破布林上軌，短線可能過熱。")
    if closes[i] < bb_lower[i]:
        risks.append("股價跌破布林下軌，弱勢或超賣，需觀察是否止跌。")
    risks.append("本系統僅供學習與資訊參考，不構成投資建議；投資前請自行研究並評估風險。")

    n = PERIOD_DAYS.get(period, 252)
    start = max(0, len(rows) - n)

    def series(values):
        return [None if v is None else round(v, 4) for v in values[start:]]

    report_lines = [
        f"股票代號：{symbol}",
        f"資料期間：{rows[start]['date']} ～ {last['date']}（{len(rows) - start} 個交易日）",
        f"最新收盤價：{closes[i]:.2f}（單日漲跌 {returns[i]:+.2%}）",
    ]
    for days, label in [(5, "近 5 日"), (20, "近 20 日"), (60, "近 60 日"), (250, "近 250 日")]:
        if changes[f"d{days}"] is not None:
            report_lines.append(f"{label}漲跌幅：{changes[f'd{days}']:+.2%}")
    if vol_ratio:
        report_lines.append(f"最新成交量：{volumes[i]:,.0f}（20 日均量的 {vol_ratio:.2f} 倍）")
    report_lines += [
        f"MA5 / MA20 / MA60：{ma5[i]:.2f} / {ma20[i]:.2f} / {ma60[i]:.2f}",
        f"RSI(14)：{rsi[i]:.1f}",
        f"MACD：{macd[i]:.3f}，訊號線：{macd_signal[i]:.3f}，柱狀：{macd_hist[i]:+.3f}",
        f"布林通道：上軌 {bb_upper[i]:.2f}，下軌 {bb_lower[i]:.2f}",
        "",
        f"趨勢評分：{score:+d} 分 → {trend}",
        "判斷依據：",
    ]
    report_lines += [f"  {'+' if s['points'] > 0 else ''}{s['points']} {s['text']}" for s in signals]
    report_lines += ["", "風險提示："] + [f"  {r}" for r in risks]

    return {
        "symbol": symbol, "source": source, "period": period,
        "latest_date": last["date"], "close": closes[i],
        "day_change": returns[i], "changes": changes,
        "volume": volumes[i], "vol_ratio": vol_ratio,
        "ma5": ma5[i], "ma20": ma20[i], "ma60": ma60[i],
        "rsi": rsi[i], "macd": macd[i], "macd_signal": macd_signal[i],
        "macd_hist": macd_hist[i], "bb_upper": bb_upper[i], "bb_lower": bb_lower[i],
        "score": score, "trend": trend, "signals": signals, "risks": risks,
        "ann_vol": ann_vol, "max_drawdown": max_dd,
        "report": "\n".join(report_lines),
        "chart": {
            "dates": [r["date"] for r in rows[start:]],
            "close": series(closes), "ma5": series(ma5), "ma20": series(ma20),
            "ma60": series(ma60), "bb_upper": series(bb_upper), "bb_lower": series(bb_lower),
            "volume": series(volumes), "vol_ma20": series(vol_ma20),
            "rsi": series(rsi), "macd": series(macd),
            "macd_signal": series(macd_signal), "macd_hist": series(macd_hist),
        },
        "recent": rows[-10:][::-1],
    }


# ---------------------------------------------------------------- HTTP 伺服器
class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, content_type):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            html = (BASE_DIR / "index.html").read_text(encoding="utf-8")
            return self._send(200, html, "text/html; charset=utf-8")
        if parsed.path == "/healthz":
            return self._send(200, "ok", "text/plain")
        if parsed.path == "/api/analyze":
            qs = urllib.parse.parse_qs(parsed.query)
            raw = (qs.get("ticker") or [""])[0].strip()
            period = (qs.get("period") or ["1y"])[0]
            if period not in PERIOD_DAYS:
                period = "1y"
            if not re.fullmatch(r"[A-Za-z0-9.\-^=]{1,15}", raw or ""):
                return self._send(400, json.dumps(
                    {"error": "代號格式不正確：台股輸入數字代號（如 2330），"
                              "上櫃可加 .TWO（如 6488.TWO），美股輸入英文代號（如 AAPL）。"},
                    ensure_ascii=False), "application/json; charset=utf-8")
            symbol = normalize_ticker(raw)
            try:
                result = analyze(symbol, period)
            except Exception:  # noqa: BLE001 - 不把後端技術細節顯示給訪客
                return self._send(404, json.dumps(
                    {"error": f"查不到「{raw}」的資料，請確認代號是否正確，"
                              "或稍後再試。"}, ensure_ascii=False),
                    "application/json; charset=utf-8")
            return self._send(200, json.dumps(result, ensure_ascii=False),
                              "application/json; charset=utf-8")
        return self._send(404, "Not Found", "text/plain")

    def log_message(self, fmt, *args):  # 保持主控台乾淨
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"智慧股票分析與投資決策系統已啟動：http://localhost:{port}")
    server.serve_forever()

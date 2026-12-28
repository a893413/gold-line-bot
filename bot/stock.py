"""
台股行情＋每日觀察名單（網頁 docs/stock，可選擇發 Discord）

資料來源：
  - 收盤行情、成交值排名：證交所每日收盤行情（備援：證交所 OpenAPI）
  - 日 K（還原除權息）和盤中價：Yahoo Finance（盤中價延遲約 20 分鐘）

用法（GitHub Actions 會自動執行）：
  python bot/stock.py update   盤中：更新盤中價；收盤後：產生觀察名單、更新成績單
  python bot/stock.py send     有新名單、而且有設定 STOCK_DISCORD_WEBHOOKS 才發 Discord

設定：config.json 的 "stock_watch"＝盤中要追蹤的股票代號
"""

import json
import math
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "stock" / "data"
OUT_DIR = ROOT / "out"
TZ = ZoneInfo("Asia/Taipei")

MOCK = os.environ.get("STOCK_MOCK", "")  # 只有測試時才會設定
TWSE_DAILY = (MOCK + "/mi?date={}") if MOCK else \
    "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={}&type=ALLBUT0999&response=json"
TWSE_OPEN = (MOCK + "/open") if MOCK else "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TWSE_EX = (MOCK + "/ex") if MOCK else "https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json"
YAHOO = [MOCK] if MOCK else ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Accept": "application/json,text/plain,*/*", "Accept-Language": "zh-TW,zh;q=0.9"}

WATCH = ["0050", "2330", "2317", "2454", "2382"]
PICK_N, UNIVERSE_N, MIN_PRICE, MIN_VALUE = 20, 200, 15, 1e8
HORIZONS = (5, 10, 20)
SIGNALS = {"bb": "突破買點", "bp": "拉回買點", "dm": "跌破月線", "db": "爆量長黑", "dh": "RSI過熱"}


# ---------- 小工具 ----------

def now_tw():
    t = os.environ.get("STOCK_NOW", "")
    return datetime.fromisoformat(t).replace(tzinfo=TZ) if t else datetime.now(TZ)


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
                    encoding="utf-8")


def num(x):
    try:
        v = float(str(x).replace(",", ""))
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def r2(x):
    return math.floor(x * 100 + 0.5 + 1e-9) / 100


# ---------- 證交所 ----------

def fetch_day(day):
    """某一天的收盤行情；休市或還沒公布回傳 None。"""
    r = requests.get(TWSE_DAILY.format(day.strftime("%Y%m%d")), headers=HEADERS, timeout=30)
    r.raise_for_status()
    j = r.json()
    if j.get("stat") != "OK":
        return None
    rows, index = [], None
    for t in j.get("tables") or []:
        f, data = [str(x).strip() for x in t.get("fields") or []], t.get("data") or []
        if "證券代號" in f and "收盤價" in f:
            ix = {k: f.index(k) for k in ("證券代號", "證券名稱", "成交股數", "成交金額", "開盤價",
                                         "最高價", "最低價", "收盤價", "漲跌(+/-)", "漲跌價差")}
            for d in data:
                sign = re.sub(r"<[^>]*>", "", str(d[ix["漲跌(+/-)"]])).strip()
                diff = num(d[ix["漲跌價差"]]) or 0
                rows.append({"code": d[ix["證券代號"]].strip(), "name": d[ix["證券名稱"]].strip(),
                             "v": num(d[ix["成交股數"]]), "val": num(d[ix["成交金額"]]),
                             "o": num(d[ix["開盤價"]]), "h": num(d[ix["最高價"]]),
                             "l": num(d[ix["最低價"]]), "c": num(d[ix["收盤價"]]),
                             "chg": -diff if sign == "-" else diff, "x": sign == "X"})
        elif index is None and f[:1] == ["指數"] and "收盤指數" in f:
            for d in data:
                if str(d[0]).strip() == "發行量加權股價指數":
                    diff = num(d[f.index("漲跌點數")]) or 0 if "漲跌點數" in f else 0
                    neg = "-" in re.sub(r"<[^>]*>", "", str(d[f.index("漲跌(+/-)")])) if "漲跌(+/-)" in f else False
                    index = [num(d[f.index("收盤指數")]), -diff if neg else diff]
    return {"date": day.strftime("%Y-%m-%d"), "rows": rows, "index": index} if rows else None


def fetch_open():
    """備援：OpenAPI（通常隔天早上才更新）"""
    r = requests.get(TWSE_OPEN, headers=HEADERS, timeout=30)
    r.raise_for_status()
    a = r.json()
    d = str(a[0].get("Date", ""))
    date = f"{int(d[:3]) + 1911}-{d[3:5]}-{d[5:7]}" if re.fullmatch(r"\d{7}", d) else ""
    if not date:
        raise RuntimeError("OpenAPI 沒有日期，不能確定是哪一天的資料")
    return {"date": date, "index": None, "rows": [
        {"code": x["Code"].strip(), "name": x["Name"].strip(), "v": num(x["TradeVolume"]),
         "val": num(x["TradeValue"]), "o": num(x["OpeningPrice"]), "h": num(x["HighestPrice"]),
         "l": num(x["LowestPrice"]), "c": num(x["ClosingPrice"]), "chg": num(x.get("Change")) or 0,
         "x": False} for x in a]}


def latest_sheet(now, have):
    """最近一個已收盤、而且比 have 新的交易日行情。沒有更新的就回傳 None。"""
    day = now if now.hour >= 14 else now - timedelta(days=1)
    try:
        asked = 0
        while asked < 10 and day.strftime("%Y-%m-%d") > (have or "0"):
            if day.weekday() < 5:
                if asked:
                    time.sleep(0 if MOCK else 2.5)
                asked += 1
                s = fetch_day(day)
                if s:
                    return s
            day -= timedelta(days=1)
        return None
    except Exception as e:  # noqa: BLE001
        print("證交所收盤行情抓不到，改用 OpenAPI：", e)
    s = fetch_open()
    return s if s["date"] > (have or "0") else None


# ---------- Yahoo ----------

def yahoo(symbol, query):
    last = None
    for t in range(4):
        try:
            r = requests.get(f"{YAHOO[t % len(YAHOO)]}/v8/finance/chart/{requests.utils.quote(symbol)}?{query}",
                             headers=HEADERS, timeout=30)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            res = (r.json().get("chart") or {}).get("result")
            return res[0] if res else None
        except Exception as e:  # noqa: BLE001
            last = e
            limited = getattr(getattr(e, "response", None), "status_code", 0) == 429
            if t < 3:
                time.sleep(0.01 if MOCK else (4 if limited else 1) * (t + 1))
    raise last


def daily_bars(symbol):
    """還原股價日 K：[[日期, 開, 高, 低, 收, 量, 還原係數], ...]"""
    p2 = int(time.time()) + 86400
    j = yahoo(symbol, f"period1={p2 - 21600000}&period2={p2}&interval=1d&events=div%2Csplits&includePrePost=false")
    if not j or not j.get("timestamp"):
        return []
    gmt = (j.get("meta") or {}).get("gmtoffset", 28800)
    q = j["indicators"]["quote"][0]
    adj = ((j["indicators"].get("adjclose") or [{}])[0] or {}).get("adjclose") or []
    out = {}
    for i, ts in enumerate(j["timestamp"]):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, c, v):
            continue
        a = adj[i] if i < len(adj) else None
        f = a / c if a and c else 1
        d = datetime.fromtimestamp(ts + gmt, timezone.utc).strftime("%Y-%m-%d")
        out[d] = [d, r2(o * f), r2(h * f), r2(l * f), r2(c * f), round(v), f]
    return [out[d] for d in sorted(out)]


def many(fn, items, workers=6):
    """平行下載；失敗的回傳 None，不中斷其他檔。"""
    def one(x):
        try:
            return x, fn(x)
        except Exception as e:  # noqa: BLE001
            print(f"  {x} 下載失敗：{e}")
            return x, None
    with ThreadPoolExecutor(workers) as ex:
        return dict(ex.map(one, items))


# ---------- 技術強度分數（和 Windows 版 1.3 同一套規則） ----------

def sma(a, n):
    return [None if i < n - 1 else sum(a[i - n + 1:i + 1]) / n for i in range(len(a))]


def rsi14(c):
    out, u, w = [None], None, None
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        up, dn = max(d, 0), max(-d, 0)
        u = up if u is None else (13 * u + up) / 14
        w = dn if w is None else (13 * w + dn) / 14
        out.append((100 if u > 0 else None) if w == 0 else 100 - 100 / (1 + u / w))
    return out


def analyze(b):
    n = len(b)
    if n < 70:
        return None
    o, h, l, c, v = ([r[k] for r in b] for k in range(1, 6))
    ma20, ma60, rsi = sma(c, 20), sma(c, 60), rsi14(c)
    tr = [h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(n)]
    atr = sum(tr[-14:]) / 14

    def at(i):
        """第 i 天的 (突破, 拉回, RSI 過熱)"""
        if i < 60:
            return False, False, False, 0, 0
        hi = max(c[i - 20:i])
        avg = sum(v[i - 5:i]) / 5
        vr = v[i] / avg if avg > 0 else 0
        up = c[i] > ma20[i] > ma60[i]
        return (up and c[i] > hi and vr >= 1.2, up and l[i] <= ma20[i] * 1.01 and c[i] > o[i],
                (rsi[i] or 0) > 80, hi, vr)

    z = n - 1
    brk, pull, hot, hi20, vr = at(z)
    pbrk, ppull, phot, _, _ = at(z - 1)
    last, r, chg = c[z], rsi[z] or 0, (c[z] / c[z - 1] - 1) * 100
    pts, tags = 0, []
    if last > ma20[z]:
        pts += 15
        tags.append("站上月線")
    if ma20[z] > ma60[z]:
        pts += 15
        tags.append("多頭排列")
    if last >= hi20:
        pts += 20
        tags.append("突破20日高")
    elif last >= 0.97 * hi20:
        pts += 10
        tags.append("逼近20日高")
    if vr >= 1.2:
        tags.append(f"量增{vr:.1f}倍")  # 只當標籤，不計分
    if 50 <= r <= 70:
        pts += 15
        tags.append(f"RSI{r:.0f}")
    elif 70 < r <= 80:
        pts += 7
        tags.append(f"RSI{r:.0f}偏熱")
    if 0 <= chg <= 7:
        pts += 15
    if r > 75 or last > ma20[z] * 1.12:
        trend = "過熱留意"
    elif last > ma20[z] and ma20[z] > ma60[z]:
        trend = "強勢上攻" if last >= hi20 else "多頭整理"
    elif last > ma20[z]:
        trend = "剛轉強"
    else:
        trend = "偏弱"
    bb = brk and not pbrk
    sig = [k for k, on in (("bb", bb), ("bp", pull and not ppull and not bb),
                           ("dm", c[z] < ma20[z] and c[z - 1] >= ma20[z - 1]),
                           ("db", vr >= 1.5 and c[z] < o[z] and chg <= -3), ("dh", hot and not phot)) if on]
    return {"score": math.floor(pts * 1.25 + 0.5), "trend": trend, "date": b[z][0], "close": last,
            "chg": round(chg, 2), "tags": tags, "sig": sig, "up": last > ma20[z],
            "sup": min(l[-20:]), "res": max(h[-60:]), "stop": r2(max(last - 1.5 * atr, 0)),
            "spark": c[-40:]}


# ---------- 盤中 ----------

def ex_today(now):
    """今天除權息的股票：昨收還沒扣掉股利，拿來比漲跌會變成假的下跌。"""
    try:
        j = requests.get(TWSE_EX, headers=HEADERS, timeout=30).json()
        want = (now.year - 1911, now.month, now.day)
        return {str(r[1]).strip() for r in j.get("data") or []
                if tuple(int(x) for x in re.findall(r"\d+", str(r[0]))[:3]) == want}
    except Exception as e:  # noqa: BLE001
        print("除權息預告抓不到（不影響價格）：", e)
        return set()


def intraday(now, picks_doc):
    cfg = load_json(ROOT / "config.json", {})
    codes = [str(x) for x in cfg.get("stock_watch") or WATCH if re.fullmatch(r"[0-9A-Z]{4,7}", str(x))]
    codes += [p["code"] for p in picks_doc.get("picks", []) if p["code"] not in codes]
    today = now.strftime("%Y-%m-%d")
    ex = ex_today(now)

    def one(code):
        j = yahoo("^TWII" if code == "TAIEX" else code + ".TW", "range=1d&interval=5m&includePrePost=false")
        if not j or not j.get("timestamp"):
            return None
        m, gmt = j["meta"], j["meta"].get("gmtoffset", 28800)
        q = j["indicators"]["quote"][0]
        line = []
        for i, ts in enumerate(j["timestamp"]):
            t = datetime.fromtimestamp(ts + gmt, timezone.utc)
            if t.strftime("%Y-%m-%d") == today and q["close"][i] is not None:
                line.append([t.strftime("%H:%M"), r2(q["close"][i])])
        rt = datetime.fromtimestamp(m["regularMarketTime"] + gmt, timezone.utc)
        if rt.strftime("%Y-%m-%d") != today or not line:
            return None
        ok = [i for i in range(len(q["close"])) if None not in (q["open"][i], q["high"][i], q["low"][i], q["close"][i])]
        prev = m.get("chartPreviousClose") or m.get("previousClose")
        return {"p": r2(m["regularMarketPrice"]), "prev": r2(prev) if prev and code not in ex else None, "t": rt.strftime("%H:%M"),
                "o": r2(q["open"][ok[0]]), "h": r2(max(q["high"][i] for i in ok)), "l": r2(min(q["low"][i] for i in ok)),
                "v": sum(x or 0 for x in q["volume"]), "line": line}

    got = {k: v for k, v in many(one, ["TAIEX"] + codes, 4).items() if v}
    if not got:
        print("沒有今天的盤中價（可能休市，或 Yahoo 暫時抓不到），網頁保留上次資料")
        return
    save_json(DATA_DIR / "live.json", {"updated": now.strftime("%Y-%m-%d %H:%M"), "date": today, "q": got})
    print(f"盤中價更新 {len(got)} 檔")


# ---------- 收盤後 ----------

def forward(bars, cal, i, k):
    """名單公布後隔天開盤買、第 k 天收盤賣的報酬 %"""
    m = {r[0]: r for r in bars}
    a, b = m.get(cal[i + 1]), m.get(cal[i + k])
    return (b[4] / a[1] - 1) * 100 if a and b and a[1] > 0 else None


def scorecard(date, ranking, picks, bars):
    items = load_json(DATA_DIR / "history.json", [])
    items = [e for e in items if e["date"] != date]
    items.append({"date": date, "codes": [p["code"] for p in picks], "names": [p["name"] for p in picks[:5]],
                  "pool": [x["code"] for x in ranking], "ret": {}})
    items.sort(key=lambda e: e["date"])
    count = {}
    for b in bars.values():
        for r in b:
            count[r[0]] = count.get(r[0], 0) + 1
    cal = sorted(d for d, k in count.items() if k >= max(1, len(bars) / 3))

    def due(e):
        i = cal.index(e["date"]) if e["date"] in cal else -1
        return i, [k for k in HORIZONS if i >= 0 and i + k < len(cal) and str(k) not in e["ret"]]
    need = {c for e in items if e.get("pool") and due(e)[1] for c in e["pool"]} - set(bars)
    if need:
        extra = many(lambda c: daily_bars(c + ".TW"), sorted(need))
        bars = {**bars, **{c: b for c, b in extra.items() if b}}
    for e in items:
        if not e.get("pool"):
            continue
        i, ks = due(e)
        for k in ks:
            f = [[x for x in (forward(bars[c], cal, i, k) for c in g if c in bars) if x is not None]
                 for g in (e["codes"], e["pool"])]
            if len(f[0]) >= 0.8 * len(e["codes"]) and len(f[1]) >= 0.8 * len(e["pool"]):
                e["ret"][str(k)] = [round(sum(x) / len(x), 3) for x in f]
        if len(e["ret"]) == len(HORIZONS) or (cal and e["date"] < cal[max(0, len(cal) - 60)]):
            e.pop("pool")  # 算完就不用留候選池，檔案才不會一直變大
    save_json(DATA_DIR / "history.json", items[-300:])


def close_update(now, picks_doc):
    sheet = latest_sheet(now, picks_doc.get("date"))
    if not sheet:
        print("沒有比網頁上更新的收盤資料")
        return False
    date = sheet["date"]
    print(f"處理 {date} 收盤資料，共 {len(sheet['rows'])} 檔")
    # 所有上市股票的收盤價：網頁查股票、算持倉用
    save_json(DATA_DIR / "close.json", {"date": date, "index": sheet["index"], "rows": {
        x["code"]: [x["name"], x["o"], x["h"], x["l"], x["c"], None if x["x"] else r2(x["chg"]), round((x["v"] or 0) / 1000)]
        for x in sheet["rows"] if x["c"] and re.fullmatch(r"[0-9]{4}[0-9A-Z]{0,2}", x["code"])}})

    uni = sorted((x for x in sheet["rows"] if re.fullmatch(r"[1-9][0-9]{3}", x["code"]) and (x["c"] or 0) >= MIN_PRICE
                  and (x["val"] or 0) >= MIN_VALUE), key=lambda x: -x["val"])[:UNIVERSE_N]
    got = many(lambda c: daily_bars(c + ".TW"), [x["code"] for x in uni])
    if sum(1 for b in got.values() if b is None) > len(uni) / 2:
        print("Yahoo 超過一半抓不到，這次不產生名單，下次排程再試")
        sys.exit(1)
    bars, ranking, pending = {}, [], 0
    for x in uni:
        b = [r for r in got.get(x["code"]) or [] if r[0] <= date]
        if not b:
            continue
        if None not in (x["o"], x["h"], x["l"], x["c"]):
            adjusted = b[-1][0] == date and len(b) > 1 and abs(b[-2][6] / b[-1][6] - 1) > 1e-6
            if b[-1][0] == date:
                b[-1][1:5] = [x["o"], x["h"], x["l"], x["c"]]
            else:
                b.append([date, x["o"], x["h"], x["l"], x["c"], x["v"] or 0, 1])
            if x["x"] and not adjusted:  # 今天除權息、Yahoo 還沒還原，算出來會是假的重挫
                pending += 1
                continue
        bars[x["code"]] = b
        a = analyze(b)
        if a and a["date"] == date:
            ranking.append({"code": x["code"], "name": x["name"], **a})
    if len(ranking) < PICK_N:
        print("有資料的股票太少，這次不產生名單")
        sys.exit(1)
    ranking.sort(key=lambda a: -a["score"])  # 同分維持成交值大的在前
    picks = ranking[:PICK_N]

    market = None
    try:
        tw = [r for r in daily_bars("^TWII") if r[0] <= date]
        if sheet["index"] and sheet["index"][0]:
            tw = [r for r in tw if r[0] < date] + [[date] + [sheet["index"][0]] * 4 + [0, 1]]
        c = [r[4] for r in tw]
        if len(c) >= 60 and tw[-1][0] == date:
            m20, m60 = sum(c[-20:]) / 20, sum(c[-60:]) / 60
            s = "站上月線與季線，偏多" if c[-1] > max(m20, m60) else "跌破月線與季線，偏空" if c[-1] < min(m20, m60) \
                else "介於月線與季線之間"
            market = {"close": c[-1], "status": s}
    except Exception as e:  # noqa: BLE001
        print("大盤資料抓不到（不影響名單）：", e)

    save_json(DATA_DIR / "picks.json", {
        "date": date, "updated": now.strftime("%Y-%m-%d %H:%M"), "n": len(ranking), "pending": pending,
        "failed": sum(1 for b in got.values() if b is None), "market": market,
        "breadth": round(sum(a["up"] for a in ranking) / len(ranking) * 100),
        "avg": round(sum(p["score"] for p in picks) / len(picks)),
        "picks": [{k: v for k, v in p.items() if k not in ("up", "date")} for p in picks]})
    # 名單股票的 K 線備份：網頁連不到 FinMind 時用
    save_json(DATA_DIR / "bars.json", {p["code"]: [r[:5] for r in bars[p["code"]][-130:]] for p in picks})
    scorecard(date, ranking, picks, bars)
    print("名單：", "、".join(f"{p['code']}{p['name']} {p['score']}" for p in picks[:8]), "…")
    return date == now.strftime("%Y-%m-%d")


# ---------- Discord ----------

def cmd_send():
    if not load_json(OUT_DIR / "stock.json", {}).get("new"):
        print("今天沒有新名單，不發訊息")
        return
    hooks = [u.strip() for u in os.environ.get("STOCK_DISCORD_WEBHOOKS", "").replace(",", "\n").splitlines() if u.strip()]
    if not hooks:
        print("沒有設定 STOCK_DISCORD_WEBHOOKS，不發 Discord（網頁照常更新）")
        return
    d = load_json(DATA_DIR / "picks.json", {})
    owner, name = os.environ.get("GITHUB_REPOSITORY", "a893413/gold-line-bot").split("/", 1)
    url = f"https://{owner.lower()}.github.io/{name}/stock/"
    lines = [f"📊 大盤 {d['market']['close']:,.0f}，{d['market']['status']}"] if d.get("market") else []
    lines += [f"📈 {d['n']} 檔中 {d['breadth']}% 站上月線", ""]
    lines += [f"**{i}.** {p['code']} {p['name']} {'🔴' if p['chg'] >= 0 else '🟢'}{p['chg']:+.1f}%｜{p['trend']}｜{p['score']}分"
              for i, p in enumerate(d["picks"], 1)]
    lines += ["", f"[👉 看走勢圖、持倉試算]({url})"]
    payload = {"username": "台股每日觀察", "allowed_mentions": {"parse": []}, "embeds": [{
        "title": f"{d['date'].replace('-', '/')} 台股觀察名單", "url": url, "color": 0x8F8BF6,
        "description": "\n".join(lines)[:4000],
        "footer": {"text": "技術強度排序的觀察清單，不代表會漲，非投資建議"}}]}
    ok = True
    for i, hook in enumerate(hooks, 1):
        r = None
        for _ in range(3):
            try:
                r = requests.post(hook, params={"wait": "true"}, json=payload, timeout=30)
            except Exception as e:  # noqa: BLE001
                print(f"Discord 第 {i} 個頻道連線失敗：{type(e).__name__}")  # 不印網址（網址就是發言鑰匙）
                r = None
                break
            if r.status_code != 429:
                break
            time.sleep(3)
        good = r is not None and r.status_code in (200, 204)
        print(f"Discord 第 {i} 個頻道", "傳送成功" if good else f"傳送失敗 {r.status_code if r is not None else ''}")
        ok = ok and good
    if not ok:
        sys.exit(1)


# ---------- 主流程 ----------

def cmd_update():
    now = now_tw()
    picks_doc = load_json(DATA_DIR / "picks.json", {})
    save_json(OUT_DIR / "stock.json", {"new": False})
    trading = now.weekday() < 5 and 9 <= now.hour < 14
    if trading:
        intraday(now, picks_doc)
    if not trading or not picks_doc:
        save_json(OUT_DIR / "stock.json", {"new": close_update(now, picks_doc)})


if __name__ == "__main__":
    if sys.argv[1:2] == ["update"]:
        cmd_update()
    elif sys.argv[1:2] == ["send"]:
        cmd_send()
    else:
        print(__doc__)
        sys.exit(2)

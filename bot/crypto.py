"""
虛擬貨幣行情偵測器（Discord）

每天 5 個時段，把幾個主要幣種的價格（USDT ＋ 台幣）和 24 小時漲跌發到 Discord。

資料來源：
  - 幣價：幣安現貨公開行情 data-api.binance.vision（備援：api.binance.com，再備援 OKX）
  - USDT 換台幣：MAX 交易所 USDT/TWD 成交價（備援：XAUS 的美元匯率）

用法（GitHub Actions 會自動執行）：
  python bot/crypto.py update          抓價格、更新網頁資料、畫圖、準備訊息
  python bot/crypto.py send IMAGE_URL  發到 Discord
  python bot/crypto.py intro           發頻道介紹文（發完到 Discord 釘選）

設定（GitHub Secrets）：
  CRYPTO_DISCORD_WEBHOOKS  一行一個 Webhook 網址，可以發到很多個頻道
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "docs" / "crypto"
DATA_DIR = WEB_DIR / "data"
CHART_PATH = WEB_DIR / "chart.png"
OUT_DIR = ROOT / "out"

TZ = ZoneInfo("Asia/Taipei")
NY = ZoneInfo("America/New_York")
UP = "#D32F2F"     # 台灣習慣：漲 = 紅
DOWN = "#2E7D32"   # 跌 = 綠
HEADERS = {"User-Agent": "crypto-price-bot (personal notifier)"}

# 幣種：市值前幾大、扣掉穩定幣和包裝幣（2026/12 查證），而且幣安現貨都有 USDT 交易對
COINS = [
    ("BTC", "比特幣"),
    ("ETH", "以太幣"),
    ("BNB", "幣安幣"),
    ("XRP", "瑞波幣"),
    ("SOL", "Solana"),
    ("TRX", "波場"),
]
BINANCE_HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]
HISTORY_DAYS = 800   # 網頁「2 年」需要約 730 天

INTRO = """## 您好！歡迎來到「虛擬貨幣行情偵測器」✨
由戴瑋霆製作，幫你隨時掌握主要虛擬貨幣的行情。

🪙 **追蹤幣種**：BTC 比特幣、ETH 以太幣、BNB 幣安幣、XRP 瑞波幣、SOL Solana、TRX 波場
💱 價格同時顯示 **USDT** 和 **台幣**

📅 全年無休，每天 5 個關鍵時段自動發送最新幣價與 24 小時漲跌（台灣時間）：
• **08:00【晨間日線】**日 K 換日、資金費率結算
• **12:00【午間速報】**亞洲盤走勢
• **16:00【歐盤時段】**歐洲資金進場、資金費率結算
• **22:30【美盤開盤】**美股開盤，全天波動最大的時段（夏令時間改為 21:30；美股休市日顯示為晚間行情）
• **00:00【午夜行情】**美盤開盤後走勢、資金費率結算

📈 每則訊息都有「看詳細走勢」連結：K 線圖、24 小時最高最低、近一年高低位置，還能試算你的持倉現在值多少
💡 幣價取自幣安（Binance）現貨 USDT 交易對；台幣用 MAX 交易所的 USDT/TWD 價格換算。實際成交價以你使用的交易所為準。虛擬貨幣波動劇烈，所有數據僅供參考，不構成投資建議。

感謝使用！有任何問題，歡迎直接找製作人 戴瑋霆 😊"""


# ---------- 小工具 ----------

def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")


def get(url, **params):
    r = requests.get(url, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def fmt_usdt(v):
    if v >= 100:
        return f"{v:,.2f}"
    if v >= 1:
        return f"{v:,.4f}"
    return f"{v:.5f}"


def fmt_twd(v):
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 100:
        return f"{v:,.1f}"
    return f"{v:,.2f}"


def page_url():
    repo = os.environ.get("GITHUB_REPOSITORY", "a893413/gold-line-bot")
    owner, name = repo.split("/", 1)
    return f"https://{owner.lower()}.github.io/{name}/crypto/"


# ---------- 抓資料 ----------

def fetch_tickers():
    """回傳 ({BTC: {p, chg, hi, lo, vol}}, 來源名稱)"""
    symbols = json.dumps([c + "USDT" for c, _ in COINS], separators=(",", ":"))
    errors = []
    for host in BINANCE_HOSTS:
        try:
            rows = get(f"{host}/api/v3/ticker/24hr", symbols=symbols)
            out = {}
            for r in rows:
                c = r["symbol"][:-4]
                out[c] = {"p": float(r["lastPrice"]), "chg": float(r["priceChangePercent"]),
                          "hi": float(r["highPrice"]), "lo": float(r["lowPrice"]),
                          "vol": float(r["quoteVolume"])}
            if len(out) == len(COINS):
                return out, "幣安（Binance）"
            errors.append(f"{host}: 幣種不齊")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{host}: {e}")
    # 備援：OKX
    try:
        rows = get("https://www.okx.com/api/v5/market/tickers", instType="SPOT")["data"]
        want = {c + "-USDT": c for c, _ in COINS}
        out = {}
        for r in rows:
            c = want.get(r["instId"])
            if c:
                p, o = float(r["last"]), float(r["open24h"])
                out[c] = {"p": p, "chg": (p - o) / o * 100 if o else 0.0,
                          "hi": float(r["high24h"]), "lo": float(r["low24h"]),
                          "vol": float(r.get("volCcy24h") or 0)}
        if len(out) == len(COINS):
            print("幣安抓不到，改用 OKX：", "；".join(errors))
            return out, "OKX"
        errors.append("OKX: 幣種不齊")
    except Exception as e:  # noqa: BLE001
        errors.append(f"OKX: {e}")
    raise RuntimeError("所有幣價來源都失敗：" + "；".join(errors))


def fetch_daily(coin):
    """每日收盤（UTC 換日）：[[YYYY-MM-DD, USDT], ...]"""
    last_err = None
    for host in BINANCE_HOSTS:
        try:
            rows = get(f"{host}/api/v3/klines", symbol=coin + "USDT", interval="1d",
                       limit=HISTORY_DAYS)
            return [[datetime.fromtimestamp(r[0] / 1000, timezone.utc).strftime("%Y-%m-%d"),
                     float(r[4])] for r in rows]
        except Exception as e:  # noqa: BLE001
            last_err = e
    raise RuntimeError(f"{coin} 歷史資料抓不到：{last_err}")


def fetch_fx(prev):
    """USDT 換台幣：回傳 (匯率, 來源)"""
    try:
        j = get("https://max-api.maicoin.com/api/v2/tickers/usdttwd")
        v = float(j["last"])
        if 25 < v < 45:
            return v, "MAX 交易所 USDT/TWD"
    except Exception as e:  # noqa: BLE001
        print("MAX 匯率抓不到：", e)
    try:
        j = get("https://xaus.com/api/v1/spot", currency="TWD", unit="gram", compact=1)
        v = float(j["fx_rate"])
        if 25 < v < 45:
            return v, "美元匯率（1 USDT ≈ 1 美元）"
    except Exception as e:  # noqa: BLE001
        print("美元匯率也抓不到：", e)
    if prev:
        return prev, "上一次的匯率"
    raise RuntimeError("抓不到 USDT 換台幣的匯率")


# ---------- 時段 ----------

def slot_name(now):
    hm = now.hour * 60 + now.minute
    def near(h, m=0, before=45, after=60):
        t = h * 60 + m
        d = (hm - t) % 1440
        return d <= after or d >= 1440 - before
    if near(8):
        return "晨間日線"
    if near(12):
        return "午間速報"
    if near(16):
        return "歐盤時段"
    if near(0):
        return "午夜行情"
    if 20 * 60 + 30 <= hm <= 23 * 60 + 15:
        ny = now.astimezone(NY)
        return "美盤開盤" if ny.weekday() < 5 else "晚間行情"
    return "行情更新"


# ---------- 畫圖 ----------

def render_chart(daily, latest, path, days=30):
    """6 格小圖：每個幣近 30 天收盤（USDT），最後一點用現價"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    n = len(COINS)
    cols = 3
    rowsn = (n + cols - 1) // cols
    fig, axes = plt.subplots(rowsn, cols, figsize=(9, 2.7 * rowsn), dpi=120)
    fig.patch.set_facecolor("white")
    axes = axes.flatten() if hasattr(axes, "flatten") else [axes]
    for ax, (c, _) in zip(axes, COINS):
        rows = daily.get(c, [])[-days:]
        vals = [r[1] for r in rows]
        if vals and c in latest:
            vals[-1] = latest[c]["p"]  # 今天這根還沒收盤，用現價
        if len(vals) < 2:
            ax.set_axis_off()
            continue
        pct = (vals[-1] - vals[0]) / vals[0] * 100
        color = UP if pct >= 0 else DOWN
        x = list(range(len(vals)))
        ax.plot(x, vals, color=color, linewidth=2.2)
        lo = min(vals)
        ax.fill_between(x, vals, lo - (max(vals) - lo) * 0.1, color=color, alpha=0.08)
        ax.scatter([x[-1]], [vals[-1]], s=30, color=color, zorder=5)
        ax.set_title(f"{c}  {fmt_usdt(vals[-1])}  ({pct:+.1f}% 30d)", fontsize=12,
                     fontweight="bold", color="#333333", loc="left")
        ax.set_xticks([0, len(x) - 1])
        labels = ax.set_xticklabels(
            ["/".join(str(int(p)) for p in rows[0][0].split("-")),
             "/".join(str(int(p)) for p in rows[-1][0].split("-"))],
            fontsize=9, color="#888888")
        labels[0].set_ha("left")
        labels[-1].set_ha("right")
        ax.yaxis.set_major_formatter(FuncFormatter(
            lambda v, _: f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.2f}" if abs(v) >= 1 else f"{v:.3f}"))
        ax.tick_params(axis="y", labelsize=9, colors="#888888")
        ax.grid(axis="y", color="#eeeeee")
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.spines["left"].set_color("#dddddd")
        ax.spines["bottom"].set_color("#dddddd")
    for ax in list(axes)[n:]:
        ax.set_axis_off()
    fig.tight_layout(pad=1.0, h_pad=1.6)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor="white")
    plt.close(fig)


# ---------- 組 Discord 訊息 ----------

def build_discord(latest, fx, fx_src, src, now, test=False):
    slot = slot_name(now)
    title = ("【測試】" if test else "") + f"【{slot}】虛擬貨幣行情"
    fields = []
    for c, name in COINS:
        t = latest[c]
        arrow = "🔺" if t["chg"] > 0 else "🔻" if t["chg"] < 0 else "➖"
        fields.append({
            "name": f"{arrow} {c} {name}　{t['chg']:+.2f}%",
            "value": f"**{fmt_usdt(t['p'])}** USDT\nNT$ {fmt_twd(t['p'] * fx)}",
            "inline": True,
        })
    btc = latest["BTC"]["chg"]
    url = page_url()
    embed = {
        "title": title,
        "url": url,
        "description": (f"{now.year}/{now.month}/{now.day} {now.strftime('%H:%M')}（台灣時間）"
                        f"・漲跌為近 24 小時\n1 USDT = {fx:.3f} 台幣（{fx_src}）\n"
                        f"[👉 看詳細走勢、K 線、持倉試算]({url})"),
        "color": int(UP[1:], 16) if btc > 0 else int(DOWN[1:], 16) if btc < 0 else 0xF7931A,
        "fields": fields,
        "image": {"url": "IMAGE_URL"},
        "footer": {"text": f"報價來源：{src} 現貨｜上圖為近 30 天收盤（USDT）｜"
                           "僅供參考，不構成投資建議"},
        "timestamp": now.astimezone(timezone.utc).isoformat(),
    }
    return {"username": "虛擬貨幣行情偵測器", "embeds": [embed],
            "allowed_mentions": {"parse": []}}


# ---------- Discord 傳送 ----------

def webhooks():
    raw = os.environ.get("CRYPTO_DISCORD_WEBHOOKS", "")
    return [u.strip() for u in raw.replace(",", "\n").splitlines() if u.strip()]


def post_all(payload):
    hooks = webhooks()
    if not hooks:
        print("沒有設定 CRYPTO_DISCORD_WEBHOOKS（請到 GitHub Secrets 設定）")
        return False
    ok = True
    for i, hook in enumerate(hooks, 1):
        name = f"Discord 第 {i} 個頻道"
        if not hook.startswith("https://"):
            print(f"{name}：網址格式不對（要 https:// 開頭），略過")
            ok = False
            continue
        r = None
        for attempt in range(3):
            try:
                r = requests.post(hook, params={"wait": "true"}, json=payload, timeout=30)
            except Exception as e:  # noqa: BLE001
                print(f"{name} 傳送失敗（連線問題）：", e)
                r = None
                break
            if r.status_code == 429 and attempt < 2:
                try:
                    wait = float(r.json().get("retry_after", 2))
                except Exception:  # noqa: BLE001
                    wait = 2
                time.sleep(min(wait, 10) + 0.5)
                continue
            break
        if r is not None and r.status_code in (200, 204):
            print(f"{name} 傳送成功")
        else:
            ok = False
            if r is not None:  # 不印出網址（網址就是發言鑰匙）
                print(f"{name} 傳送失敗：", r.status_code, r.text[:300])
                if r.status_code in (401, 404):
                    print("  這個 Webhook 可能被刪了或網址貼錯，請重新建立後更新 CRYPTO_DISCORD_WEBHOOKS。")
        time.sleep(0.5)
    return ok


# ---------- 主要流程 ----------

def cmd_update(test=False):
    now = datetime.now(TZ)
    prev_latest = load_json(DATA_DIR / "latest.json", {})
    try:
        latest, src = fetch_tickers()
    except Exception as e:  # noqa: BLE001
        print(e)
        sys.exit(1)  # 讓 GitHub 寄失敗通知
    fx, fx_src = fetch_fx(prev_latest.get("fx"))

    daily_doc = load_json(DATA_DIR / "daily.json", {"coins": {}})
    daily = daily_doc.get("coins", {})
    for c, _ in COINS:
        try:
            daily[c] = fetch_daily(c)
        except Exception as e:  # noqa: BLE001
            print(f"{e}（沿用上次的歷史資料）")
    daily = {c: daily.get(c, []) for c, _ in COINS}

    save_json(DATA_DIR / "daily.json", {"updated": now.strftime("%Y-%m-%d %H:%M"),
                                        "coins": daily})
    save_json(DATA_DIR / "latest.json", {
        "updated": now.strftime("%Y-%m-%d %H:%M"), "fx": fx, "fx_src": fx_src, "src": src,
        "coins": [dict(s=c, n=name, **latest[c]) for c, name in COINS],
    })
    render_chart(daily, latest, CHART_PATH)
    OUT_DIR.mkdir(exist_ok=True)
    save_json(OUT_DIR / "crypto_discord.json",
              build_discord(latest, fx, fx_src, src, now, test=test))
    summary = "、".join(f"{c} {fmt_usdt(latest[c]['p'])}（{latest[c]['chg']:+.2f}%）"
                       for c, _ in COINS)
    print(f"[{slot_name(now)}] 來源 {src}；1 USDT = {fx:.3f} 台幣（{fx_src}）")
    print(summary)


def cmd_send(image_url):
    payload = json.loads((OUT_DIR / "crypto_discord.json").read_text(encoding="utf-8"))
    payload["embeds"][0]["image"]["url"] = image_url
    if not post_all(payload):
        sys.exit(1)


def cmd_intro():
    if not post_all({"username": "虛擬貨幣行情偵測器", "content": INTRO,
                     "allowed_mentions": {"parse": []}}):
        sys.exit(1)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "update":
        cmd_update(test=os.environ.get("TEST_MODE", "").lower() == "true")
    elif len(sys.argv) >= 3 and sys.argv[1] == "send":
        cmd_send(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "intro":
        cmd_intro()
    else:
        print(__doc__)
        sys.exit(2)

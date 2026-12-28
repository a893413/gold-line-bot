# 黃金價格偵測器（給媽媽看的金價 LINE 通知）

製作人：戴瑋霆

平日每天 5 次，自動把**國際金價換算成台幣的參考價**傳到 LINE 官方帳號「黃金價格偵測器」的好友，同時發到 Discord 頻道（可以設定很多個頻道）。另外有一個會自動更新的走勢圖網頁。

- 走勢圖網頁：https://a893413.github.io/gold-line-bot/
- 加好友：https://line.me/R/ti/p/@574cdcsz

---

## 它現在怎麼運作

```
cron-job.org（準時鬧鐘）
   │ 週一～週五 台灣時間 09:03、10:33、12:03、13:33、15:33
   ▼
GitHub Actions「金價通知」（.github/workflows/gold.yml）
   │ 1. 抓 XAUS 國際金價和美元匯率，換算每錢／每公克台幣價
   │ 2. 更新 docs/ 裡的資料和走勢圖（網頁跟著更新）
   │ 3. 傳 LINE 訊息、發 Discord（都附走勢圖）
   ▼
LINE 官方帳號 → 媽媽的手機
Discord 頻道（一個或很多個）→ 自己看
```

- **價格來源**：XAUS（xaus.com）國際金價 × 美元匯率即時換算。1 錢 = 3.75 公克。
  原本想用台銀牌價，但台銀網站會擋雲端伺服器，所以改用國際金價。2026/11/27 實測只比台銀「買入價」高約 0.2%。
- **為什麼用 cron-job.org**：GitHub 內建的定時功能對這個專案常常晚 8～13 小時，還曾經半夜傳訊息，所以已經停用，改由 cron-job.org 準時呼叫 GitHub。
- **保險機制**：就算被不對的時間叫醒，程式也只在**平日台灣時間 08:30～17:00** 傳 LINE。其他時間只更新網頁資料，不傳訊息。週末不會新增資料點。

## LINE 裡看得到的東西

- 每次的訊息：現在每錢多少、跟前一天比漲跌（漲紅跌綠）、美元金價和匯率，附走勢圖。
- 聊天室下方的按鈕「點擊此處查看金價走勢」會打開網頁，裡面有：
  - 互動走勢圖：今天／1 週／1 個月／3 個月／6 個月／1 年／2 年，點圖上任何一點就顯示那天的金額（日期都有寫年份）
  - 可切換「錢」或「公克」
  - 「我的黃金現在價值多少？」計算機（輸入幾錢、幾兩或幾公克）
  - 「現在算高還是低？（和近一年比）」
  - 網頁開著時每分鐘自動更新，切到別的 App 時會暫停（省電）

---

## 帳號和金鑰放在哪（都不要給別人看）

| 東西 | 放在哪裡 | 用途 |
|---|---|---|
| LINE 金鑰（Channel access token） | GitHub → Settings → Secrets → `LINE_CHANNEL_ACCESS_TOKEN` | 讓程式能傳 LINE |
| Discord Webhook 網址（一行一個，可以放很多個頻道） | GitHub → Settings → Secrets → `DISCORD_WEBHOOKS` | 讓程式能發到 Discord 頻道。網址等於發言鑰匙，拿到的人都能往那個頻道貼訊息 |
| GitHub 金鑰（Fine-grained token，不會過期，只能動這個專案的 Actions） | cron-job.org 兩個排程的 Authorization 標頭 | 讓 cron-job.org 能叫 GitHub 執行 |
| cron-job.org 帳號 | 你自己的登入 | 管理兩個排程 |

cron-job.org 上的兩個排程（時區都是 Asia/Taipei）：

| 名稱 | 時間（crontab） |
|---|---|
| 金價通知 09:03、12:03 | `3 9,12 * * 1-5` |
| 金價通知 10:33、13:33、15:33 | `33 10,13,15 * * 1-5` |

兩個都是 POST 到
`https://api.github.com/repos/a893413/gold-line-bot/actions/workflows/gold.yml/dispatches`，
內容 `{"ref":"main","inputs":{"test":"false"}}`。
**`test` 一定要是 `"false"`**，不然每則訊息都會變成【測試】。

---

## 常見的調整

- **改傳送時間**：到 cron-job.org 改那兩個排程的時間（直接用台灣時間，不用換算）。
  如果新時間在 08:30 之前或 17:00 之後，也要改 `bot/main.py` 最上面的 `SEND_START`、`SEND_END`，不然那次不會傳。
- **加一個 Discord 頻道**：在那個頻道按齒輪 →「整合」→「Webhook」→「新 Webhook」→「複製 Webhook 網址」，到 GitHub 的 `DISCORD_WEBHOOKS` 按 Update，在原本的網址下面**另起一行**貼上（GitHub 不會顯示舊內容，所以要把全部網址重新貼一次）。
  Discord 沒有每月則數上限，只限制同一個網址每 2 秒最多 5 則。
- **增加次數前先算額度**：LINE 免費方案每月 200 則（只有 LINE 有這個限制），**每個好友收一則就算一則**。
  現在一天 5 則 × 每月約 22～23 個平日 ≈ 每人每月 115 則，所以**只能有媽媽一個好友**。
  你自己測試完要封鎖官方帳號（封鎖的人不算額度）。
- **心理價位提醒**：`config.json` 的 `"target_per_qian": 0` 改成例如 `15000`，每錢到 15,000 以上時，那則訊息最上面會用紅字標出來。不會多傳訊息。
- **手動傳一次**：GitHub → Actions → 金價通知 → Run workflow。
  勾著「測試模式」會傳標題有【測試】的訊息，任何時間都會傳；取消勾選就跟平常一樣，只在平日 08:30～17:00 傳。
  「傳到哪裡」選 `discord` 就只發 Discord，測試時不會吵到媽媽；選 `line` 只傳 LINE；`all` 兩邊都傳（cron-job.org 用的就是 all）。

## 出問題時看哪裡

1. **cron-job.org → 該排程的 History**：有沒有準時執行、狀態是不是 `204`。
   - `401`：GitHub 金鑰失效或被刪了，要重新產生並貼回兩個排程。
   - 連續失敗太多次，cron-job.org 會自動停用排程，要回去重新啟用。
2. **GitHub → Actions → 金價通知**：點進那次執行，看哪一步有紅色叉叉。
   - 「抓國際金價」失敗：XAUS 暫時有問題，那次就不會傳。
   - 「傳 LINE／Discord 訊息」失敗：點開看是哪一邊。LINE 多半是額度用完（下個月 1 號自動恢復）或金鑰失效；Discord 出現 404 代表那個 Webhook 被刪了或網址貼錯。一邊失敗不會擋住另一邊。
   - GitHub 會寄「執行失敗」通知到 GitHub 帳號的信箱，記得別讓它進垃圾郵件。

## 要知道的限制

- **價格是參考**：這是國際金價換算的中間價。拿金飾、金條去銀樓或銀行賣，收購價通常會再低一些，每家店也不同，還會依成色扣折，實際以店家報價為準。
- **國定假日照樣會傳**：程式只分平日和週末，不認台灣的國定假日。國際金價假日照樣在動，所以傳了也沒錯。

## 檔案說明

| 檔案 | 用途 |
|---|---|
| `bot/main.py` | 主程式：抓價格、更新資料和圖、傳 LINE 和 Discord |
| `bot/setup_richmenu.py`、`bot/richmenu.png` | 設定聊天室下方按鈕（已設定好，只需執行一次） |
| `.github/workflows/gold.yml` | 金價通知的執行步驟 |
| `.github/workflows/setup-richmenu.yml` | 設定聊天室按鈕的執行步驟 |
| `docs/` | 走勢圖網頁和資料（程式每次執行會自動更新，不要手動改 `docs/data`） |
| `config.json` | 心理價位等設定 |

---

# 虛擬貨幣行情偵測器（Discord）

同一個專案裡的第二個工具：每天 5 個時段，把 6 個主要幣種的價格（USDT ＋ 台幣）和 24 小時漲跌發到 Discord。

- 走勢網頁：https://a893413.github.io/gold-line-bot/crypto/（K 線、7 種時間範圍、USDT／台幣切換、持倉試算、近一年高低，每分鐘自動更新）
- 幣種：BTC、ETH、BNB、XRP、SOL、TRX（市值前幾大、扣掉穩定幣和包裝幣，2026/12 查證）。要改就改 `bot/crypto.py` 和 `docs/crypto/index.html` 最上面的 `COINS`。
- 幣價：幣安現貨公開行情（data-api.binance.vision；連不到就改用 OKX）
- 台幣：MAX 交易所 USDT/TWD 成交價（連不到就改用美元匯率）

| 東西 | 放在哪裡 |
|---|---|
| Discord Webhook（一行一個） | GitHub Secrets → `CRYPTO_DISCORD_WEBHOOKS` |
| 流程 | `.github/workflows/crypto.yml`（虛擬貨幣行情） |

cron-job.org 上的兩個排程（POST 到 `.../actions/workflows/crypto.yml/dispatches`，內容 `{"ref":"main","inputs":{"test":"false"}}`）：

| 名稱 | 時區 | 時間（crontab） |
|---|---|---|
| 虛擬貨幣 00/08/12/16 | Asia/Taipei | `0 0,8,12,16 * * *` |
| 虛擬貨幣 美盤開盤 | America/New_York | `31 9 * * *`（紐約 9:31，冬天＝台灣 22:31，夏天＝21:31，自動調整） |

- 訊息標題會依時間自動標成【晨間日線】【午間速報】【歐盤時段】【美盤開盤】【午夜行情】；美股休市日（週末）的晚上那則顯示【晚間行情】。
- 頻道介紹文：Actions → 虛擬貨幣行情 → Run workflow，「action」選 `intro`，發完到 Discord 對那則訊息按「釘選」。

---

# 台股行情＋每日觀察名單

同一個專案裡的第三個工具，外觀和金價、幣價網頁共用 `docs/theme.css`。

- 網頁：https://a893413.github.io/gold-line-bot/stock/（查任何一檔、K 線＋月線季線、持股試算、近一年高低、每日觀察名單、名單成績單）
- **收盤價、K 線**：網頁自己向證交所、FinMind 讀取，打開就是最新的。K 線已還原除權息與分割。
- **盤中價**：GitHub 執行時向 Yahoo Finance 抓，延遲約 20 分鐘。
- **觀察名單**：收盤後從成交值前 200 名（股價 15 元以上、成交值 1 億以上、不含 ETF 和上櫃）依技術強度排出前 20 名。規則和 Windows 版「台股 AI 儀表板」1.3 相同。分數不是會漲的機率。

| 東西 | 放在哪裡 |
|---|---|
| 流程 | `.github/workflows/stock.yml`（台股行情） |
| 程式 | `bot/stock.py` |
| 盤中要追蹤的股票 | `config.json` 的 `"stock_watch"` |
| Discord Webhook（選用，一行一個；沒設定就只更新網頁） | GitHub Secrets → `STOCK_DISCORD_WEBHOOKS` |

- **不用另外設定鬧鐘**：每次「金價通知」或「虛擬貨幣行情」跑完就會接著跑。平日 09:03、10:33、12:00、12:03、13:33 更新盤中價；15:33 或 16:00 產生當天名單，沒成功會在之後的時段補做。
- **想更密集更新盤中價**：到 cron-job.org 新增排程，時區 Asia/Taipei、時間 `*/15 9-13 * * 1-5`，POST 到 `https://api.github.com/repos/a893413/gold-line-bot/actions/workflows/stock.yml/dispatches`，內容 `{"ref":"main"}`，標頭和金價那兩個排程一樣。

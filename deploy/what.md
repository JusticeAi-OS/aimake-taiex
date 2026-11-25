# deploy — 對外主機的每日排程與服務（骨架，**未在任何機器上跑過**）

> 2026-11-24 建。國睿說有一台付費的對外 IP 主機可掛應用、每日排程；**OS／路徑／既有服務全部未知**。
> 這裡的檔案是「拿到主機後第一天要做的事」的草稿，每一行都要在那台機器上實跑過才算數。

## 用途（what）

| 檔 | 做什麼 |
|---|---|
| `daily_update.sh` | 每日：抓資料（yahoo，失敗退 twse 增量）→ 月線＋週線回測出報表 → 把最新報表複製到 `output/latest/` → 寫 log，**最後一行印資料最後日期** |
| `aimake-taiex.cron` | crontab 一行：台北時間 15:30（收盤 13:30 後資料源通常 14:00–15:00 才更新；抓不到明天補） |
| `aimake-taiex-web.service` | systemd：常駐 `web --host 127.0.0.1`，讓反向代理接 |
| `Caddyfile.example` | 反向代理＋HTTP basic auth＋自動 TLS 的最小範例 |

## 為什麼這樣做（why）

- **資料抓取與網頁分開**：抓取是排程、網頁是常駐；一個掛不影響另一個。web 讀快取檔 mtime 變了就重讀。
- **排程要印「資料最後日期」**：rc=0 不代表抓到東西（鬼屋 2026-08 事故：排程準時跑、一個檔都沒轉）。
  看門狗的判準是「最後一筆有沒有前進」，不是 rc。
- **web 綁 127.0.0.1、代理對外**：服務沒登入。basic auth 是最低限度，不是安全設計。
- **先 yahoo 後 twse**：yahoo 一次到位、twse 逐月 3 秒一請求。2026-11-26 在 Windows 主力機實連：yahoo 通；twse 增量只要 1～2 個請求，
  但 **Python ≥ 3.13 的 urllib 會因 TLS 嚴格模式拒絕證交所憑證鏈**（見 `aimake_taiex/what.md`），主機上的 Python 版本決定這條能不能走。
  官方為準：若兩條都跑，twse 要排在 yahoo 之後，同日官方覆蓋第三方。

## 第一天要做的事（照順序，每步實跑）

1. 問清楚主機：OS、Python 版本、現有服務佔了哪些埠、有沒有既有代理（nginx／caddy／cloudflared）。
2. `git clone`、`pip install -r requirements.txt`、`python -m aimake_taiex fetch --source yahoo` 看格式對不對。
3. 手動跑一次 `bash deploy/daily_update.sh`，看 log 最後一行。
4. 裝 cron；隔天看 log 最後日期有沒有前進（紀律 7③）。
5. 裝 service＋代理；外網開得了再說。

## 刻意不做

- **不做 Telegram／LINE 通知**：先讓資料每天前進再說；通知是下一個決定。
- **不碰 ghost-house-v4 的任何排程、隧道、主機**。

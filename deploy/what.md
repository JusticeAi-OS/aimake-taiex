# deploy — GX10 上的每日更新、網頁常駐、taiex 專用 Tunnel

> 2026-11-24 建骨架；**2026-12-02 改寫成 GX10 實際要用的版本**（國睿裁：第一階段全部在 GX10，只給自己與家人用）。
> 每個檔頭註解都有安裝指令。每一行要在 GX10 實跑過才算數，跑過的在下表打 ✅。

## 用途（what）

| 檔 | 做什麼 | GX10 實跑 |
|---|---|---|
| `daily_update.sh` | 指數 `fetch --source twse` 增量 → `fetch-etf` 0050、006208 增量 → 月／週線回測報表 → `output/latest/`；**最後一行 `last: TAIEX=… 0050=… 006208=… rc=…`** | 未 |
| `aimake-taiex-update.service`＋`.timer` | systemd：週一到週五 台北 17:30 以 taiex 身分跑上面那支；關機漏跑開機補 | 未 |
| `aimake-taiex-web.service` | systemd：常駐 `web --host 127.0.0.1 --port 8014 --read-only`，開機自啟 | 未 |
| `cloudflared-taiex.service` | taiex 專用 Tunnel；token 在 `/etc/cloudflared/taiex.env`（root 600，不進 git） | 未 |

對外：`taiex.purefree.app` → Tunnel → `127.0.0.1:8014`；**Cloudflare Access 只放 Email 白名單**（Email 清單只在 Cloudflare 後台，不進 repo）。

## 為什麼這樣做（why）

- **只有一台在寫**：GX10 抓、GX10 存、GX10 排程。主力機只開發，不把資料送回 GX10（2026-12-02 定）。
- **一律官方、不用 yahoo**：yahoo 每次整段重抓，`merge` 同日以後抓的為準 ⇒ 會把 1997 起的官方歷史整段換成第三方。
  舊骨架「先 yahoo 後 twse」就有這個坑，改掉。GX10 是 Python 3.12，urllib 連證交所沒有 3.13+ 的 TLS 嚴格問題。
- **一支失敗不擋別支**：指數抓不到，ETF 照抓；每支自己「有洞不存」。
- **看門狗看 `last:` 那行**，不看退出碼（紀律 7③；鬼屋 2026-08 事故：排程準時跑、一個檔都沒轉）。
- **systemd timer 不用 cron**：`OnCalendar` 可直接寫 `Asia/Taipei`、`Persistent` 補跑、輸出進 journal。
- **網頁服務關進籠子**：整個檔案系統唯讀、網路只准 localhost（`IPAddressDeny=any`）、`--read-only` 不寫設定。
  更新服務只准寫 `data/` 與 `output/`。萬一網頁被打穿，碰不到別的、也連不出去。
- **Tunnel 與鬼屋分開**：獨立 tunnel、獨立 unit、`DynamicUser`；撤 taiex＝停這個 unit＋後台刪 tunnel，鬼屋 `cloudflared.service` 不受影響。
- **Access 而不是 Tailscale 給家人**：Tailscale 等於進家裡網路，碰得到 GX10；Access 只碰得到這個網頁，且驗證在 Cloudflare 端完成。

## 刻意不做

- **不開任何對外埠、不綁 0.0.0.0**：對外只有 Tunnel 主動往外連。
- **不做付費／公開註冊**：那是第二階段，另一台主機、另一套帳號系統；而且收費提供買賣訊號可能落入投顧規範，要先問法規（2026-12-02 討論）。
- **不做 LINE／Telegram 通知**：先讓資料每天前進。
- **不碰鬼屋的 tunnel、unit、使用者、資料**。
- **不畫 png**：排程不帶 `--png`（GX10 沒裝 matplotlib；網頁本來就畫圖）。

# aimake-taiex — 當下戰況

> 本檔＝**會過期的那半**。規則在 [`CONSTITUTION.md`](CONSTITUTION.md)（謹慎與風險版）。
> **沒讀過憲法不要動手。**

@CONSTITUTION.md

> 與 ghost-house-v4 完全隔離：不同 repo、不同工作區、不同排程、不共用資料。這裡沒有案件、沒有法條。

---

## 這是什麼／不是什麼

- 是：台灣加權指數的長週期趨勢追蹤＋回測器。月線為主、週線可切、日線只看。
- 規則來源：國睿口述（2026-11-23）——退場＝MACD 退潮且 RSI 一波比一波低；進場＝回到 5 年線；不判高點；無停損。
- 不是：下單系統、選股系統、預測系統。不連券商。

## 目錄

```
aimake_taiex/
  data.py         抓資料／匯入 CSV／快取／覆蓋率        what.md ← aimake_taiex/what.md
  indicators.py   SMA／EMA／MACD／Wilder RSI／波峰／重取樣
  signals.py      規則→布林欄位；設定載入與年→根換算
  backtest.py     long/flat 引擎與績效
  report.py       md／csv／json 報表、未收盤判定
  plot.py         靜態 png（選用 matplotlib）
  synth.py        合成資料（demo／測試）
  cli.py          fetch／status／backtest／demo／web／selftest
  web/            瀏覽器介面（stdlib http.server＋內嵌 lightweight-charts）   what.md ← web/what.md
deploy/           VPS 每日排程與服務骨架（未實跑）                        what.md ← deploy/what.md
tests/            pytest；selftest＝同一套
strategy.json     規則參數（範圍）
HumanRead/        工程札記（公開；不寫個人部位）
docs/             截圖
```

## 機器與資料拓樸（2026-11-24 快照）

| 角色 | 是 | 能做什麼 | 不能 |
|---|---|---|---|
| Claude 雲端容器 | 開發環境（本 session） | 寫程式、跑測試、Playwright 開頁面、經 Google Sheets 連接器抓 GOOGLEFINANCE | **連不到** twse／stooq／yahoo／CDN（代理擋；國睿 2026-11-23 拒絕開網路） |
| 國睿主力機（Windows） | 日常使用 | `fetch` 任一來源、`web` 本機開 | 尚未接進 session（Remote Control 資料夾清單為空） |
| **對外付費 IP 主機** | 國睿說有（2026-11-24）：可掛應用、每日排程、將來 app＋網站 | 跑 `deploy/`：每日抓資料＋回測＋web | **OS／位置／已掛什麼全部不知道**——接手第一件事問清楚再動 `deploy/` |
| Google Drive | 試算表「aimake-taiex 加權指數日線（GOOGLEFINANCE TPE:IX0001，自 2008-10）」，另有分頁 `etf0050`（`TPE:0050` 自 2003-11） | 開啟即更新；匯出 CSV 給 `--source csv` | 指數只有 2008-10-02 起；0050 價格不含息、已分割調整 |

**資料現況**：
- 真資料＝Google Finance 經試算表，`TPE:IX0001`，2008-10-02 ～ 2026-11-24，4,438 日，開高低收俱全（Open 常＝前收、Volume 0）。
- 5 年線 2013-09 起有值、10 年線 2018-10 起、**20 年線算不出來**。要更長：`twse`（1999 起）或 `yahoo`／`stooq`（約 1997 起），**三條都還沒實連過**。
- ⚠【待核】2026-11-23 收 36,812 → 11-24 收 40,122（+9%），對證交所前不入帳。
- Yahoo：國睿已申請帳號（2026-11-24）。**`fetch --source yahoo` 走的 chart 端點不需要帳號**；帳號若是給別的 API 用，憑證走環境變數不進 git。

## 當下狀態（接手第一眼看這裡）

- **★本 stage（2026-11-25·場一）→ `risk` 子指令：買在 5 年線以下之後會怎樣**。國睿：「我只是想測試用 5 年線或以下買入風險多大」。
  資料多一份：Google `TPE:0050` 自 **2003-11-25**（5,591 日，已含 2025 分割調整、價格不含息），5 年線 2008-10 起有值，把 2008 事件納進來。
  結果（細節在報表）：TAIEX 2013 起 7 月／**4 次事件**、0050 2008 起 28 月／**9 次事件**；線下買的 12 根前瞻最差 -3.4%（0050）、
  最深再跌最差 -23.7%（2008-10 那次，買在線下 30% 還再跌 24%）、60 根前瞻全正；基準（任一根買）12 根最差 -27%。
  ⚠ 樣本全落在台股 2003–2026 的長多頭；**1990 年那種跌破 5 年線後十幾年不回頭的情境不在資料裡**，報表末段寫明。
  另：國睿口述的那筆 ETF 進場（2020 年底）當時指數在 5 年線上方約 40%——不是線下買，是持有五年。
  設計筆記 `docs/design_全景_退休現金流.md`（零動工、三選項附代價）。

- **★本 stage（2026-11-24·場二）→ 瀏覽器介面上線＋制度文件補齊**：`aimake-taiex web`（預設 127.0.0.1:8014）：日／週／月切換（鍵 1/2/3）、←→ 平移、三圖同步十字線、每框架各自的均線根數可在頁面改並「存成預設」寫回 `strategy.json` 的 `timeframes`；其餘參數（MACD／RSI／退潮口徑／停損／成交）可改但只存瀏覽器。Playwright 實開驗過：零 console 錯誤、鍵盤平移有效、存檔有寫入。設定結構加 `timeframes`（per-tf 根數優先於 `ma_years` 換算；日線預設 20/60/120/240、支撐 240）。憲法／戰況／what.md×3／HumanRead／deploy 骨架同批建。
- **★前 stage（2026-11-24·場一）→ 真資料首跑**：Google Sheets 連接器＋GOOGLEFINANCE 拉到 2008-10 起日線；月線 2013-09 起 4 筆交易全正、年化 17.0% vs 買進持有 12.9%、MDD -19% vs -29%；週線同規則年化 5.1% vs 12.8%、26% 在場（規則為月線設計）。修兩錯：根數≠年（週線 5 年線＝260 根）、未收盤警語。
- **★前 stage（2026-11-23·場一）→ v0.1.0 建庫**：引擎、CLI、報表、合成 demo、31 測試（手算 Wilder RSI 抓到 ewm 錯）。現成工具查證：無開源專案做此組合；TradingView 可寫 Pine 做九成但邏輯仍要自寫。

## 尾巴（活的）

1. **GitHub repo 未建**：國睿開 public `aimake-taiex`，session 掛進去即可 push。目前只有容器內的獨立 git 與 zip。
2. **三條網路抓取路徑未實連**（twse／stooq／yahoo）：第一次在有網路的機器跑，格式不符會印欄名報錯。
3. **對外主機未知**：OS／路徑／反向代理／已有服務。`deploy/` 是骨架，**沒在任何機器上跑過**。
4. **週線參數未定**：同規則週線不成立；要不要另訂＝人裁。
5. **巡視四問的機器版未建**（憲法紀律 7）。同型三次再立。
6. **HumanRead 進 git 的決定待國睿裁**（憲法紀律 6）。
7. 2026-11-24 單日 +9% 待核。
8. **提領回測（需求賣出 vs 規則退場）未做**：設計筆記選項 B，等裁。

## 常用指令

```bash
python -m pip install -r requirements.txt matplotlib
python -m aimake_taiex fetch --source yahoo          # 或 twse／stooq／csv --csv 檔
python -m aimake_taiex status --config strategy.json
python -m aimake_taiex backtest --config strategy.json --png
python -m aimake_taiex web --config strategy.json    # http://127.0.0.1:8014/
python -m aimake_taiex selftest
```

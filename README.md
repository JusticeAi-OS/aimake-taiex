# aimake-taiex

**AI-made TAIEX long-cycle trend tracker & backtester.**
台灣加權指數（TAIEX）長週期趨勢追蹤＋回測器：月線／週線、5／10／20 年線、MACD 退潮、RSI 一波比一波低。

> 這個專案的規則來自一位長期投資人的口述，由 AI（Claude）寫成可回測的程式。
> 它只追蹤**一個標的**（加權指數），只做**一件事**（把一套退場／進場判斷變成可以回頭驗證的數字）。
> 不是投資建議；回測數字描述的是「這套規則在過去資料上會怎麼做」，不是未來。

---

## 規則（strategy.json 預設值＝原始口述）

| | 規則 | 參數 |
|---|---|---|
| 時間框架 | 月線為主（週線可切） | `--tf M` / `--tf W` |
| 三條線 | 5 年線、10 年線、20 年線，**以年設定、依時間框架換算根數**（月 ×12、週 ×52、日 ×245） | `ma_years: [5,10,20]` |
| **退場** | MACD 退潮 **且** RSI 一波比一波低 | `macd_fade`、`rsi_lower_highs` |
| **進場** | 指數回到 5 年線（最低價觸線且收盤守住，或收盤重新站回） | `entry`, `support_ma: 60` |
| 高點 | **不判**（沒有「漲太多出場」這種規則） | — |
| 停損 | **沒有**（原始規則沒有；可選開 `exit.stop_below_ma`） | `exit` |

名詞定義（寫死在程式，改參數不改定義）：

- **MACD 退潮**（`hist_decline`）：MACD 柱連續 N 根（預設 2）下降，且下降前那根柱是正值——「從正值高峰退下來」才叫退潮，負值區繼續跌不算。另有 `dead_cross`（DIF 下穿 DEA）、`dif_decline` 兩種口徑可選。
- **RSI 一波比一波低**：最近兩個**已確認**的 RSI 波峰，後峰 < 前峰；前峰要 ≥ 50（低檔小波不算潮）；後峰確認距今 ≤ 6 根。波峰用左右各 2 根的區間高點判，**右側 2 根走完才算確認**，所以月線會晚 2 個月知道——這是不偷看未來的代價。
- **回到 5 年線**：當期最低價 ≤ 5 年線 × 1.01 且收盤 ≥ 5 年線（觸線守住），或收盤 > 5 年線而前一期收盤 ≤ 5 年線（跌破後站回）。收盤在線下＝不進場，等站回。

⚠ **120 個月是 10 年，不是 5 年。** 5 年線＝月線 60 根＝週線 260 根。第一版把「60 根」寫死，切到週線就變成 1.15 年線還掛著 5 年線的名字——所以改成以年設定、程式換算；要直接指定根數就寫 `ma_windows`／`support_ma`，給了根數就不換算。

## 安裝

```bash
git clone <this repo> && cd aimake-taiex
python -m pip install -r requirements.txt        # pandas, numpy
python -m pip install matplotlib                 # 選用：要畫圖才裝
```

Python ≥ 3.10。

## 用法

```bash
# 1. 抓資料（擇一；存到 data/taiex_daily.csv，之後增量）
python -m aimake_taiex fetch --source csv --csv 從GoogleSheets匯出.csv   # 見下方「Google Finance」
python -m aimake_taiex fetch --source yahoo            # 第三方，1997-07 起，一次到位（2026-11-26 實連 OK）
python -m aimake_taiex fetch --source twse             # 官方證交所，1990-01 起，逐月抓、每請求間隔 3 秒，首次約 25 分鐘
python -m aimake_taiex fetch --source stooq            # 第三方 CSV；2026-11-26 實測被 JavaScript 驗證牆擋住，程式不繞
python -m aimake_taiex fetch --source csv --csv 我的檔.csv   # 自己的檔（Google Sheets GOOGLEFINANCE 匯出也行）

# 2. 看今天的狀態（三條線在哪、兩個退場條件各自成不成立）
python -m aimake_taiex status --config strategy.json

# 3. 回測並出報表（output/日期_TAIEX_M.md + signals.csv + trades.csv + metrics.json [+ png]）
python -m aimake_taiex backtest --config strategy.json --png
python -m aimake_taiex backtest --tf W --config strategy.json   # 週線

# 3b. 「買在 5 年線以下之後會怎樣」：條件式前瞻報酬／最深再跌／回本（不是回測進出場，是回答進場點風險）
python -m aimake_taiex risk --tf M --config strategy.json              # 支撐線＝該框架 support，前瞻 12/36/60 根
python -m aimake_taiex risk --tf M --support 120 --horizons 12,60      # 換成 10 年線

# 4. 瀏覽器介面：日／週／月切換、←→ 平移、每個框架的均線根數都在頁面上設
python -m aimake_taiex web --config strategy.json        # → http://127.0.0.1:8014/

# 不抓資料也能看管線會不會跑（合成資料，數字無意義）
python -m aimake_taiex demo --png

# 測試
python -m aimake_taiex selftest        # = pytest -q tests/
```

### 資料來源與覆蓋率

每份輸出第一行都是「資料自 X 到 Y、N 個交易日、來源、有沒有開高低」。**沒有這一行的數字不要信。**

| 來源 | 性質 | 歷史起點 | 開高低收 |
|---|---|---|---|
| Google Finance（經 Google Sheets） | 試算表 `=GOOGLEFINANCE("TPE:IX0001","all",DATE(1967,1,1),TODAY(),"DAILY")`，匯出 CSV 後 `--source csv` | **2008-10-02**（實測，4,438 日；更早沒有） | 有；Volume 為 0、Open 偶爾等於前日收盤 |
| `twse` | 證交所官方逐月 JSON：1999-01-05 起 `MI_5MINS_HIST`；1990-01-04 ～ 1998-12 `FMTQIK`（每日市場成交資訊） | **1990-01-04**（實測；再往前兩支端點都回「查詢日期小於…」） | 1999 起有；**1990–1998 只有收盤**，那段觸線判定用收盤代最低價 |
| `stooq` | stooq.com `^twii` CSV | — | 2026-11-26 實測：回的是 JavaScript 驗證頁不是 CSV。程式不做瀏覽器模擬，這條目前不可用 |
| `yahoo` | Yahoo Finance `^TWII` chart API（不需帳號） | **1997-07-02**（實測，7,203 日） | 有；約 140 個日期 close 為 null 會被丟掉（多為假日／當日未收） |
| `csv` | 你自己的檔 | — | 看檔案；只有收盤時「觸線」用收盤代最低價 |

**Google Finance 的代號是 `TPE:IX0001`**（IX0001＝證交所發行量加權股價指數代碼）；`TPE:TAIEX`、`INDEXTWSE:TAIEX` 等寫法都回 `#N/A`。它只有 2008-10 起的資料：5 年線 2013-09 起有值、10 年線 2018-10 起、**20 年線永遠算不出來**。要更長的歷史用 `twse`（官方，1990 起）或 `yahoo`（1997 起）。

均線要 60／120／240 個**月**才有值：資料從 1990-01 起，5 年線 1994-12 起有值、10 年線 1999-12、20 年線 2009-12。**可交易起點＝支撐線＋MACD＋RSI 暖機完那一根**（報表會印），只拿來看的長均線不擋回測。1990 年 2 月的高點本身在暖機期裡，**規則回測不到那次崩盤，但「跌破之後三十年」在資料裡**。

**多來源同日以後抓的為準**（`source` 欄記誰）。建議順序：先 `yahoo`（快）再 `twse`（官方覆蓋同日），這樣官方數字贏。

> 三條網路路徑 2026-11-26 在 Windows 主力機第一次實連：`yahoo` 通；`twse` 兩支端點格式如預期（解析器的 fixture 改成真回應取樣）；`stooq` 回 JavaScript 驗證頁。
> **Python 3.14 注意**：3.13 起 `ssl` 預設開 RFC 5280 嚴格驗證，證交所的憑證鏈缺 Subject Key Identifier，`urllib` 會以 `CERTIFICATE_VERIFY_FAILED: Missing Subject Key Identifier` 拒絕——同一條鏈 `curl`（Windows Schannel）驗證通過。要不要在程式裡對 twse 放掉嚴格模式（CA 鏈與主機名仍驗）是使用者的決定，程式目前**沒有**改 TLS 設定；在 Python ≤ 3.12 跑就沒這問題。

## 真資料實測（證交所官方 1990-01 ～ 2026-11-25，僅供理解規則性質）

| | 月線 | 週線 |
|---|---|---|
| 可交易起點 | 1994-12（5 年線＋MACD＋RSI 暖機完） | 1994-12 |
| 樣本 | 384 根、31.9 年 | 1,645 根、31.9 年 |
| 交易筆數 | 11（7 勝 4 負） | 18 |
| 持有時間比 | 82% | 47% |
| 策略 vs 買進持有（年化） | 7.0% vs 5.4% | 4.0% vs 5.5% |
| 最大回撤 | **-67% vs -64%** | -59% vs -65% |

**讀法**：第 1 筆 1995-08 進場後**穿過 2000 年崩盤沒有退場**（退場要 MACD 退潮與 RSI 一波比一波低在**同一根**成立，那次沒對上），
2003-04 才出，持有 92 個月 -17.8%——策略的最大回撤因此比買進持有還深。這是規則的性質，不是 bug；要比較「兩條件 N 根內先後成立」的口徑，
新增一個 `mode` 並排，不覆寫原規則。1990-02 的高點（收 12,495）落在暖機期，-79.5% 的那段崩盤規則看不到；再收回那個高點以上是 2020-07。
`risk`（買在 5 年線下）：84 個月／17 次事件；12 根前瞻最差 -41%、最深再跌 -48%、回本最久 40 個月、60 根前瞻 93% 為正。

### 起點敏感的例子：同一套規則、只用 Google Finance 2008-10 起的資料

| | 月線 | 週線 |
|---|---|---|
| 可交易起點 | 2013-09 | 2013-10 |
| 交易筆數 | 4（全部正報酬） | 5 |
| 持有時間比 | 69% | 26% |
| 策略 vs 買進持有（年化） | 17.0% vs 12.9% | 5.1% vs 12.8% |
| 最大回撤 | -19% vs -29% | -13% vs -31% |

**讀法**：資料從 2008-10 起時，月線 4 筆全正、回撤比買進持有淺——拉到 1990 起就是上面那張表。**同一套規則，起點不同，結論相反**；
4 筆就是 4 筆，不是統計。週線上同樣的規則太敏感，MACD 退潮與 RSI 波峰在週線頻繁出現，26% 的時間在場、整段 2023–2026 都空手——規則是為月線設計的，直接套週線不成立。報表末行「最新狀態」若當期尚未收盤會標 ⚠，那格不是訊號。

## 瀏覽器介面

![web](docs/screenshot_web_M.png)

- 鍵 `1`/`2`/`3` 切日／週／月；`←`/`→` 平移（Shift 快移）；`End` 回最新；滾輪縮放、拖曳平移。
- 三圖同步十字線；圖例顯示游標處的開高低收、各均線值、是否持有、是否退潮、是否一波比一波低。
- 右欄「設定」：**每個框架各自**的均線根數與支撐線（頁面會換算成約幾年）、MACD／RSI 參數、退潮口徑、波峰參數、
  停損、進場模式、成交方式、費用。「套用」只存這個瀏覽器；「存成預設」把**均線根數與支撐線**寫回 `strategy.json` 的 `timeframes`。
- 頁面不算指標：全部問 `/api/series`，與 CLI 報表同一份引擎。圖表用內嵌的 TradingView Lightweight Charts（Apache-2.0），離線可開。
- 預設只綁 127.0.0.1，沒有登入；要放到對外主機見 `deploy/what.md`。

## 回測怎麼算

- 只做多／空手，一次全倉，無槓桿、無放空。
- 訊號在該期收盤確認，**下一期開盤成交**（`execution.fill: "next_open"`；改 `"close"` 為同期收盤成交，較樂觀）。
- 費用與滑價 `fee_bps`／`slippage_bps` 預設 0——指數不能直接買，依你實際標的（0050／期貨）自填。
- 對照組＝同一可交易區間的買進持有。
- 報表列：總報酬、年化、最大回撤、持有時間比、交易數、勝率、每筆明細、**最新一根狀態**、已知限制。

## 選用項（預設關＝原始規則）

```json
"exit": {
  "macd_within_bars": 1,     // 1=兩條件同一根成立；3 或 6 = MACD 退潮在最近 N 根內出現過即可
  "stop_below_ma": null      // 120 = 收盤跌破 10 年線停損。注意：停損線若高於進場線會反覆進出
}
```

合成資料上實測過一種情境：觸到 5 年線進場後**沒有先漲一波就直接崩**，MACD 柱沒回正、RSI 波峰不過 50，原始規則整段不會出場。這不是 bug，是規則沒有停損的性質；要不要加是使用者的決定，所以做成選項、預設關。

## 專案結構

規則與紀律在 [`CONSTITUTION.md`](CONSTITUTION.md)（謹慎與風險版憲法），當下戰況在 [`CLAUDE.md`](CLAUDE.md)，每個部分的 what／why／刻意不做在各自的 `what.md`。

```
aimake_taiex/
  data.py        抓資料／匯入 CSV／快取／覆蓋率聲明
  indicators.py  SMA、EMA、MACD、Wilder RSI、區間高點、日→週／月重取樣
  signals.py     規則→布林欄位（macd_fading / rsi_lower_highs / exit_signal / entry_signal）
  backtest.py    long/flat 回測引擎與績效指標
  report.py      Markdown／CSV／JSON 報表
  plot.py        三欄圖（選用 matplotlib）
  synth.py       合成測試資料
  risk.py        條件式前瞻報酬研究（線下買 vs 任一根買；事件數才是 n）
  cli.py         命令列
  web/           瀏覽器介面（stdlib http.server＋內嵌 lightweight-charts）
deploy/          對外主機每日排程與服務骨架（未實跑）
strategy.json    規則參數（改這裡不改程式）；timeframes 區＝各框架的均線根數
tests/           44 項測試：手算對照、負向控制組、不偷看未來（截斷序列訊號逐根相同）
```

## 設計原則

1. **不偷看未來**：有一支測試把序列截斷在任意一根，要求截斷前的所有訊號與全長計算逐根相同。
2. **暖機期是 NaN 不是 0**：指標沒算出來就是沒算出來，補零會在資料開頭造出假訊號。
3. **規則寫成參數、定義寫死在程式**：同一個名詞（「退潮」）只有一個定義，改口徑要改 `mode` 而不是偷偷改數字。
4. **每份輸出先報覆蓋率**：資料從哪到哪、缺什麼欄位，數字才有意義。
5. **交易筆數少就說少**：月線 20 多年只會有個位數交易，勝率與年化是這幾筆的描述，不是統計性質。報表自己會寫這句。

## 授權

MIT。

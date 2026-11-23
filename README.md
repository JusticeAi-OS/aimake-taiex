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
| 時間框架 | 月線為主（週線可切） | `timeframe: "M"` |
| 三條線 | **5 年線＝60 月**、10 年線＝120 月、20 年線＝240 月 | `ma_windows: [60,120,240]` |
| **退場** | MACD 退潮 **且** RSI 一波比一波低 | `macd_fade`、`rsi_lower_highs` |
| **進場** | 指數回到 5 年線（最低價觸線且收盤守住，或收盤重新站回） | `entry`, `support_ma: 60` |
| 高點 | **不判**（沒有「漲太多出場」這種規則） | — |
| 停損 | **沒有**（原始規則沒有；可選開 `exit.stop_below_ma`） | `exit` |

名詞定義（寫死在程式，改參數不改定義）：

- **MACD 退潮**（`hist_decline`）：MACD 柱連續 N 根（預設 2）下降，且下降前那根柱是正值——「從正值高峰退下來」才叫退潮，負值區繼續跌不算。另有 `dead_cross`（DIF 下穿 DEA）、`dif_decline` 兩種口徑可選。
- **RSI 一波比一波低**：最近兩個**已確認**的 RSI 波峰，後峰 < 前峰；前峰要 ≥ 50（低檔小波不算潮）；後峰確認距今 ≤ 6 根。波峰用左右各 2 根的區間高點判，**右側 2 根走完才算確認**，所以月線會晚 2 個月知道——這是不偷看未來的代價。
- **回到 5 年線**：當期最低價 ≤ 5 年線 × 1.01 且收盤 ≥ 5 年線（觸線守住），或收盤 > 5 年線而前一期收盤 ≤ 5 年線（跌破後站回）。收盤在線下＝不進場，等站回。

⚠ **120 個月是 10 年，不是 5 年。** 5 年線在月線上是 60 根。本專案一律以「根數」為準。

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
python -m aimake_taiex fetch --source stooq            # 最快：一個 CSV 到位，第三方
python -m aimake_taiex fetch --source twse             # 官方證交所，逐月抓、每請求間隔 3 秒，首次約 15 分鐘
python -m aimake_taiex fetch --source yahoo            # 第三方，約自 1997-07
python -m aimake_taiex fetch --source csv --csv 我的檔.csv   # 自己的檔（Google Sheets GOOGLEFINANCE 匯出也行）

# 2. 看今天的狀態（三條線在哪、兩個退場條件各自成不成立）
python -m aimake_taiex status --config strategy.json

# 3. 回測並出報表（output/日期_TAIEX_M.md + signals.csv + trades.csv + metrics.json [+ png]）
python -m aimake_taiex backtest --config strategy.json --png
python -m aimake_taiex backtest --tf W --config strategy.json   # 週線

# 不抓資料也能看管線會不會跑（合成資料，數字無意義）
python -m aimake_taiex demo --png

# 測試
python -m aimake_taiex selftest        # = pytest -q tests/
```

### 資料來源與覆蓋率

每份輸出第一行都是「資料自 X 到 Y、N 個交易日、來源、有沒有開高低」。**沒有這一行的數字不要信。**

| 來源 | 性質 | 歷史起點 | 開高低收 |
|---|---|---|---|
| `twse` | 證交所官方 `MI_5MINS_HIST` 逐月 JSON | 程式自 1999-01 往今天逐月試抓，回空的月份跳過（實際起點以抓到的為準） | 有 |
| `stooq` | stooq.com `^twii` CSV | 以下載結果為準 | 有 |
| `yahoo` | Yahoo Finance `^TWII` | 約 1997-07 | 有 |
| `csv` | 你自己的檔 | — | 看檔案；只有收盤時「觸線」用收盤代最低價 |

均線要 60／120／240 個**月**才有值：資料從 1997 起，5 年線 2002 年起有值、10 年線 2007、20 年線 2017。**可交易起點＝最長均線暖機完那一根**（報表會印），之前的年份只能看、不能回測。要縮短暖機就把 `ma_windows` 拿掉 240。

> 開發時的容器連不上以上任何主機，`twse`／`stooq`／`yahoo` 三條抓取路徑**沒有實連測過**；證交所 JSON 的解析有用照文件格式造的 fixture 測（欄位依名稱對、民國年轉換、千分位）。第一次實跑若格式不符，程式會把欄位名印出來報錯，不會靜默吐空表。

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

```
aimake_taiex/
  data.py        抓資料／匯入 CSV／快取／覆蓋率聲明
  indicators.py  SMA、EMA、MACD、Wilder RSI、區間高點、日→週／月重取樣
  signals.py     規則→布林欄位（macd_fading / rsi_lower_highs / exit_signal / entry_signal）
  backtest.py    long/flat 回測引擎與績效指標
  report.py      Markdown／CSV／JSON 報表
  plot.py        三欄圖（選用 matplotlib）
  synth.py       合成測試資料
  cli.py         命令列
strategy.json    規則參數（改這裡不改程式）
tests/           31 項測試：手算對照、負向控制組、不偷看未來（截斷序列訊號逐根相同）
```

## 設計原則

1. **不偷看未來**：有一支測試把序列截斷在任意一根，要求截斷前的所有訊號與全長計算逐根相同。
2. **暖機期是 NaN 不是 0**：指標沒算出來就是沒算出來，補零會在資料開頭造出假訊號。
3. **規則寫成參數、定義寫死在程式**：同一個名詞（「退潮」）只有一個定義，改口徑要改 `mode` 而不是偷偷改數字。
4. **每份輸出先報覆蓋率**：資料從哪到哪、缺什麼欄位，數字才有意義。
5. **交易筆數少就說少**：月線 20 多年只會有個位數交易，勝率與年化是這幾筆的描述，不是統計性質。報表自己會寫這句。

## 授權

MIT。

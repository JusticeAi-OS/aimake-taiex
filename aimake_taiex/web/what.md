# web — 瀏覽器介面 what / why

> 2026-11-24 建（國睿：「必須在瀏覽器上面開，滑鼠或按鍵往右往左，日線月線週線切換，均線用設定的」）。

## 用途（what）

`aimake-taiex web` 起一個 stdlib `http.server`（預設 127.0.0.1:8014）：
- 三個同步圖：價格＋均線＋進出場箭頭／MACD（柱＋DIF／DEA＋退潮點）／RSI（＋一波比一波低點）。
- 框架切換：日／週／月（按鈕或鍵 1/2/3）。
- 平移：滑鼠拖曳、滾輪縮放、←→（Shift 快移）、End 回最新、Home 回最早。
- 右欄：最新狀態（未收盤 ⚠）、績效（策略 vs 買進持有）、交易明細、設定。
- 設定：**每個框架各自**的均線根數＋支撐線；MACD／RSI／退潮口徑／波峰參數／停損／進場模式／成交／費用。
  「套用」＝本瀏覽器 localStorage；「存成預設」＝POST 寫回 `strategy.json` 的 `timeframes[tf]`（只寫均線根數與支撐）。

## 為什麼這樣做（why）

- **頁面不算指標**：全部問 `/api/series`，引擎只有一份。頁面上的數字和 CLI 報表同源，才不會兩邊打架。
- **設定只改範圍**（承鬼屋三層）：定義在 code。「存成預設」只寫 `timeframes`，是刻意的——
  其餘參數是「這次看看」，寫回去會讓 CLI 預設跟著漂。頁面上有一行字講明這件事。
- **純標準庫後端**：零框架。一個人用的工具多一個 FastAPI 就多一個升級坑。
- **圖表函式庫內嵌**（lightweight-charts 4.2.3，Apache-2.0）：離線能開、CDN 掛了也能開。
- **預設綁 127.0.0.1**：沒有登入，對外要擋在反向代理／隧道後面。
- **紅漲綠跌**：台股慣例。

## 用法

```bash
python -m aimake_taiex web --config strategy.json           # 本機
python -m aimake_taiex web --host 0.0.0.0 --port 8014 ...   # VPS，前面要有代理
```

API：`GET /api/config`、`GET /api/series?tf=M&ma=60,120,240&support=60&macd=12,26,9&rsi=14&...`、
`POST /api/config/timeframes {tf, ma, support}`。參數名見 `server._parse_params`。

## 刻意不做

- **不做帳號／登入**：一人工具；對外的安全交給代理（見 `deploy/`）。
- **不做參數掃描按鈕**。
- **不存「本次查看參數」到 config**（見 why）。
- **不畫持有區間底色**：箭頭＋圖例「●持有」夠用；lightweight-charts 沒有原生區間底色，硬畫會多一層狀態。
- **不做手機版排版優化**：窄螢幕能看但不是設計目標。

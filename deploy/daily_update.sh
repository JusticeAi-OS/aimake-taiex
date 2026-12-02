#!/usr/bin/env bash
# aimake-taiex 每日更新。2026-12-02 起在 GX10（taiex 帳號）實跑。用法：bash deploy/daily_update.sh [repo 路徑]
# 一律官方：指數 twse 增量、ETF fetch-etf 增量。**不用 yahoo**——yahoo 每次整段重抓，合併時會把官方歷史整段換成第三方。
# 一支失敗不擋其他支；退出碼：0 全成功；1 有任何一支抓取失敗；2 回測失敗。
# ★ 看門狗判準是最後一行的 last=…（資料最後日期有沒有前進），不是退出碼。
set -u
REPO="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$REPO" || exit 2
if [ -x .venv/bin/python ]; then PY="${PYTHON:-.venv/bin/python}"; else PY="${PYTHON:-python3}"; fi
ETFS="${ETFS:-0050 006208}"
mkdir -p output/latest
ts() { date '+%Y-%m-%d %H:%M:%S'; }
rc=0
echo "[$(ts)] start"
$PY -m aimake_taiex fetch --source twse || { echo "[$(ts)] ! 指數 twse 失敗，快取不動"; rc=1; }
for c in $ETFS; do
  $PY -m aimake_taiex fetch-etf --code "$c" || { echo "[$(ts)] ! $c 失敗，快取不動"; rc=1; }
done
for tf in M W; do
  $PY -m aimake_taiex backtest --tf "$tf" --config strategy.json || { echo "[$(ts)] ! 回測 $tf 失敗"; rc=2; }
done
for f in output/*_TAIEX_M.md output/*_TAIEX_W.md; do
  [ -f "$f" ] && cp -f "$f" "output/latest/$(basename "$f" | sed -E 's/^[0-9]{8}_//')"
done
LAST=$($PY - "$ETFS" <<'PYEOF'
import sys, pandas as pd
from pathlib import Path
out = []
for name, p in [("TAIEX", Path("data/taiex_daily.csv"))] + [(c, Path(f"data/etf/{c}_daily.csv")) for c in sys.argv[1].split()]:
    out.append(f"{name}={pd.read_csv(p, usecols=['date'])['date'].max() if p.exists() else '無'}")
print(" ".join(out))
PYEOF
)
echo "[$(ts)] last: $LAST rc=$rc"
exit $rc

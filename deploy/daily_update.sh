#!/usr/bin/env bash
# aimake-taiex 每日更新（骨架，未實跑）。用法：bash deploy/daily_update.sh [repo 路徑]
# 退出碼：0 抓到資料且回測完成；1 抓取失敗（兩條來源都沒拿到）；2 回測失敗。
set -u
REPO="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$REPO" || exit 2
PY="${PYTHON:-python3}"
LOG="output/daily_update.log"
mkdir -p output/latest
ts() { date '+%Y-%m-%d %H:%M:%S'; }
{
  echo "[$(ts)] start"
  if ! $PY -m aimake_taiex fetch --source yahoo; then
    echo "[$(ts)] yahoo 失敗，退 twse 增量"
    if ! $PY -m aimake_taiex fetch --source twse --pause 3; then
      echo "[$(ts)] 兩條來源都失敗，資料未更新"; echo "[$(ts)] rc=1"; exit 1
    fi
  fi
  $PY -m aimake_taiex backtest --tf M --config strategy.json --png || { echo "[$(ts)] rc=2 (M)"; exit 2; }
  $PY -m aimake_taiex backtest --tf W --config strategy.json --png || { echo "[$(ts)] rc=2 (W)"; exit 2; }
  # 最新報表固定檔名，給網站／app 讀
  for f in output/*_TAIEX_M.md output/*_TAIEX_M.png output/*_TAIEX_W.md output/*_TAIEX_W.png; do
    [ -f "$f" ] && cp -f "$f" "output/latest/$(basename "$f" | sed -E 's/^[0-9]{8}_//')"
  done
  # ★ 看門狗判準：資料最後日期有沒有前進（不是 rc）
  LAST=$($PY - <<'PYEOF'
import pandas as pd
d = pd.read_csv("data/taiex_daily.csv", usecols=["date"])
print(d["date"].max())
PYEOF
)
  echo "[$(ts)] data_last=$LAST rc=0"
} 2>&1 | tee -a "$LOG"
exit "${PIPESTATUS[0]}"

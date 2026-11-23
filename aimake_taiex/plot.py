"""畫圖（選用；需 matplotlib）。三欄：價格＋均線＋進出場、MACD、RSI＋波峰。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def plot(frame: pd.DataFrame, cfg: dict, out: Path, title: str = "TAIEX") -> Path:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as e:  # 明講缺什麼，不靜默跳過
        raise SystemExit("畫圖需要 matplotlib：pip install matplotlib") from e

    f = frame
    fig, (a1, a2, a3) = plt.subplots(3, 1, figsize=(14, 10), sharex=True,
                                     gridspec_kw={"height_ratios": [3, 1, 1]})
    # 圖上一律英文標籤：多數機器沒有 CJK 字型，缺字會變方塊；中文說明在 .md 報表
    a1.plot(f.index, f["close"], color="#222", lw=1.2, label="close")
    for w, c in zip(cfg["ma_windows"], ["#1f77b4", "#ff7f0e", "#2ca02c", "#9467bd"]):
        col = f"ma{int(w)}"
        if col in f:
            a1.plot(f.index, f[col], lw=1.0, color=c, label=f"SMA{int(w)}")
    if "position" in f:
        pos = f["position"].fillna(0).astype(int)
        buys = f.index[(pos.diff() == 1)]
        sells = f.index[(pos.diff() == -1)]
        a1.scatter(buys, f.loc[buys, "close"], marker="^", s=80, color="green", zorder=5, label="entry")
        a1.scatter(sells, f.loc[sells, "close"], marker="v", s=80, color="red", zorder=5, label="exit")
        a1.fill_between(f.index, f["close"].min(), f["close"].max(), where=pos.to_numpy() == 1, color="green", alpha=0.05)
    a1.set_yscale("log")
    a1.set_title(title)
    a1.legend(loc="upper left", fontsize=8)
    a1.grid(alpha=0.3)

    a2.bar(f.index, f["macd_hist"], width=20, color=["#2ca02c" if v >= 0 else "#d62728" for v in f["macd_hist"].fillna(0)])
    a2.plot(f.index, f["macd_dif"], lw=0.9, color="#1f77b4", label="DIF")
    a2.plot(f.index, f["macd_dea"], lw=0.9, color="#ff7f0e", label="DEA")
    fade = f.index[f["macd_fading"].fillna(False).astype(bool)]
    a2.scatter(fade, f.loc[fade, "macd_hist"], s=12, color="black", zorder=5, label="fading")
    a2.axhline(0, color="#999", lw=0.6)
    a2.legend(loc="upper left", fontsize=8)
    a2.grid(alpha=0.3)

    a3.plot(f.index, f["rsi"], lw=1.0, color="#9467bd", label="RSI")
    lh = f.index[f["rsi_lower_highs"].fillna(False).astype(bool)]
    a3.scatter(lh, f.loc[lh, "rsi"], s=12, color="red", zorder=5, label="lower highs")
    for y in (30, 50, 70):
        a3.axhline(y, color="#bbb", lw=0.6)
    a3.set_ylim(0, 100)
    a3.legend(loc="upper left", fontsize=8)
    a3.grid(alpha=0.3)
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=120)
    plt.close(fig)
    return out

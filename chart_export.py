"""選擇性輸出深色泡泡雷達 PNG。沒有 matplotlib 時略過，不影響摘要。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

UP = "#e5484d"
DOWN = "#30a46c"
FLAT = "#8b9bb4"


def export_radar_png(sector: pd.DataFrame, as_of: str | None, trading_days: int, path: str | Path) -> str | None:
    if sector is None or sector.empty:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except Exception:
        return None

    font_candidates = [
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    ]
    for font_path in font_candidates:
        if Path(font_path).exists():
            font_manager.fontManager.addfont(font_path)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=font_path).get_name()
            break
    plt.rcParams["axes.unicode_minus"] = False

    plot = sector.copy()
    colors = plot["direction"].map({"流入": UP, "流出": DOWN, "平衡": FLAT}).fillna(FLAT)
    sizes = plot["size_20d"].clip(lower=0.1)
    sizes = 80 + 920 * (sizes / sizes.max())
    fig, ax = plt.subplots(figsize=(10.5, 7.2), facecolor="#0b1220")
    ax.set_facecolor("#0b1220")
    ax.scatter(plot["net_5d"], plot["momentum"], s=sizes, c=colors, alpha=0.78, edgecolors="#e6edf3", linewidths=0.5)
    ax.axhline(0, color="#5b718c", linestyle="--", linewidth=0.8)
    ax.axvline(0, color="#5b718c", linestyle="--", linewidth=0.8)
    ax.set_xscale("symlog", linthresh=10)
    ax.set_yscale("symlog", linthresh=10)
    top = plot.nlargest(min(12, len(plot)), "size_20d")
    for row in top.itertuples(index=False):
        ax.annotate(row.sector, (row.net_5d, row.momentum), color="#e6edf3", fontsize=8, xytext=(0, 8), textcoords="offset points", ha="center")
    title = f"板塊資金雷達｜資料至 {as_of or '無資料'}（近 {int(trading_days or 0)} 個交易日）"
    ax.set_title(title, color="#f2f7fc", fontsize=13, pad=12)
    ax.set_xlabel("近5日法人淨買超估算金額（億元）", color="#c4d3e4")
    ax.set_ylabel("力道：近5日相對近20日平均（億元）", color="#c4d3e4")
    ax.tick_params(colors="#a9bccd")
    for spine in ax.spines.values():
        spine.set_color("#2c425f")
    ax.grid(color="#1d2c42", linewidth=0.6)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(target, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    return str(target)

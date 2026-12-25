"""選擇性輸出深色泡泡雷達與價量四象限 PNG。沒有 matplotlib 時略過，不影響摘要。"""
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


def export_quadrant_png(frame: pd.DataFrame, as_of: str | None, prev_date: str | None, path: str | Path) -> str | None:
    if frame is None or frame.empty:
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

    colors = {
        "價量齊揚": "#e5484d",
        "逆勢抗跌": "#f0b429",
        "資金撤出／修正": "#30a46c",
        "資金進場／股價未漲": "#5aa7ff",
        "近軸／持平": "#8b9bb4",
    }
    plot = frame.copy()
    fig, ax = plt.subplots(figsize=(10.8, 7.4), facecolor="#0b1220")
    ax.set_facecolor("#0b1220")
    for label, part in plot.groupby("quadrant"):
        ax.scatter(
            part["share_delta"],
            part["daily_return"],
            s=70,
            c=colors.get(label, "#8b9bb4"),
            alpha=0.82,
            edgecolors="#e6edf3",
            linewidths=0.4,
            label=label,
        )
    ax.axhline(0, color="#5b718c", linestyle="--", linewidth=0.8)
    ax.axvline(0, color="#5b718c", linestyle="--", linewidth=0.8)
    ranked = plot.assign(_score=plot["share_delta"].abs() + plot["daily_return"].abs())
    top = ranked.nlargest(min(12, len(ranked)), "_score")
    for row in top.itertuples(index=False):
        ax.annotate(row.sector, (row.share_delta, row.daily_return), color="#e6edf3", fontsize=8,
                    xytext=(4, 6), textcoords="offset points")
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    ax.text(x1, y1, "第一象限：價量齊揚", color="#d5e2ef", fontsize=9, ha="right", va="top")
    ax.text(x0, y1, "第二象限：逆勢抗跌", color="#d5e2ef", fontsize=9, ha="left", va="top")
    ax.text(x0, y0, "第三象限：資金撤出／修正", color="#d5e2ef", fontsize=9, ha="left", va="bottom")
    ax.text(x1, y0, "第四象限：資金進場／股價未漲", color="#d5e2ef", fontsize=9, ha="right", va="bottom")
    title = f"成交比重增減 × 當日漲跌幅｜{as_of or '無資料'} vs {prev_date or '無資料'}"
    ax.set_title(title, color="#f2f7fc", fontsize=13, pad=12)
    ax.set_xlabel("成交比重增減（百分點，當日−前日）｜市場熱度代理，非三大法人買賣超", color="#c4d3e4")
    ax.set_ylabel("當日漲跌幅（%）", color="#c4d3e4")
    ax.tick_params(colors="#a9bccd")
    for spine in ax.spines.values():
        spine.set_color("#2c425f")
    ax.grid(color="#1d2c42", linewidth=0.6)
    legend = ax.legend(facecolor="#121c2e", edgecolor="#2c425f", labelcolor="#e6edf3", fontsize=8)
    if legend:
        legend.get_frame().set_alpha(0.9)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(target, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    return str(target)

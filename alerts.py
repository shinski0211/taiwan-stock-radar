#!/usr/bin/env python3
"""產出每日資金流摘要，供排程通知使用。

只輸出 JSON / Markdown，不讀取權杖、不對外發送。
"""
from __future__ import annotations

import argparse
import json
import os
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from chart_export import export_quadrant_png, export_radar_png
from turnover_quadrant import collect_quadrant_snapshot
from digest_text import digest_headline_block
from money_flow import (
    collect_tide_bundle,
    consecutive_streaks,
    joint_rankings,
    muted_gain_candidates,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_RULES = ROOT / "config" / "alert_rules.toml"


def load_rules(path: Path | None = None) -> dict:
    source = Path(path) if path else DEFAULT_RULES
    if not source.exists():
        return {
            "tide": {"enabled": True},
            "joint": {"enabled": True, "threshold_yi": 0.5, "window": "5d"},
            "streak": {"enabled": True, "min_days": 3, "column": "net_shares"},
            "muted": {"enabled": True, "min_buy_yi": 1.0, "max_return_pct": 2.0},
        }
    return tomllib.loads(source.read_text(encoding="utf-8"))


def _records(frame: pd.DataFrame, columns: list[str], limit: int = 12) -> list[dict]:
    if frame is None or frame.empty:
        return []
    keep = [column for column in columns if column in frame.columns]
    rows = []
    for item in frame[keep].head(limit).to_dict(orient="records"):
        clean = {}
        for key, value in item.items():
            if isinstance(value, float):
                clean[key] = None if value != value else round(value, 3)
            else:
                clean[key] = value
        rows.append(clean)
    return rows


def evaluate_alerts(bundle: dict, rules: dict | None = None) -> dict:
    rules = rules or load_rules()
    stocks = bundle.get("stocks")
    daily = bundle.get("daily")
    flips = bundle.get("flips")
    returns = bundle.get("returns")
    alerts = []

    tide_rule = rules.get("tide") or {}
    if tide_rule.get("enabled", True) and flips is not None and not flips.empty:
        for row in flips.itertuples(index=False):
            alerts.append({
                "type": "tide_flip",
                "title": f"{row.sector} {row.flip}",
                "detail": f"近5日估算淨額由 {row.prev_net_5d:+.2f} 億轉為 {row.net_5d:+.2f} 億",
                "sector": row.sector,
                "flip": row.flip,
            })

    joint_rule = rules.get("joint") or {}
    joint = {"同買": pd.DataFrame(), "同賣": pd.DataFrame()}
    if joint_rule.get("enabled", True):
        joint = joint_rankings(
            stocks,
            threshold_yi=float(joint_rule.get("threshold_yi", 0.5)),
            window=str(joint_rule.get("window", "5d")),
        )
        for label, frame in joint.items():
            for row in frame.head(8).itertuples(index=False):
                alerts.append({
                    "type": "joint_" + ("buy" if label == "同買" else "sell"),
                    "title": f"{label} {row.name} {row.code}",
                    "detail": f"外資 {getattr(row, 'foreign_5d', 0):+.2f} 億、投信 {getattr(row, 'trust_5d', 0):+.2f} 億（估算值）",
                    "code": row.code,
                })

    streak_rule = rules.get("streak") or {}
    streaks = pd.DataFrame()
    if streak_rule.get("enabled", True):
        streaks = consecutive_streaks(
            daily,
            column=str(streak_rule.get("column", "net_shares")),
            min_days=int(streak_rule.get("min_days", 3)),
        )
        for row in streaks.head(10).itertuples(index=False):
            alerts.append({
                "type": "streak",
                "title": f"{row.name} {row.code} {row.direction} {row.streak} 日",
                "detail": "以三大法人買賣超股數連續同向計算，缺日即中斷",
                "code": row.code,
            })

    muted_rule = rules.get("muted") or {}
    muted = pd.DataFrame()
    if muted_rule.get("enabled", True):
        muted = muted_gain_candidates(
            stocks,
            returns,
            min_buy_yi=float(muted_rule.get("min_buy_yi", 1.0)),
            max_return_pct=float(muted_rule.get("max_return_pct", 2.0)),
        )
        for row in muted.head(8).itertuples(index=False):
            alerts.append({
                "type": "muted_gain",
                "title": f"買多漲少 {row.name} {row.code}",
                "detail": f"近5日估算淨買超 {row.net_5d:+.2f} 億，近5日漲幅 {row.return_5d:+.2f}%",
                "code": row.code,
            })

    return {"alerts": alerts, "joint": joint, "streaks": streaks, "muted": muted}


def build_digest(bundle: dict | None = None, rules: dict | None = None) -> dict:
    rules = rules or load_rules()
    bundle = bundle or collect_tide_bundle()
    evaluated = evaluate_alerts(bundle, rules)
    sector = bundle.get("sector")
    stocks = bundle.get("stocks")
    official = (bundle.get("official") or {}).get("combined")
    headline = digest_headline_block(
        bundle.get("as_of"),
        len(bundle.get("dates") or []),
        sector,
        bundle.get("flips"),
    )
    digest = {
        "generated_at": datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M 台北時間"),
        "as_of": bundle.get("as_of"),
        "trading_days": len(bundle.get("dates") or []),
        "header": headline["header"],
        "summary": headline["summary"],
        "freshness": bundle.get("freshness"),
        "estimate_note": "三大法人買賣超股數 × 最新收盤價的估算",
        "fetched_markets": bundle.get("fetched_markets") or [],
        "mapped_markets": bundle.get("mapped_markets") or bundle.get("markets") or [],
        "price_dates": bundle.get("price_dates") or {},
        "coverage": bundle.get("coverage") or {},
        "official_institutional": official,
        "warnings": bundle.get("warnings") or [],
        "top_inflow": _records(sector, ["sector", "net_5d", "momentum", "tide", "buy_count", "stock_count", "top_name"]),
        "top_outflow": _records(
            sector.sort_values("net_5d") if sector is not None and not sector.empty else sector,
            ["sector", "net_5d", "momentum", "tide", "buy_count", "stock_count", "top_name"],
        ),
        "flips": _records(bundle.get("flips"), ["sector", "flip", "prev_net_5d", "net_5d"]),
        "top_stock_buy": _records(stocks, ["code", "name", "sector", "net_5d", "foreign_5d", "trust_5d", "dealer_5d"]),
        "alerts": evaluated["alerts"],
        "rules": rules,
        "disclaimer": "這是資金流向整理，不是買賣建議。",
        "chart_png": None,
    }
    return digest


def digest_markdown(digest: dict) -> str:
    freshness = digest.get("freshness") or {}
    lines = [
        digest.get("header") or f"資料日期 {digest.get('as_of') or '無資料'}",
        "",
        digest.get("summary") or "目前沒有足夠的板塊資金資料可整理。這是資金流向整理，不是買賣建議。",
        "",
        f"- 產出時間：{digest.get('generated_at')}",
        f"- 資料狀態：{freshness.get('label', '未知')}",
        f"- 已抓取市場：{'＋'.join(digest.get('fetched_markets') or []) or '無'}",
        f"- 實際納入雷達：{'＋'.join(digest.get('mapped_markets') or []) or '無'}",
        "",
        "## 官方三大法人（上市＋上櫃，億元）",
    ]
    official = digest.get("official_institutional")
    if official:
        def _yi(raw):
            return f"{(raw or 0) / 1e8:+,.2f}"

        lines.extend([
            f"- 外資：{_yi(official.get('foreign_net'))} 億元",
            f"- 投信：{_yi(official.get('trust_net'))} 億元",
            f"- 自營商：{_yi(official.get('dealer_net'))} 億元",
            f"- 合計：{_yi(official.get('total_net'))} 億元",
        ])
    else:
        lines.append("- 官方金額暫時無法取得")
    lines.extend(["", "## 漲潮／退潮翻轉"])
    if digest.get("flips"):
        for row in digest["flips"]:
            lines.append(f"- {row['sector']}：{row['flip']}（{row['prev_net_5d']:+.2f} → {row['net_5d']:+.2f} 億，估算值）")
    else:
        lines.append("- 今日無板塊翻轉，或資料不足")
    lines.extend(["", "## 觸發規則"])
    if digest.get("alerts"):
        for alert in digest["alerts"][:20]:
            lines.append(f"- {alert['title']}｜{alert['detail']}")
    else:
        lines.append("- 目前沒有達到門檻的通知")
    if digest.get("warnings"):
        lines.extend(["", "## 資料警告"])
        for warning in digest["warnings"][:12]:
            lines.append(f"- {warning}")
    lines.extend(["", digest.get("disclaimer", "")])
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="產出每日資金流摘要，不對外發送")
    parser.add_argument("--format", choices=["json", "markdown", "both"], default="both")
    parser.add_argument("--rules", default=str(DEFAULT_RULES))
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--chart", action="store_true", help="若已安裝 matplotlib，另存深色泡泡雷達與價量四象限 PNG")
    parser.add_argument("--send", action="store_true", help="僅在 ALERT_DRY_RUN=false 且已設定 DISCORD_WEBHOOK_URL 時送出")
    args = parser.parse_args(argv)
    bundle = collect_tide_bundle()
    digest = build_digest(bundle, load_rules(Path(args.rules)))
    markdown = digest_markdown(digest)
    if args.output_dir:
        folder = Path(args.output_dir)
        folder.mkdir(parents=True, exist_ok=True)
        if args.chart:
            png = export_radar_png(
                bundle.get("sector"),
                bundle.get("as_of"),
                len(bundle.get("dates") or []),
                folder / "sector_radar.png",
            )
            digest["chart_png"] = png
            quadrant = collect_quadrant_snapshot("industry")
            digest["quadrant_png"] = export_quadrant_png(
                quadrant.get("frame"),
                quadrant.get("as_of"),
                quadrant.get("prev_date"),
                folder / "turnover_quadrant.png",
            )
        (folder / "tide_digest.json").write_text(json.dumps(digest, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / "tide_digest.md").write_text(markdown, encoding="utf-8")
    if args.format in {"json", "both"}:
        print(json.dumps(digest, ensure_ascii=False, indent=2))
    if args.format in {"markdown", "both"}:
        print(markdown)
    if args.send:
        dry_run = str(os.environ.get("ALERT_DRY_RUN", "true")).strip().lower()
        webhook = str(os.environ.get("DISCORD_WEBHOOK_URL", "")).strip()
        if dry_run == "false" and webhook:
            from notifier import send_alert

            send_alert(
                markdown,
                quote_timestamp=digest.get("generated_at"),
                data_source="盤後資金流摘要",
            )
        else:
            print("略過發送：需要 ALERT_DRY_RUN=false 且已設定 DISCORD_WEBHOOK_URL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

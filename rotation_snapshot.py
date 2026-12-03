"""Build and validate the post-close snapshot consumed by the bubble chart."""
import argparse
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from theme_radar import THEMES
from market_history import history

SCHEMA = 1
SNAPSHOT_URL = "https://raw.githubusercontent.com/shinski0211/taiwan-stock-radar/radar-data/rotation-latest.json"

def build(data, as_of, themes=None):
    themes = THEMES if themes is None else themes
    d = data.copy()
    d["date"] = pd.to_datetime(d["date"]).dt.normalize()
    end = pd.Timestamp(as_of)
    d = d.loc[d["date"] <= end]
    days = pd.DatetimeIndex(d.loc[d.stock == "TSE", "date"].unique()).sort_values()[-40:]
    if len(days) < 40 or days[-1] != end:
        raise ValueError(f"交易日 {as_of} 尚無完整大盤日線；保留上一版")
    d = d.loc[d.date.isin(days) & d.stock.ne("TSE")]
    codes = sorted(set().union(*map(set, themes.values())))
    if d.duplicated(["date", "stock"]).any():
        raise ValueError("有重複的個股交易日資料")
    prices = d.pivot(index="date", columns="stock", values="close").reindex(index=days, columns=codes)
    volume = d.pivot(index="date", columns="stock", values="volume").reindex_like(prices)
    valid = (prices.gt(0) & prices.lt(float("inf")) & volume.ge(0) & volume.lt(float("inf"))).all()
    covered = set(valid[valid].index)
    counts = {name: len(set(members) & covered) for name, members in themes.items()}
    if any(counts[name] < max(min(3, len(members)), .75 * len(members)) for name, members in themes.items()):
        raise ValueError(f"觀察名單覆蓋率不足：{counts}；保留上一版")
    amount = prices.loc[:, sorted(covered)] * volume.loc[:, sorted(covered)] * 1000
    divisors = {code: sum(code in members for members in themes.values()) for code in covered}
    amount = amount.div(pd.Series(divisors))
    groups = pd.DataFrame({name: amount[sorted(set(members) & covered)].sum(axis=1) for name, members in themes.items()})
    total = groups.sum(axis=1)
    if not total.gt(0).all():
        raise ValueError("觀察名單成交金額不足")
    shares = groups.div(total, axis=0) * 100
    frames = []
    for i in range(24, len(shares)):
        prior = shares.iloc[i-24:i-4].mean()
        recent = shares.iloc[i-4:i+1].mean()
        frames.append({
            "date": days[i].date().isoformat(),
            "themes": [{"name": name, "share": round(float(recent[name]), 4),
                        "delta": round(float(recent[name]-prior[name]), 4)} for name in themes],
        })
    return {"schema": SCHEMA, "as_of": as_of.isoformat(), "frames": frames, "coverage": {
        name: {"available": counts[name], "total": len(members)} for name, members in themes.items()
    }}

def live(as_of):
    codes = sorted(set().union(*map(set, THEMES.values())))
    symbols = [code + market for code in codes for market in (".TW", ".TWO")]
    data, _ = history(symbols + ["^TWII"], 550, False)
    if data.empty:
        raise ValueError("行情來源未回傳資料")
    return build(data, as_of)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--date", type=date.fromisoformat, default=datetime.now(ZoneInfo("Asia/Taipei")).date())
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--input-csv", type=Path, help="Replay a historical export with stock, date, close, volume (lots).")
    args = p.parse_args()
    data = build(pd.read_csv(args.input_csv, dtype={"stock": str}), args.date) if args.input_csv else live(args.date)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))+"\n", encoding="utf-8")
    print(f"{data['as_of']}: {len(data['frames'])} frames; {data['coverage']}")

if __name__ == "__main__":
    main()

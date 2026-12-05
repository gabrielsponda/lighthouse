#!/usr/bin/env python3
"""Daily Google Trends signal per theme (best effort: pytrends is unofficial and Google often rate-limits cloud IPs).

Each request carries the anchor "roblox" plus up to 4 theme queries, so values from different requests can be
rescaled to the same anchor. Saves the last 7 days (hourly) and 3 months (daily) worldwide and for Brazil.
Output: data/trends/YYYY-MM-DD.json. Failures are logged and partial data is saved.
"""
import json, os, sys, time
from datetime import datetime, timezone

from themes import all_queries

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
NOW = datetime.now(timezone.utc)
ANCHOR = "roblox"


def main():
    try:
        from pytrends.request import TrendReq
    except ImportError:
        print("trends skipped: pytrends not installed", file=sys.stderr); return
    qs = [(t, q[0]) for t, q in all_queries().items()]
    out = {"at": NOW.isoformat(), "anchor": ANCHOR, "series": {}, "errors": []}
    try:
        py = TrendReq(hl="en-US", tz=0, timeout=(10, 30))  # no retries: pytrends breaks with urllib3 2.x when retries > 0
    except Exception as e:
        print(f"trends failed to start: {e}", file=sys.stderr); return
    for geo in ("", "BR"):
        for tf in ("now 7-d", "today 3-m"):
            key = f"{geo or 'world'}|{tf}"
            out["series"][key] = {}
            for k in range(0, len(qs), 4):
                batch = qs[k:k + 4]
                df, err = None, None
                for wait in (0, 45, 120):  # Google answers 429 in bursts; back off and retry
                    time.sleep(wait)
                    try:
                        py.build_payload([ANCHOR] + [q for _, q in batch], timeframe=tf, geo=geo)
                        df, err = py.interest_over_time(), None
                        break
                    except Exception as e:
                        err = e
                        if "429" not in str(e): break
                try:
                    if err: raise err
                    if df is None or df.empty: continue
                    anchor = df[ANCHOR].replace(0, None)
                    for theme, q in batch:
                        if q in df:  # rescale to anchor so batches are comparable: value / anchor * 100
                            rel = (df[q] / anchor * 100).round(2)
                            out["series"][key][theme] = {"q": q, "t": [i.isoformat() for i in df.index],
                                                         "raw": df[q].tolist(), "rel": [None if v != v else v for v in rel.tolist()]}
                except Exception as e:
                    out["errors"].append(f"{key} {[q for _, q in batch]}: {e}")
                time.sleep(8)
    p = os.path.join(ROOT, "trends", NOW.strftime("%Y-%m-%d") + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(out, open(p, "w"), ensure_ascii=False, separators=(",", ":"))
    n = sum(len(v) for v in out["series"].values())
    print(f"trends: {n} series, {len(out['errors'])} errors", flush=True)


if __name__ == "__main__":
    main()

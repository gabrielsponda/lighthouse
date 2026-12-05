#!/usr/bin/env python3
"""Daily TikTok signal per theme through an Apify actor (needs the APIFY_TOKEN secret; skipped without it).

TikTok has no public API for commercial use, so this uses a paid data provider instead of scraping TikTok
directly from GitHub's IPs. Actor: igolaizola/tiktok-scraper (~US$0.20 per 1,000 videos). With the defaults
(22 themes x 20 videos a day) that is ~13K videos a month, about US$2.60, inside Apify's free monthly credit.
Output: data/tiktok/YYYY-MM-DD.json with, per theme, video count, views of videos posted in the last 7 days,
and the top 10 videos.
"""
import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, timezone

from themes import all_queries

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
NOW = datetime.now(timezone.utc)
ACTOR = os.environ.get("TIKTOK_ACTOR") or "igolaizola~tiktok-scraper"
PER = int(os.environ.get("TIKTOK_PER_THEME") or 20)


def main():
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        print("tiktok skipped: no APIFY_TOKEN secret", flush=True); return
    qs = {t: q[0] for t, q in all_queries().items()}
    body = json.dumps({"searchQueries": list(qs.values()), "maxVideosPerInput": PER, "maxTotalVideos": PER * len(qs)}).encode()
    url = f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items?" + urllib.parse.urlencode({"token": token, "timeout": 600})
    try:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=660) as r:
            items = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"tiktok failed: {e}", file=sys.stderr); return
    by_q = {}
    for it in items if isinstance(items, list) else []:
        by_q.setdefault(it.get("searchQuery") or it.get("input") or "", []).append(it)
    week = NOW.timestamp() - 7 * 86400
    out = {"at": NOW.isoformat(), "actor": ACTOR, "items": len(items) if isinstance(items, list) else 0, "themes": {}}
    for theme, q in qs.items():
        vids = []
        for it in by_q.get(q, []):
            ct = it.get("createTime")
            try: ct = float(ct)
            except Exception: ct = None
            vids.append({"id": it.get("id"), "views": it.get("playCount") or 0, "likes": it.get("diggCount") or 0,
                         "shares": it.get("shareCount") or 0, "t": (it.get("text") or "")[:150], "ct": ct,
                         "author": (it.get("authorMeta") or {}).get("name")})
        recent = [v for v in vids if v["ct"] and v["ct"] >= week]
        out["themes"][theme] = {"q": q, "n": len(vids), "n_7d": len(recent), "views": sum(v["views"] for v in vids),
                                "views_7d": sum(v["views"] for v in recent), "top": sorted(vids, key=lambda v: -v["views"])[:10]}
    p = os.path.join(ROOT, "tiktok", NOW.strftime("%Y-%m-%d") + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(out, open(p, "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"tiktok ok: {out['items']} videos, {sum(1 for v in out['themes'].values() if v['n'])} themes with data", flush=True)


if __name__ == "__main__":
    main()

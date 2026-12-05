#!/usr/bin/env python3
"""Daily TikTok signal per theme through an Apify actor (needs the APIFY_TOKEN secret; skipped without it).

TikTok has no public API for commercial use, so this uses a paid data provider instead of scraping TikTok
directly from GitHub's IPs. Actor: igolaizola/tiktok-scraper (US$0.30 per 1,000 videos on the free plan). With the defaults
(22 themes x 15 videos a day) that is ~10K videos a month, about US$3, inside Apify's US$5 free monthly credit.
Output: data/tiktok/YYYY-MM-DD.json with, per theme, video count, views of videos posted in the last 7 days,
and the top 10 videos.
"""
import json, os, sys, time, urllib.request
from datetime import datetime, timezone

from themes import all_queries

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
NOW = datetime.now(timezone.utc)
ACTOR = os.environ.get("TIKTOK_ACTOR") or "igolaizola~tiktok-scraper"
PER = int(os.environ.get("TIKTOK_PER_THEME") or 15)


def main():
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        print("tiktok skipped: no APIFY_TOKEN secret", flush=True); return
    # Hashtags, not keyword search: TikTok's search endpoint answers the provider with a Cloudflare challenge (403).
    qs = {t: q[0].replace(" ", "").replace("+", "plus").lower() for t, q in all_queries().items()}  # "roblox kaiju" -> robloxkaiju
    body = json.dumps({"hashtags": list(qs.values()), "maxVideosPerInput": PER, "maxTotalVideos": PER * len(qs)}).encode()
    api = "https://api.apify.com/v2"
    def call(path, data=None):
        req = urllib.request.Request(f"{api}{path}{'&' if '?' in path else '?'}token={token}", data=data,
                                     headers={"Content-Type": "application/json"}, method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read().decode("utf-8"))
    try:  # async run + polling (run-sync caps the wait at 300 s)
        run = call(f"/acts/{ACTOR}/runs", body)["data"]
        for _ in range(60):
            time.sleep(15)
            run = call(f"/actor-runs/{run['id']}")["data"]
            if run["status"] in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"): break
        if run["status"] != "SUCCEEDED":
            log = ""
            try:
                req = urllib.request.Request(f"{api}/logs/{run['id']}?token={token}")
                with urllib.request.urlopen(req, timeout=60) as r: log = r.read().decode("utf-8", "replace")[-2500:]
            except Exception: pass
            raise RuntimeError(f"apify run {run['status']}: {run.get('statusMessage')}\n{log}")
        items = call(f"/datasets/{run['defaultDatasetId']}/items?clean=true&format=json")
        cost = run.get("usageTotalUsd")
    except Exception as e:
        detail = ""
        try: detail = e.read().decode("utf-8", "replace")[:800]
        except Exception: pass
        print(f"tiktok failed: {e} {detail}", file=sys.stderr); return
    by_q = {}
    for it in items if isinstance(items, list) else []:
        key = (it.get("hashtag") or it.get("searchHashtag") or it.get("input") or "").lstrip("#").lower()
        by_q.setdefault(key, []).append(it)
    week = NOW.timestamp() - 7 * 86400
    out = {"at": NOW.isoformat(), "actor": ACTOR, "cost_usd": cost, "items": len(items) if isinstance(items, list) else 0, "themes": {}}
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

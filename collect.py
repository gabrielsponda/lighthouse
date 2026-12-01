#!/usr/bin/env python3
"""Roblox Radar collector. Stdlib only. Writes raw-ish JSON snapshots under data/."""
import json, os, re, sys, time, uuid, urllib.parse, urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "roblox-radar/1.0", "Accept": "application/json"}
NOW = datetime.now(timezone.utc)
STAMP = NOW.strftime("%Y-%m-%dT%H%MZ")
DEADLINE = time.time() + 30 * 60  # stop calling APIs after 30 min; save partial data
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

def get(url, tries=4):
    for i in range(tries):
        if time.time() > DEADLINE:
            print(f"skip (deadline) {url[:80]}", file=sys.stderr); return None
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            print(f"warn {url[:90]} -> {e}", file=sys.stderr)
            if getattr(e, "code", None) == 404: return None
            time.sleep((15 if getattr(e, "code", None) == 429 else 2) * 2 ** i)
    return None

def save(rel, obj):
    p = os.path.join(ROOT, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))

def sorts(country, device):
    sid = str(uuid.uuid4()); out, token = [], ""
    for _ in range(5):  # follow sort pages
        q = {"sessionId": sid, "device": device, "country": country}
        if token: q["sortsPageToken"] = token
        j = get("https://apis.roblox.com/explore-api/v1/get-sorts?" + urllib.parse.urlencode(q))
        if not j: break
        for s in j.get("sorts", []):
            games = s.get("games") or []
            if not games: continue
            out.append({"sortId": s.get("sortId"), "name": s.get("sortDisplayName"),
                        "games": [{"u": g.get("universeId"), "n": g.get("name"), "p": g.get("playerCount"),
                                   "up": g.get("totalUpVotes"), "down": g.get("totalDownVotes")} for g in games]})
        token = j.get("nextSortsPageToken") or ""
        if not token: break
    return out

META = os.path.join(ROOT, "games_meta.json")  # static per-game facts (created, genre, creator), cached across runs

def game_details(ids, cap=800):
    """Fetch details only for games not yet in the cache (Roblox rate-limits this API hard)."""
    meta = json.load(open(META)) if os.path.exists(META) else {}
    todo = [i for i in ids if i and str(i) not in meta][:cap]
    dyn = {}
    for k in range(0, len(todo), 50):
        j = get("https://games.roblox.com/v1/games?universeIds=" + ",".join(map(str, todo[k:k+50])), tries=3)
        for g in (j or {}).get("data", []):
            meta[str(g["id"])] = {"n": g.get("name"), "created": g.get("created"), "genre": g.get("genre_l1"),
                                  "genre2": g.get("genre_l2"), "creator": (g.get("creator") or {}).get("name")}
            dyn[str(g["id"])] = {"visits": g.get("visits"), "fav": g.get("favoritedCount"), "updated": g.get("updated")}
        time.sleep(6)
    save("games_meta.json", meta)
    print(f"details: {len(todo)} new, cache {len(meta)}", flush=True)
    return dyn

def search(term):
    sid = str(uuid.uuid4()); out, token = [], ""
    for _ in range(2):  # up to ~80 results
        q = {"searchQuery": term, "sessionId": sid, "pageType": "all"}
        if token: q["pageToken"] = token
        j = get("https://apis.roblox.com/search-api/omni-search?" + urllib.parse.urlencode(q), tries=2)
        if not j: break
        for grp in j.get("searchResults", []):
            for c in grp.get("contents", []):
                if c.get("contentType") == "Game":
                    out.append({"u": c.get("universeId"), "n": c.get("name"), "p": c.get("playerCount")})
        token = j.get("nextPageToken") or ""
        if not token: break
        time.sleep(1)
    return out


def steam():
    """Daily Steam signal: most-played (with last-week rank), store top sellers/new releases, SteamSpy 2-week top, tags + live players."""
    out = {"at": NOW.isoformat()}
    mp = get("https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/") or {}
    out["most_played"] = (mp.get("response") or {}).get("ranks", [])
    fc = get("https://store.steampowered.com/api/featuredcategories?cc=us&l=english") or {}
    out["top_sellers"] = [{"id": i.get("id"), "n": i.get("name"), "price": i.get("final_price")} for i in (fc.get("top_sellers") or {}).get("items", [])]
    out["new_releases"] = [{"id": i.get("id"), "n": i.get("name"), "price": i.get("final_price")} for i in (fc.get("new_releases") or {}).get("items", [])]
    spy = get("https://steamspy.com/api.php?request=top100in2weeks") or {}
    out["spy_top2w"] = [{"id": int(k), "n": v.get("name"), "dev": v.get("developer"), "ccu": v.get("ccu"), "owners": v.get("owners"),
                         "pos": v.get("positive"), "neg": v.get("negative"), "price": v.get("price")} for k, v in spy.items()]
    ids = {r.get("appid") for r in out["most_played"]} | {x["id"] for x in out["top_sellers"] + out["new_releases"]}
    apps = {}
    for a in sorted(i for i in ids if i):
        d = get(f"https://steamspy.com/api.php?request=appdetails&appid={a}", tries=2) or {}
        c = get(f"https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid={a}", tries=2) or {}
        tags = d.get("tags") or {}
        apps[a] = {"n": d.get("name"), "dev": d.get("developer"), "genre": d.get("genre"), "owners": d.get("owners"),
                   "tags": sorted(tags, key=tags.get, reverse=True)[:12] if isinstance(tags, dict) else [],
                   "players": (c.get("response") or {}).get("player_count")}
        time.sleep(1.1)  # SteamSpy rate limit
    out["apps"] = apps
    # Most-wishlisted upcoming games (store search "popularwishlist"); appid parsed from the capsule URL.
    wl = []
    for start in (0, 50):
        j = get(f"https://store.steampowered.com/search/results/?filter=popularwishlist&json=1&count=50&start={start}&cc=us&l=english") or {}
        for i in j.get("items", []):
            m = re.search(r"steam/apps/(\d+)/", i.get("logo") or "")
            wl.append({"rank": len(wl) + 1, "id": int(m.group(1)) if m else None, "n": (i.get("name") or "").strip()})
        time.sleep(2)
    for w in wl:  # SteamSpy has no tags for unreleased games, so use the store's own app details
        if not w["id"]: continue
        d = (get(f"https://store.steampowered.com/api/appdetails?appids={w['id']}&cc=us&l=english", tries=2) or {}).get(str(w["id"])) or {}
        d = d.get("data") or {}
        w["genres"] = [g.get("description") for g in d.get("genres", [])]
        w["categories"] = [c.get("description") for c in d.get("categories", [])]
        w["dev"] = (d.get("developers") or [None])[0]
        w["release"] = (d.get("release_date") or {}).get("date")
        w["desc"] = (d.get("short_description") or "")[:300]
        time.sleep(1.5)
    out["wishlist"] = wl
    return out


YT = "https://www.googleapis.com/youtube/v3/"

def youtube(trending_names):
    """Daily YouTube signal (needs YT_API_KEY). Most-viewed Roblox videos published in the last 24h/7d/30d,
    in PT (BR) and EN (US), plus last-7d videos for the top trending games. ~3.5k of the 10k free daily units."""
    key = os.environ.get("YT_API_KEY")
    if not key:
        print("youtube skipped: no YT_API_KEY", flush=True); return None
    out = {"at": NOW.isoformat(), "windows": {}, "games": {}}
    def search(q, hours, lang, region, pages=2):
        after = datetime.fromtimestamp(NOW.timestamp() - hours * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ids, token = [], ""
        for _ in range(pages):
            prm = {"part": "id", "type": "video", "q": q, "order": "viewCount", "publishedAfter": after, "maxResults": 50,
                   "relevanceLanguage": lang, "regionCode": region, "key": key}
            if token: prm["pageToken"] = token
            j = get(YT + "search?" + urllib.parse.urlencode(prm), tries=2) or {}
            ids += [i["id"]["videoId"] for i in j.get("items", []) if i.get("id", {}).get("videoId")]
            token = j.get("nextPageToken") or ""
            if not token: break
        return ids
    def details(ids):
        vids = []
        for k in range(0, len(ids), 50):
            j = get(YT + "videos?" + urllib.parse.urlencode({"part": "snippet,statistics", "id": ",".join(ids[k:k+50]), "key": key}), tries=2) or {}
            for v in j.get("items", []):
                sn, st = v.get("snippet", {}), v.get("statistics", {})
                vids.append({"id": v["id"], "t": sn.get("title"), "ch": sn.get("channelTitle"), "pub": sn.get("publishedAt"),
                             "lang": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"), "tags": (sn.get("tags") or [])[:15],
                             "views": int(st.get("viewCount", 0)), "likes": int(st.get("likeCount", 0)), "comments": int(st.get("commentCount", 0))})
        return sorted(vids, key=lambda x: -x["views"])
    # YouTube's language/region params barely change a viewCount-ordered search, so: one global list per window
    # (each video keeps its declared language), plus a Portuguese-keyword search kept to PT/undeclared videos.
    PT_Q = "roblox jogando|roblox brasil|roblox novo|roblox atualização|roblox português"
    for label, hours in (("24h", 24), ("7d", 168), ("30d", 720)):
        out["windows"][f"{label}-all"] = details(search("roblox", hours, "en", "US", pages=3))
        pt = details(search(PT_Q, hours, "pt", "BR"))
        out["windows"][f"{label}-pt"] = [v for v in pt if not v["lang"] or v["lang"].lower().startswith("pt")]
    for name in trending_names[:20]:  # per-game buzz, last 7 days, one page
        clean = re.sub(r"\[.*?\]|\(.*?\)|[^\w\s'&!-]", " ", name).strip()
        clean = re.sub(r"\s+", " ", clean)
        if clean:
            out["games"][name] = details(search(f"{clean} roblox", 168, "en", "US", pages=1))[:25]
    print(f"youtube ok: {sum(len(v) for v in out['windows'].values())} window videos, {len(out['games'])} games", flush=True)
    return out

KEY_SORTS = {"top-trending", "up-and-coming", "top-playing-now", "top-earning", "top-revisited", "fun-with-friends"}

def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "hourly"
    day = NOW.strftime("%Y-%m-%d")
    if mode == "hourly":
        # Compact: key sorts only, PC only (phone lists are near-identical); ranks + live players, names in a map.
        snap = {"at": NOW.isoformat(), "sorts": {}, "players": {}, "names": {}}
        for country in ("all", "br", "us"):
            for x in sorts(country, "computer"):
                if x["sortId"] not in KEY_SORTS: continue
                snap["sorts"][f"{country}:{x['sortId']}"] = [g["u"] for g in x["games"]]
                for g in x["games"]:
                    snap["players"][g["u"]] = g["p"]; snap["names"][g["u"]] = g["n"]
        save(f"hourly/{day}/{STAMP}.json", snap)
        print(f"hourly ok: {len(snap['players'])} games, {len(snap['sorts'])} sorts")
    elif mode == "daily":
        # Full: every sort, PC + phone, game details, saturation search, Steam.
        snap, ids = {"at": NOW.isoformat(), "charts": {}}, set()
        for country in ("all", "br", "us"):
            for device in ("computer", "phone"):
                s = sorts(country, device); snap["charts"][f"{country}-{device}"] = s
                for x in s: ids.update(g["u"] for g in x["games"])
        terms = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "terms.json")))
        snap["search"] = {}
        for t in terms:
            r = search(t); snap["search"][t] = r; time.sleep(8)
            ids.update(x["u"] for x in r[:40])
        save(f"daily/{day}.json", snap)  # save before the slow details step
        try:
            save(f"steam/{day}.json", steam()); print("steam ok", flush=True)
        except Exception as e:
            print(f"steam failed: {e}", file=sys.stderr)
        try:
            trend = next((x for x in snap["charts"].get("all-computer", []) if x["sortId"] == "top-trending"), {"games": []})
            y = youtube([g["n"] for g in trend["games"] if g.get("n")])
            if y: save(f"youtube/{day}.json", y)
        except Exception as e:
            print(f"youtube failed: {e}", file=sys.stderr)
        snap["games"] = game_details(sorted(i for i in ids if i))
        save(f"daily/{day}.json", snap)
        got = sum(1 for v in snap["search"].values() if v)
        print(f"daily ok: {len(ids)} games, search {got}/{len(terms)} terms, details {len(snap['games'])}")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Roblox Radar collector. Stdlib only. Writes raw-ish JSON snapshots under data/."""
import glob, json, os, re, sys, time, uuid, urllib.parse, urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "roblox-radar/1.0", "Accept": "application/json"}
NOW = datetime.now(timezone.utc)
STAMP = NOW.strftime("%Y-%m-%dT%H%MZ")
MODE = sys.argv[1] if len(sys.argv) > 1 else "hourly"
DEADLINE = time.time() + {"daily": 50, "extra": 70, "cohort": 35, "signals": 40, "steam": 25, "youtube": 15}.get(MODE, 20) * 60  # per step; save partial data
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
                                   "up": g.get("totalUpVotes"), "down": g.get("totalDownVotes"),
                                   "place": g.get("rootPlaceId"), "age": g.get("ageRecommendationDisplayName") or None}
                                  for g in games]})
        token = j.get("nextSortsPageToken") or ""
        if not token: break
    return out

META = os.path.join(ROOT, "games_meta.json")  # static per-game facts (created, genre, creator), cached across runs

def game_details(ids, sleep=6, votes=True):
    """Static facts go to the cache (games_meta.json); dynamic stats (visits, playing, favorites, votes...) are
    fetched for EVERY id on every call, so visits can be tracked over time for all charted games."""
    meta = json.load(open(META)) if os.path.exists(META) else {}
    ids = [i for i in ids if i]
    dyn, new = {}, 0
    for k in range(0, len(ids), 50):
        chunk = ids[k:k+50]
        j = get("https://games.roblox.com/v1/games?universeIds=" + ",".join(map(str, chunk)), tries=3)
        for g in (j or {}).get("data", []):
            u, cr = str(g["id"]), g.get("creator") or {}
            if u not in meta: new += 1
            meta[u] = {"n": g.get("name"), "created": g.get("created"), "genre": g.get("genre_l1"),
                       "genre2": g.get("genre_l2"), "creator": cr.get("name"), "creator_id": cr.get("id"),
                       "creator_type": cr.get("type"), "verified": cr.get("hasVerifiedBadge"),
                       "place": g.get("rootPlaceId"), "desc": (g.get("description") or "")[:400]}
            dyn[u] = {"visits": g.get("visits"), "playing": g.get("playing"), "fav": g.get("favoritedCount"),
                      "updated": g.get("updated"), "max": g.get("maxPlayers"), "price": g.get("price"),
                      "vip": g.get("createVipServersAllowed"), "name": g.get("name")}
        v = get("https://games.roblox.com/v1/games/votes?universeIds=" + ",".join(map(str, chunk)), tries=2) if votes else None
        for x in (v or {}).get("data", []):
            d = dyn.setdefault(str(x["id"]), {}); d["up"], d["down"] = x.get("upVotes"), x.get("downVotes")
        time.sleep(sleep)
    save("games_meta.json", meta)
    print(f"details: {len(dyn)}/{len(ids)} games with stats, {new} new in cache ({len(meta)} total)", flush=True)
    return dyn

def game_passes(ids, cap=150):
    """Monetization proxy: every game pass (name, price) of the top games. Endpoint from DevForum, unofficial."""
    out = {}
    for u in ids[:cap]:
        passes, token = [], ""
        for _ in range(3):
            q = {"passView": "Full", "pageSize": 100}
            if token: q["pageToken"] = token
            j = get(f"https://apis.roblox.com/game-passes/v1/universes/{u}/game-passes?" + urllib.parse.urlencode(q), tries=2)
            if not j: break
            for p in j.get("gamePasses", []):
                passes.append({k: v for k, v in p.items() if k not in ("description", "iconImageAssetId") and v is not None})
            token = j.get("nextPageToken") or ""
            if not token: break
        if j is not None: out[str(u)] = passes
        time.sleep(2)
    print(f"game passes: {len(out)} games, {sum(len(v) for v in out.values())} passes", flush=True)
    return out

def search(term, pages=2):
    sid = str(uuid.uuid4()); out, token = [], ""
    for _ in range(pages):  # 2 pages = up to ~80 results
        q = {"searchQuery": term, "sessionId": sid, "pageType": "all"}
        if token: q["pageToken"] = token
        j = get("https://apis.roblox.com/search-api/omni-search?" + urllib.parse.urlencode(q), tries=2)
        if not j: break
        for grp in j.get("searchResults", []):
            for c in grp.get("contents", []):
                if c.get("contentType") == "Game":
                    out.append({"u": c.get("universeId"), "n": c.get("name"), "p": c.get("playerCount"),
                                "up": c.get("totalUpVotes"), "down": c.get("totalDownVotes"),
                                "creator": c.get("creatorName"), "place": c.get("rootPlaceId")})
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
    def items(cat):
        return [{"id": i.get("id"), "n": i.get("name"), "price": i.get("final_price"), "orig": i.get("original_price"),
                 "disc": i.get("discount_percent")} for i in (fc.get(cat) or {}).get("items", [])]
    out["top_sellers"], out["new_releases"] = items("top_sellers"), items("new_releases")
    out["specials"], out["coming_soon"] = items("specials"), items("coming_soon")
    spy = get("https://steamspy.com/api.php?request=top100in2weeks") or {}
    out["spy_top2w"] = [{"id": int(k), "n": v.get("name"), "dev": v.get("developer"), "pub": v.get("publisher"), "ccu": v.get("ccu"),
                         "owners": v.get("owners"), "pos": v.get("positive"), "neg": v.get("negative"), "price": v.get("price"),
                         "initialprice": v.get("initialprice"), "discount": v.get("discount"),
                         "avg2w": v.get("average_2weeks"), "med2w": v.get("median_2weeks"), "avg_forever": v.get("average_forever")}
                        for k, v in spy.items()]
    ids = {r.get("appid") for r in out["most_played"]} | {x["id"] for x in out["top_sellers"] + out["new_releases"] + out["specials"]}
    apps = {}
    for a in sorted(i for i in ids if i):
        d = get(f"https://steamspy.com/api.php?request=appdetails&appid={a}", tries=2) or {}
        c = get(f"https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid={a}", tries=2) or {}
        tags = d.get("tags") or {}
        apps[a] = {"n": d.get("name"), "dev": d.get("developer"), "genre": d.get("genre"), "owners": d.get("owners"),
                   "tags": sorted(tags, key=tags.get, reverse=True)[:12] if isinstance(tags, dict) else [],
                   "tag_votes": dict(sorted(tags.items(), key=lambda t: -t[1])[:20]) if isinstance(tags, dict) else {},
                   "pos": d.get("positive"), "neg": d.get("negative"), "ccu_y": d.get("ccu"), "price": d.get("price"),
                   "avg2w": d.get("average_2weeks"), "med2w": d.get("median_2weeks"), "lang": d.get("languages"),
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
        w["coming_soon"] = (d.get("release_date") or {}).get("coming_soon")
        w["followers_hint"] = (d.get("recommendations") or {}).get("total")
        w["free"] = d.get("is_free")
        w["price"] = (d.get("price_overview") or {}).get("final")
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
            j = get(YT + "videos?" + urllib.parse.urlencode({"part": "snippet,statistics,contentDetails", "id": ",".join(ids[k:k+50]), "key": key}), tries=2) or {}
            for v in j.get("items", []):
                sn, st, cd = v.get("snippet", {}), v.get("statistics", {}), v.get("contentDetails", {})
                vids.append({"id": v["id"], "t": sn.get("title"), "ch": sn.get("channelTitle"), "chid": sn.get("channelId"),
                             "pub": sn.get("publishedAt"), "dur": cd.get("duration"), "cat": sn.get("categoryId"),
                             "desc": (sn.get("description") or "")[:200],
                             "lang": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"), "tags": (sn.get("tags") or [])[:30],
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

# ---------------------------------------------------------------------------------------------------------------
# "extra" mode (daily): new-game cohort from day 0, creator-group members, YouTube Shorts per theme.

DEFAULT_NAME = re.compile(r"'s place\b|^untitled|^place\s*\d*$|^baseplate|^new game\b|^my game\b", re.I)

def raw_games(ids, sleep=2, until=None, done=None):
    """Games API in chunks of 50. `until` (epoch s) stops early; `done` (list) gets the number of ids actually asked."""
    out, asked = {}, 0
    for k in range(0, len(ids), 50):
        if until and time.time() > until: break
        j = get("https://games.roblox.com/v1/games?universeIds=" + ",".join(map(str, ids[k:k+50])), tries=3)
        if j is not None: asked += len(ids[k:k+50])
        for g in (j or {}).get("data", []): out[str(g["id"])] = g
        time.sleep(sleep)
    if done is not None: done.append(asked)
    return out

def _created(g):
    """Real creation time (epoch s) or None. Unused IDs answer with a placeholder game created in year 0001."""
    c = g.get("created") or ""
    if not c or c < "2000": return None
    try: return datetime.fromisoformat(c.replace("Z", "+00:00")).timestamp()
    except ValueError: return None

def id_frontier(top, sleep=2):
    """Newest real universe ID and the ID span of the last ~24 h. IDs are sequential in time, but Roblox sometimes
    jumps millions of IDs at once (2026-12-12: from ~10,782.8M to 10,785M+), and a window anchored on the largest
    ID we already know then samples only dead IDs. Probe 50 consecutive IDs at top + 100k * 2^k (up to ~50M ahead),
    take the farthest probe with a real game, then binary-search between it and the next probe."""
    def probe(u):
        j = get("https://games.roblox.com/v1/games?universeIds=" + ",".join(str(u + i) for i in range(50)), tries=3)
        time.sleep(sleep)
        ts = sorted(t for t in (_created(g) for g in (j or {}).get("data", [])) if t)
        return ts[len(ts) // 2] if ts else None
    steps = [top + 100_000 * 2 ** k for k in range(10)]  # 100k .. 51.2M ahead; all probed, since a gap can sit between
    hits = [u for u in steps if probe(u)]
    good = max(hits, default=top)
    bad = next((u for u in steps if u > good), good + 100_000)
    while bad - good > 10_000:
        mid = (good + bad) // 2
        if probe(mid): good = mid
        else: bad = mid
    t_hi, t_lo = probe(max(good - 50, 0)), probe(max(good - 1_000_000, 0))
    span = 500_000
    if t_hi and t_lo and t_hi > t_lo:  # IDs per day near the frontier -> window = last ~24 h of IDs
        span = int(min(max(1_000_000 / ((t_hi - t_lo) / 86400), 300_000), 5_000_000))
    print(f"cohort: id frontier {good} (known top {top}), ~{span} ids/day", flush=True)
    return good + 50, span

def cohort(day):
    """Track every new game from (near) day 0, including the ones that never take off, so success rates per theme
    are not survivorship-biased. Discovery: (a) random sample of the newest universe IDs (IDs are sequential),
    (b) games created in the last 7 days seen in today's charts/search. Tracking: daily stats for 45 days."""
    reg_p = os.path.join(ROOT, "cohort", "registry.json")
    reg = json.load(open(reg_p)) if os.path.exists(reg_p) else {}
    reg = {u: r for u, r in reg.items() if not DEFAULT_NAME.search(r.get("n") or "")}
    meta = json.load(open(META)) if os.path.exists(META) else {}
    cutoff = datetime.fromtimestamp(NOW.timestamp() - 7 * 86400, timezone.utc).isoformat()
    for u, m in meta.items():  # (b) charts/search
        if u not in reg and (m.get("created") or "") >= cutoff:
            reg[u] = {"first": day, "created": m.get("created"), "n": m.get("n"), "src": "chart", "genre": m.get("genre"),
                      "ctype": m.get("creator_type")}
    live_from = datetime.fromtimestamp(NOW.timestamp() - 45 * 86400, timezone.utc).isoformat()
    # Track for 45 days: every game in its first 4 days (that is where "real launch" = 20+ visits is decided), then only
    # games that reached 20+ visits. The old rule (lowest 6,000 IDs) stopped tracking every new game once the registry
    # passed 6,000 (day 5). Visits are the highest value ever seen (45 days of files), not the last 3 files: a game left
    # unread for 3 days used to lose its eligibility for good (183 games lost from 2026-12-16 to 19).
    last_v = {}
    for f in sorted(glob.glob(os.path.join(ROOT, "cohort", "20*.json")))[-46:]:
        for u, v in json.load(open(f)).get("stats", {}).items(): last_v[u] = max(last_v.get(u, 0), v[0] or 0)
    young = datetime.fromtimestamp(NOW.timestamp() - 4 * 86400, timezone.utc).isoformat()
    has_players = lambda u: max(last_v.get(u, 0), reg[u].get("v0") or 0) >= 20
    live = [u for u, r in reg.items() if (r.get("created") or "") >= live_from
            and ((r.get("created") or "") >= young or has_players(u))]
    # Games with 20+ visits first, then the rest newest first: the time budget reads ~10,000 games a run and the list
    # reached 13,000, so whatever is last goes unread. Mostly-empty new games must not push out the ones being followed.
    track = sorted(live, key=lambda u: (has_players(u), int(u)), reverse=True)[:int(os.environ.get("COHORT_TRACK_CAP") or 30000)]
    # Tracking first and with most of the time budget: the games API answers 429 under load (2026-12-07: 10,000 sampled
    # IDs ate the whole step and 0 games were tracked). Sampling gets what is left.
    t0 = time.time()
    stats = raw_games(track, sleep=2, until=t0 + 0.6 * (DEADLINE - t0))
    import random
    top = max([int(u) for u in meta] + [int(u) for u in reg] + [0])
    n = int(os.environ.get("COHORT_SAMPLE") or 4000)
    lo_id = hi_id = 0
    if top:
        front, span = id_frontier(top)
        lo_id, hi_id = front - span, front + 10_000
    sample = random.sample(range(lo_id, hi_id), min(n, hi_id - lo_id)) if top else []  # random order: a run cut short is still a random sample
    done = []
    found = raw_games(sample, sleep=2, until=DEADLINE - 60, done=done)
    n = done[0] if done else 0  # ids actually probed (sets the sampling fraction)
    recent = datetime.fromtimestamp(NOW.timestamp() - 3 * 86400, timezone.utc).isoformat()
    kept = 0
    for u, g in found.items():
        nm = (g.get("name") or "").strip()
        if (g.get("created") or "") < recent or DEFAULT_NAME.search(nm) or u in reg: continue
        cr = g.get("creator") or {}
        reg[u] = {"first": day, "created": g.get("created"), "n": nm, "src": "sample", "genre": g.get("genre_l1"), "genre2": g.get("genre_l2"),
                  "ctype": cr.get("type"), "cid": cr.get("id"), "desc": (g.get("description") or "")[:300],
                  "v0": g.get("visits"), "max": g.get("maxPlayers"), "place": g.get("rootPlaceId"),
                  "frac": n / (hi_id - lo_id)}  # sampling fraction of the ID range that day (for entry-rate estimates)
        kept += 1
    save("cohort/registry.json", reg)
    real = {u: g for u, g in found.items() if _created(g)}  # placeholders (created 0001) are not games
    created_in_range = sorted(g["created"] for g in real.values())
    snap = {"at": NOW.isoformat(), "sample": {"n": n, "found": len(real), "answered": len(found), "kept": kept,
                                              "max_id": max(map(int, real), default=None),
                                              "range": [lo_id, hi_id] if sample else None, "frac": n / (hi_id - lo_id) if sample else None,
                                              "created_min": created_in_range[0] if created_in_range else None,
                                              "created_max": created_in_range[-1] if created_in_range else None},
            "stats": {u: [g.get("visits"), g.get("playing"), g.get("favoritedCount"), g.get("updated")] for u, g in stats.items()}}
    save(f"cohort/{day}.json", snap)
    print(f"cohort: sampled {n} ids, {len(real)} real games, {kept} new kept; registry {len(reg)}, tracked {len(stats)}", flush=True)
    return snap

def groups(day, cap=150):
    """Member counts of the groups that own the top and cohort games (community growth as a leading signal)."""
    meta = json.load(open(META)) if os.path.exists(META) else {}
    reg_p = os.path.join(ROOT, "cohort", "registry.json")
    reg = json.load(open(reg_p)) if os.path.exists(reg_p) else {}
    dp = os.path.join(ROOT, "daily", f"{day}.json")
    order = []
    if os.path.exists(dp):
        d = json.load(open(dp))
        for sid in ("top-earning", "top-trending", "up-and-coming", "top-playing-now"):
            for x in d.get("charts", {}).get("all-computer", []):
                if x["sortId"] == sid: order += [str(g["u"]) for g in x["games"]]
    cs = os.path.join(ROOT, "cohort", f"{day}.json")
    if os.path.exists(cs):  # cohort games that got some traction
        st = json.load(open(cs))["stats"]
        order += [u for u, v in sorted(st.items(), key=lambda kv: -(kv[1][0] or 0)) if (v[0] or 0) >= 1000]
    gids = []
    for u in order:
        m = meta.get(u) or reg.get(u) or {}
        gid = m.get("creator_id") or m.get("cid")
        if (m.get("creator_type") or m.get("ctype")) == "Group" and gid and gid not in gids: gids.append(gid)
    out = {}
    for gid in gids[:cap]:
        j = get(f"https://groups.roblox.com/v1/groups/{gid}", tries=2)
        if j: out[str(gid)] = {"members": j.get("memberCount"), "name": j.get("name")}
        time.sleep(0.5)
    save(f"groups/{day}.json", {"at": NOW.isoformat(), "groups": out})
    print(f"groups: {len(out)}/{len(gids)} (cap {cap})", flush=True)

def youtube_themes(day):
    """Shorts (<4 min) published in the last 7 days per theme query: count + views. ~100 quota units per query."""
    key = os.environ.get("YT_API_KEY")
    if not key: print("youtube themes skipped: no YT_API_KEY", flush=True); return
    from themes import all_queries
    after = datetime.fromtimestamp(NOW.timestamp() - 7 * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {"at": NOW.isoformat(), "themes": {}}
    for theme, qs in all_queries().items():
        q = qs[0]
        j = get(YT + "search?" + urllib.parse.urlencode({"part": "id", "type": "video", "q": q, "order": "viewCount", "videoDuration": "short",
                                                          "publishedAfter": after, "maxResults": 50, "key": key}), tries=2) or {}
        ids = [i["id"]["videoId"] for i in j.get("items", []) if i.get("id", {}).get("videoId")]
        vids = []
        if ids:
            v = get(YT + "videos?" + urllib.parse.urlencode({"part": "statistics,snippet", "id": ",".join(ids), "key": key}), tries=2) or {}
            vids = [{"id": x["id"], "views": int(x.get("statistics", {}).get("viewCount", 0)), "t": x.get("snippet", {}).get("title"),
                     "pub": x.get("snippet", {}).get("publishedAt")} for x in v.get("items", [])]
        out["themes"][theme] = {"q": q, "total": (j.get("pageInfo") or {}).get("totalResults"), "n": len(vids),
                                "views": sum(x["views"] for x in vids), "top": sorted(vids, key=lambda x: -x["views"])[:10]}
    save(f"youtube_themes/{day}.json", out)
    print(f"youtube themes ok: {len(out['themes'])}", flush=True)

def _priority_ids(day, cap):
    """Top-earning, trending and up-and-coming games of the day, then cohort games with traction."""
    order = []
    dp = os.path.join(ROOT, "daily", f"{day}.json")
    if os.path.exists(dp):
        d = json.load(open(dp))
        for sid in ("top-earning", "top-trending", "up-and-coming"):
            for x in d.get("charts", {}).get("all-computer", []):
                if x["sortId"] == sid: order += [str(g["u"]) for g in x["games"] if str(g["u"]) not in order]
    cs = os.path.join(ROOT, "cohort", f"{day}.json")
    if os.path.exists(cs):
        st = json.load(open(cs)).get("stats", {})
        order += [u for u, v in sorted(st.items(), key=lambda kv: -(kv[1][0] or 0)) if (v[0] or 0) >= 100_000 and u not in order]
    return order[:cap]

def icons(day, cap=600):
    """Icon URLs of the priority games, so icons can be classified on demand at analysis time (no AI here)."""
    ids, out = _priority_ids(day, cap), {}
    for k in range(0, len(ids), 100):
        j = get("https://thumbnails.roblox.com/v1/games/icons?" + urllib.parse.urlencode(
            {"universeIds": ",".join(ids[k:k+100]), "size": "150x150", "format": "Png", "isCircular": "false"}), tries=2)
        for x in (j or {}).get("data", []):
            if x.get("imageUrl"): out[str(x["targetId"])] = x["imageUrl"]
        time.sleep(2)
    save(f"icons/{day}.json", {"at": NOW.isoformat(), "icons": out})
    print(f"icons: {len(out)}", flush=True)

RT_UA = {"User-Agent": "Mozilla/5.0 (compatible; lighthouse-radar/1.0)", "Accept": "text/html"}

def rotrends(day, cap=None):
    """Third-party history (visits, peak CCU, earning rank) for the priority games. robots.txt allows generic agents
    (use=reference); one request every 6 s, at most ROTRENDS_CAP games a day."""
    cap = int(cap or os.environ.get("ROTRENDS_CAP") or 60)
    out, probe = {}, None
    for u in _priority_ids(day, cap):
        if time.time() > DEADLINE: break
        try:
            with urllib.request.urlopen(urllib.request.Request(f"https://rotrends.com/game/{u}", headers=RT_UA), timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
        except Exception as e:
            print(f"rotrends {u}: {e}", file=sys.stderr); time.sleep(6); continue
        rec = {}
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if m:
            try: rec["next"] = json.loads(m.group(1)).get("props", {}).get("pageProps")
            except Exception: pass
        text = re.sub(r"<[^>]+>", " ", html); text = re.sub(r"\s+", " ", text)
        for label, key in (("Visits", "visits"), ("Peak CCU", "peak"), ("Avg CCU 7d", "avg7"), ("Earning Rank", "earn_rank"),
                           ("Top Earning", "top_earning"), ("Created", "created"), ("Favorites", "fav")):
            mm = re.search(re.escape(label) + r"\s*:?\s*([#\w.,\- ]{1,24}?)(?=\s[A-Z]|$)", text)
            if mm: rec[key] = mm.group(1).strip()
        if not rec.get("next") and not rec.get("visits") and probe is None: probe = html[:300_000]
        out[u] = rec
        time.sleep(6)
    save(f"rotrends/{day}.json", {"at": NOW.isoformat(), "games": out})
    if probe:  # page layout unknown/changed: keep one raw page so the parser can be fixed
        p = os.path.join(ROOT, "rotrends", "_probe.html"); open(p, "w", encoding="utf-8").write(probe)
    print(f"rotrends: {len(out)} games, parsed visits for {sum(1 for v in out.values() if v.get('visits') or v.get('next'))}", flush=True)

def main():
    mode = MODE
    day = NOW.strftime("%Y-%m-%d")
    if mode == "steam":
        save(f"steam/{day}.json", steam()); print("steam ok", flush=True); return
    if mode == "youtube":
        d = json.load(open(os.path.join(ROOT, "daily", f"{day}.json"))) if os.path.exists(os.path.join(ROOT, "daily", f"{day}.json")) else {}
        trend = next((x for x in d.get("charts", {}).get("all-computer", []) if x["sortId"] == "top-trending"), {"games": []})
        y = youtube([g["n"] for g in trend["games"] if g.get("n")])
        if y: save(f"youtube/{day}.json", y)
        return
    if mode in ("extra", "cohort", "signals"):
        steps = {"cohort": [("cohort", cohort)],
                 "signals": [("icons", icons), ("youtube_themes", youtube_themes), ("rotrends", rotrends), ("groups", groups)]}
        todo = steps["cohort"] + steps["signals"] if mode == "extra" else steps[mode]
        for name, fn in todo:
            try: fn(day)
            except Exception as e: print(f"{name} failed: {e}", file=sys.stderr)
        return
    if mode == "hourly":
        # Compact: every sort, PC only (phone lists are near-identical); ranks + live players + votes, names in a map,
        # plus total visits/favorites of every charted game (visits per hour = real traffic, not just concurrency).
        snap = {"at": NOW.isoformat(), "sorts": {}, "players": {}, "names": {}, "votes": {}}
        for country in ("all", "br", "us"):
            for x in sorts(country, "computer"):
                snap["sorts"][f"{country}:{x['sortId']}"] = [g["u"] for g in x["games"]]
                for g in x["games"]:
                    snap["players"][g["u"]] = g["p"]; snap["names"][g["u"]] = g["n"]; snap["votes"][g["u"]] = [g["up"], g["down"]]
        save(f"hourly/{day}/{STAMP}.json", snap)  # save before the slower stats step
        every = int(os.environ.get("STATS_EVERY_H") or 1)  # repo variable; raise it to save Actions minutes
        try:
            if NOW.hour % every: raise RuntimeError(f"stats skipped this hour (every {every}h)")
            dyn = game_details(sorted(i for i in snap["players"] if i), sleep=2, votes=False)
            snap["stats"] = {u: [d.get("visits"), d.get("fav"), d.get("playing")] for u, d in dyn.items()}  # [visits, favorites, playing]
            save(f"hourly/{day}/{STAMP}.json", snap)
        except Exception as e:
            print(f"hourly stats failed: {e}", file=sys.stderr)
        print(f"hourly ok: {len(snap['players'])} games, {len(snap['sorts'])} sorts, stats {len(snap.get('stats', {}))}")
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
        snap["games"] = game_details(sorted(i for i in ids if i), sleep=4)
        save(f"daily/{day}.json", snap)
        try:  # passes for the games that matter most: top-earning first, then trending and most played
            order = []
            for sid in ("top-earning", "top-trending", "top-playing-now", "up-and-coming"):
                for c in ("all-computer", "br-computer", "us-computer"):
                    for x in snap["charts"].get(c, []):
                        if x["sortId"] == sid: order += [g["u"] for g in x["games"] if g["u"] not in order]
            save(f"passes/{day}.json", {"at": NOW.isoformat(), "games": game_passes(order)})
        except Exception as e:
            print(f"passes failed: {e}", file=sys.stderr)
        got = sum(1 for v in snap["search"].values() if v)
        print(f"daily ok: {len(ids)} games, search {got}/{len(terms)} terms, details {len(snap['games'])}")

if __name__ == "__main__":
    main()

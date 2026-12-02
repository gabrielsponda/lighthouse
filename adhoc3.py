import json, re, sys, time, uuid, urllib.parse, os
sys.argv = sys.argv[:1]
import collect
from collect import get
cfg = json.load(open("adhoc_terms.json"))
if cfg.get("wishlist"):
    a, b = cfg["wishlist"]
    rank = 0
    for start in range(0, b, 50):
        j = get(f"https://store.steampowered.com/search/results/?filter=popularwishlist&json=1&count=50&start={start}&cc=us&l=english") or {}
        for i in j.get("items", []):
            rank += 1
            if rank < a: continue
            m = re.search(r"steam/apps/(\d+)/", i.get("logo") or ""); aid = m.group(1) if m else ""
            d = ((get(f"https://store.steampowered.com/api/appdetails?appids={aid}&cc=us&l=english", tries=2) or {}).get(aid) or {}).get("data") or {} if aid else {}
            print("W|%d|%s|%s|%s|%s|%s" % (rank, aid, (i.get("name") or "").strip(), (d.get("release_date") or {}).get("date"),
                  ",".join(g.get("description") for g in d.get("genres", [])), (d.get("short_description") or "").replace("|", "/").replace("\n", " ")[:200]))
            time.sleep(1.2)
key = os.environ.get("YT_API_KEY")
for q in cfg.get("youtube", []):
    if not key: break
    j = get("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode({"part": "id", "type": "video", "q": q, "order": "relevance", "maxResults": 5, "key": key}), tries=2) or {}
    ids = [x["id"]["videoId"] for x in j.get("items", []) if x.get("id", {}).get("videoId")]
    v = get("https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode({"part": "snippet,statistics", "id": ",".join(ids), "key": key}), tries=2) or {}
    for x in v.get("items", []):
        print("Y|%s|%s|%s|%s|%s" % (q, x["snippet"]["title"].replace("|", "/")[:80], x["snippet"]["channelTitle"].replace("|", "/"), x["snippet"]["publishedAt"][:10], x["statistics"].get("viewCount")))
ids = {}
for cand, terms in cfg.get("roblox", {}).items():
    for t in terms:
        j = get("https://apis.roblox.com/search-api/omni-search?" + urllib.parse.urlencode({"searchQuery": t, "sessionId": str(uuid.uuid4()), "pageType": "all"}), tries=3) or {}
        n = 0
        for grp in j.get("searchResults", []):
            for c in grp.get("contents", []):
                if c.get("contentType") == "Game" and n < 8:
                    n += 1; ids[c["universeId"]] = 1
                    print("S|%s|%s|%d|%s|%s|%s" % (cand, t, n, c["universeId"], (c.get("name") or "").replace("|", "/"), c.get("playerCount")))
        time.sleep(4)
ids = list(ids)
for k in range(0, len(ids), 30):
    j = get("https://games.roblox.com/v1/games?universeIds=" + ",".join(map(str, ids[k:k+30]))) or {}
    for g in j.get("data", []):
        print("G|%s|%s|%s|%s|%s" % (g["id"], g.get("playing"), g.get("visits"), (g.get("created") or "")[:10], (g.get("name") or "").replace("|", "/")))
    time.sleep(3)

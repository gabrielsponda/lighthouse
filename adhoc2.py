import json, re, sys, time, uuid, urllib.parse
sys.argv = sys.argv[:1]
import collect
from collect import get
cfg = json.load(open("adhoc_terms.json"))
# 1) Steam popular upcoming
if cfg.get("steam_upcoming"):
    rank = 0
    for start in (0, 50):
        j = get(f"https://store.steampowered.com/search/results/?filter=popularcomingsoon&json=1&count=50&start={start}&cc=us&l=english") or {}
        for i in j.get("items", []):
            rank += 1
            m = re.search(r"steam/apps/(\d+)/", i.get("logo") or "")
            aid = m.group(1) if m else ""
            d = ((get(f"https://store.steampowered.com/api/appdetails?appids={aid}&cc=us&l=english", tries=2) or {}).get(aid) or {}).get("data") or {} if aid else {}
            print("UP|%d|%s|%s|%s|%s|%s" % (rank, aid, (i.get("name") or "").strip(), (d.get("release_date") or {}).get("date"),
                  ",".join(g.get("description") for g in d.get("genres", [])), (d.get("short_description") or "").replace("|", "/").replace("\n", " ")[:220]))
        time.sleep(2)
# 2) Roblox searches by mechanic keyword
ids = {}
for cand, terms in cfg.get("roblox", {}).items():
    for t in terms:
        sid = str(uuid.uuid4())
        j = get("https://apis.roblox.com/search-api/omni-search?" + urllib.parse.urlencode({"searchQuery": t, "sessionId": sid, "pageType": "all"}), tries=3) or {}
        n = 0
        for grp in j.get("searchResults", []):
            for c in grp.get("contents", []):
                if c.get("contentType") == "Game" and n < 8:
                    n += 1; ids[c["universeId"]] = 1
                    print("S|%s|%s|%d|%s|%s|%s" % (cand, t, n, c["universeId"], (c.get("name") or "").replace("|", "/"), c.get("playerCount")))
        time.sleep(4)
ids = list(ids) + [10777337522]
for k in range(0, len(ids), 30):
    j = get("https://games.roblox.com/v1/games?universeIds=" + ",".join(map(str, ids[k:k+30]))) or {}
    for g in j.get("data", []):
        print("G|%s|%s|%s|%s|%s|%s" % (g["id"], g.get("playing"), g.get("visits"), (g.get("created") or "")[:10], (g.get("name") or "").replace("|", "/"), (g.get("description") or "").replace("|","/").replace("\n"," ")[:160]))
    time.sleep(3)

import json, sys, time, urllib.request
ids = sys.argv[1].split(",")
for k in range(0, len(ids), 20):
    url = "https://games.roblox.com/v1/games?universeIds=" + ",".join(ids[k:k+20])
    for i in range(4):
        try:
            j = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "roblox-radar/1.0"}), timeout=30)); break
        except Exception as e:
            print("warn", e, file=sys.stderr); time.sleep(20 * (i + 1)); j = {}
    for g in j.get("data", []):
        print("ROW|%s|%s|%s|%s|%s" % (g["id"], g["name"], g.get("playing"), g.get("visits"), g.get("created")))
    time.sleep(5)

#!/usr/bin/env python3
"""Jogos de fora do Roblox: lançamentos da Steam, jogos da Play Store e busca por clones no Roblox. Só coleta, sem IA.

Modos: steam_new, play, clones (nessa ordem; clones usa o que os outros dois gravaram). Cada um grava um arquivo por dia
em data/<modo>/ e nunca reescreve os anteriores: os fatos fixos de um jogo (nome, descrição, tags) entram em "new" no dia
em que ele aparece, e os números que mudam entram todo dia em "stats".
"""
import glob, gzip, html, json, os, re, sys, time, urllib.parse, urllib.request
from itertools import zip_longest
from datetime import date, datetime, timezone

import collect as C  # get (JSON), save, search do Roblox

MODE = sys.argv[1] if len(sys.argv) > 1 else ""
START = time.time()
LIMIT = {"steam_new": 60, "play": 60, "clones": 75}.get(MODE, 20) * 60
C.DEADLINE = START + LIMIT
DAY = C.NOW.strftime("%Y-%m-%d")
TODAY = C.NOW.date()

STEAM_DAYS = int(os.environ.get("STEAM_NEW_DAYS") or 60)   # acompanha cada lançamento por N dias
PLAY_CAP = int(os.environ.get("PLAY_CAP") or 2000)         # páginas de jogo lidas por dia na Play Store
CLONE_CAP = int(os.environ.get("CLONE_CAP") or 150)        # buscas no Roblox por dia
CLONE_EVERY = 7                                            # refaz a busca de cada jogo a cada N dias


def left():
    return LIMIT - (time.time() - START)


def page(url, tries=3):
    """GET de HTML. "" se não existir (404); None se falhar ou o tempo do passo acabar."""
    for i in range(tries):
        if left() < 60: return None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": C.UA["User-Agent"], "Accept-Language": "en-US,en", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=40) as r:
                b = r.read()
                return (gzip.decompress(b) if r.headers.get("Content-Encoding") == "gzip" else b).decode("utf-8", "replace")
        except Exception as e:
            code = getattr(e, "code", None)
            if code == 404: return ""
            print(f"warn {url[:90]} -> {e}", file=sys.stderr)
            time.sleep((20 if code in (429, 503) else 2) * 2 ** i)
    return None


def history(folder):
    """Arquivos diários de data/<folder>/ em ordem, menos o de hoje: [(dia, conteúdo)]."""
    out = []
    for p in sorted(glob.glob(os.path.join(C.ROOT, folder, "????-??-??.json"))):
        d = os.path.basename(p)[:10]
        if d < DAY:
            with open(p, encoding="utf-8") as f: out.append((d, json.load(f)))
    return out


def age(iso):
    """Dias desde uma data AAAA-MM-DD (None se faltar)."""
    return (TODAY - date.fromisoformat(iso)).days if iso else None


# ---------------------------------------------------------------- Steam

def parse_steam(h):
    """Linhas do HTML da busca da loja -> dicts. Pacotes (sem appid único) ficam de fora."""
    out = []
    for row in re.split(r"(?=<a href=\"https://store\.steampowered\.com/)", h)[1:]:
        m = re.search(r'data-ds-appid="(\d+)"', row)
        n = re.search(r'<span class="title">(.*?)</span>', row, re.S)
        if not m or not n: continue
        d = re.search(r'search_released[^>]*>\s*([^<]*?)\s*<', row)
        try: rel = datetime.strptime(d.group(1), "%b %d, %Y").date().isoformat()
        except (AttributeError, ValueError): rel = None
        r = re.search(r'data-tooltip-html="[^"]*?(\d+)% of the ([\d,]+) user reviews', row)
        p = re.search(r'data-price-final="(\d+)"', row)
        t = re.search(r'data-ds-tagids="\[([\d,]*)\]"', row)
        out.append({"id": m.group(1), "n": html.unescape(n.group(1)).strip(), "rel": rel,
                    "tags": [int(x) for x in t.group(1).split(",") if x] if t else [],
                    "price": int(p.group(1)) if p else None,
                    "rev": int(r.group(2).replace(",", "")) if r else 0, "pct": int(r.group(1)) if r else None})
    return out


def steam_new():
    """TODOS os jogos lançados na Steam nos últimos STEAM_DAYS dias, tenham dados ou não. Usa a busca da própria loja
    (ordenada por lançamento) porque o SteamDB proíbe coleta automática."""
    hist = history("steam_new")
    known = {i for _, d in hist for i in d["new"]}
    described = {i for _, d in hist for i in d["desc"]}
    games, start, done = {}, 0, False
    while not done and start < 30000 and left() > 60:
        j = C.get("https://store.steampowered.com/search/results/?" + urllib.parse.urlencode(
            {"query": "", "start": start, "count": 100, "sort_by": "Released_DESC", "category1": 998, "infinite": 1,
             "ndl": 1, "cc": "us", "l": "english"}))
        rows = parse_steam((j or {}).get("results_html") or "")
        if not rows: break
        for g in rows:
            a = age(g["rel"])
            if a is not None and a <= STEAM_DAYS: games.setdefault(g["id"], g)
        dated = [age(g["rel"]) for g in rows if g["rel"]]
        done = bool(dated) and min(dated) > STEAM_DAYS
        start += 100
        time.sleep(1.5)
    if not games: raise RuntimeError("busca da Steam sem resultado (layout mudou?)")
    out = {"at": C.NOW.isoformat(), "days": STEAM_DAYS, "complete": done, "listed": len(games),
           "new": {i: {k: g[k] for k in ("n", "rel", "tags", "price")} for i, g in games.items() if i not in known},
           "stats": {}, "desc": {}}
    # stats = [análises, % positivas, jogando agora, preço em centavos]. Depois de 14 dias, jogo sem análise sai de stats.
    for i, g in games.items():
        if g["rev"] or age(g["rel"]) <= 14: out["stats"][i] = [g["rev"], g["pct"], None, g["price"]]
    rel = f"steam_new/{DAY}.json"
    C.save(rel, out)
    tags = C.get("https://store.steampowered.com/tagdata/populartags/english", tries=2)
    if tags: C.save("steam_new/tags.json", {str(t["tagid"]): t["name"] for t in tags})
    # Descrição da loja (uma vez por jogo): os com mais análises primeiro, depois os mais novos. ~200 chamadas a cada 5 min.
    todo = sorted((g for i, g in games.items() if i not in described), key=lambda g: (g["rev"], g["rel"]), reverse=True)
    for g in todo[:500]:
        if left() < LIMIT * 0.6: break
        r = C.get(f"https://store.steampowered.com/api/appdetails?appids={g['id']}&cc=us&l=english", tries=2)
        d = ((r or {}).get(g["id"]) or {}).get("data") or {}
        if d:
            out["desc"][g["id"]] = {"d": (d.get("short_description") or "")[:300], "dev": (d.get("developers") or [None])[0],
                                    "genres": [x.get("description") for x in d.get("genres", [])],
                                    "cats": [x.get("description") for x in d.get("categories", [])], "free": d.get("is_free")}
        time.sleep(1.6)
    C.save(rel, out)
    for i in sorted(out["stats"], key=lambda i: (games[i]["rev"], games[i]["rel"]), reverse=True):
        if left() < 90: break
        r = C.get(f"https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid={i}", tries=1)
        out["stats"][i][2] = ((r or {}).get("response") or {}).get("player_count")
        time.sleep(0.25)
    C.save(rel, out)
    print(f"steam_new: {len(games)} jogos em {STEAM_DAYS} dias (completo: {done}), {len(out['new'])} novos, {len(out['desc'])} descrições, "
          f"{sum(1 for s in out['stats'].values() if s[2] is not None)}/{len(out['stats'])} com jogadores ao vivo", flush=True)


# ---------------------------------------------------------------- Play Store

PLAY = "https://play.google.com/store/"
CATS = ["ACTION", "ADVENTURE", "ARCADE", "BOARD", "CARD", "CASUAL", "EDUCATIONAL", "MUSIC", "PUZZLE", "RACING", "ROLE_PLAYING",
        "SIMULATION", "SPORTS", "STRATEGY", "TRIVIA", "WORD"]  # cassino fora: não serve para Roblox
APP_ID = re.compile(r"[A-Za-z]\w*(\.\w+)+")


def blobs(t):
    """Dados embutidos na página (AF_initDataCallback) -> {'ds:5': [...]}."""
    out = {}
    for m in re.findall(r"AF_initDataCallback[\s\S]*?</script", t or ""):
        k, v = re.search(r"'(ds:\d+)'", m), re.search(r"data:([\s\S]*?), sideChannel: {}}\);</", m)
        if k and v:
            try: out[k.group(1)] = json.loads(v.group(1))
            except ValueError: pass
    return out


def dig(n, *path):
    for p in path:
        try: n = n[p]
        except (IndexError, KeyError, TypeError): return None
    return n


def apps_in(n):
    """Ids de app em qualquer ponto da árvore, na ordem da página (cada cartão é [[id, 7], ícone, ..., título])."""
    if not isinstance(n, list): return
    if len(n) > 3 and isinstance(n[3], str) and isinstance(dig(n, 0, 0), str) and APP_ID.fullmatch(n[0][0]):
        yield n[0][0]; return
    for x in n: yield from apps_in(x)


def first_text(n):
    if isinstance(n, str): return n if len(n) > 1 else None
    if isinstance(n, list):
        for x in n:
            t = first_text(x)
            if t: return t
    return None


def tag_names(n):
    """Etiquetas da página do jogo: itens [nome, link, ...] em qualquer nível."""
    if not isinstance(n, list): return []
    if len(n) > 1 and isinstance(n[0], str) and isinstance(n[1], list): return [n[0]]
    return [t for x in n for t in tag_names(x)]


def play_lists(t):
    """Listas de uma página da loja: {título da lista: [ids]}."""
    out = {}
    for b in blobs(t).values():
        for sec in dig(b, 0, 1) or []:
            for part in sec if isinstance(sec, list) else []:
                ids = list(dict.fromkeys(apps_in(part)))
                if len(ids) >= 3: out[(first_text(part[1:]) or "?")[:60]] = ids
    return out


def play_app(t):
    """Página de um jogo -> (fatos fixos, [instalações, nota, avaliações], ids parecidos). None se não for jogo."""
    b = blobs(t)
    v = next((x for x in (dig(d, 1, 2) for d in b.values()) if isinstance(dig(x, 0, 0), str) and dig(x, 13)), None)
    gid = dig(v, 79, 0, 0, 2) or ""
    if not v or not gid.startswith("GAME"): return None
    ts = dig(v, 10, 1, 0)
    facts = {"n": v[0][0], "rel": datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None,
             "cat": gid, "tags": tag_names(dig(v, 118))[:12], "dev": dig(v, 68, 0),
             "d": html.unescape(re.sub(r"<[^>]+>", " ", dig(v, 73, 0, 1) or ""))[:200],
             "long": html.unescape(re.sub(r"<[^>]+>", " ", dig(v, 72, 0, 1) or ""))[:400]}
    similar = [i for d in b.values() if d is not None for i in apps_in(dig(d, 1, 1))]
    return facts, [dig(v, 13, 2), round(dig(v, 51, 0, 1) or 0, 2) or None, dig(v, 51, 2, 1)], list(dict.fromkeys(similar))


def apple(country, chart):
    """Ranking oficial da App Store (feed público da Apple, categoria Jogos): [[bundle id, nome, lançamento]]."""
    j = C.get(f"https://itunes.apple.com/{country}/rss/{chart}/limit=100/genre=6014/json", tries=3) or {}
    return [[dig(e, "id", "attributes", "im:bundleId"), dig(e, "im:name", "label"), (dig(e, "im:releaseDate", "label") or "")[:10]]
            for e in dig(j, "feed", "entry") or []]


def daily_installs(hist):
    """Downloads por dia de cada jogo: diferença entre a leitura mais recente e a primeira dos últimos 10 dias."""
    seen = {}
    for d, x in hist:
        if (TODAY - date.fromisoformat(d)).days <= 10:
            for i, s in x["stats"].items():
                if s[0] is not None: seen.setdefault(i, []).append((date.fromisoformat(d), s[0]))
    return {i: (v[-1][1] - v[0][1]) / (v[-1][0] - v[0][0]).days for i, v in seen.items() if len(v) > 1}


def play():
    """Jogos da Play Store com o total exato de instalações todo dia; a diferença entre dias = downloads por dia, que dá
    os mais baixados e os que estão crescendo. Só usa páginas liberadas no robots.txt do Google: o ranking "Top charts"
    (/_/PlayStoreUi) e a busca são bloqueados lá, e os termos do Google proíbem robô em página bloqueada. Para cobrir o
    topo, os jogos do ranking oficial da Apple também são procurados na Play Store pelo mesmo id."""
    hist = history("play")
    facts, found = {}, {}
    for d, x in hist:
        facts.update(x["new"])
        for i in x["queue"]: found[i] = d
    missing = {i for _, x in hist for i in x["missing"]}
    out = {"at": C.NOW.isoformat(), "lists": {}, "apple": {}, "new": {}, "stats": {}, "queue": [], "missing": []}
    for c in ("us", "br"):
        for name, url in [("GAMES", "games")] + [(x, f"apps/category/GAME_{x}") for x in CATS]:
            for title, ids in play_lists(page(f"{PLAY}{url}?hl=en&gl={c.upper()}")).items():
                out["lists"][f"{c}:{name}:{title}"] = ids
            time.sleep(1.5)
        for chart in ("topfreeapplications", "topgrossingapplications"):
            out["apple"][f"{c}:{chart[:-12]}"] = apple(c, chart); time.sleep(1)
    rel = f"play/{DAY}.json"
    C.save(rel, out)
    if not out["lists"]: raise RuntimeError("Play Store sem listas (layout mudou?)")
    today = dict.fromkeys(i for ids in out["lists"].values() for i in ids)
    top_apple = dict.fromkeys(e[0] for l in out["apple"].values() for e in l if e[0] and APP_ID.fullmatch(e[0]))
    speed = daily_installs(hist)
    recent = [i for i, f in facts.items() if f["rel"] and age(f["rel"]) <= 365]
    # Ordem de leitura: listas de hoje, ranking da Apple, jogos com menos de 1 ano, fila de parecidos, resto por downloads/dia.
    rest = sorted(facts, key=lambda i: -speed.get(i, 0))
    order = list(dict.fromkeys([*today, *top_apple, *sorted(recent, key=lambda i: -speed.get(i, 0)), *found, *rest]))
    queue, reads, fails = {}, 0, 0
    for i in order:
        if i in missing: continue
        if reads >= PLAY_CAP or left() < 90: break
        t = page(f"{PLAY}apps/details?id={i}&hl=en&gl=US", tries=2); reads += 1
        fails = fails + 1 if t is None else 0
        if fails >= 5: print("play: 5 falhas seguidas, parando (bloqueio?)", file=sys.stderr); break
        r = play_app(t) if t else None
        if r:
            if i not in facts: out["new"][i] = r[0]
            out["stats"][i] = r[1]
            if r[0]["rel"] and age(r[0]["rel"]) <= 365: queue.update(dict.fromkeys(r[2]))  # vizinhos de jogo novo
        elif t is not None: out["missing"].append(i)  # não existe na Play Store dos EUA ou não é jogo
        if reads % 200 == 0: C.save(rel, out)
        time.sleep(0.8)
    seen = set(facts) | set(out["new"]) | set(found) | missing | set(out["missing"])
    out["queue"] = [i for i in queue if i not in seen]
    C.save(rel, out)
    print(f"play: {len(out['lists'])} listas ({len(today)} jogos), {reads} páginas lidas, {len(out['stats'])} com dados, "
          f"{len(out['new'])} novos, {len(out['missing'])} ausentes, {len(out['queue'])} na fila", flush=True)


# ---------------------------------------------------------------- clones no Roblox

ADULT = {"Sexual Content", "Nudity", "Hentai", "NSFW"}
STOP = {"the", "a", "an", "of", "and", "to", "in", "on", "game", "games", "demo", "edition"}


def clean_title(n):
    """'Block Blast!™ - Puzzle Games' -> 'Block Blast'."""
    n = re.split(r"\s[-–—|]\s|[:：|(\[]", re.sub(r"[™®©]", "", n or ""))[0]
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'&+.-]", " ", n)).strip()


def words(n):
    return {w for w in re.findall(r"[a-z0-9]+", (n or "").lower().replace("'", "")) if w not in STOP}


def candidates():
    """Jogos de fora mais fortes agora: [(fonte, id, nome, força)]. Steam = análises nos últimos STEAM_DAYS dias (mais
    jogadores ao vivo); Play = downloads por dia (enquanto só há um dia de dados, total ÷ idade)."""
    st, pl = history("steam_new"), history("play")
    for folder, l in (("steam_new", st), ("play", pl)):
        p = os.path.join(C.ROOT, folder, f"{DAY}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f: l.append((DAY, json.load(f)))
    steam, mobile = [], []
    if st:
        facts = {i: f for _, d in st for i, f in d["new"].items()}
        try:
            with open(os.path.join(C.ROOT, "steam_new", "tags.json"), encoding="utf-8") as f: names = json.load(f)
        except OSError: names = {}
        for i, s in st[-1][1]["stats"].items():
            f = facts.get(i)
            if f and not ADULT & {names.get(str(t)) for t in f["tags"]}: steam.append(("steam", i, f["n"], s[0] + (s[2] or 0)))
    if pl:
        facts, speed = {i: f for _, d in pl for i, f in d["new"].items()}, daily_installs(pl)
        for i, s in pl[-1][1]["stats"].items():
            f = facts.get(i)
            if f and s[0]: mobile.append(("play", i, f["n"], speed.get(i, s[0] / max(age(f["rel"]) or 3650, 1))))
    return [sorted(l, key=lambda x: -x[3]) for l in (steam, mobile)]


def clones():
    """Busca no Roblox pelo nome de cada jogo forte de fora e guarda os 10 primeiros resultados, refazendo a cada
    CLONE_EVERY dias (dá para ver quando o clone aparece). "sim" = fração das palavras do nome que está no título do
    jogo do Roblox. Nome diferente com a mesma mecânica NÃO é detectado: sim baixo é pista de vaga, não prova."""
    last = {}
    for d, x in history("clones"):
        for k in x["games"]: last[k] = d
    out, tried, todo = {"at": C.NOW.isoformat(), "games": {}}, set(), []
    for src in candidates():
        l = []
        for s, i, name, force in src:
            q, k = clean_title(name), f"{s}:{i}"
            if len(re.findall(r"[A-Za-z]", q)) < 3 or not words(q) or q.lower() in tried: continue
            if k in last and age(last[k]) < CLONE_EVERY: continue
            if len(l) >= CLONE_CAP // 2: break
            tried.add(q.lower()); l.append((k, q, name, force))
        todo.append(l)
    n = 0
    for k, q, name, force in (x for pair in zip_longest(*todo) for x in pair if x):  # alterna Steam e Play
        if left() < 60: break
        n += 1
        res = C.search(q, pages=1)
        if res:
            top = [[g["u"], g["n"], g["p"], g["up"], round(len(words(q) & words(g["n"])) / len(words(q)), 2)] for g in res[:10]]
            out["games"][k] = {"n": name, "q": q, "force": round(force), "top": top}
        time.sleep(25)  # a busca do Roblox aceita ~2 chamadas por minuto (medido em 2026-12-28); acima disso, 429
    C.save(f"clones/{DAY}.json", out)
    print(f"clones: {len(out['games'])}/{n} buscas com resultado, "
          f"{sum(1 for g in out['games'].values() if not any(t[4] >= 1 for t in g['top']))} sem jogo com o mesmo nome", flush=True)


if __name__ == "__main__":
    {"steam_new": steam_new, "play": play, "clones": clones}[MODE]()

"""Emergent formula detection (no AI): finds title templates and clusters of new games that the fixed theme list
does not know yet.

1. Phrases: 1-3 word n-grams of cleaned game names ("for animals", "+1", "every second", "steal a"). For each phrase:
   how many games created in the last 30 days use it vs. games created before (template velocity), and the current
   players of those games. A phrase that suddenly appears in many new games that also have players is a formula wave.
2. Clusters: TF-IDF (word + char n-grams) over name + description of recent games, KMeans; each cluster is reported
   with its top terms, games, players, and the share of games the keyword themes classify as "outros".
"""
import re
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

STOP = set("""a an the of in on to and or for with at by is it be my your our you me i we us this that from vs
roblox game games simulator sim update upd new event beta alpha testing test release released free op x2 x3 2x 3x
de da do e o os as um uma no na""".split())
JUNK = re.compile(r"\[.*?\]|\(.*?\)|[^\w\s+'&-]", re.U)


def clean(name):
    n = JUNK.sub(" ", (name or "").lower())
    n = re.sub(r"\b(update|upd|event|new|beta|alpha|release|testing|ch\s*\d+|w\d+|part\s*\d+|v\d+[\.\d]*)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def phrases(name, nmax=3):
    toks = [t for t in clean(name).split() if t]
    out = set()
    for n in range(1, nmax + 1):
        for i in range(len(toks) - n + 1):
            g = toks[i:i + n]
            if g[0] in STOP or g[-1] in STOP and n > 1: continue
            if n == 1 and (g[0] in STOP or len(g[0]) < 3) and g[0] != "+1": continue
            out.add(" ".join(g))
    return out


def emergent_phrases(games, now, recent_days=30, min_new=4, top=30):
    """games: DataFrame with columns u, n, created (Timestamp, tz-aware), ccu (latest, may be NaN), themes (list)."""
    g = games.dropna(subset=["created"]).copy()
    cut = now - pd.Timedelta(days=recent_days)
    g["recent"] = g.created >= cut
    n_new, n_old = g.recent.sum(), (~g.recent).sum()
    if n_new < 20: return None
    cnt_new, cnt_old, ccu_new, outros, examples = Counter(), Counter(), defaultdict(float), Counter(), defaultdict(list)
    for r in g.itertuples():
        for p in phrases(r.n):
            if r.recent:
                cnt_new[p] += 1
                ccu_new[p] += 0 if r.ccu != r.ccu else r.ccu
                if r.themes == ["outros"]: outros[p] += 1
                if len(examples[p]) < 3: examples[p].append(r.n[:40])
            else:
                cnt_old[p] += 1
    rows = []
    for p, k in cnt_new.items():
        if k < min_new: continue
        rate_new, rate_old = k / n_new, (cnt_old[p] + 0.5) / (n_old + 1)
        rows.append({"phrase": p, "new_games_30d": k, "older_games": cnt_old[p], "lift": rate_new / rate_old,
                     "ccu_new": ccu_new[p], "share_outros": outros[p] / k, "examples": " | ".join(examples[p])})
    if not rows: return None
    df = pd.DataFrame(rows)
    # emergence score: template velocity (log lift) x traction (log players) ; drop phrases contained in a better one
    df["score"] = np.log(df.lift) * np.log1p(df.ccu_new)
    df = df[df.lift > 1.5].sort_values("score", ascending=False)
    keep, seen = [], []
    for r in df.itertuples():
        if any(r.phrase in s and r.new_games_30d <= c * 1.2 for s, c in seen): continue
        keep.append(r.Index); seen.append((r.phrase, r.new_games_30d))
    return df.loc[keep].head(top)


def clusters(games, now, recent_days=30, k=None, top=15):
    try:
        from sklearn.cluster import KMeans
        from sklearn.feature_extraction.text import TfidfVectorizer
        from scipy.sparse import hstack
    except ImportError:
        return None
    g = games[(games.created >= now - pd.Timedelta(days=recent_days))].copy()
    if len(g) < 60: return None
    text = (g.n.fillna("").map(clean) + " " + g.desc.fillna("").str.lower().str.slice(0, 300)).values
    w = TfidfVectorizer(stop_words=list(STOP), min_df=3, max_df=0.3, ngram_range=(1, 2)).fit(text)
    c = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, max_df=0.3, max_features=5000).fit(text)
    X = hstack([w.transform(text), 0.5 * c.transform(text)]).tocsr()
    k = k or int(min(40, max(8, len(g) // 40)))
    km = KMeans(n_clusters=k, n_init=4, random_state=0).fit(X)
    g["cl"] = km.labels_
    terms = np.array(w.get_feature_names_out())
    nw = len(terms)
    rows = []
    for cl, gg in g.groupby("cl"):
        cen = km.cluster_centers_[cl][:nw]
        rows.append({"cluster": int(cl), "games": len(gg), "top_terms": ", ".join(terms[np.argsort(-cen)[:6]]),
                     "ccu": float(gg.ccu.fillna(0).sum()), "ccu_per_game": float(gg.ccu.fillna(0).mean()),
                     "share_outros": float((gg.themes.map(lambda t: t == ["outros"])).mean()),
                     "examples": " | ".join(gg.sort_values("ccu", ascending=False).n.head(3).str.slice(0, 35))})
    df = pd.DataFrame(rows)
    df = df[df.games >= 5].sort_values("ccu_per_game", ascending=False)
    return df.head(top)

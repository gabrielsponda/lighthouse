#!/usr/bin/env python3
"""Radar statistical analysis (no AI). Reads data/, writes analysis/out/<date>.md and .json.

Sections (each one is skipped with a note when there is not enough data yet):
  1. Growth per theme: per-game log-CCU slope after removing the hour-of-day profile (and day-of-week once there are
     14+ days), aggregated per theme with a bootstrap 90% CI over games.
  2. Survival of new games (cohort, no survivorship bias): Kaplan-Meier P(reach N concurrent players within X days)
     per theme, plus a Cox model (theme + group-owned) when there are enough events.
  3. Leading signals: cross-correlation with lags (YouTube Shorts views, Google Trends, group members -> Roblox CCU)
     and a Granger test when the aligned series are long enough.
  4. Opportunity index per theme: demand (CCU growth, YouTube, Trends) against supply (games with 1K+ players, new
     games in the last 14 days) and monetization (share of the theme in Top Earning).
  5. Change points: latest structural break in each theme's total CCU (binary segmentation, BIC penalty).

Usage: python analysis/analyze.py [--days 28]
"""
import argparse, glob, json, math, os, sys, warnings
from datetime import datetime, timezone

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
from themes import themes_of  # noqa: E402

DATA = os.environ.get("RADAR_DATA") or os.path.join(REPO, "data")
RNG = np.random.default_rng(42)


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return default


# ------------------------------------------------------------------ loading
def load_hourly(days):
    files = sorted(glob.glob(os.path.join(DATA, "hourly", "*", "*.json")))
    if days: files = files[-days * 26:]
    ccu, ranks, names, visits = [], [], {}, []
    for f in files:
        d = jload(f)
        if not d: continue
        t = pd.Timestamp(d["at"]).floor("h")
        for u, p in d.get("players", {}).items():
            if p is not None: ccu.append((t, int(u), p))
        names.update({int(k): v for k, v in d.get("names", {}).items()})
        for s, lst in d.get("sorts", {}).items():
            if s.startswith("all:"):
                ranks += [(t, s[4:], int(u), i + 1) for i, u in enumerate(lst)]
        for u, v in (d.get("stats") or {}).items():
            if v and v[0] is not None: visits.append((t, int(u), v[0]))
    ccu = pd.DataFrame(ccu, columns=["t", "u", "ccu"]).drop_duplicates(["t", "u"])
    return ccu, pd.DataFrame(ranks, columns=["t", "sort", "u", "rank"]), names, pd.DataFrame(visits, columns=["t", "u", "visits"])


def theme_map(names):
    meta = jload(os.path.join(DATA, "games_meta.json"), {})
    reg = jload(os.path.join(DATA, "cohort", "registry.json"), {})
    out = {}
    for u in set(map(int, meta)) | set(map(int, reg)) | set(names):
        m = meta.get(str(u)) or reg.get(str(u)) or {}
        out[u] = themes_of(m.get("n") or names.get(u, ""), m.get("desc", ""), m.get("genre", ""))
    return out, meta, reg


# ------------------------------------------------------------------ 1. growth
def growth(ccu, tmap):
    if ccu.empty: return None, "sem dados horários"
    df = ccu[ccu.ccu >= 50].copy()
    df["y"] = np.log(df.ccu)
    df["hour"], df["dow"] = df.t.dt.hour, df.t.dt.dayofweek
    span_days = (df.t.max() - df.t.min()).total_seconds() / 86400
    df["y_dm"] = df.y - df.groupby("u").y.transform("mean")
    prof_h = df.groupby("hour").y_dm.mean()  # global hour-of-day profile
    df["y_adj"] = df.y - df.hour.map(prof_h)
    if span_days >= 14:
        prof_d = (df.y_adj - df.groupby("u").y_adj.transform("mean")).groupby(df.dow).mean()
        df["y_adj"] -= df.dow.map(prof_d)
    df["days"] = (df.t - df.t.min()).dt.total_seconds() / 86400
    rows = []
    for u, g in df.groupby("u"):
        if len(g) < 24 or g.days.max() - g.days.min() < 1.5: continue
        b = np.polyfit(g.days, g.y_adj, 1)[0]
        rows.append((u, b, g.ccu.iloc[-48:].mean()))
    gs = pd.DataFrame(rows, columns=["u", "slope", "ccu"])
    if gs.empty: return None, "poucos jogos com série longa"
    gs["themes"] = gs.u.map(lambda u: tmap.get(u, ["outros"]))
    e = gs.explode("themes")
    base = gs.slope.median()
    out = []
    for th, g in e.groupby("themes"):
        if len(g) < 3: continue
        boots = [np.median(RNG.choice(g.slope.values, len(g))) for _ in range(1000)]
        lo, hi = np.percentile(boots, [5, 95])
        out.append({"theme": th, "games": len(g), "slope_day": g.slope.median(), "ci90": [lo, hi],
                    "vs_market": g.slope.median() - base, "ccu": g.ccu.sum()})
    res = pd.DataFrame(out).sort_values("vs_market", ascending=False)
    note = f"{span_days:.1f} dias de dados; mercado (mediana) {math.expm1(base)*100:+.1f}%/dia; " + \
           ("dia da semana removido" if span_days >= 14 else "dia da semana NÃO removido (precisa de 14+ dias)")
    return res, note


# ------------------------------------------------------------------ 2. survival
def km(durations, events, at=(7, 14, 30)):
    """Kaplan-Meier: returns P(event by day x) for each x."""
    d, e = np.asarray(durations, float), np.asarray(events, bool)
    order = np.argsort(d); d, e = d[order], e[order]
    s, n, curve = 1.0, len(d), []
    for t in np.unique(d):
        m = d == t
        if e[m].sum(): s *= 1 - e[m].sum() / n
        curve.append((t, s)); n -= m.sum()
    out = {}
    for x in at:
        sx = 1.0
        for t, v in curve:
            if t <= x: sx = v
        out[x] = 1 - sx
    return out


def survival(reg, tmap, thresholds=(100, 1000)):
    files = sorted(glob.glob(os.path.join(DATA, "cohort", "20*.json")))
    if not files or not reg: return None, "coorte ainda sem dados (começa no primeiro run do modo extra)"
    obs = []
    for f in files:
        d = jload(f, {}); day = pd.Timestamp(d.get("at", os.path.basename(f)[:10]))
        for u, v in d.get("stats", {}).items():
            obs.append((int(u), day, v[1] or 0, v[0] or 0))
    o = pd.DataFrame(obs, columns=["u", "day", "playing", "visits"])
    created = {int(u): pd.Timestamp(r["created"]) for u, r in reg.items() if r.get("created")}
    o["age"] = (o.day - o.u.map(created)).dt.total_seconds() / 86400
    o = o.dropna(subset=["age"])
    rows = []
    for u, g in o.groupby("u"):
        r = {"u": u, "age_max": g.age.max(), "group": reg.get(str(u), {}).get("ctype") == "Group"}
        for n in thresholds:
            hit = g[g.playing >= n]
            r[f"t{n}"], r[f"e{n}"] = (hit.age.min(), 1) if len(hit) else (g.age.max(), 0)
        rows.append(r)
    s = pd.DataFrame(rows)
    if len(s) < 30: return None, f"coorte com só {len(s)} jogos"
    s["themes"] = s.u.map(lambda u: tmap.get(u, ["outros"]))
    e = s.explode("themes")
    res = []
    for th, g in list(e.groupby("themes")) + [("TODOS", s)]:
        if len(g) < 15: continue
        r = {"theme": th, "games": len(g)}
        for n in thresholds:
            p = km(g[f"t{n}"].clip(lower=0), g[f"e{n}"])
            r.update({f"P{n}@{x}d": p[x] for x in p})
        res.append(r)
    out = {"km": pd.DataFrame(res), "n": len(s), "events": {n: int(s[f"e{n}"].sum()) for n in thresholds}}
    try:  # Cox PH for reaching 100 players: theme dummies (themes with >=10 events) + group-owned
        from statsmodels.duration.hazard_regression import PHReg
        top = [t for t, g in e.groupby("themes") if g.e100.sum() >= 10 and t != "outros"]
        if top and s.e100.sum() >= 30:
            X = pd.DataFrame({f"th_{t}": s.themes.map(lambda ts: t in ts).astype(float) for t in top})
            X["group"] = s.group.astype(float)
            X = X.T.drop_duplicates().T  # identical dummy columns make the model singular
            m = PHReg(s.t100.clip(lower=0.01).values, X.values, status=s.e100.values).fit()
            out["cox"] = pd.DataFrame({"var": X.columns, "hazard_ratio": np.exp(m.params), "p": m.pvalues})
    except Exception as ex:
        out["cox_err"] = str(ex)
    return out, f"{len(s)} jogos novos acompanhados desde o dia 0"


# ------------------------------------------------------------------ 3. leading signals
def theme_daily_ccu(ccu, tmap):
    if ccu.empty: return pd.DataFrame()
    d = ccu.copy(); d["day"] = d.t.dt.floor("D")
    d = d.groupby(["day", "u"]).ccu.mean().reset_index()
    d["themes"] = d.u.map(lambda u: tmap.get(u, ["outros"]))
    return d.explode("themes").groupby(["day", "themes"]).ccu.sum().unstack()


def external_series():
    series = {}
    for f in sorted(glob.glob(os.path.join(DATA, "youtube_themes", "*.json"))):
        d = jload(f, {}); day = pd.Timestamp(os.path.basename(f)[:10])
        for th, v in d.get("themes", {}).items(): series.setdefault(("youtube", th), {})[day] = v.get("views")
    for f in sorted(glob.glob(os.path.join(DATA, "tiktok", "*.json"))):
        d = jload(f, {}); day = pd.Timestamp(os.path.basename(f)[:10])
        for th, v in d.get("themes", {}).items(): series.setdefault(("tiktok", th), {})[day] = v.get("views_7d")
    last = sorted(glob.glob(os.path.join(DATA, "trends", "*.json")))
    if last:  # the newest 3-month file already holds daily history
        d = jload(last[-1], {})
        for th, v in d.get("series", {}).get("world|today 3-m", {}).items():
            for t, x in zip(v["t"], v["rel"]):
                if x is not None: series.setdefault(("trends", th), {})[pd.Timestamp(t).tz_localize(None).floor("D")] = x
    return {k: pd.Series(v).sort_index() for k, v in series.items()}


def leading(ccu_daily, ext):
    if ccu_daily.empty or not ext: return None, "sem séries externas ainda (YouTube por tema / Trends começam no modo extra)"
    ccu_daily.index = pd.to_datetime(ccu_daily.index).tz_localize(None)
    rows = []
    for (src, th), x in ext.items():
        if th not in ccu_daily: continue
        y = ccu_daily[th]
        df = pd.concat([x.rename("x"), y.rename("y")], axis=1).dropna()
        if len(df) < 8: continue
        dx, dy = np.log(df.x.clip(lower=1)).diff(), np.log(df.y.clip(lower=1)).diff()
        best = max(((lag, dx.shift(lag).corr(dy)) for lag in range(0, 8)), key=lambda kv: abs(kv[1]) if kv[1] == kv[1] else -1)
        r = {"source": src, "theme": th, "n_days": len(df), "best_lag_days": best[0], "corr": best[1], "granger_p": None}
        if len(df) >= 20:
            try:
                from statsmodels.tsa.stattools import grangercausalitytests
                g = grangercausalitytests(pd.concat([dy, dx], axis=1).dropna().values, maxlag=min(5, len(df) // 5), verbose=False)
                r["granger_p"] = min(v[0]["ssr_ftest"][1] for v in g.values())
            except Exception: pass
        rows.append(r)
    if not rows: return None, "séries externas e do Roblox ainda não se sobrepõem por 8+ dias"
    return pd.DataFrame(rows).sort_values("corr", key=abs, ascending=False), \
        "correlação das variações diárias (log); lag = dias que a fonte externa antecede o Roblox; Granger só com 20+ dias"


# ------------------------------------------------------------------ 4. opportunity
def opportunity(gr, ccu, ranks, tmap, reg, ext):
    if gr is None: return None, "precisa da seção de crescimento"
    last = ccu[ccu.t >= ccu.t.max() - pd.Timedelta("24h")].groupby("u").ccu.mean()
    sup = pd.Series([t for u, v in last.items() if v >= 1000 for t in tmap.get(u, ["outros"])]).value_counts()
    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta("14D")
    new = pd.Series([t for u, r in reg.items() if r.get("created") and pd.Timestamp(r["created"]) >= cutoff
                     for t in tmap.get(int(u), ["outros"])]).value_counts() if reg else pd.Series(dtype=float)
    te = ranks[(ranks["sort"] == "top-earning") & (ranks.t >= ranks.t.max() - pd.Timedelta("48h"))].u.unique()
    earn = pd.Series([t for u in te for t in tmap.get(u, ["outros"])]).value_counts()
    yt = {th: s.iloc[-1] for (src, th), s in ext.items() if src == "youtube" and len(s)}
    tr = {th: s.iloc[-7:].mean() for (src, th), s in ext.items() if src == "trends" and len(s)}
    tk = {th: s.iloc[-1] for (src, th), s in ext.items() if src == "tiktok" and len(s)}
    df = gr.set_index("theme")[["vs_market", "games"]].copy()
    df["supply_1k"] = sup.reindex(df.index).fillna(0)
    df["new_14d"] = new.reindex(df.index).fillna(0)
    df["top_earning"] = earn.reindex(df.index).fillna(0).astype(int)
    df["supply_1k"], df["new_14d"] = df.supply_1k.astype(int), df.new_14d.astype(int)
    df["yt_views_7d"] = pd.Series(yt, dtype=float).reindex(df.index)
    df["trends"] = pd.Series(tr, dtype=float).reindex(df.index)
    df["tiktok_views_7d"] = pd.Series(tk, dtype=float).reindex(df.index)
    z = lambda s: (s - s.mean()) / s.std() if s.notna().sum() > 2 and s.std() > 0 else s * 0
    demand = z(df.vs_market).fillna(0) + z(np.log1p(df.yt_views_7d)).fillna(0) + z(df.trends).fillna(0) + \
        z(np.log1p(df.tiktok_views_7d)).fillna(0)
    supply = z(np.log1p(df.supply_1k)).fillna(0) + 0.5 * z(np.log1p(df.new_14d)).fillna(0)
    money = z(df.top_earning / df.games.clip(lower=1)).fillna(0)
    df["index"] = demand - supply + 0.5 * money
    df = df.drop(index="outros", errors="ignore").sort_values("index", ascending=False)
    return df.reset_index(), "índice = demanda (crescimento vs mercado + YouTube + TikTok + Trends, em z) − oferta (jogos 1K+ e novos 14d) + 0,5 × monetização"


# ------------------------------------------------------------------ 5. change points
def binseg(y, min_size=3):
    """Single best mean-shift split if it lowers BIC; returns (index, mean_before, mean_after) or None."""
    y = np.asarray(y, float); n = len(y)
    if n < 2 * min_size: return None
    def cost(a): return ((a - a.mean()) ** 2).sum()
    base = cost(y); best = None
    for k in range(min_size, n - min_size + 1):
        c = cost(y[:k]) + cost(y[k:])
        if best is None or c < best[1]: best = (k, c)
    k, c = best
    sigma2 = max(base / n, 1e-9)
    if (base - c) / sigma2 > 2 * math.log(n):  # BIC-style penalty for one extra change point
        return k, y[:k].mean(), y[k:].mean()
    return None


def change_points(ccu, tmap):
    """Composition-robust: per game, log CCU minus its own mean and the hour-of-day profile; the theme series is the
    mean of that over games present in the block (so games entering/leaving the charts do not create fake breaks)."""
    if ccu.empty: return None, "sem dados"
    d = ccu[ccu.ccu >= 50].copy()
    d["y"] = np.log(d.ccu); d["hour"] = d.t.dt.hour
    d["y"] -= d.groupby("u").y.transform("mean")
    d["y"] -= d.hour.map(d.groupby("hour").y.mean())
    d["h"] = d.t.dt.floor("6h")
    cover = d.groupby("u").h.nunique() / d.h.nunique()
    d = d[d.u.map(cover) >= 0.6]  # stable panel
    d["themes"] = d.u.map(lambda u: tmap.get(u, ["outros"]))
    e = d.explode("themes")
    s = e.groupby(["h", "themes"]).y.mean().unstack()
    s = s.sub(d.groupby("h").y.mean(), axis=0)  # relative to the whole market, so weekend/holiday shifts cancel out
    n = e.groupby(["h", "themes"]).u.nunique().unstack()
    rows = []
    for th in s:
        y = s[th][n[th] >= 3].dropna()
        r = binseg(y.values)
        if r and th != "outros": rows.append({"theme": th, "games": int(n[th].max()), "when": str(y.index[r[0]])[:16], "change_pct": math.expm1(r[2] - r[1]) * 100})
    if not rows: return None, "nenhuma quebra estrutural significativa"
    return pd.DataFrame(rows).sort_values("when", ascending=False), \
        "blocos de 6h, painel fixo de jogos (presentes em 60%+ dos blocos), sem efeito de hora; relativo ao mercado; quebra única mais forte por tema (penalidade BIC)"


# ------------------------------------------------------------------ report
def fmt(df, cols=None, n=25):
    if df is None or len(df) == 0: return "_sem dados_\n"
    d = df[cols] if cols else df
    d = d.head(n).copy()
    for c in d.columns:
        if d[c].dtype.kind == "f": d[c] = d[c].map(lambda v: "" if v != v else f"{v:.3f}" if abs(v) < 10 else f"{v:,.0f}")
    head = "| " + " | ".join(map(str, d.columns)) + " |\n| " + " | ".join("---" for _ in d.columns) + " |\n"
    return head + "".join("| " + " | ".join(map(str, r)) + " |\n" for r in d.astype(str).values)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--days", type=int, default=28); a = ap.parse_args()
    ccu, ranks, names, visits = load_hourly(a.days)
    tmap, meta, reg = theme_map(names)
    ext = external_series()
    out, md = {}, [f"# Radar: análise estatística {datetime.now(timezone.utc):%Y-%m-%d}\n",
                   f"Gerado sem IA a partir de `data/` ({len(ccu):,} observações horárias, {ccu.u.nunique() if len(ccu) else 0} jogos).\n"]
    gr, note = growth(ccu, tmap)
    md += ["\n## 1. Crescimento por tema\n", f"_{note}_\n\n", fmt(gr.assign(ci90=gr.ci90.map(lambda c: f"[{c[0]:.3f}, {c[1]:.3f}]")) if gr is not None else None,
                                                               ["theme", "games", "slope_day", "ci90", "vs_market", "ccu"] if gr is not None else None)]
    out["growth"] = gr.to_dict("records") if gr is not None else note
    sv, note = survival(reg, tmap)
    md += ["\n## 2. Sobrevivência de jogos novos (coorte)\n", f"_{note}_\n\n"]
    if sv:
        md += [f"Eventos: {sv['events']}\n\n", fmt(sv["km"])]
        if "cox" in sv: md += ["\nCox (atingir 100 jogadores):\n\n", fmt(sv["cox"])]
        out["survival"] = {"km": sv["km"].to_dict("records"), "events": sv["events"]}
    ld, note = leading(theme_daily_ccu(ccu, tmap), ext)
    md += ["\n## 3. Sinais antecedentes\n", f"_{note}_\n\n", fmt(ld)]
    out["leading"] = ld.to_dict("records") if ld is not None else note
    op, note = opportunity(gr, ccu, ranks, tmap, reg, ext)
    md += ["\n## 4. Índice de oportunidade\n", f"_{note}_\n\n", fmt(op)]
    out["opportunity"] = op.to_dict("records") if op is not None else note
    cp, note = change_points(ccu, tmap)
    md += ["\n## 5. Quebras estruturais\n", f"_{note}_\n\n", fmt(cp)]
    out["change_points"] = cp.to_dict("records") if cp is not None else note
    od = os.path.join(HERE, "out"); os.makedirs(od, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    open(os.path.join(od, f"{stamp}.md"), "w", encoding="utf-8").write("".join(md))
    json.dump(out, open(os.path.join(od, f"{stamp}.json"), "w", encoding="utf-8"), ensure_ascii=False, default=str, indent=1)
    print(f"analysis ok -> analysis/out/{stamp}.md")


if __name__ == "__main__":
    main()

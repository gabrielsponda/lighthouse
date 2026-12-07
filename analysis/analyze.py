#!/usr/bin/env python3
"""Radar statistical analysis (no AI). Reads data/, writes analysis/out/<date>.md/.json and analysis/history/.

Sections (each one is skipped with a note when there is not enough data yet):
  0. Calendar: holiday/vacation windows that inflate everything (read every number relative to the market).
  1. Emergent formulas: title templates and text clusters of new games that the fixed theme list does not know.
  2. Growth per theme (charted games): per-game log-CCU slope without hour-of-day (and, with 14+ days, day-of-week)
     effects; theme mean of winsorized slopes vs market, empirical-Bayes shrinkage, BH-FDR q-values.
  3. New-game success (random cohort sample only, "real launches" only): success = daily visits >= threshold;
     Kaplan-Meier with delayed entry, beta-binomial shrinkage per theme, Cox with confounders (group-owned,
     group size, creator with earlier games, updates in week 1).
  4. Supply and monetization: launch rate per theme (cohort sample scaled by sampling fraction), players per launch,
     monetization efficiency (Top Earning rank vs. what the game's size predicts), game pass prices.
  5. Leading signals: lagged correlation of daily changes (YouTube Shorts / TikTok medians, Trends) vs. theme CCU,
     permutation p-value for the best lag, ADF-checked Granger test (20+ days), BH-FDR across pairs.
  6. Opportunity index (weights are a hypothesis until the backtest validates them) + saved to history.
  7. Backtest of past indexes against the cohort success that followed.
  8. Change points (market-relative).
  9. Theme classifier quality, once analysis/labels/sample.csv has labels.

Usage: python analysis/analyze.py [--days 28] [--success-vpd 2000]
"""
import argparse, glob, json, math, os, sys, warnings
from datetime import datetime, timezone

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO); sys.path.insert(0, HERE)
from themes import THEMES, themes_of  # noqa: E402
import misclass  # noqa: E402
from stats_utils import bh_fdr, eb_beta, eb_normal, km_truncated, perm_max_lag_corr, zscore  # noqa: E402
import formulas  # noqa: E402

DATA = os.environ.get("RADAR_DATA") or os.path.join(REPO, "data")
HIST = os.environ.get("RADAR_HIST") or os.path.join(HERE, "history")
RNG = np.random.default_rng(42)
NOW = pd.Timestamp.now(tz="UTC")
DEFAULT_NAME = r"'s place\b|^untitled|^place\s*\d*$|^baseplate|^new game\b|^my game\b"


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return default


def ts(x):
    try:
        t = pd.Timestamp(x)
        return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    except Exception: return pd.NaT


# ------------------------------------------------------------------ loading
def load_hourly(days):
    files = sorted(glob.glob(os.path.join(DATA, "hourly", "*", "*.json")))
    if days: files = files[-days * 26:]
    ccu, ranks, names = [], [], {}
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
    ccu = pd.DataFrame(ccu, columns=["t", "u", "ccu"]).drop_duplicates(["t", "u"])
    return ccu, pd.DataFrame(ranks, columns=["t", "sort", "u", "rank"]), names


def theme_map(names):
    meta = jload(os.path.join(DATA, "games_meta.json"), {})
    reg = jload(os.path.join(DATA, "cohort", "registry.json"), {})
    out = {}
    for u in set(map(int, meta)) | set(map(int, reg)) | set(names):
        m = meta.get(str(u)) or reg.get(str(u)) or {}
        out[u] = themes_of(m.get("n") or names.get(u, ""), m.get("desc", ""), m.get("genre", ""), m.get("genre2", ""))
    return out, meta, reg


def latest_groups():
    fs = sorted(glob.glob(os.path.join(DATA, "groups", "*.json")))
    return {int(k): v.get("members") for k, v in (jload(fs[-1], {}).get("groups", {}) if fs else {}).items()}


# ------------------------------------------------------------------ 0. calendar
def calendar_notes(t0, t1):
    notes = []
    for y in {t0.year, t1.year}:
        for a, b, label in ((f"{y}-12-18", f"{y + 1}-01-06", "férias de fim de ano (EUA e Brasil)"),
                            (f"{y}-12-01", f"{y + 1}-02-28", "férias de verão no Brasil"),
                            (f"{y}-06-10", f"{y}-08-31", "férias de verão nos EUA"),
                            (f"{y}-07-01", f"{y}-07-31", "férias de julho no Brasil"),
                            (f"{y}-11-24", f"{y}-11-30", "Thanksgiving e Black Friday")):
            A, B = ts(a), ts(b)
            if t0 <= B and t1 >= A: notes.append(f"{label} ({a[5:]} a {b[5:]})")
    return sorted(set(notes))


# ------------------------------------------------------------------ 1. emergent formulas
def games_frame(meta, reg, ccu, tmap, cohort=None):
    last = ccu[ccu.t >= ccu.t.max() - pd.Timedelta("24h")].groupby("u").ccu.mean() if len(ccu) else pd.Series(dtype=float)
    play = {}
    if cohort is not None and len(cohort):
        play = cohort.sort_values("day").groupby("u").playing.last().to_dict()
    rows = []
    for src in (meta, reg):
        for u, m in src.items():
            ui = int(u)
            rows.append({"u": ui, "n": m.get("n") or "", "desc": m.get("desc") or "", "created": ts(m.get("created")),
                         "ccu": last.get(ui, play.get(ui, np.nan)), "themes": tmap.get(ui, ["outros"])})
    return pd.DataFrame(rows).drop_duplicates("u") if rows else pd.DataFrame()


# ------------------------------------------------------------------ 2. growth
def growth(ccu, tmap):
    if ccu.empty: return None, "sem dados horários"
    df = ccu[ccu.ccu >= 50].copy()
    df["y"] = np.log(df.ccu)
    df["hour"], df["dow"] = df.t.dt.hour, df.t.dt.dayofweek
    span_days = (df.t.max() - df.t.min()).total_seconds() / 86400
    df["y_dm"] = df.y - df.groupby("u").y.transform("mean")
    df["y_adj"] = df.y - df.hour.map(df.groupby("hour").y_dm.mean())
    if span_days >= 14:
        prof_d = (df.y_adj - df.groupby("u").y_adj.transform("mean")).groupby(df.dow).mean()
        df["y_adj"] -= df.dow.map(prof_d)
    df["days"] = (df.t - df.t.min()).dt.total_seconds() / 86400
    rows = []
    for u, g in df.groupby("u"):
        if len(g) < 24 or g.days.max() - g.days.min() < 1.5: continue
        rows.append((u, np.polyfit(g.days, g.y_adj, 1)[0], g.ccu.iloc[-48:].mean()))
    gs = pd.DataFrame(rows, columns=["u", "slope", "ccu"])
    if gs.empty: return None, "poucos jogos com série longa"
    lo, hi = gs.slope.quantile([0.05, 0.95])
    gs["sw"] = gs.slope.clip(lo, hi)  # winsorized: one exploding game should not define a theme
    base = gs.sw.mean()  # same estimator as the theme side (mean of winsorized slopes); median vs mean biased every theme down
    gs["themes"] = gs.u.map(lambda u: tmap.get(u, ["outros"]))
    e = gs.explode("themes")
    out = []
    for th, g in e.groupby("themes"):
        if len(g) < 3: continue
        se = g.sw.std(ddof=1) / math.sqrt(len(g)) if len(g) > 1 else np.nan
        out.append({"theme": th, "games": len(g), "vs_market": g.sw.mean() - base, "se": se, "ccu": g.ccu.sum()})
    res = pd.DataFrame(out)
    from scipy.stats import norm
    res["p"] = 2 * norm.sf(np.abs(res.vs_market / res.se))
    res["q_fdr"] = bh_fdr(res.p)
    res["vs_market_shrunk"], _, tau2 = eb_normal(res.vs_market, res.se, use=res.theme != "outros")  # "outros" is not a theme
    res["vs_market_pct_day_shrunk"] = np.expm1(res.vs_market_shrunk) * 100
    res = res.sort_values("vs_market_shrunk", ascending=False)
    note = (f"{span_days:.1f} dias; mercado {math.expm1(base) * 100:+.1f}%/dia; "
            + ("dia da semana removido; " if span_days >= 14 else "dia da semana NÃO removido (precisa de 14+ dias); ")
            + "só jogos que passaram pelos charts (viés de sobrevivência: use a seção 3 para taxa de sucesso); "
            + "encolhido = estimativa puxada para a média conforme o ruído; q = FDR de Benjamini-Hochberg"
            + ("; τ²≈0: as diferenças entre temas ainda são indistinguíveis de ruído (todos encolhem para a média)" if tau2 == 0 else ""))
    return res, note


# ------------------------------------------------------------------ 3. cohort success
def cohort_panel():
    obs = []
    for f in sorted(glob.glob(os.path.join(DATA, "cohort", "20*.json"))):
        d = jload(f, {})
        day = ts(d.get("at") or os.path.basename(f)[:10])
        for u, v in d.get("stats", {}).items():
            obs.append((int(u), day, v[0], v[1], v[2] if len(v) > 2 else None, v[3] if len(v) > 3 else None))
    return pd.DataFrame(obs, columns=["u", "day", "visits", "playing", "fav", "updated"])


def cohort_games(reg, panel, tmap, success_vpd, min_launch_visits=20):
    """One row per cohort game with launch flags, event times (days since creation) and confounders."""
    if panel.empty or not reg: return pd.DataFrame()
    created = {int(u): ts(r.get("created")) for u, r in reg.items()}
    p = panel.copy()
    p["created"] = p.u.map(created)
    p = p.dropna(subset=["created"])
    p["age"] = (p.day - p.created).dt.total_seconds() / 86400
    p = p[p.age > 0].sort_values(["u", "age"])
    p["visits"] = p.visits.fillna(0)
    prev_v, prev_a = p.groupby("u").visits.shift(), p.groupby("u").age.shift()
    p["vpd"] = np.where(prev_v.notna(), (p.visits - prev_v) / (p.age - prev_a).clip(lower=0.25), p.visits / p.age.clip(lower=0.25))
    groups = latest_groups()
    meta = jload(os.path.join(DATA, "games_meta.json"), {})
    creator_games = {}
    for u, m in list(meta.items()) + list(reg.items()):
        cid = m.get("creator_id") or m.get("cid")
        if cid: creator_games.setdefault(cid, []).append(ts(m.get("created")))
    rows = []
    for u, g in p.groupby("u"):
        r = reg.get(str(u), {})
        # Seen within 2 days of creation: observed from birth (first visits/day = average since creation).
        # Seen later: delayed entry at first sighting; a game already above the bar then is a prevalent case and is
        # excluded (it cannot be "at risk" of an event that already happened).
        a0 = g.age.min()
        entry = 0.0 if a0 <= 2 else a0
        early = g[g.age <= 3.5].visits.max()
        early = r.get("v0") if early != early else early
        desc_ok = len((r.get("desc") or "").strip()) >= 10 or (r.get("genre") or "") not in ("", "All")
        name_ok = not pd.Series([r.get("n") or ""]).str.contains(DEFAULT_NAME, case=False, regex=True).iloc[0]
        real = r.get("src") == "sample" and name_ok and desc_ok and (early or 0) >= min_launch_visits
        row = {"u": u, "src": r.get("src"), "real_launch": bool(real), "created": created[u], "frac": r.get("frac"),
               "entry": entry, "group": r.get("ctype") == "Group",
               "group_members": math.log1p(groups.get(r.get("cid"), 0) or 0) if r.get("ctype") == "Group" else 0.0,
               "creator_prior": int(any(c == c and c < created[u] for c in creator_games.get(r.get("cid"), []))),
               "updates_w1": g[g.age <= 7].updated.nunique()}
        for name, thr in (("s", success_vpd), ("big", success_vpd * 10)):
            hit = g[g.vpd >= thr]
            row[f"t_{name}"], row[f"e_{name}"] = (hit.age.min(), 1) if len(hit) else (g.age.max(), 0)
            row[f"prevalent_{name}"] = bool(entry > 0 and len(hit) and hit.age.min() <= a0)
        rows.append(row)
    s = pd.DataFrame(rows)
    s["themes"] = s.u.map(lambda u: tmap.get(u, ["outros"]))
    return s


def success_section(s, success_vpd, horizons=(7, 14, 30)):
    if s.empty: return None, "coorte ainda sem dados"
    real = s[s.real_launch & ~s.prevalent_s]
    note = (f"{len(s)} jogos na coorte; {len(real)} lançamentos reais (amostra aleatória, nome e descrição próprios, "
            f"20+ visitas nos 3 primeiros dias); sucesso = {success_vpd:,} visitas/dia (grande = {success_vpd * 10:,}); "
            "Kaplan-Meier com entrada atrasada; P encolhida = beta-binomial empírica")
    if len(real) < 30: return {"n": len(real)}, note + f" — poucos lançamentos reais ainda ({len(real)})"
    e = real.explode("themes")
    rows = []
    H = max(h for h in horizons if True)
    for th, g in list(e.groupby("themes")) + [("TODOS", real)]:
        if len(g) < 10: continue
        r = {"theme": th, "launches": len(g)}
        for nm in ("s", "big"):
            pk = km_truncated(g.entry, g[f"t_{nm}"].clip(lower=0), g[f"e_{nm}"], at=horizons)
            r.update({f"P_{nm}@{x}d": pk[x] for x in horizons})
        h = 14
        done = (g.e_s.astype(bool) & (g.t_s <= h)) | (g.t_s >= h)
        r["k14"], r["n14"] = int((g.e_s.astype(bool) & (g.t_s <= h)).sum()), int(done.sum())
        rows.append(r)
    km = pd.DataFrame(rows)
    if len(km):
        mask = km.theme != "TODOS"
        shr, a, b = eb_beta(km.loc[mask, "k14"], km.loc[mask, "n14"])
        km.loc[mask, "P14_shrunk"] = shr
        km = km.sort_values("P14_shrunk", ascending=False, na_position="last")
    out = {"km": km, "n": len(real), "events": int(real.e_s.sum())}
    try:
        from statsmodels.duration.hazard_regression import PHReg
        top = [t for t, g in e.groupby("themes") if g.e_s.sum() >= 5 and t != "outros"]
        if real.e_s.sum() >= 20:
            X = pd.DataFrame({f"th_{t}": real.themes.map(lambda ts_: t in ts_).astype(float) for t in top}, index=real.index)
            for c in ("group", "group_members", "creator_prior", "updates_w1"): X[c] = real[c].astype(float)
            X = X.loc[:, X.std() > 0]
            X = X.T.drop_duplicates().T
            # Cox has no intercept: theme dummies that add up to a constant are not identified -> drop the most
            # common theme(s) as reference until [X, 1] has full rank.
            ths = sorted([c for c in X if c.startswith("th_")], key=lambda c: -X[c].sum())
            while ths and np.linalg.matrix_rank(np.c_[X.values, np.ones(len(X))]) < X.shape[1] + 1:
                X = X.drop(columns=ths.pop(0))
            m = PHReg(real.t_s.clip(lower=0.01).values, X.values, status=real.e_s.values,
                      entry=real.entry.clip(lower=0).values).fit()
            cox = pd.DataFrame({"var": X.columns, "hazard_ratio": np.exp(m.params), "p": m.pvalues})
            cox["q_fdr"] = bh_fdr(cox.p)
            out["cox"] = cox.sort_values("hazard_ratio", ascending=False)
    except Exception as ex:
        out["cox_err"] = str(ex)[:200]
    return out, note


# ------------------------------------------------------------------ 4. supply + monetization
def supply_section(s, ccu, tmap, days=14):
    last = ccu[ccu.t >= ccu.t.max() - pd.Timedelta("24h")].groupby("u").ccu.mean() if len(ccu) else pd.Series(dtype=float)
    demand = pd.Series([(t, v) for u, v in last.items() for t in tmap.get(u, ["outros"])], dtype=object)
    dem = pd.DataFrame(demand.tolist(), columns=["theme", "ccu"]).groupby("theme").ccu.sum() if len(demand) else pd.Series(dtype=float)
    sup1k = pd.Series([t for u, v in last.items() if v >= 1000 for t in tmap.get(u, ["outros"])]).value_counts()
    # median players of a 1K+ game: the theme sum is dominated by one giant (Brookhaven, Steal a Brainrot) and says little
    # about room for a newcomer
    med1k = pd.DataFrame([(t, v) for u, v in last.items() if v >= 1000 for t in tmap.get(u, ["outros"])],
                         columns=["theme", "ccu"]).groupby("theme").ccu.median()
    top1 = pd.DataFrame([(t, v) for u, v in last.items() for t in tmap.get(u, ["outros"])], columns=["theme", "ccu"]) \
        .groupby("theme").ccu.agg(lambda x: x.max() / x.sum() if x.sum() else np.nan)
    df = pd.DataFrame({"ccu_charts": dem, "games_1k": sup1k}).fillna(0)
    df["median_ccu_1k"], df["top1_share"] = med1k.reindex(df.index), top1.reindex(df.index)
    if s is not None and len(s):
        r = s[s.real_launch & (s.created >= NOW - pd.Timedelta(days=days))].explode("themes")
        if len(r):
            r["w"] = 1 / r.frac.fillna(r.frac.median() if r.frac.notna().any() else 0.004)
            n_launch = r.u.nunique() if "u" in r else len(r)
            k = r.groupby("themes").size().reindex(df.index).fillna(0)
            # theme share of launches, beta-binomial shrunk so a theme with 0 sampled launches is not "0 supply"
            share, _, _ = eb_beta(k.values, np.full(len(k), n_launch))
            total_per_day = r.drop_duplicates("u").w.sum() / days if "u" in r else r.w.sum() / days
            df["launches_sampled"] = k
            df["launch_share"] = share
            df["launches_per_day_est"] = df.launch_share * total_per_day
            df["ccu_per_launch"] = df.ccu_charts / df.launches_per_day_est.replace(0, np.nan)
            if n_launch >= 100:
                return df.drop(index="outros", errors="ignore").sort_values("ccu_per_launch", ascending=False), \
                    (f"{n_launch} lançamentos reais sorteados em {days} dias; lançamentos/dia = participação do tema "
                     "(encolhida, beta-binomial) × total estimado (÷ fração sorteada); jogadores por lançamento = demanda ÷ oferta. "
                     "A escala absoluta é aproximada (a faixa de IDs não cobre exatamente 1 dia); o índice só usa a comparação entre temas")
            df = df.drop(columns=["launch_share", "ccu_per_launch"])
            return df.drop(index="outros", errors="ignore").sort_values("games_1k"), \
                (f"só {n_launch} lançamentos reais na coorte (precisa de 100+): oferta no índice = jogos com 1K+ jogadores nos charts; "
                 "colunas de lançamento são indicativas")
    return df.drop(index="outros", errors="ignore").sort_values("games_1k"), "sem coorte suficiente: oferta = jogos com 1K+ jogadores nos charts"


def monetization_section(ranks, ccu, tmap):
    if ranks.empty or ccu.empty: return None, "sem dados"
    t0 = ranks.t.max() - pd.Timedelta("48h")
    er = ranks[(ranks["sort"] == "top-earning") & (ranks.t >= t0)].groupby("u")["rank"].median()
    c = ccu[ccu.t >= t0].groupby("u").ccu.median()
    d = pd.DataFrame({"rank": er, "ccu": c}).dropna()
    d = d[d.ccu > 0]
    if len(d) < 20: return None, "poucos jogos no Top Earning com jogadores conhecidos"
    b, a = np.polyfit(np.log(d.ccu), np.log(d["rank"]), 1)
    d["resid"] = (a + b * np.log(d.ccu)) - np.log(d["rank"])  # >0: earns better than its size predicts
    d["themes"] = d.index.map(lambda u: tmap.get(u, ["outros"]))
    e = d.explode("themes")
    rows = []
    for th, g in e.groupby("themes"):
        if len(g) < 2: continue
        rows.append({"theme": th, "games": len(g), "efficiency": g.resid.mean(),
                     "se": (g.resid.std(ddof=1) / math.sqrt(len(g))) if len(g) > 2 else d.resid.std()})
    res = pd.DataFrame(rows)
    res["efficiency_shrunk"], _, tau2m = eb_normal(res.efficiency, res.se, use=res.theme != "outros")
    fs = sorted(glob.glob(os.path.join(DATA, "passes", "*.json")))
    if fs:
        pas = jload(fs[-1], {}).get("games", {})
        pr = []
        for u, lst in pas.items():
            prices = [p.get("price") or p.get("priceInRobux") for p in lst if (p.get("price") or p.get("priceInRobux"))]
            for th in tmap.get(int(u), ["outros"]):
                pr.append((th, len(lst), max(prices) if prices else 0, np.median(prices) if prices else 0))
        pp = pd.DataFrame(pr, columns=["theme", "n_passes", "max_price", "median_price"]).groupby("theme").median()
        res = res.merge(pp, left_on="theme", right_index=True, how="left")
    note = (f"eficiência = log(ranking esperado pelo tamanho) − log(ranking real) no Top Earning (ajuste em {len(d)} jogos, "
            f"inclinação {b:.2f}); >0 fatura acima do tamanho; passes = mediana por jogo do tema"
            + ("; τ²≈0: diferenças entre temas ainda indistinguíveis de ruído" if tau2m == 0 else ""))
    return res.drop(res[res.theme == "outros"].index).sort_values("efficiency_shrunk", ascending=False), note


# ------------------------------------------------------------------ 5. leading signals
def theme_daily_ccu(ccu, tmap):
    if ccu.empty: return pd.DataFrame()
    d = ccu.copy(); d["day"] = d.t.dt.floor("D")
    d = d.groupby(["day", "u"]).ccu.mean().reset_index()
    d["themes"] = d.u.map(lambda u: tmap.get(u, ["outros"]))
    out = d.explode("themes").groupby(["day", "themes"]).ccu.sum().unstack()
    out.index = pd.to_datetime(out.index).tz_localize(None)
    return out


def _median_top(v, key="views", since=None):
    """Median views of the top videos; with `since` (epoch s) only videos posted after it, so an old viral video
    that still tops a hashtag does not count as current interest."""
    top = [x for x in (v.get("top") or []) if since is None or (x.get("ct") or 0) >= since]
    vals = [x.get(key) or 0 for x in top]
    return float(np.median(vals)) if len(vals) >= 2 else None


def external_series():
    """Robust metrics: median views of the top videos (one viral video cannot dominate) instead of sums."""
    series = {}
    for src, folder in (("youtube", "youtube_themes"), ("tiktok", "tiktok")):
        for f in sorted(glob.glob(os.path.join(DATA, folder, "*.json"))):
            d = jload(f, {}); day = pd.Timestamp(os.path.basename(f)[:10])
            since = (day - pd.Timedelta(days=30)).timestamp() if src == "tiktok" else None
            for th, v in d.get("themes", {}).items():
                m = _median_top(v, since=since)
                if m is not None: series.setdefault((src, th), {})[day] = m
    # files from before 2026-12-07 used the "roblox" anchor in every request, which rounded every theme to 0: skip them
    last = [f for f in sorted(glob.glob(os.path.join(DATA, "trends", "*.json"))) if jload(f, {}).get("norm") == "per-query"]
    if last:
        d = jload(last[-1], {})
        for th, v in d.get("series", {}).get("world|today 3-m", {}).items():
            for t, x in zip(v["t"], v["rel"]):
                if x is not None: series.setdefault(("trends", th), {})[pd.Timestamp(t).tz_localize(None).floor("D")] = x
    return {k: pd.Series(v).sort_index() for k, v in series.items()}


def stationary(x):
    try:
        from statsmodels.tsa.stattools import adfuller
        return adfuller(x.dropna(), autolag="AIC")[1] < 0.1
    except Exception: return True


def leading(ccu_daily, ext):
    if ccu_daily.empty or not ext: return None, "sem séries externas ainda"
    rows = []
    for (src, th), x in ext.items():
        if th not in ccu_daily: continue
        df = pd.concat([x.rename("x"), ccu_daily[th].rename("y")], axis=1).dropna()
        if len(df) < 8: continue
        dx, dy = np.log(df.x.clip(lower=1)).diff().dropna(), np.log(df.y.clip(lower=1)).diff().dropna()
        lag, c, p = perm_max_lag_corr(dx, dy, rng=RNG)
        r = {"source": src, "theme": th, "n_days": len(df), "best_lag_days": lag, "corr": c, "p_perm": p, "granger_p": None}
        if len(df) >= 20:
            try:
                from statsmodels.tsa.stattools import grangercausalitytests
                if not stationary(dx): dx = dx.diff().dropna()
                if not stationary(dy): dy = dy.diff().dropna()
                z = pd.concat([dy, dx], axis=1).dropna()
                try: g = grangercausalitytests(z.values, maxlag=min(5, len(z) // 5), verbose=False)
                except TypeError: g = grangercausalitytests(z.values, maxlag=min(5, len(z) // 5))  # statsmodels >= 0.15
                r["granger_p"] = min(v[0]["ssr_ftest"][1] for v in g.values())
            except Exception: pass
        rows.append(r)
    if not rows: return None, "séries externas e do Roblox ainda não se sobrepõem por 8+ dias"
    res = pd.DataFrame(rows)
    res["q_fdr"] = bh_fdr(res.p_perm)
    return res.sort_values("p_perm"), ("variações diárias em log; mediana das views dos vídeos do topo; p_perm = permutação que já desconta "
                                       "a escolha do melhor lag; Granger com teste ADF, só com 20+ dias; q = FDR entre todos os pares")


# ------------------------------------------------------------------ 6. opportunity
def opportunity(gr, succ, sup, mon, ext):
    if gr is None: return None, "precisa da seção de crescimento"
    df = gr.set_index("theme")[["vs_market_shrunk", "games"]].astype(float).copy()
    if succ and "km" in succ and "P14_shrunk" in succ["km"]:
        df["p_success14"] = succ["km"].set_index("theme").P14_shrunk.reindex(df.index)
    if sup is not None:
        # demand per unit of supply: per estimated launch/day when the cohort is big enough, else per 1K+ game in charts
        if "ccu_per_launch" in sup: df["demand_per_supply"] = sup.ccu_per_launch.reindex(df.index).astype(float)
        else: df["demand_per_supply"] = sup.median_ccu_1k.where(sup.games_1k >= 5).reindex(df.index).astype(float)  # median of <5 games = noise
    if mon is not None: df["money"] = mon.set_index("theme").efficiency_shrunk.reindex(df.index)
    for src in ("youtube", "tiktok", "trends"):
        vals = {th: (s.iloc[-1] if src != "trends" else (s.iloc[-7:].mean() / s.mean() if s.mean() > 0 else np.nan))
                for (sr, th), s in ext.items() if sr == src and len(s)}  # Trends series are per-query (0-100): use momentum
        df[src] = pd.Series(vals, dtype=float).reindex(df.index)
    zs = lambda c: zscore(np.log1p(df[c].astype(float)) if c in ("youtube", "tiktok", "demand_per_supply") else df[c]).fillna(0) if c in df else 0
    # a source enters only if it separates 3+ themes (Trends anchored on "roblox" is 0 for most niche themes)
    ext_z = [zs(c) for c in ("youtube", "tiktok", "trends") if c in df and (df[c].fillna(0) > 0).sum() > 2]
    df["index"] = (1.5 * zs("p_success14") + zs("vs_market_shrunk") + (0.5 * sum(ext_z) / len(ext_z) if ext_z else 0)
                   + zs("demand_per_supply") + 0.5 * zs("money"))
    df = df.drop(index="outros", errors="ignore").sort_values("index", ascending=False)
    return df.reset_index(), ("índice = 1,5×P(sucesso 14d) + crescimento encolhido + 0,5×média(YouTube, TikTok, Trends) "
                              "+ demanda por unidade de oferta (log; sem coorte suficiente = jogadores do jogo mediano com 1K+, não a soma, que premia monopólios) + 0,5×monetização (tudo em z; fonte ausente = média). "
                              "Usar a razão demanda/oferta em vez de 'menos oferta' evita premiar tema só por ser pequeno. "
                              "Pesos são hipótese até o backtest validar.")


# ------------------------------------------------------------------ 7. backtest
def backtest(s, horizon=30, window=14):
    fs = sorted(glob.glob(os.path.join(HIST, "index_*.csv")))
    if not fs: return None, "sem histórico de índices ainda (o primeiro é salvo hoje)"
    if s is None or s.empty: return None, f"{len(fs)} índice(s) salvo(s); falta coorte"
    rows = []
    for f in fs:
        t = ts(os.path.basename(f)[6:16])
        if t > NOW - pd.Timedelta(days=horizon + window): continue
        idx = pd.read_csv(f).set_index("theme")["index"]
        r = s[s.real_launch & (s.created >= t) & (s.created < t + pd.Timedelta(days=window))].explode("themes")
        rate = r.groupby("themes").apply(lambda g: pd.Series({"n": len(g), "rate": ((g.e_s == 1) & (g.t_s <= horizon)).mean()}))
        j = rate[rate.n >= 10].join(idx, how="inner")
        if len(j) < 5: continue
        top3 = j.sort_values("index", ascending=False).head(3)
        rows.append({"index_date": str(t.date()), "themes": len(j), "spearman": j["index"].corr(j.rate, method="spearman"),
                     "top3_rate": top3.rate.mean(), "others_rate": j.drop(top3.index).rate.mean()})
    if not rows:
        first = ts(os.path.basename(fs[0])[6:16])
        return None, f"{len(fs)} índice(s) salvo(s); o primeiro poderá ser testado a partir de {(first + pd.Timedelta(days=horizon + window)).date()}"
    return pd.DataFrame(rows), (f"para cada índice antigo: taxa de sucesso em {horizon} dias dos lançamentos reais criados nos {window} dias "
                                "seguintes, por tema; Spearman > 0 e top3 > demais = o índice prevê")


# ------------------------------------------------------------------ 8. change points
def binseg(y, min_size=3):
    y = np.asarray(y, float); n = len(y)
    if n < 2 * min_size: return None
    def cost(a): return ((a - a.mean()) ** 2).sum()
    base = cost(y); best = None
    for k in range(min_size, n - min_size + 1):
        c = cost(y[:k]) + cost(y[k:])
        if best is None or c < best[1]: best = (k, c)
    k, c = best
    if (base - c) / max(base / n, 1e-9) > 2 * math.log(n): return k, y[:k].mean(), y[k:].mean()
    return None


def change_points(ccu, tmap):
    if ccu.empty: return None, "sem dados"
    d = ccu[ccu.ccu >= 50].copy()
    d["y"] = np.log(d.ccu); d["hour"] = d.t.dt.hour
    d["y"] -= d.groupby("u").y.transform("mean")
    d["y"] -= d.hour.map(d.groupby("hour").y.mean())
    d["h"] = d.t.dt.floor("6h")
    cover = d.groupby("u").h.nunique() / d.h.nunique()
    d = d[d.u.map(cover) >= 0.6]
    d["themes"] = d.u.map(lambda u: tmap.get(u, ["outros"]))
    e = d.explode("themes")
    s = e.groupby(["h", "themes"]).y.mean().unstack().sub(d.groupby("h").y.mean(), axis=0)
    n = e.groupby(["h", "themes"]).u.nunique().unstack()
    rows = []
    for th in s:
        y = s[th][n[th] >= 3].dropna()
        r = binseg(y.values)
        if r and th != "outros":
            rows.append({"theme": th, "games": int(n[th].max()), "when": str(y.index[r[0]])[:16], "change_pct": math.expm1(r[2] - r[1]) * 100})
    if not rows: return None, "nenhuma quebra estrutural significativa"
    return pd.DataFrame(rows).sort_values("when", ascending=False), "blocos de 6h, painel fixo, relativo ao mercado (penalidade BIC)"


# ------------------------------------------------------------------ 9. classifier quality
def classifier_rates(meta):
    """Design-weighted precision (PPV) and sensitivity per theme from the labelled sample, with bootstrap SDs."""
    d = misclass.load(meta)
    if d is None: return None, None
    return misclass.rates(d, themes_of, list(THEMES), B=300), d


def classifier_quality(R, d):
    if not os.path.exists(os.path.join(HERE, "labels", "sample.csv")): return None, "amostra não criada (python analysis/label_sample.py)"
    if R is None: return None, "menos de 30 jogos rotulados; rotule a coluna `label` (temas separados por ;)"
    pred, true = misclass._sets(d, themes_of)
    w = d.w.values
    tp = sum(wi * len(p & t) for p, t, wi in zip(pred, true, w)); fp = sum(wi * len(p - t) for p, t, wi in zip(pred, true, w))
    fn = sum(wi * len(t - p) for p, t, wi in zip(pred, true, w))
    exact = np.average([p == t for p, t in zip(pred, true)], weights=w)
    raw = cor = better = 0
    for seed in range(30):  # repeated half/half splits: does the count correction beat the raw counts out of sample?
        _, a, b = misclass.validate(d.sample(frac=1, random_state=seed), themes_of, list(THEMES))
        raw += a / 30; cor += b / 30; better += b < a
    res = R.reset_index()[["theme", "ppv", "ppv_sd", "sens", "sens_sd", "true_w"]].rename(columns={"true_w": "support_w"})
    note = (f"{len(d)} jogos rotulados (pesos do sorteio estratificado, temas recalculados com o themes.py atual); "
            f"precisão {tp / max(tp + fp, 1e-9):.2f}, recall {tp / max(tp + fn, 1e-9):.2f}, {exact:.0%} com todos os temas certos. "
            f"Validação metade/metade (30 sorteios): erro da prevalência por tema {raw * 100:.2f} p.p. bruto vs {cor * 100:.2f} p.p. "
            f"corrigido (correção melhor em {better}/30) — "
            + ("a correção ajuda, mas fica como análise de sensibilidade." if cor < raw else
               "com 200 rótulos a correção ainda erra mais do que corrige; as colunas *_corr nas seções 2 e 4 são só "
               "sensibilidade (o índice usa os valores brutos).") + " ppv baixo = tema inflado por jogos de fora; sens baixa = tema subcontado")
    return res.sort_values("ppv"), note


def add_misclass(df, R, col, se_col=None, base=0.0):
    """Sensitivity columns: estimate and SE after undoing the dilution by misclassified games (misclass.correct_mean)."""
    if df is None or R is None or col not in df: return df
    r = R.reindex(df.theme)
    est, se = misclass.correct_mean(df[col].values, df[se_col].values if se_col else 0.0, r.ppv.values, r.ppv_sd.values, base)
    df = df.copy(); df["ppv"] = r.ppv.values; df[f"{col}_corr"] = est
    if se_col: df[f"{se_col}_corr"] = se
    return df


# ------------------------------------------------------------------ report
def fmt(df, cols=None, n=25):
    if df is None or len(df) == 0: return "_sem dados_\n"
    d = (df[[c for c in cols if c in df]] if cols else df).head(n).copy()
    for c in d.columns:
        if d[c].dtype == object:
            num = pd.to_numeric(d[c], errors="coerce")
            if num.notna().sum() and num.notna().sum() == d[c].notna().sum(): d[c] = num.astype(float)
        if d[c].dtype.kind == "f":
            d[c] = d[c].map(lambda v: "" if v != v else f"{v:.3f}" if abs(v) < 10 else f"{v:,.0f}")
    head = "| " + " | ".join(map(str, d.columns)) + " |\n| " + " | ".join("---" for _ in d.columns) + " |\n"
    return head + "".join("| " + " | ".join(str(x).replace("|", "/") for x in r) + " |\n" for r in d.astype(str).values)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=28)
    ap.add_argument("--success-vpd", type=int, default=2000, help="visits/day that count as success for a new game")
    a = ap.parse_args()
    ccu, ranks, names = load_hourly(a.days)
    tmap, meta, reg = theme_map(names)
    ext = external_series()
    panel = cohort_panel()
    out, md = {}, [f"# Radar: análise estatística {NOW:%Y-%m-%d}\n",
                   f"Gerado sem IA a partir de `data/` ({len(ccu):,} observações horárias, {ccu.u.nunique() if len(ccu) else 0} jogos nos charts, "
                   f"{len(reg):,} jogos na coorte).\n"]
    if len(ccu):
        cal = calendar_notes(ccu.t.min(), ccu.t.max())
        md += ["\n## 0. Calendário\n", ("Período com " + "; ".join(cal) + ". Números absolutos sobem em todos os temas; "
                                         "leia tudo em relação ao mercado.\n") if cal else "Sem feriado ou férias relevante no período.\n"]
        out["calendar"] = cal

    gf = games_frame(meta, reg, ccu, tmap, panel)
    ph = formulas.emergent_phrases(gf, NOW) if len(gf) else None
    cl = formulas.clusters(gf, NOW) if len(gf) else None
    md += ["\n## 1. Fórmulas emergentes\n",
           "_Moldes de título que aparecem bem mais em jogos criados nos últimos 30 dias do que antes (lift), com jogadores. "
           "share_outros alto = a lista de temas ainda não conhece a fórmula._\n\n",
           fmt(ph, ["phrase", "new_games_30d", "older_games", "lift", "ccu_new", "share_outros", "examples"]),
           "\n_Grupos de jogos novos por texto (TF-IDF + KMeans, local e gratuito), ordenados por jogadores por jogo:_\n\n",
           fmt(cl, ["cluster", "games", "top_terms", "ccu_per_game", "share_outros", "examples"])]
    out["formulas"] = {"phrases": ph.to_dict("records") if ph is not None else None, "clusters": cl.to_dict("records") if cl is not None else None}

    R, lab = classifier_rates(meta)
    gr, note = growth(ccu, tmap)
    gr = add_misclass(gr, R, "vs_market", "se")
    md += ["\n## 2. Crescimento por tema (jogos dos charts)\n", f"_{note}_\n\n",
           fmt(gr, ["theme", "games", "vs_market_pct_day_shrunk", "vs_market", "se", "q_fdr", "ppv", "vs_market_corr", "se_corr", "ccu"])]
    out["growth"] = gr.to_dict("records") if gr is not None else note

    sg = cohort_games(reg, panel, tmap, a.success_vpd)
    sv, note = success_section(sg, a.success_vpd)
    md += ["\n## 3. Sucesso de jogos novos (coorte aleatória)\n", f"_{note}_\n\n"]
    if sv and "km" in sv:
        md += [f"Eventos de sucesso: {sv['events']}\n\n", fmt(sv["km"], ["theme", "launches", "P14_shrunk", "k14", "n14", "P_s@7d", "P_s@14d", "P_s@30d", "P_big@30d"])]
        if "cox" in sv: md += ["\nCox (chegar ao sucesso), com confundidores:\n\n", fmt(sv["cox"])]
        elif "cox_err" in sv: md += [f"\n_Cox não ajustado: {sv['cox_err']}_\n"]
        out["success"] = {"km": sv["km"].to_dict("records"), "events": sv["events"]}

    sup, note = supply_section(sg, ccu, tmap)
    if sup is not None and R is not None:
        r = R.reindex(sup.index)
        sup["games_1k_corr"] = misclass.correct_count(sup.games_1k, r.ppv, r.sens).round(1)
    md += ["\n## 4. Oferta e monetização\n", f"_{note}_\n\n", fmt(sup.reset_index().rename(columns={"index": "theme"}) if sup is not None else None)]
    mon, note = monetization_section(ranks, ccu, tmap)
    mon = add_misclass(mon, R, "efficiency", "se")
    md += [f"\n_{note}_\n\n", fmt(mon)]
    out["supply"] = sup.reset_index().to_dict("records") if sup is not None else None
    out["monetization"] = mon.to_dict("records") if mon is not None else note

    ld, note = leading(theme_daily_ccu(ccu, tmap), ext)
    md += ["\n## 5. Sinais antecedentes\n", f"_{note}_\n\n", fmt(ld)]
    out["leading"] = ld.to_dict("records") if ld is not None else note

    op, note = opportunity(gr, sv, sup, mon, ext)
    md += ["\n## 6. Índice de oportunidade\n", f"_{note}_\n\n", fmt(op)]
    out["opportunity"] = op.to_dict("records") if op is not None else note

    bt, note = backtest(sg)
    md += ["\n## 7. Backtest do índice\n", f"_{note}_\n\n", fmt(bt) if bt is not None else ""]
    out["backtest"] = bt.to_dict("records") if bt is not None else note

    cp, note = change_points(ccu, tmap)
    md += ["\n## 8. Quebras estruturais\n", f"_{note}_\n\n", fmt(cp)]
    out["change_points"] = cp.to_dict("records") if cp is not None else note

    cq, note = classifier_quality(R, lab)
    md += ["\n## 9. Qualidade da classificação de temas\n", f"_{note}_\n\n", fmt(cq) if cq is not None else ""]

    stamp = f"{NOW:%Y-%m-%d}"
    od = os.path.join(HERE, "out"); os.makedirs(od, exist_ok=True)
    open(os.path.join(od, f"{stamp}.md"), "w", encoding="utf-8").write("".join(md))
    json.dump(out, open(os.path.join(od, f"{stamp}.json"), "w", encoding="utf-8"), ensure_ascii=False, default=str, indent=1)
    if op is not None:
        os.makedirs(HIST, exist_ok=True)
        op.to_csv(os.path.join(HIST, f"index_{stamp}.csv"), index=False)
    print(f"analysis ok -> analysis/out/{stamp}.md")


if __name__ == "__main__":
    main()

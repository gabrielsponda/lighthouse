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
from stats_utils import bh_fdr, eb_beta, eb_normal, km_truncated, perm_max_lag_corr, rates_differ, zscore  # noqa: E402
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
    last_day = panel.day.max()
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
        row = {"u": u, "src": r.get("src"), "real_launch": bool(real), "created": created[u], "first": r.get("first"), "frac": r.get("frac"),
               "entry": entry, "group": r.get("ctype") == "Group",
               "group_members": math.log1p(groups.get(r.get("cid"), 0) or 0) if r.get("ctype") == "Group" else 0.0,
               "creator_prior": int(any(c == c and c < created[u] for c in creator_games.get(r.get("cid"), []))),
               "updates_w1": g[g.age <= 7].updated.nunique(), "follow": g.age.max(),
               "launch_window_closed": created[u] <= last_day - pd.Timedelta(days=3.5)}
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
    # Only launches whose 3.5-day window is over: a younger game is a "real launch" only if it already got its 20 visits,
    # so the newest days contained just the fast growers and inflated the success rate (8.6% vs. 7.0% on 2026-12-21).
    real = s[s.real_launch & ~s.prevalent_s & s.launch_window_closed]
    note = (f"{len(s)} jogos na coorte; {len(real)} lançamentos reais (amostra aleatória, nome e descrição próprios, "
            f"20+ visitas nos 3 primeiros dias, criados há 3,5+ dias); sucesso = {success_vpd:,} visitas/dia (grande = {success_vpd * 10:,}); "
            "Kaplan-Meier com entrada atrasada (vazio = menos de 5 jogos em observação quando houve um sucesso); "
            "P14 = beta-binomial empírica só com lançamentos acompanhados 14 dias (n14): tema com poucos maduros fica perto da média geral")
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
        # Only launches followed for the full 14 days. The old denominator also took early successes of games not yet
        # 14 days old, so a theme with 2 fresh hits and nothing mature got P = 1.0.
        mature = g.follow >= h
        r["k14"], r["n14"] = int((mature & g.e_s.astype(bool) & (g.t_s <= h)).sum()), int(mature.sum())
        rows.append(r)
    km = pd.DataFrame(rows)
    p_diff = np.nan
    if len(km):
        mask = km.theme != "TODOS"
        shr, a, b = eb_beta(km.loc[mask, "k14"], km.loc[mask, "n14"])
        # A theme with few mature launches is pulled to the overall rate. It used the raw Kaplan-Meier before, which is
        # noise with <10 games and is not on the same (shrunk) scale as the other themes.
        prior = a / (a + b) if a == a else np.nan
        km.loc[mask, "P14_shrunk"] = np.where(np.isnan(shr), prior, shr)
        th_ = mask & (km.theme != "outros")
        p_diff = rates_differ(km.loc[th_, "k14"], km.loc[th_, "n14"])
        km = km.sort_values("P14_shrunk", ascending=False, na_position="last")
    out = {"km": km, "n": len(real), "events": int(real.e_s.sum()), "p_themes_differ": p_diff}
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
            # Two daily runs on the same date (GitHub schedule + external cron) sample the same ~24 h of IDs twice: a game's
            # chance of being drawn is that of either run, not of its own run alone, or launches/day come out doubled.
            runs = s[s.src == "sample"].dropna(subset=["frac"]).groupby("first").frac.unique()
            r["frac"] = r["first"].map(runs.map(lambda f: 1 - np.prod(1 - np.asarray(f, float))))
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
    # One fit per day over the last 14 days, then each game's mean residual. A single 48 h window swung themes with
    # few games (kaiju +0.48 -> +0.03 between two runs); the last 48 h stay as a separate column (trend).
    t0 = ranks.t.max() - pd.Timedelta(days=14)
    er = ranks[(ranks["sort"] == "top-earning") & (ranks.t >= t0)]
    er = er.assign(day=er.t.dt.floor("D")).groupby(["day", "u"])["rank"].median()
    cc = ccu[ccu.t >= t0]
    cc = cc.assign(day=cc.t.dt.floor("D")).groupby(["day", "u"]).ccu.median()
    dd = pd.DataFrame({"rank": er, "ccu": cc}).dropna()
    dd = dd[dd.ccu > 0].reset_index()
    parts, slopes = [], []
    for day, g in dd.groupby("day"):
        if len(g) < 20: continue
        b, a = np.polyfit(np.log(g.ccu), np.log(g["rank"]), 1)
        parts.append(g.assign(resid=(a + b * np.log(g.ccu)) - np.log(g["rank"])))  # >0: earns better than its size predicts
        slopes.append(b)
    if not parts: return None, "poucos jogos no Top Earning com jogadores conhecidos"
    dd = pd.concat(parts)
    recent = dd[dd.day >= dd.day.max() - pd.Timedelta(days=1)].groupby("u").resid.mean()
    d = dd.groupby("u").agg(resid=("resid", "mean"), days=("day", "nunique"))
    d["resid_48h"] = recent.reindex(d.index)
    c0 = d.resid.mean()  # 0 = the typical Top Earning game (games seen on more days weigh more in the daily fits)
    d["resid"], d["resid_48h"] = d.resid - c0, d.resid_48h - c0
    b, n_days = float(np.mean(slopes)), dd.day.nunique()
    d["themes"] = d.index.map(lambda u: tmap.get(u, ["outros"]))
    e = d.explode("themes")
    rows = []
    for th, g in e.groupby("themes"):
        if len(g) < 2: continue
        rows.append({"theme": th, "games": len(g), "efficiency": g.resid.mean(), "efficiency_48h": g.resid_48h.mean(),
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
    note = (f"eficiência = log(ranking esperado pelo tamanho) − log(ranking real) no Top Earning, ajuste diário em {n_days} dias "
            f"({len(d)} jogos, inclinação média {b:.2f}), média por jogo; efficiency_48h = só os 2 últimos dias (tendência); "
            ">0 fatura acima do tamanho; passes = mediana por jogo do tema"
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
            # A query that is 0 on most days is below Google's reporting threshold: "last 7 days / mean" then jumps to ~8
            # (90% zeros) against 1-2 for a normal theme, and that alone lifted a theme in the index.
            if np.mean([(x or 0) > 0 for x in v["rel"]] or [0]) < 0.7: continue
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
        if len(df) >= 14:  # remove the weekly cycle first: both series share it, and it showed up as a "7-day lead"
            dx = dx - dx.groupby(dx.index.dayofweek).transform("mean")
            dy = dy - dy.groupby(dy.index.dayofweek).transform("mean")
        lags = range(0, max(2, min(8, len(dx) // 3)))  # a lag needs 2/3 of the series left to correlate
        lag, c, p = perm_max_lag_corr(dx, dy, lags=lags, rng=RNG, block=7 if len(dx) >= 21 else 1)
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
    return res.sort_values("p_perm"), ("variações diárias em log, sem o ciclo semanal (14+ dias); mediana das views dos vídeos do topo; "
                                       "lag máximo = 1/3 da série; p_perm = permutação (em blocos de 7 dias com 21+ dias) que já desconta "
                                       "a escolha do melhor lag; Granger com teste ADF, só com 20+ dias; q = FDR entre todos os pares")


def trends_hourly(ccu, tmap):
    """Hourly Google Trends (last 7 days) vs. the theme's summed CCU: VAR on hour-of-day-adjusted log differences,
    Granger F-test in both directions, BH-FDR. Many more points than the daily series, so it can say something early."""
    fs = sorted(glob.glob(os.path.join(DATA, "trends", "*.json")))
    tr = jload(fs[-1], {}) if fs else {}
    if tr.get("norm") != "per-query" or ccu.empty: return None, "sem Trends horário"
    try:
        from statsmodels.tsa.api import VAR
    except ImportError:
        return None, "statsmodels ausente"
    rows = []
    for geo, ser in (tr.get("series") or {}).items():
        if "7-d" not in geo: continue
        for th, sv in ser.items():
            x = pd.Series(sv.get("raw") or [], index=pd.to_datetime(sv.get("t") or [], utc=True), dtype=float)
            if len(x) < 100 or (x > 0).mean() < 0.8: continue
            w = ccu[(ccu.t >= x.index.min()) & (ccu.t <= x.index.max())]
            w = w[w.u.map(lambda u: th in tmap.get(u, []))]
            pv = w.pivot_table(index="t", columns="u", values="ccu")
            pv = pv.loc[:, pv.notna().mean() > 0.9].interpolate(limit=3)
            if pv.shape[1] < 3: continue
            d = pd.concat([np.log1p(x).rename("x"), np.log(pv.sum(axis=1)).rename("y")], axis=1).dropna()
            if len(d) < 100: continue
            for col in ("x", "y"): d[col] = d[col] - d[col].groupby(d.index.hour).transform("mean")
            d = d.diff().dropna()
            try:
                m = VAR(d[["y", "x"]]).fit(maxlags=12, ic="aic")
                if m.k_ar == 0: m = VAR(d[["y", "x"]]).fit(1)
                rows.append({"geo": geo.split("|")[0], "theme": th, "hours": len(d), "games": pv.shape[1], "lag_h": m.k_ar,
                             "p_trends_to_roblox": m.test_causality("y", ["x"], kind="f").pvalue,
                             "p_roblox_to_trends": m.test_causality("x", ["y"], kind="f").pvalue})
            except Exception: continue
    if not rows: return None, "séries horárias curtas demais"
    r = pd.DataFrame(rows)
    r["q_trends_to_roblox"], r["q_roblox_to_trends"] = bh_fdr(r.p_trends_to_roblox), bh_fdr(r.p_roblox_to_trends)
    return r.sort_values("p_trends_to_roblox"), ("Trends horário (7 dias) x jogadores do tema: VAR em diferenças de log sem o efeito da hora, "
                                                 "lag por AIC até 12 h; Granger nas duas direções; q = FDR")


def halves_persistence(ccu, tmap):
    """Does growth persist? Split the period in two, rank themes (and games) by growth in each half, Spearman.
    Returns (theme rho, game rho, per-game table with both halves) for the index weight and the persistent-games list."""
    if ccu.empty or (ccu.t.max() - ccu.t.min()).days < 10: return None, None, None
    from scipy.stats import norm, spearmanr
    tmid = ccu.t.min() + (ccu.t.max() - ccu.t.min()) / 2
    f = ccu[ccu.ccu >= 50].copy()  # day-of-week profile from the whole period (a half has only one of each weekday)
    f["y"] = np.log(f.ccu)
    f["y_dm"] = f.y - f.groupby("u").y.transform("mean")
    f["y_adj"] = f.y - f.t.dt.hour.map(f.groupby(f.t.dt.hour).y_dm.mean())
    dow = (f.y_adj - f.groupby("u").y_adj.transform("mean")).groupby(f.t.dt.dayofweek).mean()
    def half(df):
        df = df[df.ccu >= 50].copy()
        df["y"] = np.log(df.ccu)
        df["y_dm"] = df.y - df.groupby("u").y.transform("mean")
        df["y_adj"] = df.y - df.t.dt.hour.map(df.groupby(df.t.dt.hour).y_dm.mean()) - df.t.dt.dayofweek.map(dow)
        df["days"] = (df.t - df.t.min()).dt.total_seconds() / 86400
        out = {}
        for u, g in df.groupby("u"):
            if len(g) < 48 or g.days.max() - g.days.min() < 3: continue
            x, y = g.days.values, g.y_adj.values
            b, a = np.polyfit(x, y, 1)
            r = y - (a + b * x)
            rho = min(max(np.corrcoef(r[:-1], r[1:])[0, 1], 0), 0.95) if len(r) > 3 else 0.0
            se = math.sqrt((r ** 2).sum() / (len(r) - 2) / ((x - x.mean()) ** 2).sum()) * math.sqrt((1 + rho) / (1 - rho))  # AR(1)
            out[u] = (b, se, g.ccu.iloc[-48:].mean())
        d = pd.DataFrame(out, index=["b", "se", "ccu"]).T
        lo, hi = d.b.quantile([0.05, 0.95])
        d["ex"] = d.b - d.b.clip(lo, hi).mean()  # vs. market (mean of winsorized slopes)
        return d
    h1, h2 = half(ccu[ccu.t < tmid]), half(ccu[ccu.t >= tmid])
    j = h1.join(h2, lsuffix="1", rsuffix="2", how="inner")
    if len(j) < 30: return None, None, None
    rho_g = spearmanr(j.ex1, j.ex2)[0]
    e = j.assign(themes=j.index.map(lambda u: tmap.get(u, ["outros"]))).explode("themes")
    m = e.groupby("themes").agg(m1=("ex1", "mean"), m2=("ex2", "mean"), n=("ex1", "size"))
    m = m[(m.n >= 5) & (m.index != "outros")]
    rho_t = tuple(spearmanr(m.m1, m.m2)) if len(m) >= 6 else None  # (rho, p)
    j["p"] = np.maximum(norm.sf(j.ex1 / j.se1), norm.sf(j.ex2 / j.se2))  # above market in BOTH halves
    j["q"] = bh_fdr(j.p)
    return rho_t, rho_g, j


def persistent_games(j, tmap, meta, names, q_max=0.25, min_ccu=300):
    """Games above the market in both halves (growth persists per game, not per theme)."""
    if j is None: return None, "precisa de 10+ dias"
    d = j[(j.q < q_max) & (j.ccu2 >= min_ccu)].copy()
    cand = j[(j.ex1 > 0) & (j.ex2 > 0) & (j.ccu2 >= 3000)].copy()
    d["status"], cand["status"] = "confirmado", "candidato"
    d = pd.concat([d, cand.drop(index=d.index, errors="ignore").sort_values("ex2", ascending=False).head(15)])
    if d.empty: return None, "nenhum jogo"
    m = lambda u: meta.get(str(u)) or {}
    d["name"] = [(m(u).get("n") or names.get(u) or "")[:45] for u in d.index]
    d["created"] = [(m(u).get("created") or "")[:10] for u in d.index]
    d["theme"] = [",".join(tmap.get(u, ["outros"])) for u in d.index]
    d["half1_pct_day"], d["half2_pct_day"] = np.expm1(d.ex1) * 100, np.expm1(d.ex2) * 100
    d = d.reset_index().rename(columns={"index": "u", "ccu2": "ccu"})
    return d[["status", "name", "theme", "created", "ccu", "half1_pct_day", "half2_pct_day", "q", "u"]], (
        f"crescimento vs. mercado em cada metade do período (efeito da hora removido; erro-padrão corrigido por autocorrelação AR(1)); "
        f"confirmado = acima do mercado nas duas metades com q < {q_max} (FDR) e {min_ccu}+ jogadores; "
        "candidato = acima nas duas, 3.000+ jogadores, sem significância (parte é ruído)")


# ------------------------------------------------------------------ 6. opportunity
def opportunity(gr, succ, sup, mon, ext, rho_t=None, min_games=10):
    if gr is None: return None, "precisa da seção de crescimento"
    df = gr.set_index("theme")[["vs_market_shrunk", "games"]].astype(float).copy()
    df = df[df.games >= min_games]  # 5 games put "anomaly" in 1st place on 2026-12-14
    # theme growth without persistence is noise: it enters only when theme ranks agree between halves (rho >= 0.3, p < 0.05)
    w_growth = 1.0 if (rho_t is not None and rho_t[0] >= 0.3 and rho_t[1] < 0.05) else 0.0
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
    # A z-score stretches any difference to full size, even 4.4% vs. 4.9% after shrinkage: success enters only when the
    # themes' rates differ beyond binomial noise (same p < 0.05 rule as growth)
    p_diff = (succ or {}).get("p_themes_differ", np.nan)
    w_success = 1.5 if p_diff < 0.05 else 0.0
    zs = lambda c: zscore(np.log1p(df[c].astype(float)) if c in ("youtube", "tiktok", "demand_per_supply") else df[c]).fillna(0) if c in df else 0
    # a source enters only if it separates 3+ themes (Trends anchored on "roblox" is 0 for most niche themes)
    ext_z = [zs(c) for c in ("youtube", "tiktok", "trends") if c in df and (df[c].fillna(0) > 0).sum() > 2]
    df["index"] = (w_success * zs("p_success14") + w_growth * zs("vs_market_shrunk") + (0.5 * sum(ext_z) / len(ext_z) if ext_z else 0)
                   + zs("demand_per_supply") + 0.5 * zs("money"))
    df = df.drop(index="outros", errors="ignore").sort_values("index", ascending=False)
    rt = "n/d" if rho_t is None else f"{rho_t[0]:.2f}, p = {rho_t[1]:.2f}"
    return df.reset_index(), (f"temas com {min_games}+ jogos; peso do crescimento = {w_growth:g} (ρ entre metades = {rt}; entra só com ρ ≥ 0,3 e p < 0,05); "
                              f"peso do sucesso = {w_success:g} (p da diferença entre temas = {p_diff:.2f}; entra só com p < 0,05). "
                              "índice = peso×P(sucesso 14d) + peso×crescimento encolhido + 0,5×média(YouTube, TikTok, Trends) "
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

    th_, note = trends_hourly(ccu, tmap)
    md += ["\n_Trends horário:_ " + f"_{note}_\n\n", fmt(th_)]
    out["trends_hourly"] = th_.to_dict("records") if th_ is not None else note

    rho_t, rho_g, halves = halves_persistence(ccu, tmap)
    pg, note = persistent_games(halves, tmap, meta, names)
    pers = ("ρ entre metades: temas " + ("n/d" if rho_t is None else f"{rho_t[0]:.2f} (p = {rho_t[1]:.2f})") + ", jogos "
            + ("n/d" if rho_g is None else f"{rho_g:.2f}") + ". ")
    md += ["\n## 5b. Jogos com crescimento persistente\n", f"_{pers}{note}_\n\n", fmt(pg, n=40)]
    out["persistence"] = {"rho_themes": rho_t[0] if rho_t else None, "p_themes": rho_t[1] if rho_t else None, "rho_games": rho_g, "games": pg.to_dict("records") if pg is not None else note}

    op, note = opportunity(gr, sv, sup, mon, ext, rho_t)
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

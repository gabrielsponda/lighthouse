"""Corrects theme statistics for classifier error, using the hand/AI-labelled sample (analysis/labels/sample.csv).

The sample is stratified by the predicted primary theme at draw time, so every row carries a design weight
`w` = (games in its stratum in the pool) / (sampled games in that stratum). With those weights:

  PPV_t  = P(truly t | predicted t)   -> share of a theme's games that really belong to it
  sens_t = P(predicted t | truly t)   -> share of the theme's real games the classifier finds

Corrections (all estimates come with bootstrap draws so the uncertainty of the 200 labels reaches the CIs):
  count : true games ~= predicted games x PPV / sens
  mean  : mean_obs = PPV x mean_true + (1 - PPV) x mean_wrong  ->  mean_true = (mean_obs - (1 - PPV) x base) / PPV
          where base is the average of the games wrongly put in the theme (~ the market for relative measures)
Small themes are shrunk toward the overall (micro) PPV/sensitivity with a prior worth `prior` labelled games.
"""
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "labels", "sample.csv")


def load(meta=None):
    if not os.path.exists(SAMPLE): return None
    d = pd.read_csv(SAMPLE, dtype=str).fillna("")
    d = d[d.label.str.strip() != ""].copy()
    if len(d) < 30: return None
    d["w"] = pd.to_numeric(d.get("w", pd.Series(1.0, index=d.index)), errors="coerce").fillna(1.0)
    d["w"] = d.w / d.w.mean()
    if "genre2" not in d: d["genre2"] = d.u.map(lambda u: ((meta or {}).get(u) or {}).get("genre2") or "")
    return d


def _sets(d, classify):
    pred = [set(classify(r.name, r.desc, r.genre, r.genre2)) for r in d.itertuples()]
    true = [{t.strip() for t in r.label.split(";") if t.strip()} for r in d.itertuples()]
    return pred, true


def _rates_once(pred, true, w, themes, prior):
    tp = {t: 0.0 for t in themes}; pp = dict(tp); tt = dict(tp)
    for p, t, wi in zip(pred, true, w):
        for th in p:
            if th in pp: pp[th] += wi
        for th in t:
            if th in tt: tt[th] += wi
        for th in p & t:
            if th in tp: tp[th] += wi
    TP, PP, TT = sum(tp.values()), sum(pp.values()), sum(tt.values())
    m_ppv, m_sens = TP / max(PP, 1e-9), TP / max(TT, 1e-9)
    ppv = {t: (tp[t] + prior * m_ppv) / (pp[t] + prior) for t in themes}
    sens = {t: (tp[t] + prior * m_sens) / (tt[t] + prior) for t in themes}
    return ppv, sens, pp, tt


def rates(d, classify, themes, B=500, prior=3.0, seed=0):
    """Per-theme PPV and sensitivity with bootstrap SDs. classify(name, desc, genre, genre2) -> list of themes."""
    pred, true = _sets(d, classify)
    w = d.w.values
    ppv, sens, pp, tt = _rates_once(pred, true, w, themes, prior)
    rng = np.random.default_rng(seed)
    bp, bs = {t: [] for t in themes}, {t: [] for t in themes}
    n = len(d)
    for _ in range(B):
        ix = rng.integers(0, n, n)
        p_, s_, _, _ = _rates_once([pred[i] for i in ix], [true[i] for i in ix], w[ix], themes, prior)
        for t in themes: bp[t].append(p_[t]); bs[t].append(s_[t])
    return pd.DataFrame({"theme": themes, "ppv": [ppv[t] for t in themes], "ppv_sd": [np.std(bp[t]) if B else np.nan for t in themes],
                         "sens": [sens[t] for t in themes], "sens_sd": [np.std(bs[t]) if B else np.nan for t in themes],
                         "pred_w": [pp[t] for t in themes], "true_w": [tt[t] for t in themes]}).set_index("theme")


def correct_mean(theta, se, ppv, ppv_sd, base=0.0):
    """Undo the dilution of a theme mean by wrongly classified games (delta-method SE)."""
    ppv = np.clip(ppv, 0.3, 1.0)
    est = (theta - (1 - ppv) * base) / ppv
    d_ppv = (base - theta) / ppv ** 2  # d est / d ppv
    se_c = np.sqrt((se / ppv) ** 2 + (d_ppv * ppv_sd) ** 2)
    return est, se_c


def correct_count(n, ppv, sens):
    return n * np.clip(ppv, 0.3, 1.0) / np.clip(sens, 0.3, 1.0)


def validate(d, classify, themes, seed=0):
    """Fit rates on the even rows, predict theme prevalence on the odd rows (weighted), compare with the labels."""
    tune, test = d.iloc[::2], d.iloc[1::2]
    r = rates(tune, classify, themes, B=0, seed=seed)
    pred, true = _sets(test, classify)
    w = test.w.values; W = w.sum()
    rows = []
    for t in themes:
        p_obs = sum(wi for p, wi in zip(pred, w) if t in p) / W
        p_true = sum(wi for s, wi in zip(true, w) if t in s) / W
        rows.append({"theme": t, "true": p_true, "raw": p_obs, "corrected": correct_count(p_obs, r.ppv[t], r.sens[t])})
    v = pd.DataFrame(rows)
    return v, float((v.raw - v.true).abs().mean()), float((v.corrected - v.true).abs().mean())

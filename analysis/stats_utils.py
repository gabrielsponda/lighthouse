"""Small statistical helpers used by analyze.py (numpy/pandas only)."""
import numpy as np
import pandas as pd


def bh_fdr(p):
    """Benjamini-Hochberg q-values (NaN-safe)."""
    p = pd.Series(p, dtype=float)
    ok = p.dropna()
    if ok.empty: return p
    n = len(ok)
    order = ok.sort_values()
    q = (order * n / np.arange(1, n + 1))[::-1].cummin()[::-1].clip(upper=1)
    return q.reindex(p.index)


def eb_normal(theta, se, use=None):
    """Empirical-Bayes normal-normal shrinkage: pulls noisy estimates (big SE) toward the precision-weighted mean.
    tau2 (between-group variance) by DerSimonian-Laird: the unweighted moment estimator is dragged to 0 when a few
    groups have huge SEs. `use` (bool mask) picks the groups that define the prior (e.g. without the "outros" bucket);
    every group is still shrunk toward it. Returns (shrunk, prior_mean, tau2)."""
    theta, se = np.asarray(theta, float), np.asarray(se, float)
    ok = np.isfinite(theta) & np.isfinite(se) & (se > 0)
    fit = ok & (np.asarray(use, bool) if use is not None else True)
    if fit.sum() < 3: return theta, np.nan, np.nan
    w = 1 / se[fit] ** 2
    mu_fe = (w * theta[fit]).sum() / w.sum()
    q = (w * (theta[fit] - mu_fe) ** 2).sum()
    tau2 = max(0.0, (q - (fit.sum() - 1)) / (w.sum() - (w ** 2).sum() / w.sum()))
    wr = 1 / (se[fit] ** 2 + tau2)
    mu = (wr * theta[fit]).sum() / wr.sum()
    b = np.where(ok, tau2 / (tau2 + se ** 2), np.nan)
    return np.where(ok, mu + b * (theta - mu), theta), mu, tau2


def eb_beta(k, n):
    """Empirical-Bayes beta-binomial shrinkage of rates k/n (method of moments). Returns (shrunk rates, a, b)."""
    k, n = np.asarray(k, float), np.asarray(n, float)
    ok = n > 0
    if ok.sum() < 3 or k[ok].sum() == 0: return np.where(ok, k / np.maximum(n, 1), np.nan), np.nan, np.nan
    p = k[ok] / n[ok]
    m = (k[ok].sum() / n[ok].sum())
    v = np.var(p, ddof=1)
    nbar = n[ok].mean()
    # var(p) ~ m(1-m)/nbar + m(1-m)*rho ; prior strength a+b = 1/rho - 1
    rho = max((v - m * (1 - m) / nbar) / max(m * (1 - m), 1e-12), 1e-4)
    s = 1 / rho - 1
    a, b = m * s, (1 - m) * s
    return np.where(ok, (k + a) / (n + a + b), np.nan), a, b


def rates_differ(k, n, n_sim=5000, seed=0):
    """p-value for "all groups share one success rate": Pearson chi-square with a simulated binomial null, because the
    counts (0-3 successes per theme) are far too small for the asymptotic test. NaN with <3 groups or no successes."""
    k, n = np.asarray(k, float), np.asarray(n, float)
    k, n = k[n > 0], n[n > 0]
    if len(n) < 3 or k.sum() == 0 or k.sum() == n.sum(): return np.nan
    def chi2(x):
        p = (x.sum(-1) / n.sum())[..., None]
        return ((x - n * p) ** 2 / (n * np.maximum(p * (1 - p), 1e-12))).sum(-1)
    sim = np.random.default_rng(seed).binomial(n.astype(int), k.sum() / n.sum(), size=(n_sim, len(n)))
    return float((1 + (chi2(sim) >= chi2(k) - 1e-9).sum()) / (n_sim + 1))


def km_truncated(entry, exit_, event, at=(7, 14, 30), min_risk=5):
    """Kaplan-Meier with delayed entry (left truncation): a game is at risk at time t only if entry < t <= exit.
    Returns {x: P(event by x)}, or NaN from the first event that happens with fewer than `min_risk` games at risk:
    with delayed entry the early risk set can be 1-2 games, and a single success then drives the curve to P = 1
    for good (party-social, 2026-12-21)."""
    entry, exit_, event = (np.asarray(a, float) for a in (entry, exit_, event))
    times = np.unique(exit_[event > 0])
    s, curve = 1.0, []
    for t in times:
        at_risk = ((entry < t) & (exit_ >= t)).sum()
        d = ((exit_ == t) & (event > 0)).sum()
        if at_risk < min_risk: s = np.nan
        elif at_risk > 0: s *= 1 - d / at_risk
        curve.append((t, s))
    out = {}
    for x in at:
        sx = 1.0
        for t, v in curve:
            if t <= x: sx = v
        out[x] = 1 - sx
    return out


def perm_max_lag_corr(dx, dy, lags=range(0, 8), n_perm=500, rng=None, block=1):
    """Best |corr| over lags between dx(t-lag) and dy(t), with a permutation p-value that accounts for picking the
    best lag (dx is shuffled, which breaks any lead/lag relation). block > 1 shuffles whole blocks of that length,
    which keeps short-range autocorrelation (e.g. a weekly cycle) in the null instead of mistaking it for a lead."""
    rng = rng or np.random.default_rng(0)
    dx, dy = pd.Series(dx).reset_index(drop=True), pd.Series(dy).reset_index(drop=True)
    if block > 1:
        lag, c, _ = perm_max_lag_corr(dx, dy, lags, 0, rng)
        if c != c: return lag, c, np.nan
        cuts = [dx.values[i:i + block] for i in range(0, len(dx), block)]
        hits = 0
        for _ in range(n_perm):
            order = rng.permutation(len(cuts))
            xs = pd.Series(np.concatenate([cuts[i] for i in order]))
            cs = [xs.shift(l).corr(dy) for l in lags]
            cs = [abs(v) for v in cs if v == v]
            if cs and max(cs) >= abs(c): hits += 1
        return lag, c, (hits + 1) / (n_perm + 1)
    def best(x):
        cs = [(lag, x.shift(lag).corr(dy)) for lag in lags]
        cs = [c for c in cs if c[1] == c[1]]
        return max(cs, key=lambda c: abs(c[1])) if cs else (None, np.nan)
    lag, c = best(dx)
    if c != c: return lag, c, np.nan
    vals = dx.values.copy()
    hits = 0
    for _ in range(n_perm):
        rng.shuffle(vals)
        if abs(best(pd.Series(vals))[1]) >= abs(c): hits += 1
    return lag, c, (hits + 1) / (n_perm + 1)


def zscore(s):
    s = pd.Series(s, dtype=float)
    return (s - s.mean()) / s.std() if s.notna().sum() > 2 and s.std() > 0 else s * 0

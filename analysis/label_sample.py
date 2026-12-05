#!/usr/bin/env python3
"""Draws the stratified sample used to measure the theme classifier (precision/recall in section 9 of the report).

Writes analysis/labels/sample.csv with columns u, src, name, desc, genre, predicted, label. `label` starts empty:
fill it with the true themes separated by ";" (use the names in themes.py, or "outros"), by hand or with an AI run
that Gabriel asks for. Nothing here calls an AI.

Sampling: half from games that reach the charts (data/games_meta.json), half from real launches of the random cohort
(own name and description), stratified by the predicted primary theme so small themes get enough examples
(~equal quota per theme, the rest random). An existing file keeps its labels: rows already labelled are never
replaced unless --force.
"""
import argparse, csv, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from themes import THEMES, themes_of  # noqa: E402

DATA = os.environ.get("RADAR_DATA") or os.path.join(os.path.dirname(HERE), "data")
OUT = os.path.join(HERE, "labels", "sample.csv")
DEFAULT_NAME = re.compile(r"'s place\b|^untitled|^place\s*\d*$|^baseplate|^new game\b|^my game\b", re.I)
COLS = ["u", "src", "name", "desc", "genre", "predicted", "label"]


def jload(p):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return {}


def pool():
    meta = jload(os.path.join(DATA, "games_meta.json"))
    reg = jload(os.path.join(DATA, "cohort", "registry.json"))
    charts, cohort = [], []
    for u, m in meta.items():
        if m.get("n"): charts.append((u, "charts", m))
    for u, m in reg.items():
        n, d = m.get("n") or "", (m.get("desc") or "").strip()
        if m.get("src") == "sample" and n and not DEFAULT_NAME.search(n) and len(d) >= 10 and u not in meta:
            cohort.append((u, "cohort", m))
    return charts, cohort


def stratified(items, k, rng):
    by = {}
    for it in items:
        u, src, m = it
        by.setdefault(themes_of(m.get("n"), m.get("desc", ""), m.get("genre", ""))[0], []).append(it)
    for v in by.values(): rng.shuffle(v)
    quota = max(1, k // (len(THEMES) + 1))
    out = [it for v in by.values() for it in v[:quota]]
    rest = [it for v in by.values() for it in v[quota:]]
    rng.shuffle(rest)
    out += rest[:max(0, k - len(out))]
    rng.shuffle(out)
    return out[:k]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--force", action="store_true", help="redraw even if labels exist")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    old = {}
    if os.path.exists(OUT) and not a.force:
        old = {r["u"]: r for r in csv.DictReader(open(OUT, encoding="utf-8"))}
        if sum(1 for r in old.values() if r.get("label", "").strip()):
            print(f"{OUT} already has labels; keeping it (use --force to redraw)"); return
    charts, cohort = pool()
    half = a.n // 2
    picked = stratified(charts, half, rng) + stratified(cohort, a.n - half, rng)
    if len(picked) < a.n:  # top up from whichever pool still has games
        seen = {u for u, _, _ in picked}
        extra = [it for it in charts + cohort if it[0] not in seen]
        rng.shuffle(extra); picked += extra[:a.n - len(picked)]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for u, src, m in picked:
            desc = re.sub(r"\s+", " ", (m.get("desc") or ""))[:300]
            w.writerow({"u": u, "src": src, "name": m.get("n", ""), "desc": desc, "genre": m.get("genre", ""),
                        "predicted": ";".join(themes_of(m.get("n"), m.get("desc", ""), m.get("genre", ""))), "label": ""})
    print(f"{len(picked)} games -> {OUT} ({sum(s == 'charts' for _, s, _ in picked)} charts, "
          f"{sum(s == 'cohort' for _, s, _ in picked)} cohort). Fill the `label` column.")


if __name__ == "__main__":
    main()

"""Who should a bank phone next? ModularAI, a simple rule and standard machine learning on the same calls.

  python compare_outreach.py --tune    settle the design on practice calls only
  python compare_outreach.py           score everything on calls set aside, writes results.json (3 minutes)
  python compare_outreach.py --only next_calls    redo one half: random_split or next_calls

Needs numpy, scikit-learn and data/bank.zip (see README.md), but not Docker. ModularAI's calculation is
repeated here because there are thousands of contacts. live_check.py confirms the services agree.
Call duration is left out because nobody knows it before the call.
"""
import os
os.environ.setdefault("OMP_NUM_THREADS", "4")  # several processes share the machine
import argparse
import csv
import io
import json
import zipfile
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

import numpy as np
from sklearn.compose import make_column_transformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

HERE = Path(__file__).parent
NUMBERS = ("age", "campaign", "previous", "emp.var.rate", "cons.price.idx", "cons.conf.idx", "euribor3m", "nr.employed")
WORDS = ("job", "marital", "education", "default", "housing", "loan", "contact", "month", "day_of_week", "poutcome")
SIZES = (100, 200, 400, 800, 1600, 3200, 6400)
ROUNDS, WORKERS = 30, 3
CALL_SHARE = .2
# Assumptions, not from the data: what a call costs and what a sale is worth, in euros.
COST, VALUES = 5, (25, 50, 100)
WEIGHT = 5  # how many made-up average records steady each rate


def load():
    with zipfile.ZipFile(HERE / "data" / "bank.zip") as outer:
        with zipfile.ZipFile(io.BytesIO(outer.read("bank-additional.zip"))) as inner:
            text = inner.read("bank-additional/bank-additional-full.csv").decode()
    seen, rows = set(), []
    for row in csv.DictReader(io.StringIO(text), delimiter=";"):
        if (key := tuple(row.values())) not in seen:  # 12 exact repeats
            seen.add(key)
            rows.append(row)
    y = np.array([r["y"] == "yes" for r in rows])
    return rows, y


# ---- The yes/no findings ModularAI sees. Cut points are everyday ones, fixed before looking at results.
FINDINGS = {
    "bought in an earlier campaign": lambda r: r["poutcome"] == "success",
    "contacted in an earlier campaign": lambda r: r["poutcome"] != "nonexistent",
    "reached by mobile": lambda r: r["contact"] == "cellular",
    "already called 3 or more times": lambda r: int(r["campaign"]) > 3,  # the count includes this call
    "aged 60 or over": lambda r: int(r["age"]) >= 60,
    "aged under 30": lambda r: int(r["age"]) < 30,
    "student or retired": lambda r: r["job"] in ("student", "retired"),
    "manual or service job": lambda r: r["job"] in ("blue-collar", "services", "housemaid"),
    "single": lambda r: r["marital"] == "single",
    "university degree": lambda r: r["education"] == "university.degree",
    "credit default status known": lambda r: r["default"] != "unknown",
    "summer call": lambda r: r["month"] in ("jun", "jul", "aug"),
    "interest rate below 2%": lambda r: float(r["euribor3m"]) < 2,
    "employment falling": lambda r: float(r["emp.var.rate"]) < 0,
    "consumer confidence above -40": lambda r: float(r["cons.conf.idx"]) > -40,
}
NAMES = list(FINDINGS)


def tables(rows):
    found = np.array([[f(r) for f in FINDINGS.values()] for r in rows])
    full = np.array([[float(r[c]) for c in NUMBERS] + [r[c] for c in WORDS] for r in rows], dtype=object)
    # 2 bought before, 1 contacted before, 0 new. Fewer calls so far breaks ties.
    tier = np.array([{"success": 2, "failure": 1, "nonexistent": 0}[r["poutcome"]] for r in rows])
    calls = np.array([int(r["campaign"]) for r in rows])
    return dict(found=found, full=full, tier=tier, calls=calls)


# ---- ModularAI: a Bayesian network from "buys" to each finding
def fit_network(x, y, linked, weight=WEIGHT):
    """Rates counted from past calls. When linked, a finding may also depend on one other finding."""
    n, k = x.shape
    odds = (y.sum() + weight * .11) / (n + weight)  # 11% is only a mild starting guess
    overall = (x.sum(0) + .5) / (n + 1)
    rates = np.array([(x[y == b].sum(0) + weight * overall) / ((y == b).sum() + weight) for b in (False, True)])
    parent = [None] * k
    if linked:
        # Chow-Liu tree: join the findings that say most about each other once the outcome is known.
        info = np.zeros((k, k))
        for b in (False, True):
            z = x[y == b].astype(float)
            m = len(z) + 2
            on = (z.sum(0) + 1) / m
            both = (z.T @ z + .5) / m
            for p, a, c in ((both, on[:, None], on[None]), (on[:, None] - both, on[:, None], 1 - on[None]),
                            (on[None] - both, 1 - on[:, None], on[None]),
                            (1 - on[:, None] - on[None] + both, 1 - on[:, None], 1 - on[None])):
                p = np.clip(p, 1e-6, 1)
                info += (len(z) / n) * p * np.log(p / (a * c))
        joined, left = [0], set(range(1, k))
        while left:
            i, j = max(((i, j) for i in joined for j in left), key=lambda e: info[e])
            parent[j] = i
            joined.append(j)
            left.remove(j)
    table = {}
    for j in range(k):
        for b in (0, 1):
            for v in (0, 1) if parent[j] is not None else (None,):
                if v is None:
                    table[j, b, v] = rates[b, j]
                else:
                    group = x[(y == b) & (x[:, parent[j]] == v), j]
                    table[j, b, v] = (group.sum() + weight * rates[b, j]) / (len(group) + weight)
    return dict(odds=float(odds), parent=parent, table=table)


def weights(net, x):
    """Log odds each finding adds for each person. Their sum, plus the starting odds, is the answer."""
    out = np.zeros(x.shape)
    for j, up in enumerate(net["parent"]):
        for v in (0, 1) if up is not None else (None,):
            here = np.ones(len(x), bool) if v is None else x[:, up] == v
            no, yes = net["table"][j, 0, v], net["table"][j, 1, v]
            out[here, j] = np.where(x[here, j], np.log(yes / no), np.log((1 - yes) / (1 - no)))
    return out


def chance(net, x):
    total = np.log(net["odds"] / (1 - net["odds"])) + weights(net, x).sum(1)
    return 1 / (1 + np.exp(-total))


# ---- The others
def encode():
    n = len(NUMBERS)
    return make_column_transformer((StandardScaler(), slice(0, n)),
                                   (OneHotEncoder(handle_unknown="ignore", sparse_output=False), slice(n, None)))


def predict(name, data, y, train, test):
    x, z = data["found"], data["full"]
    if name == "ModularAI":
        return chance(fit_network(x[train], y[train], False), x[test])
    if name == "ModularAI, linked findings":
        return chance(fit_network(x[train], y[train], True), x[test])
    if name == "simple rule":
        rate = [(y[train][data["tier"][train] == t].sum() + WEIGHT * y[train].mean()) /
                ((data["tier"][train] == t).sum() + WEIGHT) for t in range(3)]
        # The rule fixes the order. Rates only decide whether a call pays, and must respect that order.
        rate = np.maximum.accumulate(rate)
        return rate[data["tier"][test]]
    if name == "logistic regression, same findings":
        return LogisticRegression(max_iter=2000).fit(x[train], y[train]).predict_proba(x[test])[:, 1]
    model = {"logistic regression": LogisticRegression(max_iter=2000, alpha=10),
             "random forest": RandomForestClassifier(300, min_samples_leaf=5, n_jobs=4, random_state=0),
             "gradient boosting": HistGradientBoostingClassifier(learning_rate=.05, max_iter=100, max_leaf_nodes=8,
                                                                 random_state=0)}[name]
    return make_pipeline(encode(), model).fit(z[train], y[train]).predict_proba(z[test])[:, 1]


METHODS = ("simple rule", "ModularAI", "ModularAI, linked findings", "logistic regression, same findings",
           "logistic regression", "random forest", "gradient boosting")
MAIN = "ModularAI, linked findings"  # chosen with --tune: plain findings count related facts twice


# ---- Scoring
def score(name, p, y, calls, rng):
    """Everything is per 1,000 people so that test sets of different sizes compare."""
    tie = -calls + rng.random(len(y)) * .5 if name == "simple rule" else rng.random(len(y))
    order = np.lexsort((tie, p))[::-1]
    rank = np.empty(len(y))
    rank[order] = np.arange(len(y), 0, -1)
    top = order[:round(CALL_SHARE * len(y))]
    out = dict(auc=roc_auc_score(y, rank), found=y[top].sum() / y.sum(), hit=y[top].mean(),
               called=float(len(top)), bias=p.mean() / y.mean())
    for value in VALUES:
        call = p * value > COST
        out[f"profit {value}"] = (y[call].sum() * value - call.sum() * COST) / len(y) * 1000
        out[f"called {value}"] = call.mean()
        out[f"everyone {value}"] = (y.mean() * value - COST) * 1000
    return out


def references(y):
    return {str(v): dict(call_everyone=(y.mean() * v - COST) * 1000, perfect=y.mean() * (v - COST) * 1000)
            for v in VALUES}


def average(scores):
    return {k: dict(mean=round(float(np.mean([s[k] for s in scores])), 4),
                    low=round(float(np.quantile([s[k] for s in scores], .1)), 4),
                    high=round(float(np.quantile([s[k] for s in scores], .9)), 4)) for k in scores[0]}


@cache
def everything():
    rows, y = load()
    return tables(rows), y


def trial(train, test, seeds, resample):
    """Fit every method on the same past calls. Resampling the unseen calls shows how much luck is in the score."""
    data, y = everything()
    guesses = {m: predict(m, data, y, train, test) for m in METHODS}
    out = []
    for seed in seeds:
        rng = np.random.default_rng(seed)
        pick = rng.choice(len(test), len(test)) if resample else np.arange(len(test))
        out.append({m: score(m, p[pick], y[test][pick], data["calls"][test][pick], np.random.default_rng(seed))
                    for m, p in guesses.items()})
    return out


def summarise(trials):
    """Averages, plus ModularAI's lead over each other method on the same calls."""
    ours = [t[MAIN] for t in trials]
    return {m: average([t[m] for t in trials]) | dict(
        modular_lead=average([{k: a[k] - t[m][k] for k in a} for a, t in zip(ours, trials)])) for m in METHODS}


def curve(jobs, y, pool, test, rounds):
    """Learn from a few randomly drawn past calls, then score the same unseen calls."""
    waiting = {}
    for size in (*SIZES, len(pool)):
        waiting[size] = []
        for r in range(rounds if size < len(pool) else 1):
            rng = np.random.default_rng([r, size])
            train = rng.choice(pool, size, replace=False)
            while y[train].sum() < 2:
                train = rng.choice(pool, size, replace=False)
            waiting[size].append(jobs.submit(trial, train, test, [r] if size < len(pool) else range(rounds), True))
    return {f"{size} past calls": summarise([t for f in found for t in f.result()]) for size, found in waiting.items()}


def later(jobs, y, sizes=(400, 1600, 6400), ahead=2000):
    """The harder, more realistic test: learn from the latest calls, then score the next 2,000."""
    waiting = {(size, start): jobs.submit(trial, np.arange(start - size, start), np.arange(start, start + ahead), [start], False)
               for size in sizes for start in range(6400, len(y) - ahead, ahead) if y[start - size:start].sum() > 1}
    out = {}
    for size in sizes:
        trials = [f.result()[0] for (n, _), f in waiting.items() if n == size]
        out[f"latest {size} calls, next {ahead}"] = summarise(trials)
        for m in METHODS:
            wins = sum(t[MAIN]["auc"] > t[m]["auc"] for t in trials)
            out[f"latest {size} calls, next {ahead}"][m]["modular_ranked_better"] = f"{wins} of {len(trials)}"
    return out


def who_or_when(y, pool, test):
    """How well ModularAI ranks people using only facts about the person, or only facts about the date."""
    data, _ = everything()
    dated = np.array([n in ("summer call", "interest rate below 2%", "employment falling", "consumer confidence above -40")
                      for n in NAMES])
    return {k: round(float(roc_auc_score(y[test], chance(fit_network(data["found"][pool][:, use], y[pool], True),
                                                         data["found"][test][:, use]))), 4)
            for k, use in (("person", ~dated), ("date", dated), ("both", np.ones_like(dated)))}


def show(title, results):
    print(f"\n{title}\n{'':36}{'ranking':>8}{'found':>7}{'bias':>6}" + "".join(f"{f'€{v} sale':>11}" for v in VALUES) + "   lead in ranking")
    for m, r in results.items():
        lead = r["modular_lead"]["auc"]
        print(f"{m:36}{r['auc']['mean']:8.3f}{r['found']['mean']:7.0%}{r['bias']['mean']:6.2f}" +
              "".join(f"{r[f'profit {v}']['mean']:11,.0f}" for v in VALUES) +
              f"   {lead['mean']:+.3f} ({lead['low']:+.3f} to {lead['high']:+.3f})")


def split(n):
    """Set 8,000 calls aside before anything else. Tuning only ever sees the rest."""
    order = np.random.default_rng(2026).permutation(n)
    return order[8000:], order[:8000]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tune", action="store_true")
    parser.add_argument("--only", choices=("random_split", "next_calls"))
    args = parser.parse_args()
    _, y = everything()
    pool, test = split(len(y))
    with ProcessPoolExecutor(WORKERS) as jobs:
        if args.tune:
            print(f"{len(y)} calls, {y.mean():.1%} bought")
            for title, r in curve(jobs, y, pool[8000:], pool[:8000], 8).items():
                show(title, r)
            return
        parts = {}
        if args.only != "next_calls":
            parts["random_split"] = curve(jobs, y, pool, test, ROUNDS)
        if args.only != "random_split":
            parts["next_calls"] = later(jobs, y)
    for part in parts.values():
        for title, r in part.items():
            show(title, r)
    file = HERE / "results.json"
    old = json.loads(file.read_text(encoding="utf-8")) if args.only and file.exists() else {}
    result = dict(assumptions=dict(cost_per_call=COST, value_of_a_sale=VALUES), calls=len(y), test_calls=len(test),
                  bought=round(float(y[test].mean()), 4), references=references(y[test])) | {
        k: parts.get(k, old.get(k)) for k in ("random_split", "next_calls")} | dict(
        ranking_by=who_or_when(y, pool, test))
    print("ModularAI's ranking from facts about:", result["ranking_by"])
    file.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

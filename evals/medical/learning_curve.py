"""How many past patients does ModularAI need before its symptom rates are good enough?

  python learning_curve.py

Offline: no Docker and no language model. Each round splits the synthetic patients in half at random,
learns the starting odds and symptom rates from some of one half, then diagnoses the whole other half
with 4 questions each. Two starting points are compared: knowing nothing, and the table Claude wrote,
which counts as a few patients per condition. The messy version flips 1 answer in 10, in both halves.
"""
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random
from statistics import mean, quantiles

from compare_patients import ASK, DATA, NAMES, QUESTIONS, best_question, update

HERE = Path(__file__).parent
SIZES = (0, 25, 50, 100, 200, 400, 800, 1600)
ROUNDS, FLIP, GUESS_WEIGHT = 40, .1, 2
GUESS = json.loads((HERE / "results.json").read_text(encoding="utf-8"))["estimated"]
EVEN = dict(rates={q: dict.fromkeys(NAMES, .5) for q in QUESTIONS}, aged_50_or_over=dict.fromkeys(NAMES, .5))


def learn(past, start, weight):
    """Counts from past patients, plus a starting table that counts as `weight` patients per condition."""
    groups = {c: [p for p in past if p["condition"] == c] for c in NAMES}
    odds = {c: (len(groups[c]) + .5) / (len(past) + 4) for c in NAMES}

    def rates(before, test):
        return {c: (sum(map(test, groups[c])) + weight * before[c]) / (len(groups[c]) + weight) for c in NAMES}
    return odds, dict(aged_50_or_over=rates(start["aged_50_or_over"], lambda p: p["age"] >= 50),
                      rates={q: rates(start["rates"][q], lambda p: q in p["yes"]) for q in QUESTIONS})


def diagnose(odds, table, patients):
    """Same method as compare_patients.py. Patients with the same answers share one calculation."""
    seen = {}

    def state(older, answers):
        key = older, answers
        if key not in seen:
            if answers:
                before, q = state(older, answers[:-1])
                now = update(before, table["rates"][q], answers[-1])
            else:
                now = update(odds, table["aged_50_or_over"], older)
            asked = [state(older, answers[:i])[1] for i in range(len(answers))]
            seen[key] = now, best_question(table, now, asked) if len(answers) < ASK else None
        return seen[key]
    out = []
    for p in patients:
        answers = ()
        for _ in range(ASK):
            answers += (state(p["age"] >= 50, answers)[1] in p["yes"],)
        now = state(p["age"] >= 50, answers)[0]
        out.append(max(now, key=now.get))
    return out


def one_round(seed):
    rng = Random(seed)
    people = rng.sample(DATA["patients"], len(DATA["patients"]))
    messy = [{**p, "yes": {q for q in QUESTIONS if (q in p["yes"]) != (rng.random() < FLIP)}} for p in people]
    half, out = len(people) // 2, {}
    for kind, group in (("clean", people), ("messy", messy)):
        past, new = group[:half], group[half:]
        for name, start, weight in (("scratch", EVEN, 1), ("guess", GUESS, GUESS_WEIGHT)):
            for size in SIZES:
                found = diagnose(*learn(past[:size], start, weight), new)
                risky = [(f, p["condition"]) for f, p in zip(found, new) if p["condition"] in DATA["dangerous"]]
                out[f"{kind} {name} {size}"] = (mean(f == p["condition"] for f, p in zip(found, new)),
                                                mean(f != c for f, c in risky))
    return out


def main():
    with ProcessPoolExecutor(4) as pool:
        rounds = list(pool.map(one_round, range(ROUNDS)))
    summary = {}
    for key in rounds[0]:
        right, missed = zip(*(r[key] for r in rounds))
        tenths = quantiles(right, n=10)
        summary[key] = dict(right=round(mean(right), 4), low=round(tenths[0], 4), high=round(tenths[-1], 4),
                            dangerous_missed=round(mean(missed), 4))
    for kind in ("clean", "messy"):
        print(f"\n{kind} answers: right on average (middle 80% of rounds), dangerous conditions missed")
        print(f"{'past patients':>13}{'from scratch':>28}{'starting from Claude':>30}")
        for size in SIZES:
            cells = [summary[f"{kind} {n} {size}"] for n in ("scratch", "guess")]
            print(f"{size:>13}" + "".join(f"{c['right']:>13.0%} ({c['low']:.0%}-{c['high']:.0%}) {c['dangerous_missed']:>5.0%}"
                                          for c in cells))
    (HERE / "learning_curve.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

"""Do the extracted rules reach the right answer once the person has answered the questions that matter?

  python known_facts.py collect              every yes/no answer path ShARC lists for the 40 texts (needs data/sharc.zip)
  python known_facts.py read --claude PATH   Sonnet matches each path's facts to the conditions, Haiku answers from the text
  python known_facts.py score                no models needed

Each path is a list of ShARC's own questions with yes/no answers, and the answer they lead to. No story has to be read.
Fixed before any result was seen:
- A rule can need a fact that ShARC never asks about. It then stays open. An open path is not counted as right or wrong.
- Pass: at least 90% right on the paths Haiku's rules settle, because Haiku was the chosen extractor.
- If they settle fewer than 80% of paths, the check is inconclusive whatever the accuracy.
- Haiku reading the text with the same facts shows how much the ShARC labels themselves can be matched.
"""
import argparse
import json
import zipfile
from collections import defaultdict
from statistics import mean

from rules_eval import CASES, DIRECT, EXTRACTORS, HERE, READ, RESULTS, clean, fact, load, questions, run, save, settled, usable

PATHS = HERE / "paths.json"


def collect():
    with zipfile.ZipFile(HERE / "data/sharc.zip") as z:
        negative = set(z.read("sharc1-official/negative_sample_utterance_ids/sharc_negative_question_utterance_ids.txt").decode().split())
        rows = json.loads(z.read("sharc1-official/json/sharc_test.json"))
    found = defaultdict(dict)
    for r in rows:
        if not r["scenario"] and r["answer"] in ("Yes", "No") and r["history"] and r["utterance_id"] not in negative:
            facts = [list(fact(f)) for f in r["history"]]
            found[r["tree_id"]][json.dumps(facts)] = dict(facts=facts, yes=r["answer"] == "Yes")
    out = {t["id"]: list(found[t["id"]].values()) for t in load(CASES)["test"]}
    save(PATHS, out)
    paths = [p for ps in out.values() for p in ps]
    print(len(out), "texts,", len(paths), "paths,", sum(p["yes"] for p in paths), "yes, fewest per text", min(map(len, out.values())))


def show(tree, path):
    return "\n".join(f"Asked \"{q}\" they said {a.lower()}." for q, a in path["facts"]) + f"\nTheir question: {tree['question']}"


def read(claude):
    results, paths, jobs = load(RESULTS), load(PATHS), []
    for t in load(CASES)["test"]:
        listed = "\n\n".join(f"[{n}] {show(t, p)}" for n, p in enumerate(paths[t["id"]], 1))
        asked = "\n".join(f"{n}. {q}" for n, q in enumerate(questions(results, t), 1))
        jobs.append(("known facts", t["id"], EXTRACTORS["Sonnet"], READ.format(questions=asked, cases=listed)))
        jobs.append(("known facts direct", t["id"], EXTRACTORS["Haiku"], DIRECT.format(text=t["text"], cases=listed)))
    run(claude, jobs)


def outcomes(name):
    """(text, path, rule's answer or None, whether Haiku reading the text was right) for every path."""
    results, paths = load(RESULTS), load(PATHS)
    for t in load(CASES)["test"]:
        conditions, rule = usable(results["extract"][f"{name}/{t['id']}"])
        listed = questions(results, t)
        for n, p in enumerate(paths[t["id"]], 1):
            said = results["known facts"][t["id"]]["reply"].get(str(n), {})
            facts = {k: {"yes": True, "no": False}.get(said.get(str(listed.index(c["question"]) + 1))) for k, c in conditions.items()}
            direct = results["known facts direct"][t["id"]]["reply"].get(str(n))
            yield t, p, settled(rule, facts), (direct == "yes") == p["yes"], facts


def score(misses=None):
    from random import Random
    for name in EXTRACTORS:
        rows = list(outcomes(name))
        kept = [(t["id"], out == p["yes"], ok) for t, p, out, ok, _ in rows if out is not None]
        groups = defaultdict(list)
        for key, right, _ in kept:
            groups[key].append(right)
        rng, groups = Random(1), list(groups.values())
        tries = sorted(mean(x for g in rng.choices(groups, k=len(groups)) for x in g) for _ in range(4000))
        print(f"{name:<7}{len(kept)} of {len(rows)} settled ({len(kept) / len(rows):.0%}), {mean(r for _, r, _ in kept):.1%} right "
              f"({tries[100]:.0%}-{tries[-101]:.0%}). Haiku reading the text: {mean(o for *_, o in kept):.1%} on those, {mean(ok for *_, ok, _ in rows):.1%} on all")
        if misses == name:
            for t, p, out, ok, facts in rows:
                if out is not None and out != p["yes"]:
                    conditions, rule = usable(load(RESULTS)["extract"][f"{name}/{t['id']}"])
                    print("\n##", t["text"], "\nQ:", t["question"], "\nFACTS", p["facts"], "\nSHARC", p["yes"], "RULE", out, "HAIKU RIGHT", ok, "\n", json.dumps(rule), {k: (c["question"], facts[k]) for k, c in conditions.items()})
    if misses == "open":
        for t, p, out, *_, facts in outcomes("Haiku"):
            if out is None:
                print(t["question"], p, facts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["collect", "read", "score"])
    parser.add_argument("--claude", default="claude")
    parser.add_argument("--misses", choices=[*EXTRACTORS, "open"], help="also list these rules' mistakes, or the open paths")
    args = parser.parse_args()
    collect() if args.step == "collect" else read(args.claude) if args.step == "read" else score(args.misses)

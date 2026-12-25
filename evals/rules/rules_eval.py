"""Can rules extracted once by a large model, then applied locally, replace reading the text for every question?

  python rules_eval.py pick                           choose 40 rule texts and their cases (needs data/sharc.zip)
  python rules_eval.py extract --claude PATH          Haiku, Sonnet and Opus each write the rules once
  python rules_eval.py read --claude PATH             Sonnet reads the cases (reference), Haiku answers directly
  python rules_eval.py local                          Qwen reads the cases, needs the local stack
  python rules_eval.py score                          no models needed

Fixed before any result was seen:
- Every case has a known yes or no answer. A condition the case leaves open counts as no.
- "Good enough" extractor: the cheapest within 3 points of the best when Sonnet reads the cases.
- Worth continuing: those rules with Qwen reading beat Qwen reading the text (95% interval of the paired
  difference above 0, resampling whole rule texts), and trail Haiku reading the text by 5 points at most.
- Prompts for Qwen are chosen on the separate development set.
"""
import argparse
import json
import re
import subprocess
import tempfile
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from statistics import mean

HERE = Path(__file__).parent
CASES, RESULTS = HERE / "cases.json", HERE / "results.json"
EXTRACTORS = {"Haiku": "claude-haiku-5-5", "Sonnet": "claude-sonnet-5-6", "Opus": "claude-opus-5-6"}
TREES, PER_TREE, REPEATED = 40, 5, 20

EXTRACT = """Turn the rule text into yes/no conditions and a logical rule that a simple program can apply without you.

Rule text:
<text>
{text}
</text>

The decision to encode: "{question}"

Reply with JSON only:
{{"conditions": [{{"id": "c1", "question": "a yes/no question about the person or their situation", "quote": "the exact words of the rule text this comes from"}}],
 "rule": an expression that is true when the answer to the decision is yes}}

An expression is a condition id such as "c1", or {{"all": [expressions]}}, {{"any": [expressions]}} or {{"not": expression}}.
Give each condition one fact only, understandable without the rule text. Include exceptions. Copy quotes character for character."""

READ = """Each case below describes one person. For every case, say whether each statement-question is true of that person, using only the case.
Answer "yes", "no", or "unknown" if the case does not settle it.

Questions:
{questions}

Cases:
{cases}

Reply with JSON only: {{"case number": {{"question number": "yes|no|unknown", ...}}, ...}}"""

DIRECT = """Use the rule text to answer each person's question with yes or no. Judge each case separately.

Rule text:
<text>
{text}
</text>

Cases:
{cases}

Reply with JSON only: {{"case number": "yes|no", ...}}"""

SYSTEM = "Answer with one word: yes or no."
FACT_PROMPTS = {
    "case": "{case}\n\nQuestion: {q}\nGoing by the case above, is the answer yes or no?",
    "default no": "{case}\n\nQuestion: {q}\nAnswer yes only if the case above says or clearly implies it. Otherwise answer no.",
    "examples": "Case: I am 34 and rent a flat in Leeds.\nQuestion: Are you under 25?\nAnswer: no\n\nCase: My wife and I run a bakery.\n"
                "Question: Are you married?\nAnswer: yes\n\n{case}\nQuestion: {q}\nAnswer:"}
TEXT_PROMPTS = {
    "text first": "Rules:\n{text}\n\n{case}\n\nUnder the rules, is the answer to the person's question yes or no?",
    "case first": "{case}\n\nRules:\n{text}\n\nApplying these rules to the case, is the answer to \"{q}\" yes or no?",
    "check": "Rules:\n{text}\n\n{case}\n\nCheck each condition in the rules against the case. Question: {q}\nAnswer yes or no:"}
LOOP = r'''
import json,math,sys
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request,urlopen
def read(m):
    body=dict(temperature=0,max_tokens=1,logprobs=True,top_logprobs=20,messages=[dict(role="system",content=m[0]),dict(role="user",content=m[1])])
    r=json.load(urlopen(Request("http://language-model:8080/v1/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json"}),timeout=300))
    p={"yes":1e-9,"no":1e-9}
    for t in r["choices"][0]["logprobs"]["content"][0]["top_logprobs"]:
        w=t["token"].strip().lower()
        if w in p: p[w]+=math.exp(t["logprob"])
    return p["yes"]/(p["yes"]+p["no"])
with ThreadPoolExecutor(4) as pool: print(json.dumps(list(pool.map(read,json.load(sys.stdin)))))
'''


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save(path, value):
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def fact(f):
    """The development set spells its keys differently."""
    return clean(f.get("follow_up_question") or f["followup_question"]), f.get("follow_up_answer") or f["followup_answer"]


def clean(text):
    return re.sub(r"(?<=\w)\ufffd(?=\w)", "'", text).replace("\ufffd", "").strip()


# ---- Cases
def pick():
    with zipfile.ZipFile(HERE / "data/sharc.zip") as z:
        negative = set()
        for kind in ("question", "scenario"):
            negative |= set(z.read(f"sharc1-official/negative_sample_utterance_ids/sharc_negative_{kind}_utterance_ids.txt").decode().split())
        rng, out = Random(7), {}
        for split, count in (("test", TREES), ("dev", 20)):
            trees = defaultdict(list)
            for row in json.loads(z.read(f"sharc1-official/json/sharc_{split}.json")):
                if row["scenario"] and row["answer"] in ("Yes", "No") and row["utterance_id"] not in negative:
                    trees[row["tree_id"]].append(row)
            chosen, texts = [], set()
            for key in rng.sample(sorted(trees), len(trees)):
                rows = trees[key]
                paths = defaultdict(dict)
                for r in rows:
                    facts = sorted(map(fact, r["history"] + r["evidence"]))
                    paths[json.dumps(facts)].setdefault(r["scenario"], []).append(r)
                text = clean(rows[0]["snippet"])
                if len(paths) < 3 or text in texts:
                    continue
                # One case per path in turn. Prefer cases where the story, not the listed answers, holds the facts.
                queues = []
                for path in rng.sample(sorted(paths), len(paths)):
                    options = [max(same, key=lambda r: len(r["evidence"])) for _, same in sorted(paths[path].items())]
                    rng.shuffle(options)
                    queues.append(sorted(options, key=lambda r: not r["evidence"]))
                cases = [q[i] for i in range(max(map(len, queues))) for q in queues if i < len(q)][:PER_TREE]
                if len(cases) < PER_TREE:
                    continue
                texts.add(text)
                chosen.append(dict(id=key, source=rows[0]["source_url"], text=text, question=clean(rows[0]["question"]), cases=[
                    dict(scenario=clean(r["scenario"]), said=[list(fact(f)) for f in r["history"]],
                         evidence=[list(fact(f)) for f in r["evidence"]], yes=r["answer"] == "Yes") for r in cases]))
                if len(chosen) == count:
                    break
            out[split] = chosen
    save(CASES, out)
    for split, trees in out.items():
        cases = [c for t in trees for c in t["cases"]]
        print(split, len(trees), "texts,", len(cases), "cases,", sum(c["yes"] for c in cases), "yes,", sum(bool(c["evidence"]) for c in cases), "need reading the story")


def show(tree, case):
    said = "".join(f"\nAsked \"{q}\" they said {a.lower()}." for q, a in case["said"])
    return f"Case: {case['scenario']}{said}\nTheir question: {tree['question']}"


# ---- Claude
def ask(claude, model, prompt):
    """Returns the parsed JSON reply and what the call used. Runs in an empty folder so no project files are read."""
    calls = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as empty:
            done = subprocess.run([claude, "-p", "--model", model, "--system-prompt", "Follow the instructions exactly.", "--tools", "", "--strict-mcp-config",
                                   "--setting-sources", "", "--no-session-persistence", "--output-format", "json"],
                                  input=prompt, text=True, encoding="utf-8", capture_output=True, cwd=empty, timeout=300)
        try:
            reply = json.loads(done.stdout)
        except ValueError:
            raise SystemExit(f"Claude failed: {done.stdout[-300:]} {done.stderr[-300:]}")
        if reply.get("is_error"):
            raise SystemExit(f"Claude stopped: {reply.get('result')}")
        calls.append(dict(usd=reply["total_cost_usd"], seconds=reply["duration_ms"] / 1000, output=reply["usage"]["output_tokens"]))
        found = re.search(r"\{.*\}", reply["result"], re.S)
        try:
            return json.loads(found[0]), calls
        except (TypeError, ValueError):
            continue
    return None, calls


def run(claude, jobs):
    """jobs: (section, key, model, prompt). Skips saved ones, saves after each, 3 at a time to spare memory."""
    results = load(RESULTS)
    todo = [j for j in jobs if j[1] not in results.get(j[0], {})]
    print(len(todo), "calls to make")
    with ThreadPoolExecutor(3) as pool:
        for (section, key, *_), (reply, calls) in zip(todo, pool.map(lambda j: ask(claude, j[2], j[3]), todo)):
            results.setdefault(section, {})[key] = dict(reply=reply, calls=calls)
            save(RESULTS, results)


def ids(rule):
    if isinstance(rule, str):
        return [rule]
    if not isinstance(rule, dict) or len(rule) != 1:
        raise ValueError(rule)
    (kind, parts), = rule.items()
    if kind not in ("all", "any", "not") or (kind != "not" and not isinstance(parts, list)):
        raise ValueError(rule)
    return [i for p in (parts if isinstance(parts, list) else [parts]) for i in ids(p)]


def usable(entry):
    """The conditions as {id: condition} and the rule, or None if a program could not run them."""
    try:
        conditions = {c["id"]: c for c in entry["reply"]["conditions"] if c["question"]}
        return (conditions, entry["reply"]["rule"]) if set(ids(entry["reply"]["rule"])) <= conditions.keys() else None
    except (KeyError, TypeError, ValueError):
        return None


def holds(rule, facts):
    if isinstance(rule, str):
        return facts[rule]
    (kind, parts), = rule.items()
    values = [holds(p, facts) for p in (parts if isinstance(parts, list) else [parts])]
    return all(values) if kind == "all" else any(values) if kind == "any" else not values[0]


def questions(results, tree):
    """Every different condition the extractors wrote for this text."""
    found = [usable(results["extract"][f"{name}/{tree['id']}"]) for name in EXTRACTORS]
    return list(dict.fromkeys(c["question"] for f in found if f for c in f[0].values()))


def extract(claude, split="test"):
    run(claude, [("extract" if split == "test" else "trial", f"{name}/{t['id']}", model, EXTRACT.format(**t))
                 for t in load(CASES)[split][:None if split == "test" else 2] for name, model in EXTRACTORS.items()])


def read(claude):
    results, jobs = load(RESULTS), []
    for i, t in enumerate(load(CASES)["test"]):
        listed = "\n\n".join(f"[{n}] {show(t, c)}" for n, c in enumerate(t["cases"], 1))
        asked = "\n".join(f"{n}. {q}" for n, q in enumerate(questions(results, t), 1))
        jobs.append(("reference", t["id"], EXTRACTORS["Sonnet"], READ.format(questions=asked, cases=listed)))
        jobs += [(name, t["id"], EXTRACTORS["Haiku"], DIRECT.format(text=t["text"], cases=listed))
                 for name in (("direct", "direct again") if i < REPEATED else ("direct",))]
    run(claude, jobs)


# ---- Local model
def qwen(prompts):
    done = subprocess.run(["docker", "exec", "-i", "modularai-linguistic-1", "python", "-c", LOOP], text=True, encoding="utf-8",
                          input=json.dumps([[SYSTEM, p] for p in prompts]), capture_output=True, timeout=3000)
    if done.returncode:
        raise SystemExit(done.stderr[-500:])
    return json.loads(done.stdout)


def tune():
    """Pick both prompts on the development set, where the evidence says which facts each story holds."""
    results, dev = load(RESULTS), load(CASES)["dev"]
    facts = [(t, c, q, a == "Yes") for t in dev for c in t["cases"] for q, a in c["evidence"]]
    cases = [(t, c, t["question"], c["yes"]) for t in dev for c in t["cases"]]
    chosen = {}
    for kind, prompts, rows in (("facts", FACT_PROMPTS, facts), ("text", TEXT_PROMPTS, cases)):
        scores = {}
        for name, prompt in prompts.items():
            reads = qwen([prompt.format(case=show(t, c), q=q, text=t["text"]) for t, c, q, _ in rows])
            scores[name] = round(mean((p >= .5) == yes for p, (*_, yes) in zip(reads, rows)), 3)
        chosen[kind] = dict(prompt=max(scores, key=scores.get), scores=scores, rows=len(rows))
    results["tuned"] = chosen
    save(RESULTS, results)
    print(chosen)


def local():
    from time import monotonic
    results, test = load(RESULTS), load(CASES)["test"]
    fact_prompt, text = FACT_PROMPTS[results["tuned"]["facts"]["prompt"]], TEXT_PROMPTS[results["tuned"]["text"]["prompt"]]
    direct = [text.format(case=show(t, c), q=t["question"], text=t["text"]) for t in test for c in t["cases"]]
    keys = [[t["id"], n, q] for t in test for n in range(len(t["cases"])) for q in questions(results, t)]
    by_id = {t["id"]: t for t in test}
    facts = [fact_prompt.format(case=show(by_id[i], by_id[i]["cases"][n]), q=q) for i, n, q in keys]
    for name, prompts in (("qwen text", direct), ("qwen text again", direct[:100]), ("qwen facts", facts), ("qwen facts again", facts[:400])):
        started = monotonic()
        results[name] = dict(chances=qwen(prompts), seconds_each=round((monotonic() - started) / len(prompts), 2))
        save(RESULTS, results)
        print(name, len(prompts), results[name]["seconds_each"])
    results["qwen facts"]["keys"] = keys
    save(RESULTS, results)


# ---- Scoring
def settled(rule, facts):
    """Like holds, but None when a fact the answer depends on is unknown. Added after the first results."""
    if isinstance(rule, str):
        return facts[rule]
    (kind, parts), = rule.items()
    values = [settled(p, facts) for p in (parts if isinstance(parts, list) else [parts])]
    if kind == "not":
        return None if values[0] is None else not values[0]
    decisive = kind == "any"
    return decisive if decisive in values else None if None in values else not decisive


def squash(text):
    return re.sub(r"\W+", " ", text).strip().lower()


def spread(hits, trees, rng=None):
    """95% interval, resampling whole rule texts because cases of one text rise and fall together."""
    rng = rng or Random(1)
    groups = [hits[i:i + PER_TREE] for i in range(0, len(hits), PER_TREE)]
    means = sorted(mean(mean(rng.choice(groups)) for _ in groups) for _ in range(4000))
    return means[100], means[-101]


def score():
    results, test = load(RESULTS), load(CASES)["test"]
    truth = [c["yes"] for t in test for c in t["cases"]]
    story = [bool(c["evidence"]) for t in test for c in t["cases"]]
    qwen_reads = {tuple(k): p >= .5 for k, p in zip(results["qwen facts"]["keys"], results["qwen facts"]["chances"])}
    answers, agree = {}, []

    def claude_reads(t, n, q):
        reply = results["reference"][t["id"]]["reply"] or {}
        return reply.get(str(n + 1), {}).get(str(questions(results, t).index(q) + 1), "unknown")

    for t in test:
        for n in range(len(t["cases"])):
            for q in questions(results, t):
                said = claude_reads(t, n, q)
                if said != "unknown":
                    agree.append((said == "yes") == qwen_reads[t["id"], n, q])
    for name in EXTRACTORS:
        for reader, how in (("Sonnet", lambda t, n, q: claude_reads(t, n, q) == "yes"), ("Qwen", lambda t, n, q: qwen_reads[t["id"], n, q])):
            out = []
            for t in test:
                found = usable(results["extract"][f"{name}/{t['id']}"])
                for n in range(len(t["cases"])):
                    out.append(None if not found else holds(found[1], {i: how(t, n, c["question"]) for i, c in found[0].items()}))
            answers[f"{name} rules, {reader} reads the case"] = out
    answers["Qwen reads the text"] = [p >= .5 for p in results["qwen text"]["chances"]]
    answers["Haiku reads the text"] = [(results["direct"][t["id"]]["reply"] or {}).get(str(n + 1)) == "yes" for t in test for n in range(len(t["cases"]))]
    answers["always yes"] = [True] * len(truth)
    hits = {name: [a == y for a, y in zip(out, truth)] for name, out in answers.items()}
    print(f"{len(test)} rule texts, {len(truth)} cases\n{'':<34}{'right':>7}{'95% range':>12}{'story cases':>13}")
    for name, h in hits.items():
        low, high = spread(h, test)
        print(f"{name:<34}{mean(h):>7.1%}{f'{low:.0%}-{high:.0%}':>12}{mean(x for x, s in zip(h, story) if s):>13.0%}")

    print(f"\n{'extractor':<10}{'usable':>8}{'conditions':>12}{'exact quotes':>14}{'US$ per text':>14}{'seconds':>9}")
    for name in EXTRACTORS:
        entries = [results["extract"][f"{name}/{t['id']}"] for t in test]
        found = [usable(e) for e in entries]
        quotes = [bool(squash(c.get("quote", ""))) and squash(c["quote"]) in squash(t["text"]) for f, t in zip(found, test) if f for c in f[0].values()]
        calls = [sum(c["usd"] for c in e["calls"]) for e in entries]
        print(f"{name:<10}{sum(map(bool, found)):>8}{len(quotes):>12}{mean(quotes):>14.0%}{mean(calls):>14.4f}{mean(sum(c['seconds'] for c in e['calls']) for e in entries):>9.1f}")

    print("\nAdded afterwards: cases where Sonnet's reading settles the rule, instead of counting unknown as no")
    for name in EXTRACTORS:
        kept = []
        for i, (t, n) in enumerate((t, n) for t in test for n in range(len(t["cases"]))):
            conditions, rule = usable(results["extract"][f"{name}/{t['id']}"])
            known = {k: {"yes": True, "no": False}.get(claude_reads(t, n, c["question"])) for k, c in conditions.items()}
            if (out := settled(rule, known)) is not None:
                kept.append((out == truth[i], hits["Haiku reads the text"][i]))
        print(f"{name:<10}{len(kept)} of {len(truth)} settled, {mean(a for a, _ in kept):.0%} right. Haiku reading the text, same cases: {mean(b for _, b in kept):.0%}")

    best = max(mean(hits[f"{n} rules, Sonnet reads the case"]) for n in EXTRACTORS)
    chosen = next(n for n in EXTRACTORS if mean(hits[f"{n} rules, Sonnet reads the case"]) >= best - .03)
    print("\nCheapest good enough extractor:", chosen)
    for other in ("Qwen reads the text", "Haiku reads the text"):
        for reader in ("Qwen", "Sonnet"):
            gap = [a - b for a, b in zip(hits[f"{chosen} rules, {reader} reads the case"], hits[other])]
            low, high = spread(gap, test)
            print(f"{chosen} rules, {reader} reads, minus {other}: {mean(gap):+.1%} ({low:+.0%} to {high:+.0%})")
    print(f"\nQwen agrees with Sonnet on {mean(agree):.0%} of {len(agree)} facts the case settles")
    first, again = results["direct"], results["direct again"]
    pairs = [(first[k]["reply"].get(str(n)), again[k]["reply"].get(str(n))) for k in again for n in range(1, PER_TREE + 1)]
    print(f"Changed on a repeat: Haiku {sum(a != b for a, b in pairs)} of {len(pairs)}, " + ", ".join(
        f"{name} {sum((a >= .5) != (b >= .5) for a, b in zip(results[name]['chances'], results[name + ' again']['chances']))} of {len(results[name + ' again']['chances'])}"
        for name in ("qwen text", "qwen facts")))
    print("Seconds per local reading:", {k: results[k]["seconds_each"] for k in ("qwen text", "qwen facts")}, " Prompts:", results["tuned"])
    print("US$ in all:", round(sum(c["usd"] for s in ("trial", "extract", "reference", "direct", "direct again") for e in results.get(s, {}).values() for c in e["calls"]), 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["pick", "trial", "extract", "read", "tune", "local", "score"])
    parser.add_argument("--claude", default="claude", help="the Claude Code program, if it is not on the path")
    args = parser.parse_args()
    {"pick": pick, "trial": lambda: extract(args.claude, "dev"), "extract": lambda: extract(args.claude), "read": lambda: read(args.claude),
     "tune": tune, "local": local, "score": score}[args.step]()

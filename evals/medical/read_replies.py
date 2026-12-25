"""Can the local Qwen model turn patients' own words into yes/no findings, and what does that do to diagnosis?

  python read_replies.py             needs the language service from the local stack
  python read_replies.py --saved     redo the scoring from replies_read.json, no Docker

A quarter of the replies choose the prompt and measure how often Qwen misreads. The rest are scored.
Then every test patient answers in words: each question draws a scored reply that means the true answer,
and ModularAI only sees how Qwen read it.
"""
import argparse
import json
import re
import subprocess
from concurrent.futures import ProcessPoolExecutor
from random import Random
from statistics import mean

import learning_curve
from compare_patients import DATA, HERE, MEASURED, ODDS, QUESTIONS

DRAWS = 10
PROMPTS = {
    "short": ("Decide whether the patient's reply means yes or no. Answer with one word: yes or no.",
              "Question: {q}\nPatient: {t}\nDoes the patient mean yes or no?"),
    "statement": ("You read what patients say. Answer with one word: yes or no.",
                  "A nurse asked: \"{q}\"\nThe patient said: \"{t}\"\nIs the honest answer to the nurse's question yes or no?"),
    "examples": ("Decide whether the patient's reply means yes or no. Answer with one word: yes or no.",
                 "Question: Do you have trouble sleeping?\nPatient: I'm up staring at the ceiling every night.\nAnswer: yes\n\n"
                 "Question: Do you have trouble sleeping?\nPatient: Out like a light, every night.\nAnswer: no\n\n"
                 "Question: Do you have a pet at home?\nPatient: My two cats would be offended if I forgot them.\nAnswer: yes\n\n"
                 "Question: Do you have a pet at home?\nPatient: Never had one, I'm allergic.\nAnswer: no\n\n"
                 "Question: {q}\nPatient: {t}\nAnswer:")}
# Runs inside the language service, because the model has no port on the host. Returns the chance of yes.
LOOP = r'''
import json,math,sys
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request,urlopen
def read(m):
    body=dict(temperature=0,max_tokens=1,logprobs=True,top_logprobs=20,messages=[dict(role="system",content=m[0]),dict(role="user",content=m[1])])
    r=json.load(urlopen(Request("http://"+sys.argv[1]+":8080/v1/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json"}),timeout=120))
    p={"yes":1e-9,"no":1e-9}
    for t in r["choices"][0]["logprobs"]["content"][0]["top_logprobs"]:
        w=t["token"].strip().lower()
        if w in p: p[w]+=math.exp(t["logprob"])
    return p["yes"]/(p["yes"]+p["no"])
with ThreadPoolExecutor(4) as pool: print(json.dumps(list(pool.map(read,json.load(sys.stdin)))))
'''


def qwen(prompt, rows, host="language-model"):
    system, user = PROMPTS[prompt]
    messages = [[system, user.format(q=QUESTIONS[r["question"]], t=r["text"])] for r in rows]
    done = subprocess.run(["docker", "exec", "-i", "modularai-linguistic-1", "python", "-c", LOOP, host], text=True,
                          input=json.dumps(messages), encoding="utf-8", capture_output=True, timeout=900)
    if done.returncode:
        raise SystemExit(done.stderr[-500:])
    return json.loads(done.stdout)


def word_rule(text):
    """Reference: no if there is a negative word anywhere."""
    return not re.search(r"\b(no|nope|not|never|nothing|none|nah|without)\b|n't\b", text.lower().replace("’", "'"))


def right(rows, reads):
    return mean(a == r["yes"] for a, r in zip(reads, rows))


def adjusted(hit, false_alarm):
    """The chance Qwen reports yes for each condition, given how often it misreads."""
    return dict(aged_50_or_over=MEASURED["aged_50_or_over"], rates={
        q: {c: p * hit + (1 - p) * false_alarm for c, p in MEASURED["rates"][q].items()} for q in QUESTIONS})


def diagnose(table, patients, asks, pick=None):
    """pick(patient, question) gives the finding ModularAI sees. Without it, answers are perfect."""
    seen = patients if pick is None else [{**p, "yes": {q for q in QUESTIONS if pick(p, q)}} for p in patients]
    learning_curve.ASK = asks
    found = learning_curve.diagnose(ODDS, table, seen)
    risky = [(f, p["condition"]) for f, p in zip(found, patients) if p["condition"] in DATA["dangerous"]]
    return sum(f == p["condition"] for f, p in zip(found[:40], patients)), \
        mean(f == p["condition"] for f, p in zip(found, patients)), mean(f != c for f, c in risky)


def draw(scored, table, source, asks, seed):
    """One round of interviews. Each answer draws a scored reply with the right meaning."""
    if source is None:
        return diagnose(table, DATA["patients"], asks)
    values, kinds, unsure = source
    choices, rng = {}, Random(seed)
    for i, r in enumerate(scored):
        choices.setdefault((r["question"], r["yes"], r["roundabout"]), []).append(i)

    def pick(p, q):
        yes = q in p["yes"]
        i = rng.choice([i for k in kinds for i in choices[q, yes, k]])
        if unsure and unsure[i]:
            i = rng.choice(choices[q, yes, False])
        return values[i]
    return diagnose(table, DATA["patients"], asks, pick)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--saved", action="store_true")
    saved, path = parser.parse_args().saved, HERE / "replies_read.json"
    rows = json.loads((HERE / "replies.json").read_text(encoding="utf-8"))
    tuning, scored = [r for r in rows if r["tuning"]], [r for r in rows if not r["tuning"]]
    if saved:
        kept = json.loads(path.read_text(encoding="utf-8"))
        tries, best, cut, chances = (kept[k] for k in ("tuning", "prompt", "cutoff", "scored"))
    else:
        tries = {name: qwen(name, tuning) for name in PROMPTS}
        # The model may lean one way, so the cutoff for yes is chosen along with the prompt.
        best, cut = max(((n, c / 100) for n in PROMPTS for c in range(5, 100, 5)),
                        key=lambda nc: (right(tuning, [p >= nc[1] for p in tries[nc[0]]]), -abs(nc[1] - .5)))
        chances = qwen(best, scored)
        path.write_text(json.dumps(dict(prompt=best, cutoff=cut, tuning=tries, scored=chances)) + "\n", encoding="utf-8")
    print("Choosing the prompt, right on the tuning replies at a cutoff of 0.5:",
          {n: f"{right(tuning, [p >= .5 for p in t]):.0%}" for n, t in tries.items()}, f"-> {best}, cutoff {cut}")
    reads, rule = [p >= cut for p in chances], [word_rule(r["text"]) for r in scored]
    print(f"\n{'replies read correctly':<26}{'Qwen':>7}{'word rule':>11}")
    for name, keep in (("all", lambda r: True), ("plain", lambda r: not r["roundabout"]),
                       ("roundabout", lambda r: r["roundabout"]), ("meaning yes", lambda r: r["yes"]),
                       ("meaning no", lambda r: not r["yes"])):
        at = [i for i, r in enumerate(scored) if keep(r)]
        cells = [mean(x[i] == scored[i]["yes"] for i in at) for x in (reads, rule)]
        print(f"{name + f' ({len(at)})':<26}{cells[0]:>7.0%}{cells[1]:>11.0%}")

    def misread(values):
        return [mean(v for v, r in zip(values, tuning) if r["yes"] == meant) for meant in (True, False)]
    fair = [p >= .5 for p in chances]
    allow = {"Qwen": adjusted(*misread([p >= cut for p in tries[best]])),
             "word rule": adjusted(*misread([word_rule(r["text"]) for r in tuning]))}
    both, plain = (False, True), (False,)
    lines = [("perfect answers", MEASURED, None)]
    for who, values in (("Qwen", reads), ("word rule", rule)):
        for kind, kinds in (("mixed", both), ("plain", plain)):
            lines += [(f"{who}, {kind} replies, taken as fact", MEASURED, (values, kinds, None)),
                      (f"{who}, {kind} replies, allowing for misreads", allow[who], (values, kinds, None))]
    unsure = [.1 < p < .9 for p in chances]
    late = [("Qwen, mixed replies, cutoff 0.5", MEASURED, (fair, both, None)),
            ("  and asks again when unsure", MEASURED, (fair, both, unsure))]
    print(f"\n{'diagnosis, average of ' + str(DRAWS) + ' draws':<48}{'4 questions':>24}{'8 questions':>24}")
    print(f"{'':<48}" + f"{'of 40':>8}{'all':>8}{'danger':>8}" * 2)
    with ProcessPoolExecutor(4) as pool:
        def show(group):
            jobs = [[pool.submit(draw, scored, table, source, asks, seed) for seed in range(DRAWS)]
                    for _, table, source in group for asks in (4, 8)]
            cells = [[mean(x) for x in zip(*(j.result() for j in job))] for job in jobs]
            for i, (name, *_) in enumerate(group):
                print(f"{name:<48}" + "".join(f"{x:>8.1f}{y:>8.0%}{z:>8.0%}" for x, y, z in cells[2 * i:2 * i + 2]))
        show(lines)
        print(f"Tried after seeing the results above (reads {right(scored, fair):.0%} correctly at a cutoff of 0.5):")
        show(late)
    print(f"Qwen is unsure, between 10% and 90% yes, on {mean(unsure):.0%} of replies. The second reply is always plain.")
    print("danger = dangerous conditions missed")


if __name__ == "__main__":
    main()

"""Let ModularAI and a language model question the same made-up patients, then compare diagnoses.

  python compare_patients.py --offline                 ModularAI's method on every test patient, no Docker
  python compare_patients.py --command "claude -p"     both, on the first 40 patients
  python compare_patients.py --command ... --limit 2   quick check

Research demo only. Not for real patients. Each side sees age, sex and the complaint, then asks up to
4 yes/no questions. ModularAI sends every step through the workspace, so each belief is saved with the
evidence behind it. The model also writes its own table of symptom rates, which ModularAI uses in a
second run that never sees DDXPlus rates.
"""
import argparse
import json
import math
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

HERE = Path(__file__).parent
API = "http://127.0.0.1:18080"
DATA = json.loads((HERE / "patients.json").read_text(encoding="utf-8"))
NAMES, ODDS, QUESTIONS = list(DATA["odds"]), DATA["odds"], DATA["questions"]
MEASURED = dict(rates=DATA["rates"], aged_50_or_over=DATA["aged_50_or_over"])
BITS = ("bit 1", "bit 2", "bit 3")
CODE = dict(zip(NAMES, product((True, False), repeat=3)))
ASK = 4
CALLS = threading.Semaphore(3)  # model calls at once across every group, since each one needs memory


# ---- ModularAI
def network(table, patient, answers):
    """Exactly one of the 8 conditions is present, so 3 yes/no bits name it. Findings depend on the bits."""
    def row(when, p):
        return {"when": when, "probability_true": p}

    def share(chosen, fixed):
        total = sum(ODDS[c] for c in NAMES if CODE[c][:len(fixed)] == fixed)
        return sum(ODDS[c] for c in NAMES if CODE[c][:len(fixed) + 1] == fixed + (chosen,)) / total

    variables = {BITS[0]: {"type": "binary", "probability_true": share(True, ())}}
    for i in (1, 2):
        variables[BITS[i]] = {"type": "binary", "parents": list(BITS[:i]), "conditional_probabilities": [
            row(dict(zip(BITS, fixed)), share(True, fixed)) for fixed in product((True, False), repeat=i)]}

    def finding(rates):
        return {"type": "binary", "parents": list(BITS),
                "conditional_probabilities": [row(dict(zip(BITS, CODE[c])), rates[c]) for c in NAMES]}
    for name in NAMES:
        variables[name] = finding({c: float(c == name) for c in NAMES})
    variables["aged 50 or over"] = finding(table["aged_50_or_over"])
    evidence = {"aged 50 or over": patient["age"] >= 50}
    for q, yes in answers.items():
        variables[QUESTIONS[q]] = finding(table["rates"][q])
        evidence[QUESTIONS[q]] = yes
    return {"model_type": "bayesian_network", "variables": variables, "evidence": evidence, "query": NAMES}


def believe(ws, table, patient, answers):
    """Submit the evidence as an observation and wait for the belief the reasoner derives from it."""
    key = str(uuid4())
    body = dict(id=key, workspace_id=ws, type="observation.v1", source="compare",
                data=dict(content=dict(inference=network(table, patient, answers))))
    with urlopen(Request(API + "/items", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=60):
        pass
    belief = uuid5(NAMESPACE_URL, f"modularai:inference:v1:{ws}:{key}")
    deadline = monotonic() + 90
    while monotonic() < deadline:
        try:
            with urlopen(f"{API}/workspaces/{ws}/items/{belief}", timeout=60) as r:
                posterior = json.load(r)["event"]["data"]["content"]["result"]["posterior"]
            return {c: posterior[c]["true"] for c in NAMES}
        except HTTPError as error:
            if error.code != 404:
                raise
        sleep(.1)
    raise SystemExit(f"No belief for patient {patient['id']} in {ws}. Is the full stack running?")


def update(odds, rates, yes):
    new = {c: odds[c] * (rates[c] if yes else 1 - rates[c]) for c in NAMES}
    total = sum(new.values())
    return {c: v / total for c, v in new.items()}


def offline(_, table, patient, answers):
    """The same calculation without the services."""
    odds = update(ODDS, table["aged_50_or_over"], patient["age"] >= 50)
    for q, yes in answers.items():
        odds = update(odds, table["rates"][q], yes)
    return odds


def best_question(table, odds, asked):
    """The question expected to leave the least uncertainty, averaged over its two answers."""
    doubt = lambda p: -sum(v * math.log2(v) for v in p.values() if v > 0)

    def left(q):
        rates = table["rates"][q]
        yes = sum(odds[c] * rates[c] for c in NAMES)
        return yes * doubt(update(odds, rates, True)) + (1 - yes) * doubt(update(odds, rates, False))
    return min((q for q in QUESTIONS if q not in asked), key=lambda q: round(left(q), 9))


def modular(ws, table, infer=believe):
    def step(patient, answers):
        odds = infer(ws, table, patient, answers)
        top = max(odds, key=odds.get)
        return top, odds[top], best_question(table, odds, answers) if len(answers) < ASK else None
    return step


# ---- Language model
class Model:
    def __init__(self, command, table=None):
        self.command, self.table = command, table

    def ask(self, prompt, usable):
        """Run in an empty folder so it cannot read the answers."""
        for _ in range(3):
            with CALLS, TemporaryDirectory() as empty:
                done = subprocess.run(self.command, input=prompt, shell=True, text=True, encoding="utf-8",
                                      capture_output=True, timeout=300, cwd=empty)
            try:
                reply = json.loads(done.stdout[done.stdout.index("{"):done.stdout.rindex("}") + 1])
                if done.returncode == 0 and usable(reply):
                    return reply
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        raise SystemExit(f"The command gave no usable answer: {(done.stdout + done.stderr)[-500:]}")

    def __call__(self, patient, answers):
        facts = dict(possible_conditions_and_starting_odds=ODDS, questions=QUESTIONS)
        if self.table:
            facts["chance_of_yes_for_each_condition"] = self.table["rates"]
            facts["chance_of_being_50_or_over"] = self.table["aged_50_or_over"]
        left = ASK - len(answers)
        prompt = (
            "This is a research exercise with synthetic patients. Exactly one of the listed conditions is present.\n"
            f"{json.dumps(facts)}\n\nPatient: age {patient['age']}, sex {patient['sex']}. Complaint: {DATA['complaint']}.\n"
            f"Answers so far: {json.dumps({q: 'yes' if y else 'no' for q, y in answers.items()})}\n"
            f"Yes/no questions you can still ask: {left}\n\n"
            "Give the likeliest condition now and your probability that it is right"
            + (", then the code of the unasked question that would help most." if left else ".")
            + '\nReply with only JSON: {"diagnosis": exact name, "probability": 0 to 1, "next_question": '
            + ("code}" if left else "null}"))
        reply = self.ask(prompt, lambda r: r["diagnosis"] in ODDS and 0 <= r["probability"] <= 1 and (
            not left or r["next_question"] in QUESTIONS and r["next_question"] not in answers))
        return reply["diagnosis"], reply["probability"], reply["next_question"] if left else None

    def estimate(self):
        """Have the model write the symptom table from its own medical knowledge."""
        prompt = (
            f"Among adults and children whose main complaint is {DATA['complaint']}, estimate for each condition the "
            f"chance that a patient answers yes to each question.\nConditions, in order: {json.dumps(NAMES)}\n"
            f"Questions: {json.dumps(QUESTIONS | {'AGE': 'Are you aged 50 or over?'})}\n\n"
            "Reply with only JSON that maps every question code, including AGE, to a list of 8 whole percentages from 1 "
            "to 99 in the order of the conditions.")
        reply = self.ask(prompt, lambda r: all(len(r[q]) == 8 and all(1 <= v <= 99 for v in r[q])
                                               for q in [*QUESTIONS, "AGE"]))
        table = {q: {c: v / 100 for c, v in zip(NAMES, row)} for q, row in reply.items()}
        return dict(aged_50_or_over=table.pop("AGE"), rates={q: table[q] for q in QUESTIONS})


# ---- Interview and scoring
def interview(step, patient):
    answers, steps = {}, []
    while True:
        diagnosis, probability, question = step(patient, answers)
        steps.append(dict(diagnosis=diagnosis, probability=round(probability, 4), next_question=question))
        if question is None:
            return dict(id=patient["id"], condition=patient["condition"], answers=answers, steps=steps)
        answers = {**answers, question: question in patient["yes"]}


def run(step, patients, threads):
    with ThreadPoolExecutor(threads) as pool:
        return list(pool.map(lambda p: interview(step, p), patients))


def report(results, size):
    print(f"{'':<36}{'right after 0-4 questions':>27}{'dangerous missed':>18}{'own estimate':>14}   of {size}")
    for name, rows in results.items():
        right = [sum(r["steps"][k]["diagnosis"] == r["condition"] for r in rows) for k in range(ASK + 1)]
        risky = [r for r in rows if r["condition"] in DATA["dangerous"]]
        missed = sum(r["steps"][-1]["diagnosis"] != r["condition"] for r in risky)
        sure = sum(r["steps"][-1]["probability"] for r in rows) / len(rows)
        print(f"{name:<36}{' '.join(f'{n:>4}' for n in right):>27}{f'{missed}/{len(risky)}':>18}{sure:>14.0%}")


def same(a, b):
    return sum(x["steps"][-1]["diagnosis"] == y["steps"][-1]["diagnosis"] for x, y in zip(a, b)), \
        sum(list(x["answers"]) == list(y["answers"]) for x, y in zip(a, b))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--command")
    parser.add_argument("--label", default="Model")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--repeat", type=int, default=10, help="patients the model sees a second time")
    parser.add_argument("--threads", type=int, default=8, help="patients a model group interviews at once")
    parser.add_argument("--out", default="results.json")
    args = parser.parse_args()
    out = HERE / args.out
    if args.offline:
        everyone = DATA["patients"]
        results = {"ModularAI, DDXPlus rates": run(modular(None, MEASURED, offline), everyone, 1)}
        if out.exists() and (table := json.loads(out.read_text(encoding="utf-8")).get("estimated")):
            results["ModularAI, estimated rates"] = run(modular(None, table, offline), everyone, 1)
        return report(results, len(everyone))
    if not args.command:
        parser.error("give --offline or --command")
    started, patients = monotonic(), DATA["patients"][:args.limit]
    model, informed = Model(args.command), Model(args.command, MEASURED)
    ws = "patients-" + str(uuid4())
    # The groups don't depend on each other, except that one needs the model's own table first.
    with ThreadPoolExecutor(6) as pool:
        table = pool.submit(model.estimate)
        jobs = {"ModularAI, DDXPlus rates": pool.submit(run, modular(ws, MEASURED), patients, 3),
                f"ModularAI, {args.label}'s rates": pool.submit(
                    lambda: run(modular(ws, table.result()), patients, 3)),
                f"{args.label}, own knowledge": pool.submit(run, model, patients, args.threads),
                f"{args.label}, given DDXPlus rates": pool.submit(run, informed, patients, args.threads)}
        repeats = dict(modular=pool.submit(run, modular(ws, MEASURED), patients, 3),
                       model=pool.submit(run, model, patients[:args.repeat], args.threads))
        results = {name: job.result() for name, job in jobs.items()}
        again, estimated = {k: job.result() for k, job in repeats.items()}, table.result()
    first = list(results.values())
    out.write_text(json.dumps(dict(label=args.label, workspace=ws, estimated=estimated, results=results, again=again),
                              indent=1) + "\n", encoding="utf-8")
    report(results, len(patients))
    print("\nAsked twice, same diagnosis and same questions:")
    print("  ModularAI {}/{n} and {}/{n}".format(*same(first[0], again["modular"]), n=len(patients)))
    print("  {} {}/{n} and {}/{n}".format(args.label, *same(first[2], again["model"]), n=len(again["model"])))
    agree = [interview(modular(None, t, offline), p) == r for t, rows in ((MEASURED, first[0]), (estimated, first[1]))
             for p, r in zip(patients, rows)]
    print(f"Interviews where the services match the offline calculation: {sum(agree)}/{len(agree)}")
    print(f"Evidence trail: {API}/workspaces/{ws}/items\n{monotonic() - started:.0f} seconds")


if __name__ == "__main__":
    main()

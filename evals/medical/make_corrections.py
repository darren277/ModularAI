"""Have a language model write corrections to recorded answers, for read_corrections.py.

  python make_corrections.py --command "claude -p"
  python make_corrections.py --command "claude -p" --fresh   70 more, for scoring only, in corrections_new.json

Each case is an interview part way through: the answers recorded so far, one or two of them wrong, the question
now being asked, and a message that corrects the record. Some messages give the right answer and some only say
the record is wrong. A second request, which sees only the record and the message, marks what it changes as a
check. The 170 older cases chose how to read corrections, so only the fresh ones are a clean score.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from random import Random

from compare_patients import DATA, HERE, QUESTIONS, Model, best_question, update

BATCH = 10


def plan(fresh):
    if not fresh:
        return cases(23, 400, 500) + cases(24, 500, 570)
    return cases(25, 570, 640)


def cases(seed, start, end):
    rng, out = Random(seed), []
    for p in DATA["patients"][start:end]:
        kind, turns = rng.choice(["flip"] * 6 + ["two"] * 2 + ["drop"] * 2), rng.randint(2, 6)
        wrong = set(rng.sample(range(turns), 2 if kind == "two" else 1))
        odds, record = update(DATA["odds"], DATA["aged_50_or_over"], p["age"] >= 50), {}
        for n in range(turns):
            q = best_question(DATA, odds, record)
            record[q] = (q in p["yes"]) != (n in wrong)
            odds = update(odds, DATA["rates"][q], record[q])
        out.append(dict(id=p["id"], age=p["age"], kind=kind, record=record, asking=best_question(DATA, odds, record),
                        change={q: None if kind == "drop" else not record[q] for n, q in enumerate(record) if n in wrong}))
    return out


def show(row):
    return dict(recorded_so_far={QUESTIONS[q]: "yes" if y else "no" for q, y in row["record"].items()},
                question_now_on_screen=QUESTIONS[row["asking"]])


def write(model, rows):
    asks = {str(r["id"]): dict(show(r), must_correct=[
        f"{QUESTIONS[q]} The record says {'yes' if r['record'][q] else 'no'}. " + (
            "They say this was misread or that they never said it, without giving the right answer." if now is None else
            f"The truth is {'yes' if now else 'no'}.") for q, now in r["change"].items()]) for r in rows}
    prompt = (
        "You are helping test software with invented patients. A clinic's chat is asking a patient yes/no questions. For each "
        "case, the patient notices a mistake in what was recorded and, instead of answering the question on screen, types a "
        "message that corrects it. Write that message in their own everyday words, 3 to 35 words. Vary the tone, education and "
        "typing style a lot. Many should be short and blunt, and some should not say outright that it is a correction. Make "
        "clear which recorded answer they mean without copying its wording. Do not answer the question on screen and do not "
        f"mention any other symptom, illness or history.\n{json.dumps(asks)}\n\n"
        "Reply with only JSON mapping each case number to the message.")
    return model.ask(prompt, lambda r: r.keys() == asks.keys() and all(isinstance(t, str) and len(t) <= 500 for t in r.values()))


def check(model, rows):
    cases = {str(r["id"]): dict(recorded_so_far={q: [QUESTIONS[q], "yes" if y else "no"] for q, y in r["record"].items()},
                                question_now_on_screen=QUESTIONS[r["asking"]], message=r["text"]) for r in rows}
    prompt = (
        "In each case below a patient is part way through yes/no questions and types a message. For each, list the code of "
        "every recorded answer that the message changes, with yes or no if it gives the new answer, or withdrawn if it only "
        "says the record is wrong or was never said. Leave out recorded answers it does not change.\n"
        f"{json.dumps(cases)}\n\nReply with only JSON mapping each case number to an object of question code to yes, no or withdrawn.")
    return model.ask(prompt, lambda r: r.keys() == cases.keys() and all(
        q in QUESTIONS and v in ("yes", "no", "withdrawn") for found in r.values() for q, v in found.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--command", required=True)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    model, rows = Model(args.command), plan(args.fresh)

    def batch(i):
        part = rows[i:i + BATCH]
        for key, text in write(model, part).items():
            next(r for r in part if str(r["id"]) == key)["text"] = text
        for key, found in check(model, part).items():
            next(r for r in part if str(r["id"]) == key)["checked"] = {q: {"yes": True, "no": False}.get(v) for q, v in found.items()}
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(batch, range(0, len(rows), BATCH)))
    (HERE / ("corrections_new.json" if args.fresh else "corrections.json")).write_text(json.dumps(rows, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(rows)} corrections. The check agrees on {sum(r['checked'] == r['change'] for r in rows)} of them.")


if __name__ == "__main__":
    main()

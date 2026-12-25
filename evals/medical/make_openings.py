"""Have a language model write opening messages for synthetic patients, for read_openings.py.

  python make_openings.py --command "claude -p"
  python make_openings.py --command "claude -p" --fresh   80 more, for scoring only, in openings_new.json

Each opening gives the patient's age, their breathlessness and 0 to 4 of their other true answers, one of
them sometimes a denial. A second request, which sees only the message, marks what it settles as a check.
The first 40 openings chose how to read symptoms. The other 80 then showed that casual wording was not
understood, so they were used to fix that, and only the fresh ones are a clean score. Patients come from after
the first 40 in patients.json, so none of them are the ones medical_demo.py scores.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from random import Random

from compare_patients import DATA, HERE, QUESTIONS, Model

BATCH, TUNING = 10, 40


def plan(fresh):
    rng, out = Random(22 if fresh else 21), []
    for i, p in enumerate(DATA["patients"][300:380] if fresh else DATA["patients"][100:220]):
        yes = rng.sample(p["yes"], min(len(p["yes"]), rng.choice((0, 1, 2, 2, 3, 3, 4))))
        no = rng.sample([q for q in QUESTIONS if q not in p["yes"]], 1) if yes and rng.random() < .35 else []
        out.append(dict(id=p["id"], age=p["age"], sex=p["sex"], tuning=not fresh and i < TUNING,
                        told={**dict.fromkeys(yes, True), **dict.fromkeys(no, False)}))
    return out


def write(model, rows):
    asks = {str(r["id"]): dict(age=r["age"], sex=r["sex"], true_for_them=[QUESTIONS[q] for q, y in r["told"].items() if y],
                               not_true_for_them=[QUESTIONS[q] for q, y in r["told"].items() if not y]) for r in rows}
    prompt = (
        "You are helping test software with invented patients. For each one, write the first message they might type to a "
        "clinic's chat, in their own everyday words, 10 to 70 words. Vary the tone, education and typing style a lot.\n"
        "Every message must say they are short of breath or having trouble breathing, and give their age as a number. It must "
        "make every listed fact clear without copying the question's wording. It must not mention or hint at any other symptom, "
        "illness, habit or medical history, but may include harmless everyday detail. If nothing is listed, give only the "
        f"breathlessness, the age and everyday detail.\n{json.dumps(asks)}\n\n"
        "Reply with only JSON mapping each patient number to the message.")
    return model.ask(prompt, lambda r: r.keys() == asks.keys() and all(isinstance(t, str) and len(t) <= 900 for t in r.values()))


def check(model, rows):
    prompt = (
        "Each message below is from a patient. For each, list the code of every question that the message settles, with yes "
        "or no. Leave out questions it does not settle: do not guess or infer from what is merely typical.\n"
        f"Questions: {json.dumps(QUESTIONS)}\nMessages: {json.dumps({str(r['id']): r['text'] for r in rows})}\n\n"
        "Reply with only JSON mapping each message number to an object of question code to yes or no.")
    return model.ask(prompt, lambda r: r.keys() == {str(x["id"]) for x in rows} and all(
        q in QUESTIONS and v in ("yes", "no") for found in r.values() for q, v in found.items()))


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
            next(r for r in part if str(r["id"]) == key)["checked"] = {q: v == "yes" for q, v in found.items()}
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(batch, range(0, len(rows), BATCH)))
    (HERE / ("openings_new.json" if args.fresh else "openings.json")).write_text(json.dumps(rows, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    told = sum(len(r["told"]) for r in rows)
    print(f"{len(rows)} openings with {told} facts. The check found {sum(r['checked'].get(q) == y for r in rows for q, y in r['told'].items())} "
          f"of them, plus {sum(q not in r['told'] for r in rows for q in r['checked'])} that were not planned.")


if __name__ == "__main__":
    main()

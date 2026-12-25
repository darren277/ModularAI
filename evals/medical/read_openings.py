"""Score what ModularAI picks up from a patient's first message. Run make_openings.py first.

  python read_openings.py         the 80 fresh openings, for scoring
  python read_openings.py --old   80 that were used to fix how casual wording is understood

Sends each opening to the chat service in a new workspace, then works out offline how much the picked up
answers help the diagnosis, assuming every later question is answered correctly. Needs the full stack.
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from uuid import uuid4

from compare_patients import DATA, HERE, QUESTIONS, best_question

sys.path.insert(0, str(HERE.parents[1]))
import medical_demo as demo


def update(odds, rates, yes):
    new = {c: p * (rates[c] if yes else 1 - rates[c]) for c, p in odds.items()}
    return {c: p / sum(new.values()) for c, p in new.items()}


def diagnose(patient, heard, count):
    odds, asked = update(DATA["odds"], DATA["aged_50_or_over"], patient["age"] >= 50), []
    for q, yes in heard.items():
        odds, asked = update(odds, DATA["rates"][q], yes), [*asked, q]
    for _ in range(count):
        q = best_question(DATA, odds, asked)
        odds, asked = update(odds, DATA["rates"][q], q in patient["yes"]), [*asked, q]
    return max(odds, key=odds.get)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", action="store_true")
    name = "openings.json" if parser.parse_args().old else "openings_new.json"
    rows = [r for r in json.loads((HERE / name).read_text(encoding="utf-8")) if not r["tuning"]]
    patients = {p["id"]: p for p in DATA["patients"]}
    demo.load()

    def read(row):
        started = monotonic()
        result = demo.call(demo.LANGUAGE, "/ask", dict(workspace_id=demo.ws, conversation_id=str(uuid4()),
                                                       request_id=str(uuid4()), text=row["text"]))
        return result, monotonic() - started
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(read, rows))
    good = missed = 0
    heard = {}
    for row, (result, _) in zip(rows, results):
        if result["status"] != "asking":
            print(f"  Not started ({result.get('question')}): {row['text']}")
            continue
        if result["interview"]["age"] != row["age"]:
            print(f"  Age read as {result['interview']['age']}, not {row['age']}: {row['text']}")
        found = heard[row["id"]] = {f["question"]: f["read_as"] == "yes" for f in result["picked_up"]}
        for q, yes in found.items():
            good += row["checked"].get(q) == yes
            if row["checked"].get(q) != yes:
                kind = "Wrong way round" if q in row["checked"] else "Not in the message"
                truth = "true" if (q in patients[row["id"]]["yes"]) == yes else "false"
                print(f"  {kind}, {truth} for the patient: {QUESTIONS[q]} {yes} | {row['text']}")
    facts, picked = sum(len(r["checked"]) for r in rows), sum(map(len, heard.values()))
    times = sorted(s for _, s in results)
    print(f"{len(rows)} openings, {len(heard)} started. Picked up {good} of {facts} facts and {picked - good} wrong ones.")
    print(f"Seconds per opening, two at a time: typically {times[len(times) // 2]:.1f}, slowest {times[-1]:.1f}")
    for count in (0, 2, 4, 8):
        with_it, without = (sum(diagnose(patients[i], h if use else {}, count) == patients[i]["condition"]
                                for i, h in heard.items()) for use in (True, False))
        print(f"  After {count} questions: {with_it} right with the picked up answers, {without} without")


if __name__ == "__main__":
    main()

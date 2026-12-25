"""Score how ModularAI handles corrections to recorded answers. Run make_corrections.py first.

  python read_corrections.py         the 70 fresh cases, for scoring
  python read_corrections.py --old   the 170 that chose how to read corrections

Replays each interview through the chat service up to the correction, sends it, and compares the record with
what the independent check says was meant. It also checks that the belief is the one the corrected answers
would have given from the start.
"""
import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from uuid import uuid4

from compare_patients import DATA, HERE, QUESTIONS, update

sys.path.insert(0, str(HERE.parents[1]))
import medical_demo as demo


def run(row):
    conversation = str(uuid4())
    say = lambda text: demo.call(demo.LANGUAGE, "/ask", dict(workspace_id=demo.ws, conversation_id=conversation,
                                                             request_id=str(uuid4()), text=text))
    result = say(f"I'm {row['age']} and short of breath")
    for q, yes in row["record"].items():
        if result["question_id"] != q:
            raise SystemExit(f"Case {row['id']} asked {result['question_id']}, not {q}")
        result = say("yes" if yes else "no")
    started = monotonic()
    result = say(row["text"])
    # An unclear reply gets a request for a yes or no and leaves the record alone.
    record = {a["question"]: a["read_as"] == "yes" for a in result["answers"]} if "answers" in result else row["record"]
    odds = update(DATA["odds"], DATA["aged_50_or_over"], row["age"] >= 50)
    for q, yes in record.items():
        odds = update(odds, DATA["rates"][q], yes)
    off = max((abs(odds[c["condition"]] - c["probability"]) for c in result.get("likely", [])), default=0)
    return record, off, monotonic() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", action="store_true")
    name = "corrections.json" if parser.parse_args().old else "corrections_new.json"
    rows = json.loads((HERE / name).read_text(encoding="utf-8"))
    demo.load()
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, rows))
    counts = Counter()
    for row, (record, _, _) in zip(rows, results):
        want = {q: row["checked"].get(q, yes) for q, yes in row["record"].items()}
        now = {q: record.get(q) for q in want}
        extra = [q for q in want if q not in row["checked"] and now[q] != want[q]]
        if row["asking"] in record:
            kind = "taken as an answer to the question on screen"
        elif now == want:
            kind = "right"
        elif record == row["record"]:
            kind = "left alone and asked again"
        elif extra:
            kind = "changed something else"
        elif all(now[q] in (want[q], None) for q in want):
            kind = "removed the answer instead of changing it"
        else:
            kind = "partly or wrongly changed"
        counts[kind] += 1
        if kind != "right":
            say = lambda v: "removed" if v is None else "yes" if v else "no"
            print(f"  {kind}: {row['text']}")
            print("     " + "; ".join(f"{QUESTIONS.get(q)} was {say(row['record'].get(q))}, now {say(record.get(q))}, meant {say(want.get(q))}"
                                      for q in {**row["checked"], **dict.fromkeys(extra)}))
    print(f"{len(rows)} corrections: " + ", ".join(f"{n} {kind}" for kind, n in counts.most_common()) + ".")
    print(f"Largest difference from the belief the corrected answers give: {max(r[1] for r in results):.4f}")
    times = sorted(r[2] for r in results)
    print(f"Seconds per correction, four at a time: typically {times[len(times) // 2]:.1f}, slowest {times[-1]:.1f}")


if __name__ == "__main__":
    main()

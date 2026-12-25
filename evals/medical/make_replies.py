"""Have a language model write patient replies to the 32 questions, for read_replies.py.

  python make_replies.py --command "claude -p"
  python make_replies.py --command ... --out replies_new.json --avoid replies.json   a fresh set

Each question gets 4 plain and 4 roundabout replies meaning yes, and the same meaning no. A second
request, which sees each reply without its label, reads them all back as a check on the labels.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from random import Random

from compare_patients import HERE, QUESTIONS, Model

KINDS = {"plain_yes": True, "roundabout_yes": True, "plain_no": False, "roundabout_no": False}
EACH = 4


def write(model, codes, used):
    old = {q: [r["text"] for r in used if r["question"] == q] for q in codes}
    prompt = (
        "You are helping test software with invented patients. For each question below, write what different patients "
        "might say out loud in reply, in their own everyday words: varied ages, moods and levels of education, 4 to 25 "
        "words each, sometimes with extra detail. Every reply must clearly settle the question.\n"
        "- plain_yes and plain_no: a direct reply, not always opening with yes or no\n"
        "- roundabout_yes and roundabout_no: never use the words yes, yeah, no, nope or the question's own key words. "
        "The listener has to infer the answer\n"
        f"Write {EACH} replies of each of the 4 kinds for each question.\n{json.dumps({q: QUESTIONS[q] for q in codes})}\n\n"
        + (f"These were already used. Write clearly different ones:\n{json.dumps(old)}\n\n" if used else "") +
        f'Reply with only JSON: {{question code: {{"plain_yes": [{EACH} replies], "roundabout_yes": [...], '
        '"plain_no": [...], "roundabout_no": [...]}}')
    return model.ask(prompt, lambda r: all(len(r[q][k]) == EACH and all(isinstance(t, str) for t in r[q][k])
                                           for q in codes for k in KINDS))


def check(model, items):
    listing = {str(i): dict(question=QUESTIONS[r["question"]], reply=r["text"]) for i, r in items}
    prompt = ("Each item is a question to a patient and the patient's reply. Decide whether the reply means yes, no or "
              f"unclear.\n{json.dumps(listing)}\n\nReply with only JSON mapping each item number to yes, no or unclear.")
    return model.ask(prompt, lambda r: r.keys() == listing.keys() and set(r.values()) <= {"yes", "no", "unclear"})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--command", required=True)
    parser.add_argument("--out", default="replies.json")
    parser.add_argument("--avoid", help="an earlier set whose replies should not come back")
    args = parser.parse_args()
    model, codes = Model(args.command), list(QUESTIONS)
    used = json.loads((HERE / args.avoid).read_text(encoding="utf-8")) if args.avoid else []
    with ThreadPoolExecutor(3) as pool:
        written = {}
        for part in pool.map(lambda i: write(model, codes[i:i + 4], used), range(0, len(codes), 4)):
            written |= part
        # The first plain and first roundabout reply of each kind are for choosing the prompt, the rest for scoring.
        rows = [dict(question=q, yes=yes, roundabout=kind.startswith("r"), tuning=n == 0, text=text)
                for q in codes for kind, yes in KINDS.items() for n, text in enumerate(written[q][kind])]
        mixed = list(enumerate(rows))
        Random(5).shuffle(mixed)
        for part in pool.map(lambda i: check(model, mixed[i:i + 64]), range(0, len(mixed), 64)):
            for i, verdict in part.items():
                rows[int(i)]["checked"] = verdict
    (HERE / args.out).write_text(json.dumps(rows, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    odd = [r for r in rows if r["checked"] != ("yes" if r["yes"] else "no")]
    print(f"{len(rows)} replies, {len(odd)} where the check disagreed with the label")
    for r in odd:
        print(f"  meant {'yes' if r['yes'] else 'no'}, read as {r['checked']}: {QUESTIONS[r['question']][:60]} | {r['text']}")


if __name__ == "__main__":
    main()

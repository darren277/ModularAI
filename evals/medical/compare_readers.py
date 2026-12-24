"""Compare models at reading a fresh set of patient replies, with the rules fixed beforehand.

  python compare_readers.py --read "Qwen 0.5B"                     the stack's own model reads them
  python compare_readers.py --read "Qwen 1.5B" --host qwen15-test  another llama.cpp server on the same network
  python compare_readers.py                                        compare the saved readings, no Docker

replies_new.json comes from make_replies.py. Each model picks its prompt on the tuning replies in the
older replies.json. A reply counts as yes from 50%, and a reply read as 10% to 90% yes is asked again.
"""
import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from statistics import mean
from time import monotonic

from compare_patients import HERE, MEASURED
from read_replies import DRAWS, PROMPTS, draw, qwen, right

PATH = HERE / "readers.json"


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def read(label, host):
    tuning, new = [r for r in load("replies.json") if r["tuning"]], load("replies_new.json")
    tries = {name: qwen(name, tuning, host) for name in PROMPTS}
    scores = {name: right(tuning, [p >= .5 for p in t]) for name, t in tries.items()}
    best = max(scores, key=scores.get)
    started = monotonic()
    chances = qwen(best, new, host)
    saved = load(PATH.name) if PATH.exists() else {}
    saved[label] = dict(prompt=best, tuning={k: round(v, 3) for k, v in scores.items()},
                        seconds_per_reply=round((monotonic() - started) / len(new), 2), chances=chances)
    PATH.write_text(json.dumps(saved) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--read", metavar="LABEL")
    parser.add_argument("--host", default="language-model")
    args = parser.parse_args()
    if args.read:
        read(args.read, args.host)
    new, readers = load("replies_new.json"), load(PATH.name)
    print(f"{'replies read correctly':<24}{'all':>6}{'plain':>7}{'roundabout':>12}{'yes':>6}{'no':>6}{'unsure':>8}{'seconds':>9}  prompt")
    lines = []
    for label, r in readers.items():
        reads, unsure = [p >= .5 for p in r["chances"]], [.1 < p < .9 for p in r["chances"]]
        cells = [mean(a == x["yes"] for a, x in zip(reads, new) if keep(x)) for keep in (
            lambda x: True, lambda x: not x["roundabout"], lambda x: x["roundabout"], lambda x: x["yes"], lambda x: not x["yes"])]
        print(f"{label:<24}" + "".join(f"{c:>{w}.0%}" for c, w in zip([*cells, mean(unsure)], (6, 7, 12, 6, 6, 8)))
              + f"{r['seconds_per_reply']:>9}  {r['prompt']} {r['tuning']}")
        lines += [(label, (reads, (False, True), None)), (f"{label}, asks again when unsure", (reads, (False, True), unsure))]
    if len(readers) == 2:
        a, b = ([(p >= .5) == x["yes"] for p, x in zip(r["chances"], new)] for r in readers.values())
        print(f"Only the first is right on {sum(x and not y for x, y in zip(a, b))} replies, only the second on "
              f"{sum(y and not x for x, y in zip(a, b))}")
    print(f"\n{'diagnosis, average of ' + str(DRAWS) + ' draws':<40}{'4 questions':>24}{'8 questions':>24}")
    print(f"{'':<40}" + f"{'of 40':>8}{'all':>8}{'danger':>8}" * 2)
    with ProcessPoolExecutor(4) as pool:
        for name, source in [("perfect answers", None), *lines]:
            jobs = [[pool.submit(draw, new, MEASURED, source, asks, seed) for seed in range(DRAWS)] for asks in (4, 8)]
            cells = [[mean(x) for x in zip(*(j.result() for j in job))] for job in jobs]
            print(f"{name:<40}" + "".join(f"{x:>8.1f}{y:>8.0%}{z:>8.0%}" for x, y, z in cells))
    print("danger = dangerous conditions missed")


if __name__ == "__main__":
    main()

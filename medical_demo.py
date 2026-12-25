"""Interview synthetic patients about shortness of breath through ModularAI's chat service.

  python medical_demo.py                one interview, printed in full
  python medical_demo.py --patients 40  the same patients as evals/medical, scored

Research demo only. Not for real patients. Requires Python 3 and the local services. Each run
creates a new workspace. Patients answer with the invented replies in evals/medical/replies_new.json,
half plain and half roundabout, and with a plain one when asked to say yes or no.
"""
import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

WORKSPACE, LANGUAGE = (f"http://127.0.0.1:{p}" for p in (18080, 18082))
DATA, REPLIES = (json.loads((Path(__file__).parent / "evals" / "medical" / n).read_text(encoding="utf-8"))
                 for n in ("patients.json", "replies_new.json"))
PAIN = """pain pains painful hurt hurts hurting ache aches aching achy sore soreness stabbing sharp cramp cramps
tender burning""".split()
# Qwen takes trouble breathing for pain, so these two questions need words of their own in the first message.
NEEDS = {"E_53": PAIN, "E_220": ["breathe in", "breathing in", "breath in", "breaths in", "deep breath", "deep breaths",
                                 "big breath", "big breaths", "inhale", "inhaling", "inhales", "breathe deep",
                                 "breathe deeply", "breathing deeply"]}
PROFILE = dict(
    complaint="shortness of breath",
    terms=["short of breath", "shortness of breath", "breathless", "breathlessness", "out of breath", "can't breathe",
           "cannot breathe", "trouble breathing", "difficulty breathing", "hard to breathe", "struggling to breathe",
           "can't catch my breath"],
    conditions={c: dict(odds=p, dangerous=c in DATA["dangerous"]) for c, p in DATA["odds"].items()},
    at_least=dict(years=50, rates=DATA["aged_50_or_over"]),
    questions={q: dict(text=text, rates=DATA["rates"][q], **({"needs": NEEDS[q]} if q in NEEDS else {})) for q, text in DATA["questions"].items()}, ask=8,
    note="This is a research demo built on synthetic patients, not medical advice. "
         "If someone really is struggling to breathe, call emergency services now.")
ws = "medical-" + str(uuid4())


def call(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(base + path, data, {"Content-Type": "application/json"}), timeout=180) as r:
        return json.load(r)


def load():
    call(WORKSPACE, "/items", dict(id=str(uuid4()), workspace_id=ws, type="constraint.v1", source="medical-demo",
                                   data=dict(content=dict(interview_profile=PROFILE))))
    deadline = monotonic() + 45
    while not call(WORKSPACE, f"/workspaces/{ws}/interview-profiles"):
        if monotonic() > deadline:
            raise SystemExit("Timed out. Is the full stack running?")
        sleep(.25)


def interview(patient, show=False):
    rng, conversation, asks, again = Random(patient["id"]), str(uuid4()), [], 0

    def say(text):
        started = monotonic()
        result = call(LANGUAGE, "/ask", dict(workspace_id=ws, conversation_id=conversation, request_id=str(uuid4()), text=text))
        asks.append(monotonic() - started)
        if show:
            print(f"\nYou> {text}")
            for part in (result.get("explanation"), result.get("question")):
                if part:
                    print("  ", part)
        if result["status"] not in ("asking", "assessed"):
            raise SystemExit(f"Unexpected reply: {result}")
        return result
    result = say(f"I'm {patient['age']} and I'm really short of breath.")
    while result["status"] == "asking":
        q = result["question_id"]
        sure = result.get("rechecking", False)
        again += sure
        roundabout = not sure and rng.random() < .5
        result = say(rng.choice([r["text"] for r in REPLIES if (r["question"], r["yes"], r["roundabout"])
                                 == (q, q in patient["yes"], roundabout)]))
    misread = sum((a["read_as"] == "yes") != (a["question"] in patient["yes"]) for a in result["answers"])
    return dict(id=patient["id"], condition=patient["condition"], found=result["likely"][0]["condition"],
                probability=result["likely"][0]["probability"], misread=misread, again=again, seconds=asks,
                changed=len(result["interview"].get("fixed", [])))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--patients", type=int, default=1)
    count = parser.parse_args().patients
    load()
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda p: interview(p, count == 1), DATA["patients"][:count]))
    if count == 1:
        print(f"\nThis patient's condition in the data: {rows[0]['condition']}")
    else:
        risky = [r for r in rows if r["condition"] in DATA["dangerous"]]
        times = sorted(t for r in rows for t in r["seconds"])
        print(f"Right: {sum(r['found'] == r['condition'] for r in rows)} of {count}. "
              f"Dangerous conditions missed: {sum(r['found'] != r['condition'] for r in risky)} of {len(risky)}.")
        print(f"Replies misread: {sum(r['misread'] for r in rows)} of {count * PROFILE['ask']}. Asked again: {sum(r['again'] for r in rows)}. "
              f"Taken for corrections: {sum(r['changed'] for r in rows)}.")
        print(f"Seconds per turn with 4 interviews at once: typically {times[len(times) // 2]:.1f}, slowest {times[-1]:.1f}.")
        for (condition, found), n in Counter((r["condition"], r["found"]) for r in rows if r["found"] != r["condition"]).items():
            print(f"  {n} x {condition} taken for {found}")
    print(f"\nTry it yourself: python chat.py --workspace {ws}\nStart with: I'm 45 and I'm short of breath")


if __name__ == "__main__":
    main()

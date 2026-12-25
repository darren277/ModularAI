"""Do the running services agree with compare_outreach.py, and can each choice be traced to its evidence?

  python live_check.py              40 unseen contacts, needs the stack's reasoning and decision services

Each contact goes in as an observation, the Bayesian service works out the chance of a sale, and the
decision service weighs it against the cost. That choice is stored as a plan linked to the belief.
Then every plan is followed back to its evidence, and its chance worked out again from that alone.
"""
import json
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

import numpy as np

from compare_outreach import COST, NAMES, chance, everything, fit_network, split

API, PEOPLE, VALUE, PAST = "http://127.0.0.1:18080", 40, 50, 6400
BUYS, CALL = "buys", "call this person"
DECIDE = ("import sys,json\nfrom optimization import Problem,optimize\n"
          "print(json.dumps([optimize(Problem(**p)) for p in json.load(sys.stdin)]))")


def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(API + path, data, {"Content-Type": "application/json"}), timeout=60) as r:
        return json.load(r)


def submit(ws, kind, content, parents=()):
    key = str(uuid4())
    call("/items", dict(id=key, workspace_id=ws, type=kind, source="outreach",
                        data=dict(content=content, derived_from=list(parents))))
    return key


def item(ws, key):
    return call(f"/workspaces/{ws}/items/{key}")["event"]


def request(net, person):
    variables = {BUYS: {"type": "binary", "probability_true": net["odds"]}}
    for j, name in enumerate(NAMES):
        up = net["parent"][j]
        rows = [{"when": {BUYS: bool(b)} | ({} if v is None else {NAMES[up]: bool(v)}),
                 "probability_true": float(net["table"][j, b, v])}
                for b in (1, 0) for v in ((None,) if up is None else (1, 0))]
        variables[name] = {"type": "binary", "parents": [BUYS] + ([] if up is None else [NAMES[up]]),
                           "conditional_probabilities": rows}
    return dict(model_type="bayesian_network", variables=variables, query=[BUYS],
                evidence={n: bool(v) for n, v in zip(NAMES, person)})


def believe(ws, content):
    key = submit(ws, "observation.v1", dict(inference=content))
    belief = str(uuid5(NAMESPACE_URL, f"modularai:inference:v1:{ws}:{key}"))
    deadline = monotonic() + 60
    while monotonic() < deadline:
        try:
            return belief, item(ws, belief)["data"]["content"]["result"]["posterior"][BUYS]["true"]
        except HTTPError as error:
            if error.code != 404:
                raise
        sleep(.1)
    raise SystemExit(f"No belief in {ws}. Is the stack running?")


def trace(ws, plan):
    """Uses only what the workspace saved."""
    plan = item(ws, plan)
    belief = item(ws, plan["data"]["derived_from"][0])
    source = item(ws, belief["data"]["derived_from"][0])
    saved = source["data"]["content"]["inference"]
    evidence, start = saved["evidence"], saved["variables"][BUYS]["probability_true"]
    reasons = {}
    for name, v in saved["variables"].items():
        if name != BUYS:
            p = {r["when"][BUYS]: r["probability_true"] for r in v["conditional_probabilities"]
                 if all(evidence[k] == x for k, x in r["when"].items() if k != BUYS)}
            yes, no = (p[True], p[False]) if evidence[name] else (1 - p[True], 1 - p[False])
            reasons[name if evidence[name] else "not: " + name] = yes / no
    odds = start / (1 - start) * math.prod(reasons.values())
    return dict(chance=odds / (1 + odds), start=start, reasons=reasons,
                choice=plan["data"]["content"]["decision"]["recommendation"])


def main():
    data, y = everything()
    pool, test = split(len(y))
    past = np.random.default_rng(0).choice(pool, PAST, replace=False)
    net = fit_network(data["found"][past], y[past], True)
    people = data["found"][test[:PEOPLE]]
    ours = chance(net, people)
    ws = "outreach-" + str(uuid4())
    began = monotonic()
    with ThreadPoolExecutor(3) as jobs:
        beliefs = list(jobs.map(lambda p: believe(ws, request(net, p)), people))
    action = dict(name=CALL, cause=BUYS, cost=COST, if_present=float(VALUE), if_absent=0.0)
    problems = [dict(budget=COST, actions=[action], probabilities={BUYS: p}) for _, p in beliefs]
    done = subprocess.run(["docker", "exec", "-i", "modularai-optimal-1", "python", "-c", DECIDE],
                          input=json.dumps(problems), capture_output=True, text=True, check=True, timeout=120)
    choices = json.loads(done.stdout.strip().splitlines()[-1])
    plans = [submit(ws, "plan.v1", dict(decision=c), [b]) for c, (b, _) in zip(choices, beliefs)]
    seconds = monotonic() - began
    traces = [trace(ws, p) for p in plans]
    result = dict(
        workspace=ws, people=PEOPLE, past_calls=PAST, seconds=round(seconds, 1),
        largest_gap_from_script=max(abs(a - b) for a, (_, b) in zip(ours, beliefs)),
        largest_gap_from_trace=max(abs(t["chance"] - b) for t, (_, b) in zip(traces, beliefs)),
        same_choice=int(sum((t["choice"] == CALL) == (p * VALUE > COST) for t, p in zip(traces, ours))),
        called=sum(t["choice"] == CALL for t in traces))
    print(json.dumps(result, indent=1))
    best = max(range(PEOPLE), key=lambda i: ours[i])
    t = traces[best]
    example = dict(chance=round(t["chance"], 3), starting_chance=round(t["start"], 3), choice=t["choice"],
                   reasons={k: round(v, 2) for k, v in sorted(t["reasons"].items(), key=lambda r: -abs(math.log(r[1])))[:6]})
    print("Most promising contact. Each reason multiplies the odds of a sale:\n" + json.dumps(example, indent=1))
    (Path(__file__).parent / "live_check.json").write_text(
        json.dumps(result | dict(example=example), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

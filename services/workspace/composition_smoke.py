"""Exercise selected fact -> observation -> symbolic reflection -> Julia belief."""
import json
import sys
import time
from math import isclose, prod
from urllib.request import Request, urlopen
from uuid import uuid4

from reasoner import recall, reason, recommend
from workspace import Item

ws = "composition-" + str(uuid4())
effect = "excess vibration"
leak = 0.02
params = {"bearing failure": (0.05, 0.9), "misalignment": (0.12, 0.7), "imbalance": (0.08, 0.6)}


def api(event=None):
    path = "/items" if event else f"/workspaces/{ws}/items"
    body = json.dumps(event).encode() if event else None
    req = Request("http://localhost:8000" + path, body, {"Content-Type": "application/json"})
    with urlopen(req, timeout=10) as r:
        return json.load(r)


def submit(kind, content):
    key = str(uuid4())
    api(dict(id=key, workspace_id=ws, source="demo", type=kind, data={"content": content}))
    return key


def wait(count):
    for _ in range(240):
        rows = api()
        if len(rows) >= count and all(r["status"] == "selected" for r in rows):
            return {r["event"]["id"]: r["event"] for r in rows}
        time.sleep(0.25)
    raise AssertionError([(r["status"], r["event"]["type"]) for r in rows])


facts = [submit("fact.v1", {"triple": dict(subject=name, predicate="causes", object=effect),
                           "noisy_or": dict(prior=p, strength=s)}) for name, (p,s) in params.items()]
wait(3)
observation = {"entity": "machine-42", "explain": {"effect": effect, "leak": leak}}
obs = submit("observation.v1", observation)
events = wait(6)
reflection, = [e for e in events.values() if e["type"] == "reflection.v1"]
belief, = [e for e in events.values() if e["type"] == "belief.v1"]
assert reflection["source"] == "ontological_memory"
assert set(reflection["data"]["derived_from"]) == {obs, *facts}
assert belief["source"] == "bayesian" and belief["data"]["derived_from"] == [reflection["id"]]
output = belief["data"]["content"]
posterior = output["result"]["posterior"]
# Independent closed-form check, without using the network generator.
evidence = 1 - (1-leak) * prod(1-p*s for p,s in params.values())
for name, (p,s) in params.items():
    other = prod(1-a*b for k,(a,b) in params.items() if k != name)
    expected = p * (1 - (1-leak)*(1-s)*other) / evidence
    assert isclose(posterior[name]["true"], expected)
assert output["ranking"] == ["misalignment", "imbalance", "bearing failure"]
recall(Item.model_validate(events[obs]))
reason(Item.model_validate(reflection))
assert len(api()) == 6
print("Passed", ws, posterior, flush=True)

if "--decision" in sys.argv:
    actions = [
        dict(name="Check alignment", cause="misalignment", cost=70, if_present=500, if_absent=0),
        dict(name="Check balance", cause="imbalance", cost=20, if_present=300, if_absent=0),
        dict(name="Inspect bearing", cause="bearing failure", cost=40, if_present=300, if_absent=0),
    ]
    for i, (budget, expected) in enumerate([(50, "Check balance"), (100, "Check alignment"),
                                            (10, None)], start=1):
        key = submit("observation.v1", {**observation, "decision": dict(budget=budget, actions=actions)})
        count = 6 + 4*i
        batch = wait(count)
        plan, = [e for e in batch.values() if e["type"] == "plan.v1" and key in e["data"]["derived_from"]]
        assert plan["source"] == "optimal"
        parent = batch[plan["data"]["derived_from"][0]]
        assert parent["data"]["content"]["result"]["posterior"] == posterior
        decision = plan["data"]["content"]["decision"]
        assert decision["solver"] == "pulp_cbc" and decision["status"] == "optimal"
        assert decision["recommendation"] == expected
        best = max([0] + [posterior[a["cause"]]["true"] * a["if_present"] - a["cost"]
                          for a in actions if a["cost"] <= budget])
        assert abs(decision["expected_net"] - best) < 1e-6
        recommend(Item.model_validate(parent))
        assert len(api()) == count
        print(ws, budget, expected, decision["expected_net"], flush=True)

ws = "missing-" + str(uuid4())
submit("fact.v1", {"triple": dict(subject="unknown source", predicate="causes", object=effect)})
wait(1)
submit("observation.v1", observation)
events = wait(3)
gap, = [e for e in events.values() if e["type"] == "reflection.v1"]
plan = gap["data"]["content"]["noisy_or"]
assert plan["status"] == "needs_parameters" and plan["missing"] == ["unknown source"]
reason(Item.model_validate(gap))
assert len(api()) == 3
print("Missing inputs handled", ws)

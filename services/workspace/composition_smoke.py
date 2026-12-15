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
    path = "/items" if event else f"/workspaces/{ws}/items?limit=200"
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

if "--simulation" in sys.argv:
    from reasoner import imagine
    baseline = len(api())
    for i, (delay, expected) in enumerate([(1, "Alignment"), (22, "Balance")], 1):
        common = dict(loss=800, mean_time_to_loss=12, duration=[1, 3],
                      effectiveness=0.9, disruption_per_time=4, cost=30)
        scenario = dict(horizon=24, trials=2000, seed=42, actions=[
            dict(**common, name="Alignment", cause="misalignment", delay=delay),
            dict(**common, name="Balance", cause="imbalance", delay=1)])
        key = submit("observation.v1", {**observation, "simulation": dict(budget=100, scenario=scenario)})
        count = baseline + 5*i
        batch = wait(count)
        plan, = [e for e in batch.values() if e["type"] == "plan.v1" and key in e["data"]["derived_from"]]
        prediction = batch[plan["data"]["derived_from"][0]]
        assert prediction["type"] == "prediction.v1" and prediction["source"] == "forward_simulation"
        parent = batch[prediction["data"]["derived_from"][0]]
        assert parent["data"]["content"]["result"]["posterior"] == posterior
        result = plan["data"]["content"]["decision"]
        assert result["recommendation"] == expected
        for opt in prediction["data"]["content"]["simulation"]["estimates"]:
            if opt["name"] == expected:
                p = posterior[opt["cause"]]["true"]
                net = p * opt["if_present"] + (1-p) * opt["if_absent"] - opt["cost"]
                assert abs(result["expected_net"] - net) < 1e-6
        imagine(Item.model_validate(parent))
        recommend(Item.model_validate(prediction))
        assert len(api()) == count
        print(ws, delay, expected, result["expected_net"], flush=True)

if "--routing" in sys.argv:
    from reasoner import imagine
    from urllib.error import HTTPError

    action = dict(name="Alignment", cause="misalignment", cost=30)
    scenario = dict(horizon=24, trials=2000, seed=42, actions=[
        dict(**action, loss=800, mean_time_to_loss=12, duration=[1, 3],
             effectiveness=0.9, disruption_per_time=4, delay=1)])
    direct = dict(budget=100, actions=[dict(**action, if_present=500, if_absent=0)])
    request = dict(**observation, simulation=dict(budget=100, scenario=scenario))
    try:
        submit("observation.v1", dict(**request, executive=dict(
            mode="adaptive", direct=dict(direct, budget=101))))
    except HTTPError as error:
        assert error.code == 422
    else:
        raise AssertionError("Accepted mismatched budgets")

    count = len(api())
    for mode, limit, threshold, alternative, expected, size in [
        ("adaptive", 1, 0, direct, "stop", 2),
        ("adaptive", 2, 0, direct, "stop", 3),
        ("adaptive", 3, 0, None, "simulate", 4),
        ("adaptive", 3, 0, direct, "optimize", 4),
        ("adaptive", 4, 1, direct, "optimize", 4),
        ("adaptive", 4, 0, direct, "simulate_then_optimize", 5),
        ("shadow", 4, 1, direct, "simulate_then_optimize", 5),
    ]:
        policy = dict(mode=mode, max_stages=limit, direct=alternative,
                      simulation_uncertainty=threshold)
        key = submit("observation.v1", dict(**request, executive=policy))
        count += size
        batch = wait(count)
        parent = key
        kinds = ["reflection.v1"]
        if limit > 1:
            kinds.append("belief.v1")
        if expected.startswith("simulate"):
            kinds.append("prediction.v1")
        if expected.endswith("optimize"):
            kinds.append("plan.v1")
        for kind in kinds:
            event, = [e for e in batch.values() if e["type"] == kind
                      and e["data"]["derived_from"][0] == parent]
            parent = event["id"]
            if kind in ("reflection.v1", "belief.v1"):
                audit = event["data"]["content"]["routing"]
            model = Item.model_validate(event)
            if kind == "reflection.v1":
                reason(model)
            if kind == "belief.v1":
                imagine(model)
            recommend(model)
        assert audit["selected"] == expected and len(api()) == count
        if mode == "shadow":
            assert audit["proposed"] == "optimize"
        print(ws, limit, audit, flush=True)

ws = "missing-" + str(uuid4())
submit("fact.v1", {"triple": dict(subject="unknown source", predicate="causes", object=effect)})
wait(1)
submit("observation.v1", observation)
events = wait(3)
gap, = [e for e in events.values() if e["type"] == "reflection.v1"]
plan = gap["data"]["content"]["noisy_or"]
assert plan["status"] == "needs_parameters" and plan["missing"] == ["unknown source"]
reason(Item.model_validate(gap))
assert len([r for r in api() if r["event"]["type"] != "goal.v1"]) == 3
print("Missing inputs handled", ws)

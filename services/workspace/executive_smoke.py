"""Live policy comparison in a fresh workspace. Only local fixture reads."""
import json
import time
from urllib.request import Request, urlopen
from uuid import uuid4

ws = "executive-" + str(uuid4())
base = "/workspaces/" + ws
print(base, flush=True)


def api(path, data=None):
    req = Request("http://localhost:8000" + path, json.dumps(data).encode() if data else None,
                  {"Content-Type": "application/json"})
    with urlopen(req, timeout=15) as response:
        return json.load(response)


def wait(fn):
    for _ in range(200):
        result = fn()
        if result:
            return result
        time.sleep(.25)
    raise AssertionError("Timeout waiting for " + base)


def review(effect, field, value):
    return wait(lambda: next((r["review"]["data"]["content"]
                              for r in api(base + "/metacognition")["attempts"]
                              if r["review"] and r["forecast"]["effect"] == effect
                              and r["review"]["data"]["content"][field] == value), None))


def investigate(effect, providers, budget=1, **policy):
    for provider, p in providers:
        api(base + "/sources", dict(id=str(uuid4()), effect=effect, cause="fault", provider=provider,
            cost=1, calibration=None if p is None else dict(prior=p, strength=0.8)))
    request = dict(budget=budget, hypotheses={"*": [.5, .5]})
    if policy:
        request["regulation"] = policy
    obs = dict(id=str(uuid4()), workspace_id=ws, type="observation.v1", source="demo",
               data={"content": {"explain": {"effect": effect, "leak": 0}, "acquisition": request}})
    api("/items", obs)
    api("/items", obs)
    result = wait(lambda: next((r["data"]["content"] for r in api(base+"/investigations")
                              if r["data"]["content"]["effect"] == effect), None))
    assert result["spent"] == sum(t["cost"] for t in result["trials"]) <= budget
    print(effect, result["spent"], [t["provider"] for t in result["trials"]], flush=True)
    return result


for effect in ["gap1", "gap2"]:
    history = investigate(effect, [("archive", 0)])
    assert "executive" not in history
    assert review(effect, "retry_status", "blocked")["attributed"]

offers = [("archive", 0), ("alternative", .2)]
shadow = investigate("preview", offers, mode="shadow")
step = shadow["executive"]["decisions"][0]
assert step["action"] == "switch" and step["executed"] == step["baseline"]
assert shadow["trials"][0]["provider"] == "archive"
review("preview", "retry_status", "blocked")
live = investigate("live", offers, mode="adaptive")
step = live["executive"]["decisions"][0]
assert step["action"] == "switch" and step["executed"] == step["proposed"]
assert live["trials"][0]["provider"] == "alternative"
review("live", "retry_status", "belief_produced")

stop = investigate("stop", [("new", .2)], mode="adaptive", min_gain_per_cost=.75)
assert stop["spent"] == 0 and stop["executive"]["decisions"][0]["stop_reason"] == "below_gain_threshold"
single = investigate("unverified", [("archive", .3)], mode="adaptive")
assert single["spent"] == 0 and single["executive"]["decisions"][0]["stop_reason"] == "no_affordable_corroboration"

pair = [("a", .1), ("b", .1)]
agreement = investigate("agreement", pair, 2, mode="adaptive", verification="always")
assert agreement["status"] == "retrieved" and len(agreement["trials"]) == 2
review("agreement", "retry_status", "belief_produced")
conflict = investigate("conflict", [("a", .1), ("b", .2)], 2, mode="adaptive", verification="always")
assert conflict["status"] == "incomplete" and conflict["spent"] == 2
assert review("conflict", "selection", "disagreement")["advice"] == "request_independent_adjudication"
assert api(base + "/goals/" + conflict["goal_id"] + "/tree")["status"] == "active"
miss = investigate("miss", [("a", None), ("b", .2)], 2, mode="adaptive", verification="always")
assert miss["status"] == "incomplete"
review("miss", "selection", "unconfirmed")
assert not any(row["event"]["type"] == "fact.v1" and
               row["event"]["data"]["content"]["triple"]["object"] in ("miss", "conflict")
               for row in api(base+"/items"))

# Even with the verification gate disabled, the observed yield changes the ranking.
discount = investigate("discount", offers, mode="adaptive", verification="never")
assert discount["executive"]["decisions"][0]["action"] == "switch"
assert discount["trials"][0]["provider"] == "alternative"
assert next(b for b in discount["offers"] if b["provider"] == "archive")["assessment"]["weight"] == .25
assert conflict["executive"]["stop_reason"] == "request_independent_adjudication"
assert len(api(base+"/investigations")) == 10
print("Passed", base+"/investigations")

"""Live regression test for both Julia models and selected-event replay."""
import json
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from reasoner import reason
from workspace import Item

base = "http://localhost:8000"
ws = "reasoning-" + str(uuid4())


def api(path, payload=None):
    body = json.dumps(payload).encode() if payload else None
    with urlopen(Request(base + path, body, {"Content-Type": "application/json"}), timeout=15) as r:
        return json.load(r)


models = api("/capabilities")[0]["models"]
assert {"beta_bernoulli", "bayesian_network"} <= set(models)
beta = dict(model_type="beta_bernoulli", alpha=8, beta=2, successes=1, failures=1)
network = dict(model_type="bayesian_network", variables={
    "fault": dict(type="binary", probability_true=0.05),
    "vibration": dict(type="binary", parents=["fault"], conditional_probabilities=[
        dict(when={"fault": True}, probability_true=0.9),
        dict(when={"fault": False}, probability_true=0.1)])},
    query=["fault"], evidence={"vibration": True})

expected = {}
for model, score, probability in [(beta, 0, None), (network, 1, 9/28), (beta, 1, 0.75)]:
    event = dict(id=str(uuid4()), workspace_id=ws, source="demo", type="observation.v1",
                 data=dict(salience=score, content={"inference": model}))
    api("/items", event)
    if probability:
        expected[event["id"]] = probability

for _ in range(120):
    rows = api(f"/workspaces/{ws}/items")
    if len(rows) >= 5 and all(r["status"] != "pending" for r in rows):
        break
    time.sleep(0.5)
assert len(rows) == 5 and sum(r["status"] == "deferred" for r in rows) == 1
for row in rows:
    item = row["event"]
    if item["type"] == "belief.v1":
        assert item["source"] == "bayesian" and row["status"] == "selected"
        parent, = item["data"]["derived_from"]
        assert abs(item["data"]["probability"] - expected.pop(parent)) < 1e-10
    elif row["status"] == "selected":
        reason(Item.model_validate(item))
assert not expected and len(api(f"/workspaces/{ws}/items")) == 5
print("Passed", ws)

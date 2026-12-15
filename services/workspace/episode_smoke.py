"""Close a synthetic episode and verify transfer, isolation and idempotence."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ws = "experience-" + str(uuid4())
root = f"/workspaces/{ws}/episodes"


def api(path, body=None, status=200):
    req = Request("http://localhost:8000" + path, json.dumps(body).encode() if body else None,
                  {"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=15) as r:
            assert r.status == status
            return json.load(r)
    except HTTPError as error:
        if error.code != status:
            raise AssertionError(error.read())
        return None


def submit(kind, content):
    key = str(uuid4())
    api("/items", dict(id=key, workspace_id=ws, type=kind, source="demo", data={"content": content}))
    return key


def until(test):
    for _ in range(180):
        result = test()
        if result:
            return result
        time.sleep(0.25)
    raise AssertionError("Timed out waiting for workspace")


effect = "excess vibration"
for cause,p,s in [("misalignment",0.12,0.7), ("imbalance",0.08,0.6)]:
    submit("fact.v1", {"triple": dict(subject=cause, predicate="causes", object=effect),
                       "noisy_or": dict(prior=p, strength=s)})
until(lambda: sum(r["status"] == "selected" for r in api(f"/workspaces/{ws}/items")) == 2)
common = dict(loss=800, mean_time_to_loss=12, duration=[1,3], delay=1,
              effectiveness=0.9, disruption_per_time=4, cost=30)
scenario = dict(horizon=24, trials=2000, seed=42, actions=[
    dict(**common, name="Alignment", cause="misalignment"),
    dict(**common, name="Balance", cause="imbalance")])


def forecast(cohort, expected, failures):
    old = len(api(root))
    key = submit("observation.v1", {"explain": dict(effect=effect, leak=0.02),
        "simulation": dict(budget=100, scenario=scenario,
                           learning=dict(cohort=cohort, prior_weight=1))})
    until(lambda: len(api(root)) == old + 1)
    episode = api(root)[0]
    assert episode["recommended"] == expected and not episode["closed_at"], episode
    path = root + "/" + episode["plan_id"]
    events = [row["event"] for row in api(path)]
    assert key in {e["id"] for e in events}
    assert [e["type"] for e in events][-5:] == [
        "observation.v1","reflection.v1","belief.v1","prediction.v1","plan.v1"]
    audit = events[-2]["data"]["content"]["simulation"]["learning"]["actions"]
    assert audit[0]["failures"] == failures and audit[0]["successes"] == 0
    assert audit[0]["effective_probability"] == 0.9 / (1 + failures)
    assert audit[1]["effective_probability"] == 0.9
    print(ws, path, expected, audit, flush=True)
    return path


first = forecast("line-1", "Alignment", 0)
report = dict(id=str(uuid4()), source="synthetic", action="Alignment",
              actual_net=-38, verified_effective=False)
post = first + "/outcome"
api(post.replace(ws, ws + "-other"), report, 404)
api(post, {**report, "action": "Not evaluated"}, 422)
api(post, {**report, "action": None}, 422)
answer = api(post, report)
assert api(post, report) == answer
api(post, {**report, "id":str(uuid4())}, 409)
assert api(first)[-1]["event"]["id"] == report["id"]
comparison = api(root)[0]["outcome"]
assert comparison["net_error"] == -38 - comparison["expected_net"]
second = forecast("line-1", "Balance", 1)
api(second + "/outcome", dict(id=str(uuid4()), source="synthetic", action="Alignment", actual_net=70))
assert not api(root)[0]["outcome"]["eligible"]
forecast("line-1", "Balance", 1)
forecast("line-2", "Alignment", 0)
print("Passed", root)

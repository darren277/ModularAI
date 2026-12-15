"""Run in the workspace API with the simulation profile enabled."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ws = "goals-" + str(uuid4())
root = f"/workspaces/{ws}"
goals = root + "/goals"
effect = "excess vibration"


def api(path, data=None, method=None, expected=200):
    req = Request("http://localhost:8000" + path, json.dumps(data).encode() if data else None,
                  {"Content-Type": "application/json"}, method=method)
    try:
        with urlopen(req, timeout=10) as response:
            assert response.status == expected
            return json.load(response)
    except HTTPError as exc:
        if exc.code != expected:
            raise AssertionError(exc.read())


def until(check):
    for _ in range(200):
        result = check()
        if result:
            return result
        time.sleep(0.25)
    raise AssertionError("Workspace timeout")


def submit(kind, content, score=1, workspace=ws):
    key = str(uuid4())
    api("/items", dict(id=key, workspace_id=workspace, source="demo", type=kind,
                       data=dict(content=content, relevance=score, salience=score)))
    return until(lambda: next((r for r in api(f"/workspaces/{workspace}/items")
                               if r["event"]["id"] == key and r["status"] != "pending"), None))


request = dict(explain=dict(effect=effect, leak=0.02))
assert submit("observation.v1", request, 0.3)["status"] == "deferred"
goal = dict(id=str(uuid4()), title="Confirm an effective alignment", effect=effect,
            importance=1, verified_success=dict(action="Alignment", cause="misalignment"))
path = goals + "/" + goal["id"]
assert api(goals, goal)["priority"] == 0.75
assert api(goals, goal)["version"] == 1
api(goals, {**goal, "title": "conflict"}, expected=409)
assert api(goals.replace(ws, ws+"-other")) == []
assert submit("observation.v1", request, 0.3, ws+"-other")["status"] == "deferred"
api(path, dict(version=1, operation="advance"), "PATCH", 409)
api(path, dict(version=1, operation="pause"), "PATCH")
api(path, dict(version=1, operation="resume"), "PATCH", 409)
assert submit("observation.v1", request, 0.3)["status"] == "deferred"
api(path, dict(version=2, operation="resume"), "PATCH")
second = dict(id=str(uuid4()), title="Inspect vibration", effect=effect, importance=0.4,
              deadline="2020-01-01T00:00:00Z", target=2)
assert api(goals, second)["priority"] == 0.4
assert api(goals)[0]["id"] == goal["id"]
cause = "misalignment"
submit("fact.v1", dict(triple=dict(subject=cause, predicate="causes", object=effect),
                      noisy_or=dict(prior=0.12, strength=0.7)))
action = dict(name="Alignment", cause=cause, loss=800, mean_time_to_loss=12,
              duration=[1,3], delay=1, effectiveness=0.9, disruption_per_time=4, cost=30)
scenario = dict(horizon=24, trials=200, seed=42, actions=[action])
obs = submit("observation.v1", {**request, "simulation": dict(budget=100, scenario=scenario,
             learning=dict(cohort="demo", prior_weight=10))}, 0.3)
assert obs["status"] == "selected" and abs(obs["score"] - 0.525) < 1e-9
assert obs["attention"]["goal"]["id"] == goal["id"]
episode = until(lambda: api(root + "/episodes"))[0]
assert episode["recommended"] == "Alignment"
assert api(goals)[0]["progress"] == 0
report = dict(id=str(uuid4()), source="synthetic", action="Alignment", actual_net=250,
              verified_effective=True)
endpoint = root + "/episodes/" + episode["plan_id"] + "/outcome"
assert api(endpoint, report) == api(endpoint, report)
agenda = api(goals)
assert agenda[1]["status"] == "completed" and agenda[1]["version"] == 4
assert submit("observation.v1", request, 0.3)["status"] == "deferred"
manual = goals + "/" + second["id"]
assert api(manual, dict(version=1, operation="advance"), "PATCH")["priority"] == 0.2
assert api(manual, dict(version=2, operation="reprioritize", importance=1), "PATCH")["priority"] == 0.5
assert api(manual, dict(version=3, operation="cancel"), "PATCH")["priority"] == 0
print("Passed", goals, episode["plan_id"])

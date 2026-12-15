"""Run inside the API container with the memory and reasoning profiles."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ws = "tree-" + str(uuid4())
root = f"/workspaces/{ws}"
goals = root + "/goals"
effect = "vibration"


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


def wait(check):
    for _ in range(180):
        result = check()
        if result:
            return result
        time.sleep(0.25)
    raise AssertionError(api(goals))


def submit(kind, content, score=1):
    key = str(uuid4())
    item = dict(id=key, workspace_id=ws, source="demo", type=kind,
                data=dict(content=content, relevance=score, salience=score))
    api("/items", item)
    api("/items", item)
    return wait(lambda: next((r for r in api(root + "/items")
                              if r["event"]["id"] == key and r["status"] != "pending"), None))


def fact(cause, calibrated=False, score=1, inverse=False):
    triple = dict(subject=cause, predicate="causes", object=effect)
    if inverse:
        triple = dict(subject=effect, predicate="caused_by", object=cause)
    content = {"triple": triple}
    if calibrated:
        content["noisy_or"] = dict(prior=0.1, strength=0.8)
    return submit("fact.v1", content, score)


def patch(key, version, op, expected=200):
    return api(goals + "/" + key, dict(version=version, operation=op), "PATCH", expected)


fact("imbalance")
fact("misalignment")
submit("observation.v1", {"explain": dict(effect=effect, leak=0.05)})
parent, = [g for g in wait(lambda: api(goals)) if g["kind"] == "acquire_evidence"]
tree = goals + "/" + parent["id"] + "/tree"
assert len(api(tree)["subgoals"]) == 2
api(tree.replace(ws, ws+"-other"), expected=404)
patch(parent["id"], 1, "advance", 409)
patch(parent["children"][0], 1, "advance", 409)
assert fact("unrelated", True, 0.3)["status"] == "deferred"
assert fact("imbalance", True, 0.3)["status"] == "selected"
assert api(tree)["progress"] == 1
assert not any(r["event"]["type"] == "belief.v1" for r in api(root + "/items"))
patch(parent["id"], 2, "pause")
fact("misalignment", True, inverse=True)
assert api(tree)["progress"] == 1
patch(parent["id"], 3, "resume")
assert api(tree)["status"] == "completed"
belief = wait(lambda: next((r["event"] for r in api(root + "/items")
                            if r["event"]["type"] == "belief.v1"), None))
assert set(belief["data"]["content"]["ranking"]) == {"imbalance", "misalignment"}
fact("imbalance", True)
assert sum(r["event"]["source"] == "goals.retry" for r in api(root + "/items")) == 1
print("Recovered", tree, flush=True)


def goal(title):
    return dict(id=str(uuid4()), title=title, effect=effect, importance=0.8)


main, a, b, c = map(goal, ["Prepare inspection", "Gather data", "Review", "Measure"])
api(goals, main)
path = goals + "/" + main["id"]
api(path + "/decompose", dict(version=1, children=[a,a]), expected=409)
api(path + "/decompose", dict(version=1, children=[a,b]))
api(goals + "/" + a["id"] + "/decompose", dict(version=1, children=[c]))
patch(main["id"], 2, "pause")
patch(c["id"], 2, "advance", 409)
patch(main["id"], 3, "resume")
patch(c["id"], 3, "advance")
assert api(path + "/tree")["progress"] == 1
patch(b["id"], 3, "advance")
assert api(path + "/tree")["status"] == "completed"
print("Manual hierarchy", path + "/tree", flush=True)

# No cause is known. Require one supplied causal edge with both parameters.
effect = "overheating"
submit("observation.v1", {"explain": dict(effect=effect, leak=0.05)})
def generated():
    return next((g for g in api(goals) if g["effect"] == effect and
                 g.get("kind") == "acquire_evidence"), None)


unknown = wait(generated)
assert unknown["target"] == 1
assert fact("blocked intake", True, 0.3)["status"] == "selected"
assert generated()["status"] == "completed"
wait(lambda: any(row["event"]["type"] == "belief.v1" and
                 row["event"]["data"]["content"].get("effect") == effect
                 for row in api(root + "/items")))

effect = "noise"
submit("observation.v1", {"explain": dict(effect=effect, leak=0.05)})
cancelled = wait(generated)
patch(cancelled["id"], 1, "cancel")
fact("worn belt", True)
assert generated()["status"] == "cancelled"
assert not any(r["event"]["id"] == cancelled["retry_id"] for r in api(root + "/items"))
print("Unknown cause recovery and cancellation passed", ws)

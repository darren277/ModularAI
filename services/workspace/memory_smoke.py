"""Run in the workspace API container with the memory profile enabled."""
import json
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from reasoner import recall
from workspace import Item

ws = "memory-" + str(uuid4())


def api(path, event=None):
    body = json.dumps(event).encode() if event else None
    req = Request("http://localhost:8000" + path, body, {"Content-Type": "application/json"})
    with urlopen(req, timeout=15) as r:
        return json.load(r)


def submit(kind, content, workspace=ws, score=1):
    event = dict(id=str(uuid4()), workspace_id=workspace, source="memory-demo", type=kind,
                 data=dict(content=content, salience=score))
    api("/items", event)
    return event["id"]


def wait(count):
    for _ in range(200):
        rows = api(f"/workspaces/{ws}/items")
        if len(rows) >= count and all(r["status"] != "pending" for r in rows):
            return [r["event"] for r in rows]
        time.sleep(0.2)
    raise AssertionError(rows)


def location(a, b):
    return {"triple": {"subject": a, "predicate": "located_in", "object": b}}


assert any(p["available"] and p["provider"] == "ontological_memory"
           for p in api("/capabilities"))
places = ["Lab", "Vancouver", "BC", "Canada"]
ids = [submit("fact.v1", location(a,b)) for a,b in zip(places, places[1:])]
submit("fact.v1", location("Lab","Deferred"), score=0)
submit("fact.v1", location("Lab","Elsewhere"), workspace=ws + "-other")
wait(4)
question = submit("question.v1", {"ontology": {"subject": "Lab", "predicate": "located_in"}})
submit("question.v1", {"ontology": {"subject": "Nowhere", "predicate": "contains"}})
events = wait(8)
answers = [e["data"] for e in events if e["source"] == "ontological_memory"]
assert len(answers) == 2
answer, = [a for a in answers if question in a["derived_from"]]
matches = {m["object"]: m for m in answer["content"]["ontology"]["matches"]}
assert set(matches) == set(places[1:])
assert not matches["Vancouver"]["inferred"]
assert matches["Canada"]["inferred"] and set(matches["Canada"]["supports"]) == set(ids)
assert any(a["content"]["ontology"]["status"] == "unknown" for a in answers)
recall(Item.model_validate(next(e for e in events if e["id"] == question)))
assert len(wait(8)) == 8
print("Passed", ws)

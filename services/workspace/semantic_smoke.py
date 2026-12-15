"""Live pgvector, ontology, language and episodic retrieval regression checks."""
import json
from time import sleep
from urllib.request import Request, urlopen
from uuid import uuid4

ws = "semantic-" + str(uuid4())
api = "http://api:8000"
language = "http://linguistic:8000"
root = f"/workspaces/{ws}"


def call(path, payload=None, host=api):
    data = json.dumps(payload).encode() if payload is not None else None
    with urlopen(Request(host + path, data, {"Content-Type": "application/json"}), timeout=120) as r:
        return json.load(r)


def insert(kind, content, status="selected"):
    key = str(uuid4())
    score = 0 if status == "deferred" else 1
    call("/items", dict(workspace_id=ws, id=key, source="demo", type=kind,
                        data=dict(content=content, relevance=score, salience=score)))
    for _ in range(80):
        if call(root + "/items/" + key)["status"] == status:
            return key
        sleep(.25)
    raise AssertionError(key)


def recall(text, **kwargs):
    return call("/recall", {"workspace_id": ws, "text": text, **kwargs}, "http://semantic:8000")


def ask(text, preview=True):
    return call("/comprehend" if preview else "/ask",
                dict(workspace_id=ws, request_id=str(uuid4()),
                     text=text + ". We have a budget of $100. What should we investigate first?"),
                language)


entity = "Machine 42"
effect = "excess vibration"
cause = "misalignment"
profile = dict(entity=entity, entity_aliases=["unit 42"], aliases=["vibrating excessively"],
               explain=dict(effect=effect, leak=.02),
               actions=[dict(name="Check alignment", cause=cause, cost=70, if_present=500, if_absent=0)])
print(ws, flush=True)
key = insert("constraint.v1", dict(language_profile=profile))
fact = dict(triple=dict(subject=cause, predicate="causes", object=effect),
            noisy_or=dict(prior=.12, strength=.7))
insert("fact.v1", fact, "deferred")
assert ask("Machine 42 is shaking")["status"] == "needs_clarification"
support = insert("fact.v1", fact)
initial = call(root + "/items")
r = recall("shaking", entity=entity)
assert r["status"] == "matched" and r["matches"][0]["profile_id"] == key
assert r["matches"][0]["associations"]["matches"] == [
    dict(object=cause, inferred=True, supports=[support])]
assert recall(cause, predicate="causes")["matches"][0]["associations"]["matches"][0]["object"] == effect
assert recall("shaking", workspace_id="empty-" + ws)["matches"] == []
assert recall("shaking", entity="Machine 43")["matches"] == []
assert ask("Machine 42 is overheating")["status"] == "needs_clarification"
assert ask("Machine 42 is not shaking")["status"] == "needs_clarification"
assert ask("Unit 42 has excessive oscillation")["status"] == "ready"
assert initial == call(root + "/items")
answer = ask("Machine 42 is shaking", preview=False)
assert answer["status"] == "answered", answer
assert answer["observation"]["data"]["content"]["language"]["semantic"]["supports"] == [support]
plan = answer["plan_id"]
assert recall("shaking", entity=entity)["matches"][0]["episodes"][0]["plan_id"] == plan
outcome = str(uuid4())
call(root + "/episodes/" + plan + "/outcome",
     dict(id=outcome, source="demo", action="Check alignment", actual_net=30))
episode = recall("shaking", entity=entity)["matches"][0]["episodes"][0]
assert episode["outcome_id"] == outcome and episode["reported_net"] == 30
insert("constraint.v1", dict(language_profile=dict(profile, explain=dict(effect="imbalance", leak=.1))))
assert recall("shaking", entity=entity, limit=1)["status"] == "ambiguous"
assert ask("Machine 42 is shaking")["status"] == "needs_clarification"
print("Passed semantic matching, attribution, isolation, ambiguity, episode and outcome links", ws)

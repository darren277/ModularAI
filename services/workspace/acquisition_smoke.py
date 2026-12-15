"""Live test with workspace-scoped catalog, MCP, CBC and Julia."""
from urllib.request import Request, urlopen
from uuid import uuid4
import json
import time

ws = "investigation-" + str(uuid4())
root = "/workspaces/" + ws


def api(path, data=None):
    req = Request("http://localhost:8000"+path, json.dumps(data).encode() if data else None,
                  {"Content-Type":"application/json"})
    with urlopen(req,timeout=10) as response:
        return json.load(response)


def wait(fn):
    for _ in range(240):
        result = fn()
        if result:
            return result
        time.sleep(.25)
    raise AssertionError(api(root+"/investigations"))


def submit(kind, content):
    event = dict(id=str(uuid4()), type=kind, workspace_id=ws, source="demo", data={"content":content})
    api("/items",event)
    api("/items",event)
    wait(lambda: any(r["event"]["id"] == event["id"] and r["status"]=="selected"
                     for r in api(root+"/items")))
    return event["id"]


def offer(effect, cause, provider, cost, hit=True):
    body = dict(id=str(uuid4()), effect=effect, cause=cause, provider=provider, cost=cost,
                calibration=dict(prior=.1,strength=.8) if hit else None)
    assert "calibration" not in api(root+"/sources",body)


def observe(effect, budget, priors):
    submit("observation.v1",dict(explain=dict(effect=effect,leak=.02),
                                 acquisition=dict(budget=budget,hypotheses=priors)))
    return wait(lambda: next((r["data"]["content"] for r in api(root+"/investigations")
                              if r["data"]["content"]["effect"]==effect),None))


offer("noise","wear","archive",1,False)
miss = observe("noise",1,{"wear":[.5,.5]})
assert miss["spent"]==1 and not miss["trials"][0]["hit"]
print("Miss recorded",ws,flush=True)

effect="vibration"
for cause in ["alignment","imbalance"]:
    submit("fact.v1",dict(triple=dict(subject=cause,predicate="causes",object=effect)))
offer(effect,"alignment","archive",1,False)
offer(effect,"alignment","manual",2)
offer(effect,"imbalance","sensor",1)
offer(effect,"imbalance","costly",10)
report=observe(effect,3,{"alignment":[.5,.5],"imbalance":[.7,.3]})
assert report["spent"]==3 and {t["provider"] for t in report["trials"]}=={"manual","sensor"}
assert next(b for b in report["offers"] if b["provider"]=="archive")["misses"]==1
wait(lambda: any(r["event"]["type"]=="belief.v1" and
                 r["event"]["data"]["content"].get("effect")==effect for r in api(root+"/items")))
assert api(root+"/goals/"+report["goal_id"]+"/tree")["status"]=="completed"
assert api(root.replace(ws,ws+"-other")+"/sources")==[]
offer("heat","friction","sensor",2)
offer("heat","friction","manual2",1)
# Prior sensor hit favors it. A successful first lookup stops further spending.
result=observe("heat",3,{"friction":[.5,.5]})
assert len(result["trials"])==1 and result["spent"]==2
offer("delay","queue","manual",2)
blocked=observe("delay",1,{"queue":[.5,.5]})
assert blocked["trials"]==[] and blocked["spent"]==0
assert len(api(root+"/investigations"))==4
print("Passed",root+"/investigations")

# A previously reliable provider misses. Use the remaining unit on a fallback.
offer("rattle","gear","sensor",1,False)
offer("rattle","gear","backup",1)
fallback=observe("rattle",2,{"*":[.5,.5]})
assert [t["hit"] for t in fallback["trials"]] == [False,True]
assert fallback["spent"]==2 and len(fallback["rounds"])==2
assert fallback["status"]=="retrieved"

# Equal cost and equally new providers. Spend the single unit on higher entropy.
for cause in ("bearing","mount"):
    submit("fact.v1",dict(triple=dict(subject=cause,predicate="causes",object="shake")))
    offer("shake",cause,cause,1)
partial=observe("shake",1,{"bearing":[.99,.01],"mount":[.5,.5]})
assert partial["spent"]==1 and partial["trials"][0]["cause"]=="mount"
assert partial["outstanding"]==["bearing"]
assert len(api(root+"/investigations"))==6
print("Fallback and information gain passed",ws)

# A miss cannot earn credit from a different source that resolved the question.
def reviews():
    return [a["review"]["data"]["content"] for a in api(root+"/metacognition")["attempts"]
            if a["review"]]


def fallback_reviews():
    matches = [r for r in reviews() if r["forecast"]["effect"] == "rattle"
               and r["retry_status"] == "belief_produced"]
    return matches if len(matches) == 2 else None


pair = wait(fallback_reviews)
assert {r["forecast"]["provider"] for r in pair if r["attributed"]} == {"backup"}
assert all(r["correctness"] == "unknown" for r in pair)
assert all(r["brier"] == (r["forecast"]["hit_probability"] - int(r["hit"]))**2 for r in pair)
assert not api(root.replace(ws,ws+"-other")+"/metacognition")["attempts"]
assert "knowledge" in api("/metacognition/taxonomy?concept=conditional.strategy")[0]["ancestors"]

# A returned calibration can complete its evidence goal yet block inference.
api(root+"/sources",dict(id=str(uuid4()),effect="alarm",cause="fault",provider="fixture",
                         cost=1,calibration=dict(prior=0,strength=0.8)))
submit("observation.v1",dict(explain=dict(effect="alarm",leak=0),
                              acquisition=dict(budget=1,hypotheses={"*":[0.5,0.5]})))
blocked = wait(lambda: next((r for r in reviews() if r["model_status"]=="impossible_evidence"),None))
assert blocked["hit"] and blocked["attributed"] and blocked["retry_status"]=="blocked"
assert blocked["advice"]=="review_model_assumptions"
summary = api(root+"/metacognition")
assert len(summary["attempts"]) == len(reviews()) == 8
assert len({a["id"] for a in summary["attempts"]}) == 8
assert sum(p["attempts"] for p in summary["providers"]) == 8
print("Metacognition passed",root+"/metacognition")

"""Run inside linguistic with a cycle_smoke workspace as the argument."""
from concurrent.futures import ThreadPoolExecutor
from sys import argv
from urllib.error import HTTPError
from uuid import uuid4
from app import Request, read, workspace, json

ws = argv[1]
cid = str(uuid4())
root = f"/workspaces/{ws}"
state = root + "/conversations/" + cid
print(state, flush=True)


def question(text, **kwargs):
    return dict(workspace_id=ws, conversation_id=cid, request_id=str(uuid4()), text=text, **kwargs)


def call(body, path="ask"):
    try:
        return read(Request("http://localhost:8000/" + path, json.dumps(body).encode(),
                            {"Content-Type": "application/json"}), 150)
    except HTTPError as exc:
        if exc.code == 409:
            return 409
        raise


first = question("Machine 42 is shaking. We have a budget of $100. What should we investigate first?")
limit = "What if we only have $50?"
history = "Have we encountered this problem before?"
a = call(first)
assert a["status"] == "answered" and "169.10" in a["explanation"], a
print(a["plan_id"], flush=True)
before = call(question(history), "comprehend")
second = question(limit, expected_revision=1)
assert call(second, "comprehend")["status"] == "ready"
assert workspace(state)["revision"] == 1
b = call(second)
assert b["status"] == "answered" and b["inherited"]["entity"] == first["request_id"], b
assert b["incident_id"] == first["request_id"] and b["hypothetical"]
for answer, action in [(a, "Check alignment"), (b, "Check balance")]:
    plan = workspace(root + "/items/" + answer["plan_id"])["event"]
    assert plan["data"]["content"]["decision"]["recommendation"] == action
assert "65.77" in b["explanation"]
assert call(first) == a and call(second) == b
assert call(dict(second, text="$40")) == 409
assert call(question(limit, expected_revision=1)) == 409
assert call(dict(question(limit), conversation_id=str(uuid4())))["status"] == "needs_clarification"
assert call(dict(question(limit), workspace_id="other-" + cid))["status"] == "needs_clarification"
items = workspace(root + "/items")
c = call(question(history))
assert c["other_incidents"] == c["incidents"] - 1
assert c["incidents"] == before["incidents"] and c["plans"] == before["plans"] + 1, c
assert {a["plan_id"], b["plan_id"]} <= {r["plan_id"] for r in c["records"]}
assert items == workspace(root + "/items")
print(c["explanation"], flush=True)
report = dict(id=str(uuid4()), source="demo", action=None, actual_net=0)
workspace(root + "/episodes/" + b["plan_id"] + "/outcome", report)
with ThreadPoolExecutor(2) as pool:
    results = list(pool.map(call, [question(history, expected_revision=3) for _ in range(2)]))
assert results.count(409) == 1
d = next(r for r in results if r != 409)
assert d["reported_outcomes"] == c["reported_outcomes"] + 1
assert report["id"] in {r["outcome_id"] for r in d["records"]}
assert call(question("Machine 99 is shaking. What should we check?"))["status"] == "needs_clarification"
assert call(question(limit))["status"] == "needs_clarification"
missing = question("Machine 42 is vibrating excessively. What should we investigate first?")
assert call(missing)["status"] == "needs_clarification"
reply = call(question("$50"), "comprehend")
assert reply["inherited"]["entity"] == missing["request_id"] and not reply["hypothetical"]
print("Conversation checks passed", state)

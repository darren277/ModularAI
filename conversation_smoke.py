"""Run inside linguistic. With no argument create a fresh integrated demo."""
from runpy import run_path
from time import sleep
from concurrent.futures import ThreadPoolExecutor
from sys import argv
from urllib.error import HTTPError
from uuid import uuid4
from app import Request, read, workspace, json

ws = argv[1] if len(argv) > 1 else run_path("cycle_smoke.py")["demo"]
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

if len(argv) > 1:
    # Keep existing demo profiles intact when given a workspace.
    raise SystemExit(0)

# A second machine shares the calibrated effect. No extra service or model.
profile = workspace(root + "/language-profiles")[0]["profile"]
other = dict(profile, entity="Machine 43", entity_aliases=["Press B"])
profile_id = str(uuid4())
workspace("/items", dict(workspace_id=ws, id=profile_id, source="demo", type="constraint.v1",
                         data={"content": {"language_profile": other}}))
for _ in range(80):
    if len(workspace(root + "/language-profiles")) == 2:
        break
    sleep(.25)
else:
    raise AssertionError("Second profile was not selected")

origin = call(question("$100"))
assert origin["status"] == "answered"
fix = question("Actually, I meant $50.")
corrected = call(fix)
assert corrected["corrects"] == origin["observation"]["id"] and not corrected["hypothetical"]
assert corrected["incident_id"] == origin["incident_id"] and "65.77" in corrected["explanation"]
assert corrected["plan_id"] != origin["plan_id"]
pointer = call(question("I meant Machine 43"), "comprehend")
assert pointer["status"] == "needs_clarification" and "budget" in pointer["question"]
items = workspace(root + "/items")
switch = question("What about Press B?")
assert call(switch)["status"] == "needs_clarification"
assert call(question("$50"))["status"] == "needs_clarification"
condition = question("Excessive vibration")
assert "budget" in call(condition)["question"]
assert workspace(root + "/items") == items
other_plan = call(question("$100"))
assert other_plan["status"] == "answered" and other_plan["inherited"]["entity"] == switch["request_id"]
assert other_plan["inherited"]["effect"] == condition["request_id"]
assert other_plan["incident_id"] != origin["incident_id"]
assert other_plan["observation"]["data"]["content"]["entity"] == "Machine 43"
assert call(question(history))["incidents"] == 1
items = workspace(root + "/items")
back = call(question("Back to Machine 42"))
assert back["status"] == "focused" and back["incident_id"] == origin["incident_id"]
assert call(question("What about the other machine?"))["entity"] == "Machine 43"
assert call(fix) == corrected
assert len(call(question("Back to excess vibration"))["choices"]) == 2
assert call(question("$50"))["status"] == "needs_clarification"
assert call(question("Machine 42"))["incident_id"] == origin["incident_id"]
ambiguous = call(question("Machine 42 or Machine 43 is vibrating excessively"))
assert len(ambiguous["choices"]) == 2
for unclear in ("it", "$50", history):
    assert call(question(unclear))["status"] == "needs_clarification"
assert "budget" in call(question("Machine 42"))["question"]
assert call(question("$50"), "comprehend")["observation"]["data"]["content"]["entity"] == "Machine 42"
assert workspace(root + "/items") == items
print("Integrated attention checks passed", state, flush=True)

# An explicit request replaces the recorded payoffs with simulated ones.
cid = str(uuid4())
full = "Machine 42 is shaking. We have a budget of $100. What should we investigate first?"
simulate = "Can you simulate those options before recommending one?"
assert call(question(simulate))["status"] == "needs_clarification"
opening = question(full)
direct = call(opening)
assert direct["routing"]["selected"] == "optimize" and "Check alignment" in direct["explanation"]
ask = question(simulate)
simulated = call(ask)
assert simulated["status"] == "answered", simulated
assert simulated["routing"]["selected"] == "simulate_then_optimize"
assert simulated["incident_id"] == direct["incident_id"]
assert simulated["inherited"]["budget"] == opening["request_id"]
plan = workspace(root + "/items/" + simulated["plan_id"])["event"]["data"]
assert workspace(root + "/items/" + plan["derived_from"][0])["event"]["type"] == "prediction.v1"
# The demo alignment visit cannot start until hour 22 of 24.
assert plan["content"]["decision"]["recommendation"] == "Check balance"
assert call(ask) == simulated
lower = call(question("What if we only have $50?"), "comprehend")
assert lower["observation"]["data"]["content"]["simulation"]["budget"] == 50
again = call(question(full + " Please simulate the options first."), "comprehend")
assert "simulation" in again["observation"]["data"]["content"]
assert "decision" in call(question(full), "comprehend")["observation"]["data"]["content"]
plain = dict(profile, entity="Machine 44", scenario=None, learning=None)
workspace("/items", dict(workspace_id=ws, id=str(uuid4()), source="demo", type="constraint.v1",
                         data={"content": {"language_profile": plain}}))
for _ in range(80):
    if len(workspace(root + "/language-profiles")) == 3:
        break
    sleep(.25)
missing = call(question(full.replace("42", "44") + " Please simulate the options first."), "comprehend")
assert missing["status"] == "needs_clarification" and "simulation" in missing["question"], missing
print("Simulation request checks passed", root + "/conversations/" + cid, flush=True)

# Findings enter the network as evidence, accumulate and can be cleared.
cid = str(uuid4())


def beliefs(answer):
    options = workspace(root + "/items/" + answer["plan_id"])["event"]["data"]["content"]["decision"]["options"]
    return {a["cause"]: a["probability"] for a in options}


def known(answer):
    return answer["observation"]["data"]["content"]["explain"].get("findings", {})


opening = call(question(full))
prior = beliefs(opening)
aligned = question("Misalignment is ruled out. What should we check next?")
ruled = call(aligned)
assert ruled["status"] == "answered" and not ruled["hypothetical"], ruled
assert ruled["incident_id"] == opening["incident_id"]
after = beliefs(ruled)
assert after["misalignment"] == 0 and after["imbalance"] > prior["imbalance"]
assert after["bearing failure"] > prior["bearing failure"]
assert "Check balance ranked first" in ruled["explanation"] or "recommended Check balance" in ruled["explanation"]
assert "misalignment ruled out" in ruled["explanation"]
assert call(aligned) == ruled
quiet = call(question("There was no bearing noise"))
assert known(quiet) == {"misalignment": False, "bearing failure": False}
sources = quiet["observation"]["data"]["content"]["language"]["finding_sources"]
assert sources["misalignment"] == aligned["request_id"] and sources["bearing failure"] != aligned["request_id"]
for text in ("What if we only have $50?", simulate):
    assert known(call(question(text), "comprehend")) == known(quiet)
unclear = call(question("There was no network change"))
assert unclear["status"] == "needs_clarification" and "imbalance" in unclear["question"], unclear
assert call(question("There was some bearing noise"))["status"] == "needs_clarification"
assert known(call(question("What if we only have $50?"), "comprehend")) == known(quiet)
sure = call(question("We confirmed a worn bearing"))
assert beliefs(sure)["bearing failure"] == 1 and "Inspect bearing" in sure["explanation"]
cleared = call(question("Forget the findings"))
assert known(cleared) == {} and beliefs(cleared) == prior
once = question(full.replace("shaking.", "shaking. Misalignment is ruled out."))
del once["conversation_id"]
assert beliefs(call(once)) == after
stray = dict(workspace_id=ws, id=str(uuid4()), source="demo", type="observation.v1", data={"content": {
    "explain": dict(profile["explain"], findings={"gremlins": True})}})
workspace("/items", stray)
from uuid import NAMESPACE_URL, uuid5
stopped = root + "/items/" + str(uuid5(NAMESPACE_URL, f"modularai:ontology:v1:{ws}:{stray['id']}"))
for _ in range(80):
    if row := workspace(stopped, optional=True):
        break
    sleep(.25)
assert row["event"]["data"]["content"]["noisy_or"]["status"] == "unknown_findings"
print("Findings checks passed", root + "/conversations/" + cid, flush=True)

# Results are recorded once and only train the model when the cause was confirmed.
def trials(answer):
    plan = workspace(root + "/items/" + answer["plan_id"])["event"]["data"]
    forecast = workspace(root + "/items/" + plan["derived_from"][0])["event"]["data"]["content"]["simulation"]
    return {a["name"]: (a["successes"], a["failures"]) for a in forecast["learning"]["actions"]}


def outcome(plan_id):
    rows = [r["event"]["data"]["content"] for r in workspace(root + "/episodes/" + plan_id)
            if r["event"]["type"] == "outcome.v1"]
    return rows[0] if rows else None


cid = str(uuid4())
assert call(question("It worked"))["status"] == "needs_clarification"
fresh = full + " Please simulate the options first."
start = call(question(fresh))
assert trials(start)["Check balance"] == (0, 0) and "Check balance" in start["explanation"]
wondering = call(question("Balancing didn't work"))
assert wondering["status"] == "needs_clarification" and "imbalance" in wondering["question"], wondering
assert outcome(start["plan_id"]) is None
assert call(question("yes"), "comprehend")["status"] == "would_record" and outcome(start["plan_id"]) is None
yes = question("yes")
kept = call(yes)
assert kept["status"] == "recorded" and kept["used_for_learning"] and not kept["worked"], kept
stored = outcome(start["plan_id"])
assert stored["eligible"] and stored["report"]["verified_effective"] is False and stored["net_error"] is None
assert call(yes) == kept
assert "already has a result" in call(question("Balancing failed"))["question"]
following = call(question("What should we try next?"))
assert following["status"] == "answered" and "Check balance" not in trials(following), following
assert known(following) == {"imbalance": True} and following["incident_id"] == start["incident_id"]
fumbled = call(question("The balancing might have worked"))
assert fumbled["status"] == "needs_clarification" and outcome(following["plan_id"]) is None

# A new incident learns from the failure. An unconfirmed cause does not count.
cid = str(uuid4())
relearned = call(question(fresh))
assert trials(relearned)["Check balance"] == (0, 1)
call(question("Balancing didn't work"))
unsure = call(question("not sure"))
assert unsure["status"] == "recorded" and not unsure["used_for_learning"]
assert not outcome(relearned["plan_id"])["eligible"]
cid = str(uuid4())
direct = call(question(full))
call(question("We confirmed misalignment"))
fixed = call(question("Checking alignment fixed it"))
assert fixed["status"] == "recorded" and fixed["worked"] and fixed["used_for_learning"], fixed
cid = str(uuid4())
assert trials(call(question(fresh))) == {"Check alignment": (1, 0), "Check balance": (0, 1), "Inspect bearing": (0, 0)}
call(question("It didn't work"))
wrong = call(question("no"))
assert wrong["status"] == "recorded" and not wrong["used_for_learning"]
assert known(call(question("What should we try next?"), "comprehend")) == {wrong["cause"]: False}
print("Outcome checks passed", root + "/conversations/" + cid, flush=True)

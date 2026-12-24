"""Checkout incident triage with made-up data. Requires Python 3 and the local services.

Creates a new workspace, then shows a decision, a tighter budget, simulated payoffs,
extra evidence and learning from reported outcomes. All money is in dollars.
"""
import json
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

WORKSPACE, LANGUAGE, BAYESIAN = (f"http://127.0.0.1:{p}" for p in (18080, 18082, 18084))
EFFECT, LEAK = "checkout slowdown", 0.02
QUESTION = "Checkout is slow. We have a budget of $150. What should we check first?"
# cause: prior, strength, action, cost, payoff, hours until work starts, hours of work, effectiveness
CAUSES = {
    "bad deploy": (.15, .8, "Roll back the deploy", 120, 1200, .25, [.25, .75], .9),
    "payment provider slowdown": (.10, .6, "Fail over payments", 200, 1200, .5, [.5, 1.], .9),
    "database lock contention": (.08, .7, "Clear database locks", 60, 1200, .1, [.1, .5], .7),
    "connection pool exhaustion": (.06, .9, "Restart the connection pool", 40, 1200, .05, [.05, .15], .8),
    "cache failure": (.05, .7, "Rebuild the cache", 80, 1200, .1, [.5, 1.], .8),
}
ws, conversation = "incident-" + str(uuid4()), str(uuid4())
root = f"/workspaces/{ws}"


def call(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(base + path, data, {"Content-Type": "application/json"}), timeout=180) as r:
        return json.load(r)


def submit(kind, content):
    key = str(uuid4())
    call(WORKSPACE, "/items", dict(id=key, workspace_id=ws, type=kind, source="incident-demo",
                                   data={"content": content}))
    return key


def until(test):
    deadline = monotonic() + 45
    while monotonic() < deadline:
        if result := test():
            return result
        sleep(.25)
    raise SystemExit("Timed out. Is the full stack running?")


def show(plan_id):
    decision = call(WORKSPACE, f"{root}/items/{plan_id}")["event"]["data"]["content"]["decision"]
    for a in sorted(decision["options"], key=lambda a: -a["expected_net"]):
        mark = "->" if a["name"] == decision["recommendation"] else "  "
        note = "" if a["affordable"] else "  over budget"
        print(f"  {mark} {a['name']:<29}{a['probability']:>6.1%}  cost ${a['cost']:<4} net ${a['expected_net']:>8,.2f}{note}")
    return decision["recommendation"]


def ask(text):
    print("\nYou>", text)
    result = call(LANGUAGE, "/ask", dict(workspace_id=ws, conversation_id=conversation,
                                         request_id=str(uuid4()), text=text))
    if result["status"] != "answered":
        raise SystemExit(f"Unexpected reply: {result}")
    return show(result["plan_id"])


def infer(evidence):
    """Same noisy-OR network as the workspace, with extra findings as evidence."""
    names = list(CAUSES)
    rows = []
    for bits in range(2 ** len(names)):
        when = {c: bool(bits >> i & 1) for i, c in enumerate(names)}
        absent = 1 - LEAK
        for c in names:
            absent *= 1 - CAUSES[c][1] * when[c]
        rows.append(dict(when=when, probability_true=1 - absent))
    variables = {c: dict(type="binary", probability_true=CAUSES[c][0]) for c in names}
    variables[EFFECT] = dict(type="binary", parents=names, conditional_probabilities=rows)
    query = [c for c in names if c not in evidence]
    result = call(BAYESIAN, "/inference", dict(model_type="bayesian_network", variables=variables,
                                               evidence={EFFECT: True, **evidence}, query=query))
    return {c: result["posterior"][c]["true"] for c in query}


def incident(service, budget=150):
    """Submit an incident with learning enabled. The cohort keeps services separate."""
    key = submit("observation.v1", dict(
        explain=dict(effect=EFFECT, leak=LEAK),
        simulation=dict(budget=budget, scenario=scenario, learning=dict(cohort=service, prior_weight=4))))

    def finished():
        for row in call(WORKSPACE, root + "/items?limit=200"):
            event = row["event"]
            if event["type"] == "plan.v1" and row["status"] == "selected" and key in event["data"]["derived_from"]:
                return event
    plan = until(finished)
    forecast = call(WORKSPACE, f"{root}/items/{plan['data']['derived_from'][0]}")["event"]
    audit = forecast["data"]["content"]["simulation"]["learning"]["actions"]
    return plan["id"], plan["data"]["content"]["decision"], {a["name"]: a for a in audit}


actions, timed = [], []
for cause, (prior, strength, name, cost, payoff, delay, duration, works) in CAUSES.items():
    base = dict(name=name, cause=cause, cost=cost)
    actions.append(dict(base, if_present=payoff, if_absent=0))
    timed.append(dict(base, loss=2000, mean_time_to_loss=3, delay=delay, duration=duration,
                      effectiveness=works, disruption_per_time=20))
    submit("fact.v1", dict(triple=dict(subject=cause, predicate="causes", object=EFFECT),
                           noisy_or=dict(prior=prior, strength=strength)))
scenario = dict(horizon=8, trials=2000, seed=42, actions=timed)
submit("constraint.v1", dict(language_profile=dict(
    entity="Checkout", aliases=["slow", "slowdown"], explain=dict(effect=EFFECT, leak=LEAK),
    actions=actions, scenario=scenario)))
until(lambda: sum(r["status"] == "selected" for r in call(WORKSPACE, root + "/items")) == len(CAUSES) + 1)
print("Workspace", ws, "\nConversation", conversation)

print("\n1. ASK, THEN CHANGE THE BUDGET")
ask(QUESTION)
ask("What if we only have $100?")

print("\n2. SIMULATE THE TIMING (budget still $100)")
ask("Can you simulate those options before recommending one?")

print("\n3. ADD A FINDING: there was no recent deploy (direct call to the Julia service)")
before, after = infer({}), infer({"bad deploy": False})
for cause in CAUSES:
    print(f"     {cause:<29}{before[cause]:>6.1%} -> {after.get(cause, 0):>6.1%}")

print("\n4. LEARN: rollbacks keep failing on the checkout service (budget $150)")
first = "Roll back the deploy"
for number in range(1, 9):
    plan_id, decision, audit = incident("checkout")
    choice = decision["recommendation"]
    print(f"     Incident {number}: rollback effectiveness {audit[first]['effective_probability']:.2f}, recommends {choice}")
    if choice != first:
        break
    call(WORKSPACE, f"{root}/episodes/{plan_id}/outcome", dict(
        id=str(uuid4()), source="incident-demo", action=first, actual_net=-120, verified_effective=False,
        notes="Synthetic: the release included a migration that rollback cannot undo"))
_, decision, audit = incident("search")
print(f"     Another service with no failures: effectiveness {audit[first]['effective_probability']:.2f}, "
      f"recommends {decision['recommendation']}")
print("\nExplore it with: python chat.py --workspace", ws)

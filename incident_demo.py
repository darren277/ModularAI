"""Checkout incident triage with made-up data. Requires Python 3 and the local services.

Creates a new workspace, then shows a decision, a tighter budget, simulated payoffs,
a finding and learning from reported results, all in conversation. All money is in dollars.
"""
import json
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

WORKSPACE, LANGUAGE = (f"http://127.0.0.1:{p}" for p in (18080, 18082))
EFFECT, LEAK = "slow responses", 0.02
QUESTION = "Checkout is slow. We have a budget of $150. What should we check first?"
ROLLBACK = "Roll back the deploy"
# cause: prior, strength, action, cost, payoff, hours until work starts, hours of work, effectiveness
CAUSES = {
    "bad deploy": (.15, .8, "Roll back the deploy", 120, 1200, .25, [.25, .75], .9),
    "payment provider slowdown": (.10, .6, "Fail over payments", 200, 1200, .5, [.5, 1.], .9),
    "database lock contention": (.08, .7, "Clear database locks", 60, 1200, .1, [.1, .5], .7),
    "connection pool exhaustion": (.06, .9, "Restart the connection pool", 40, 1200, .05, [.05, .15], .8),
    "cache failure": (.05, .7, "Rebuild the cache", 80, 1200, .1, [.5, 1.], .8),
}
ws = "incident-" + str(uuid4())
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


def say(text, conversation):
    result = call(LANGUAGE, "/ask", dict(workspace_id=ws, conversation_id=conversation,
                                         request_id=str(uuid4()), text=text))
    if result["status"] not in ("answered", "recorded", "needs_clarification"):
        raise SystemExit(f"Unexpected reply: {result}")
    return result


def ask(text, conversation):
    print("\nYou>", text)
    result = say(text, conversation)
    if result["status"] == "answered":
        show(result["plan_id"])
    else:
        print("  ", result.get("question") or result["explanation"])


def incident(service):
    """Start a new incident. Return the recommendation and the learned rollback effectiveness."""
    conversation = str(uuid4())
    result = say(QUESTION.replace("Checkout", service) + " Please simulate the options first.", conversation)
    plan = call(WORKSPACE, f"{root}/items/{result['plan_id']}")["event"]["data"]
    forecast = call(WORKSPACE, f"{root}/items/{plan['derived_from'][0]}")["event"]["data"]["content"]
    works = {a["name"]: a["effective_probability"] for a in forecast["simulation"]["learning"]["actions"]}
    return conversation, plan["content"]["decision"]["recommendation"], works[ROLLBACK]


actions, timed = [], []
for cause, (prior, strength, name, cost, payoff, delay, duration, works) in CAUSES.items():
    base = dict(name=name, cause=cause, cost=cost)
    actions.append(dict(base, if_present=payoff, if_absent=0))
    timed.append(dict(base, loss=2000, mean_time_to_loss=3, delay=delay, duration=duration,
                      effectiveness=works, disruption_per_time=20))
    submit("fact.v1", dict(triple=dict(subject=cause, predicate="causes", object=EFFECT),
                           noisy_or=dict(prior=prior, strength=strength)))
scenario = dict(horizon=8, trials=2000, seed=42, actions=timed)
for service in ("Checkout", "Search"):
    # Each service has its own cohort, so results on one never affect the other.
    submit("constraint.v1", dict(language_profile=dict(
        entity=service, aliases=["slow"], explain=dict(effect=EFFECT, leak=LEAK),
        actions=actions, scenario=scenario, learning=dict(cohort=service, prior_weight=4),
        cause_terms=[dict(cause="bad deploy", requires=["recent deploy"])],
        action_terms=[dict(action=ROLLBACK, aliases=["rollback"])])))
until(lambda: sum(r["status"] == "selected" for r in call(WORKSPACE, root + "/items")) == len(CAUSES) + 2)
print("Workspace", ws)
chat = str(uuid4())

print("\n1. ASK, THEN CHANGE THE BUDGET")
ask(QUESTION, chat)
ask("What if we only have $100?", chat)

print("\n2. SIMULATE THE TIMING (budget still $100)")
ask("Can you simulate those options before recommending one?", chat)

print("\n3. REPORT A FINDING (still simulated, budget $100)")
ask("There was no recent deploy. What should we check next?", chat)

print("\n4. REPORT A RESULT, THEN LEARN FROM REPEATS (new incidents, budget $150)")
for number in range(1, 9):
    chat, choice, works = incident("Checkout")
    print(f"\n     Incident {number}: rollback effectiveness {works:.2f}, recommends {choice}")
    if choice != ROLLBACK:
        break
    if number == 1:
        ask("The rollback didn't work", chat)
        ask("Yes", chat)
        ask("What should we try next?", chat)
    else:
        say("The rollback didn't work", chat)
        say("Yes", chat)
_, choice, works = incident("Search")
print(f"     Search, with no failures: effectiveness {works:.2f}, recommends {choice}")
print("\nExplore it with: python chat.py --workspace", ws)

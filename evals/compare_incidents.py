"""Give ModularAI and a language model the same incidents and score their first move.

  python compare_incidents.py                      local Qwen model from the Compose stack
  python compare_incidents.py --command "claude -p"  any command that reads a prompt on stdin
  python compare_incidents.py --limit 3            quick check
  python compare_incidents.py --data real          real incidents, see README.md

Needs the full local stack. Every run creates new workspaces. Results go to results.json, or to --out.
"""
import argparse
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import real_incidents
from make_incidents import CAUSES

HERE = Path(__file__).parent
API, EFFECT = "http://127.0.0.1:18080", "slow responses"


def use(data):
    """Set the incidents, estimates and simulation that everything below reads."""
    global DATA, EST, ACTION, SCENARIO
    DATA, EST = data, data["estimates"]
    ACTION = {e["action"]: cause for cause, e in EST.items()}
    SCENARIO = dict(horizon=DATA["horizon"], trials=2000, seed=42, actions=[
        dict(name=e["action"], cause=c, cost=e["cost"], loss=DATA["loss"], mean_time_to_loss=DATA["mean_time_to_loss"],
             delay=e["delay"], duration=e["duration"], effectiveness=e["effectiveness"], disruption_per_time=20)
        for c, e in EST.items()])


use(json.loads((HERE / "incidents.json").read_text(encoding="utf-8")))


def call(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(url, data, {"Content-Type": "application/json"}), timeout=180) as r:
        return json.load(r)


# ---- ModularAI
def submit(ws, kind, content):
    key = str(uuid4())
    call(API + "/items", dict(id=key, workspace_id=ws, type=kind, source="compare", data={"content": content}))
    return key


def until(test, message):
    deadline = monotonic() + 60
    while monotonic() < deadline:
        if result := test():
            return result
        sleep(.1)
    raise SystemExit(message)


def workspace():
    ws = "compare-" + str(uuid4())
    for cause, e in EST.items():
        submit(ws, "fact.v1", dict(triple=dict(subject=cause, predicate="causes", object=EFFECT),
                                   noisy_or=dict(prior=e["prior"], strength=e["strength"])))
    until(lambda: sum(r["status"] == "selected" for r in call(f"{API}/workspaces/{ws}/items")) == len(EST),
          "Workspace was not ready. Is the full stack running?")
    return ws


def plan_id(ws, observation):
    key = UUID(observation)
    for step in ("ontology", "inference", "simulation", "decision"):
        key = uuid5(NAMESPACE_URL, f"modularai:{step}:v1:{ws}:{key}")
    return str(key)


def modular(ws, incident, learn):
    """Submit what the chat adapter would, without spending time on written explanations."""
    explain = dict(effect=EFFECT, leak=DATA["leak"], findings={c: False for c in incident["ruled_out"]})
    plan = plan_id(ws, submit(ws, "observation.v1", dict(
        explain=explain, executive=dict(mode="adaptive", max_stages=4),
        simulation=dict(budget=incident["budget"], scenario=SCENARIO, learning=dict(cohort="checkout", prior_weight=4)))))

    def ready():
        try:
            row = call(f"{API}/workspaces/{ws}/items/{plan}")
            return row["event"] if row["status"] == "selected" else None
        except HTTPError as error:
            if error.code != 404:
                raise
    decision = until(ready, f"No plan for incident {incident['id']} in {ws}")["data"]["content"]["decision"]
    cause = max(decision["options"], key=lambda a: a["probability"])["cause"]
    action = decision["recommendation"]
    if learn and action:
        # Same rule as chat: a trial only counts when the cause was confirmed.
        result = score(incident, cause, action)
        call(f"{API}/workspaces/{ws}/episodes/{plan}/outcome", dict(
            id=str(uuid4()), source="compare", action=action,
            verified_effective=result["fixed"] if result["target_right"] else None))
    return cause, action


# ---- Language model
LOOP = ("import sys,json\nfrom app import choose\nfor line in sys.stdin:\n"
        " r=json.loads(line)\n print(json.dumps(choose(r['system'],r['user'],r['fields'])),flush=True)\n")
SYSTEM = ("You are an incident responder. Name the most likely cause, then the single action to try first. "
          "Maximize expected value: weigh each cause's likelihood, the action's cost, speed and effectiveness. "
          "Stay within the budget and learn from past incidents if any are given. Return only JSON.")


class Model:
    def __init__(self, command):
        self.command = command
        if not command:
            self.process = subprocess.Popen(
                ["docker", "exec", "-i", "modularai-linguistic-1", "python", "-c", LOOP], text=True,
                encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def __call__(self, incident, history, order):
        causes = {c: {k: EST[c][k] for k in ("action", "cost", "effectiveness")} | dict(
            prior_probability=EST[c]["prior"], chance_it_causes_the_symptoms=EST[c]["strength"],
            hours_until_work_starts=EST[c]["delay"], hours_of_work=EST[c]["duration"]) for c in order}
        # Unchanging facts come first so a local model can reuse its prompt cache.
        user = dict(possible_causes=causes, value_of_fixing=DATA["loss"], average_hours_until_loss=DATA["mean_time_to_loss"],
                    past_incidents=history, incident_now=dict(report=" ".join(incident["report"]),
                                                             ruled_out=incident["ruled_out"], budget=incident["budget"]))
        fields = dict(cause=list(order), action=[EST[c]["action"] for c in order])
        if self.command:
            prompt = f"{SYSTEM}\n\n{json.dumps(user)}\n\nReply with only {{\"cause\": ..., \"action\": ...}} using exact names."
            reply = self.ask(prompt)
        else:
            self.process.stdin.write(json.dumps(dict(system=SYSTEM, user=user, fields=fields)) + "\n")
            self.process.stdin.flush()
            reply = json.loads(self.process.stdout.readline())
        return reply.get("cause"), reply.get("action")

    def ask(self, prompt):
        """Run the command in an empty folder so it cannot read the answers in incidents.json."""
        for _ in range(3):
            with TemporaryDirectory() as empty:
                done = subprocess.run(self.command, input=prompt, shell=True, text=True, encoding="utf-8",
                                      capture_output=True, timeout=180, cwd=empty)
            found = re.search(r"\{[^{}]*\}", done.stdout)
            if done.returncode == 0 and found:
                return json.loads(found[0])
        raise SystemExit(f"The command gave no usable answer: {(done.stdout + done.stderr)[-500:]}")


# ---- Scoring
def score(incident, cause, action):
    """Acting outside the budget or on an unknown action counts as doing nothing."""
    truth, target = incident["truth"], ACTION.get(action)
    valid = target is not None and EST[target]["cost"] <= incident["budget"]
    fixed = valid and target == truth["cause"] and truth["fix_works"]  # None when nobody tried the right fix
    chance = EST[target]["effectiveness"] if fixed is None else fixed
    net = DATA["value_if_fixed"] * chance - (EST[target]["cost"] if valid else 0)
    return dict(id=incident["id"], cause=cause, action=action, cause_right=cause == truth["cause"], valid=valid,
                target_right=valid and target == truth["cause"], fixed=fixed, net=net)


def ranked(incident, prior):
    """Always try the likeliest cause that fits the budget. Used by the two reference rows."""
    open_ = [c for c in EST if c not in incident["ruled_out"]]
    cause = max(open_, key=lambda c: prior[c] * EST[c]["strength"])
    can = [c for c in open_ if EST[c]["cost"] <= incident["budget"]]
    return cause, EST[max(can, key=lambda c: prior[c] * EST[c]["strength"])]["action"] if can else None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", help="folder of real incidents, in place of the made-up ones")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--command")
    parser.add_argument("--label", help="name for the command in the results")
    parser.add_argument("--out", default="results.json")
    args = parser.parse_args()
    if args.data:
        data, problems, _ = real_incidents.load(args.data)
        if problems:
            raise SystemExit("\n".join([*problems, f"Run python real_incidents.py check {args.data}"]))
        use(data)
    real = DATA.get("real", False)
    rows = DATA["incidents"][:args.limit]
    names = list(EST)

    def learning():
        ws = workspace()
        return [score(i, *modular(ws, i, True)) for i in rows]

    def fixed_modular():
        ws = workspace()
        with ThreadPoolExecutor(3) as pool:
            return [[score(i, *a) for i, a in zip(rows, pool.map(lambda i: modular(ws, i, False), rows))]
                    for _ in range(2)]

    def model_history():
        model, history, out = Model(args.command), [], []
        for i in rows:
            row = score(i, *model(i, history, names))
            out.append(row)
            history.append(dict(ruled_out=i["ruled_out"], action_tried=row["action"], fixed=row["fixed"],
                                cause_was=i["truth"]["cause"] if row["target_right"] else "not " + str(ACTION.get(row["action"]))))
        return out

    def model_fixed():
        def run(seed):
            model, rng = Model(args.command), Random(seed)
            orders = [names if not seed else rng.sample(names, len(names)) for _ in rows]
            # A command can answer several incidents at once. The local model takes one at a time.
            with ThreadPoolExecutor(3 if args.command else 1) as each:
                return [score(i, *a) for i, a in zip(rows, each.map(lambda io: model(io[0], [], io[1]), zip(rows, orders)))]
        with ThreadPoolExecutor(3) as pool:
            return list(pool.map(run, range(3)))

    started = monotonic()
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(f) for f in (learning, fixed_modular, model_history, model_fixed)]
        learned, repeats, remembered, shuffled = [j.result() for j in jobs]
    label = args.label or args.command or "Qwen 0.5B"
    believed = {c: EST[c]["prior"] for c in EST}
    results = {"ModularAI, learning": learned, "ModularAI, no learning": repeats[0],
               f"{label}, past incidents": remembered, f"{label}, no history": shuffled[0],
               "Reference: likeliest cause": [score(i, *ranked(i, believed)) for i in rows]}
    if real:
        results["What you tried first"] = [score(i, ACTION.get(i["first_fix"]), i["first_fix"]) for i in rows]
    else:
        actual = {c: CAUSES[c][7] / EST[c]["strength"] for c in EST}
        results["Reference: knows true rates"] = [score(i, *ranked(i, actual)) for i in rows]
    print(f"{'':<32}{'cause':>7}{'right fix':>11}{'fixed':>7}{'invalid':>9}{'net $':>9}   of {len(rows)}")
    for name, out in results.items():
        print(f"{name:<32}{sum(r['cause_right'] for r in out):>7}{sum(r['target_right'] for r in out):>11}"
              f"{sum(bool(r['fixed']) for r in out):>7}{sum(not r['valid'] for r in out):>9}{sum(r['net'] for r in out):>9,.0f}")
    if unknown := sum(i["truth"]["fix_works"] is None for i in rows):
        print(f"In {unknown} incidents nobody tried the right fix, so net $ uses its estimated success rate.")
    same = lambda runs: sum(len({(r["cause"], r["action"]) for r in group}) == 1 for group in zip(*runs))
    print(f"\nSame answer when asked twice, ModularAI: {same(repeats)}/{len(rows)}")
    print(f"Same answer with the causes listed in 3 orders, {label}: {same(shuffled)}/{len(rows)}")
    late = [] if real else [i["id"] for i in rows if i["id"] > 10]
    if late:
        print("Rollbacks tried after they stopped working (incident 11 on):")
        for name, out in results.items():
            print(f"  {name:<32}{sum(r['action'] == 'Roll back the deploy' for r in out if r['id'] in late)}/{len(late)}")
    (HERE / args.out).write_text(json.dumps(dict(results=results, modular_repeats=repeats, model_orders=shuffled),
                                            indent=1) + "\n", encoding="utf-8")
    print(f"\n{monotonic() - started:.0f} seconds")


if __name__ == "__main__":
    main()

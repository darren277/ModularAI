"""Translate selected observations into attributable workspace beliefs."""
import routing
import logging
import os
import signal
import time
import sys
from urllib.error import HTTPError
from uuid import NAMESPACE_URL, uuid5

from confluent_kafka import Consumer, KafkaException

from learning import forecast_inputs
from composition import network, prepare
from registry import invoke, discover, post
from workspace import SELECTED, Conflict, Item, connect, store


def pending(item, operation):
    ws = item.workspace_id
    result_id = uuid5(NAMESPACE_URL, f"modularai:{operation}:v1:{ws}:{item.id}")
    with connect() as db:
        original = db.execute(
            "SELECT event FROM items WHERE workspace_id=%s AND id=%s AND status='selected'",
            (ws, item.id)).fetchone()
        if not original or original[0] != item.model_dump(mode="json"):
            raise ValueError("Missing or inconsistent selection")
        if db.execute("SELECT 1 FROM items WHERE workspace_id=%s AND id=%s",
                      (ws, result_id)).fetchone():
            return None

    return result_id


def reason(item):
    content = item.data.content
    composed = item.type == "reflection.v1" and item.source == "ontological_memory"
    if composed:
        plan = content.get("noisy_or")
        if not isinstance(plan, dict) or plan.get("status") != "ready":
            return
        if not item.data.derived_from:
            return
        parent = item.data.derived_from[0]
        if item.id != uuid5(NAMESPACE_URL, f"modularai:ontology:v1:{item.workspace_id}:{parent}"):
            return
        if "routing" in content and content["routing"]["selected"] != "infer":
            return
        request = network(plan)
    elif item.type == "observation.v1" and "inference" in content:
        request = content["inference"]
    else:
        return
    if not isinstance(request, dict):
        raise ValueError("Expected inference object")

    result_id = pending(item, 'inference')
    if result_id is None:
        return
    ws = item.workspace_id

    provider, result = invoke(request)
    posterior = result["posterior"]
    probability = None
    if request["model_type"] == "beta_bernoulli":
        probability = posterior["mean"]
    elif len(posterior) == 1:
        probability = next(iter(posterior.values()))["true"]

    output = {"model_type": request["model_type"], "result": result}
    if composed:
        if "routing" in content:
            with connect() as db:
                observation = selected_parent(db, item)
            output["routing"] = routing.evaluate(observation.data.content, posterior)
        output["effect"] = plan["effect"]
        output["ranking"] = sorted(posterior, key=lambda name: (-posterior[name]["true"], name))
    belief = Item(id=result_id, workspace_id=ws, source=provider, type="belief.v1",
                  data={"derived_from": [item.id], "probability": probability,
                        "content": output})
    with connect() as db:
        store(db, belief, publish=True)


def recall(item):
    content = item.data.content
    explain = item.type == "observation.v1" and "explain" in content
    if not explain and (item.type != "question.v1" or "ontology" not in content):
        return
    result_id = pending(item, "ontology")
    if result_id is None:
        return
    provider = "ontological_memory"
    query = ({"subject": content["explain"]["effect"], "predicate": "caused_by"}
             if explain else content["ontology"])
    info = discover(provider)
    limit = info["max_facts"]
    with connect() as db:
        rows = db.execute("""
            SELECT id,event->'data'->'content'->'triple',event->'data'->'content'->'noisy_or' FROM items
            WHERE workspace_id=%s AND status='selected' AND event->>'type'='fact.v1'
              AND event->'data'->'content' ? 'triple'
            ORDER BY created_at,id LIMIT %s""", (item.workspace_id, limit + 1)).fetchall()
    if len(rows) > limit:
        result = {"query": query, "status": "capacity_exceeded", "matches": []}
    elif query["predicate"] not in info["predicates"]:
        result = {"query": query, "status": "unsupported_predicate", "matches": []}
    else:
        facts = [dict(triple, id=str(key)) for key, triple, _ in rows]
        result = post(provider, "/query", {"query": query, "facts": facts})
    supports = dict.fromkeys(ref for match in result["matches"] for ref in match["supports"])
    output = {"ontology": result}
    if explain:
        plan = prepare(content["explain"], result, rows)
        output["noisy_or"] = plan
        if "executive" in content:
            output["routing"] = routing.symbolic(content, plan, item.source == "goals.retry")
        for params in plan["causes"].values():
            supports.update(dict.fromkeys(params["sources"]))
    answer = Item(id=result_id, workspace_id=item.workspace_id, source=provider,
                  type="reflection.v1", data={"content": output,
                                               "derived_from": [item.id, *supports]})
    with connect() as db:
        store(db, answer, publish=True)


def selected_parent(db, item):
    if not item.data.derived_from:
        return None
    row = db.execute(
        "SELECT event FROM items WHERE workspace_id=%s AND id=%s AND status='selected'",
        (item.workspace_id, item.data.derived_from[0])).fetchone()
    return Item.model_validate(row[0]) if row else None


def origin(item):
    if item.type != "belief.v1" or item.source != "bayesian" or "ranking" not in item.data.content:
        return
    ws = item.workspace_id
    # Follow the immutable chain, never the most recent observation in the workspace.
    with connect() as db:
        reflection = selected_parent(db, item)
        if not reflection or reflection.type != "reflection.v1" or reflection.source != "ontological_memory":
            return
        observation = selected_parent(db, reflection)
        if not observation or observation.type != "observation.v1":
            return
    if (item.id != uuid5(NAMESPACE_URL, f"modularai:inference:v1:{ws}:{reflection.id}") or
            reflection.id != uuid5(NAMESPACE_URL, f"modularai:ontology:v1:{ws}:{observation.id}")):
        return
    return observation


def imagine(item):
    observation = origin(item)
    if not observation or "simulation" not in observation.data.content:
        return
    route = item.data.content.get("routing")
    if route and route["selected"] not in ("simulate", "simulate_then_optimize"):
        return
    key = pending(item, "simulation")
    if key is None:
        return
    with connect() as db:
        scenario, audit = forecast_inputs(db, observation)
    provider = "forward_simulation"
    if "intervention.v1" not in discover(provider)["models"]:
        raise ValueError("Simulation unavailable")
    try:
        output = post(provider, "/simulate", scenario)
        if audit:
            output["learning"] = audit
        kind = "prediction.v1"
    except HTTPError as error:
        if error.code != 422:
            raise
        output = {"status": "invalid_scenario", "detail": "Check POST /simulate schema"}
        kind = "reflection.v1"
    prediction = Item(id=key, workspace_id=item.workspace_id, source=provider, type=kind,
                      data={"derived_from": [item.id, observation.id],
                            "content": {"simulation": output}})
    with connect() as db:
        store(db, prediction, publish=True)


def recommend(event):
    simulated = event.type == "prediction.v1" and event.source == "forward_simulation"
    if simulated:
        with connect() as db:
            item = selected_parent(db, event)
        if not item or event.id != uuid5(NAMESPACE_URL, f"modularai:simulation:v1:{event.workspace_id}:{item.id}"):
            return
    else:
        item = event
    observation = origin(item)
    if not observation:
        return
    ws = item.workspace_id
    plan_id = pending(event, "decision")
    if plan_id is None:
        return
    content = observation.data.content
    route = item.data.content.get("routing")
    if route and route["selected"] != ("simulate_then_optimize" if simulated else "optimize"):
        return
    if simulated and "simulation" in content:
        fields = ("name", "cause", "cost", "if_present", "if_absent")
        estimates = event.data.content["simulation"]["estimates"]
        decision = {"budget": content["simulation"]["budget"],
                    "actions": [{k: row[k] for k in fields} for row in estimates]}
    elif not simulated and "decision" in content:
        decision = content["decision"]
    elif route and not simulated and content["executive"].get("direct"):
        decision = content["executive"]["direct"]
    else:
        return
    if "expected_utility" not in discover("optimal")["models"]:
        raise ValueError("Expected utility unavailable")
    posterior = item.data.content["result"]["posterior"]
    probabilities = {name: values["true"] for name, values in posterior.items()}
    result = post("optimal", "/decide", {**decision, "probabilities": probabilities})
    plan = Item(id=plan_id, workspace_id=ws, source="optimal", type="plan.v1",
                data={"derived_from": [event.id, observation.id],
                      "content": {"decision": result, "effect": item.data.content["effect"]}})
    with connect() as db:
        store(db, plan, publish=True)


def main():
    handlers = {"memory": (recall, "workspace-memory-v1"),
                "simulation": (imagine, "workspace-simulation-v1"),
                "decision": (recommend, "workspace-decision-v1"),
                "inference": (reason, "workspace-inference-v1")}
    if sys.argv[1:] == ["acquisition"]:
        from acquisition import investigate
        handlers["acquisition"] = (investigate, "workspace-acquisition-v1")
    handler, group = handlers[sys.argv[1] if len(sys.argv) > 1 else "inference"]
    consumer = Consumer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"],
                         "group.id": group, "auto.offset.reset": "earliest",
                         "session.timeout.ms": 10000, "enable.auto.commit": False})
    consumer.subscribe([SELECTED])
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    try:
        while not stopping:
            msg = consumer.poll(0.5)
            if msg is None:
                continue
            if msg.error():
                raise KafkaException(msg.error())
            try:
                item = Item.model_validate_json(msg.value() or b"")
                if msg.key() != item.workspace_id.encode():
                    raise ValueError("Key mismatch")
                handler(item)
            except HTTPError as exc:
                if exc.code not in (400, 413, 422):
                    raise
                logging.warning("Rejected inference at offset %s: HTTP %s", msg.offset(), exc.code)
            except (ValueError, Conflict) as exc:
                logging.warning("Invalid inference at offset %s: %s", msg.offset(), type(exc).__name__)
            consumer.commit(message=msg, asynchronous=False)
    finally:
        consumer.close()


if __name__ == "__main__":
    try:
        main()
    except OSError:
        logging.exception("Inference unavailable, restarting with uncommitted offset")
        time.sleep(3)
        raise

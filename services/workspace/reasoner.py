"""Translate selected observations into attributable workspace beliefs."""
import logging
import os
import signal
import time
from urllib.error import HTTPError
from uuid import NAMESPACE_URL, uuid5

from confluent_kafka import Consumer, KafkaException

from registry import invoke
from workspace import SELECTED, Conflict, Item, connect, store


def reason(item):
    request = item.data.content.get("inference")
    if item.type != "observation.v1" or request is None:
        return
    if not isinstance(request, dict):
        raise ValueError("Expected inference object")

    ws = item.workspace_id
    result_id = uuid5(NAMESPACE_URL, f"modularai:inference:v1:{ws}:{item.id}")
    with connect() as db:
        original = db.execute(
            "SELECT event FROM items WHERE workspace_id=%s AND id=%s AND status='selected'",
            (ws, item.id)).fetchone()
        if not original or original[0] != item.model_dump(mode="json"):
            raise ValueError("Missing or inconsistent selection")
        if db.execute("SELECT 1 FROM items WHERE workspace_id=%s AND id=%s",
                      (ws, result_id)).fetchone():
            return

    provider, result = invoke(request)
    posterior = result["posterior"]
    probability = None
    if request["model_type"] == "beta_bernoulli":
        probability = posterior["mean"]
    elif len(posterior) == 1:
        probability = next(iter(posterior.values()))["true"]

    belief = Item(id=result_id, workspace_id=ws, source=provider, type="belief.v1",
                  data={"derived_from": [item.id], "probability": probability,
                        "content": {"model_type": request["model_type"], "result": result}})
    with connect() as db:
        store(db, belief, publish=True)


def main():
    consumer = Consumer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"],
                         "group.id": "workspace-inference-v1", "auto.offset.reset": "earliest",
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
                reason(item)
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

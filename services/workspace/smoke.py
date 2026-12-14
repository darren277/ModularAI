"""Run inside the API container with the workspace stack running."""
import json
import os
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from uuid import uuid4

from confluent_kafka import Consumer, Producer, TopicPartition
from workspace import OBSERVATIONS, SELECTED, connect

ws = f"smoke-{uuid4()}"
event = dict(id=str(uuid4()), workspace_id=ws, type="observation.v1",
             source="sensor", data={"content": {"text": "Excess vibration"}, "salience": 0.9})


def api(payload=None):
    path = "/items" if payload else f"/workspaces/{ws}/items"
    req = Request("http://localhost:8000" + path, json.dumps(payload).encode() if payload else None,
                  {"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return json.load(response)


config = {"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"]}
reader = Consumer({**config, "group.id": ws, "enable.auto.commit": False})
_, end = reader.get_watermark_offsets(TopicPartition(SELECTED, 0), timeout=10)
reader.assign([TopicPartition(SELECTED, 0, end)])
api(event)
api(event)
for bad, expected in [({**event, "source": "changed"}, 409),
                      ({**event, "data": {"content": {}, "probability": 2}}, 422)]:
    try:
        api(bad)
        raise AssertionError("Unexpected acceptance")
    except HTTPError as error:
        assert error.code == expected

deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    msg = reader.poll(1)
    if msg and msg.key() == ws.encode():
        selected = json.loads(msg.value())
        assert selected["id"] == event["id"]
        break
else:
    raise AssertionError("Missing selected event")
reader.close()

producer = Producer(config)
for record in [selected, {**event, "id": str(uuid4()), "data": {"content": {}, "salience": 0}}]:
    producer.produce(OBSERVATIONS, key=ws, value=json.dumps(record))
assert producer.flush(10) == 0
for _ in range(100):
    records = api()
    if sorted(r["status"] for r in records) == ["deferred", "selected"]:
        break
    time.sleep(0.1)
else:
    raise AssertionError(records)
with connect() as db:
    assert db.execute("SELECT count(*) FROM outbox WHERE topic=%s AND event->>'workspace_id'=%s",
                      (SELECTED,ws)).fetchone()[0] == 1
print("Passed", ws)

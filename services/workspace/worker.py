import json
import logging
import os
import signal

from confluent_kafka import Consumer, Producer, KafkaException
from workspace import (CANDIDATES, OBSERVATIONS, Item, Conflict, connect, decide)


def dispatch(db, producer):
    row = db.execute("""SELECT seq,topic,event FROM outbox WHERE sent_at IS NULL
                        ORDER BY seq LIMIT 1 FOR UPDATE""").fetchone()
    if not row:
        return False
    seq, topic, event = row
    errors = []
    producer.produce(topic, key=event["workspace_id"], value=json.dumps(event, ensure_ascii=False),
                     on_delivery=lambda err, _: errors.append(err))
    if producer.flush(12) or errors != [None]:
        raise RuntimeError(f"Delivery failed: {errors}")
    db.execute("UPDATE outbox SET sent_at=now() WHERE seq=%s", (seq,))
    return True


def main():
    config = {"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"]}
    producer = Producer({**config, "enable.idempotence": True, "message.timeout.ms": 10000})
    consumer = Consumer({**config, "group.id": "workspace-v1", "auto.offset.reset": "earliest",
                         "session.timeout.ms": 10000, "enable.auto.commit": False})
    consumer.subscribe([CANDIDATES, OBSERVATIONS])
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    try:
        with connect() as db:
            while not stopping:
                with db.transaction():
                    busy = dispatch(db, producer)
                msg = consumer.poll(0.01 if busy else 0.5)
                if msg is None:
                    continue
                if msg.error():
                    raise KafkaException(msg.error())
                try:
                    item = Item.model_validate_json(msg.value() or b"")
                    if msg.key() != item.workspace_id.encode():
                        raise ValueError("Key mismatch")
                    with db.transaction():
                        decide(db, item)
                except (ValueError, Conflict) as exc:
                    logging.warning("Skipping %s %s/%s/%s", type(exc).__name__,
                                    msg.topic(), msg.partition(), msg.offset())
                consumer.commit(message=msg, asynchronous=False)
    finally:
        consumer.close()


if __name__ == "__main__":
    main()

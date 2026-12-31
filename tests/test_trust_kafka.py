import json
import time

import certifi

from app.collectors.kafka_feed import FRESH_S, MAX_BACKLOG, TDKafkaFeed, TrustKafkaFeed
from app.collectors.stomp_client import MultiplexStompFeed
from app.config import Settings


class Trust:
    def __init__(self):
        self.got = []

    def handle_message(self, payload):
        self.got.append(payload)


def settings(**changes):
    values = {
        "raildata_trust_kafka_group": "group",
        "raildata_trust_kafka_username": "user",
        "raildata_trust_kafka_password": "secret",
    }
    values.update(changes)
    return Settings(**values)


def test_config_and_readiness_are_separate_from_td():
    configured = settings()
    config = TrustKafkaFeed(configured, None, Trust())._config()
    assert config["ssl.ca.location"] == certifi.where()
    assert config["client.id"] == "uk-activity-radar-trust"
    assert configured.raildata_trust_kafka_ready
    assert not Settings(raildata_trust_kafka_group="group").raildata_trust_kafka_ready


def test_record_reaches_existing_trust_parser_as_kafka():
    trust = Trust()
    feed = TrustKafkaFeed(settings(), None, trust)
    payload = json.dumps([{"header": {"msg_type": "0003"}, "body": {"train_id": "123"}}])
    feed.handle(payload.encode())
    assert trust.got == [("kafka", payload)]
    assert feed.live and feed.messages == 1
    feed.last_message_at = time.monotonic() - FRESH_S - 1
    assert not feed.live


def test_a_full_queue_of_signal_steps_does_not_stop_train_movements_being_read():
    # Seen live: 25 minutes after a restart the step queue was full, so the
    # movements feed had paused at its first 200 messages and its reports
    # were a quarter of an hour old.
    trust, td = Trust(), Trust()
    td.drop_stale_backlog = True
    hub = MultiplexStompFeed(settings(), [trust, td])
    movements = TrustKafkaFeed(settings(), None, trust, hub=hub)
    steps = TDKafkaFeed(settings(), None, td, hub=hub)
    for _ in range(MAX_BACKLOG + 200):
        steps.handle(b"{}")
    assert steps.held_back() and not movements.held_back()
    for _ in range(MAX_BACKLOG + 1):
        movements.handle(b"{}")
    assert movements.held_back()                     # its own backlog still holds its replay back
    assert movements.report()["worker_backlog"] == MAX_BACKLOG + 1 and hub.backlog() == 2 * MAX_BACKLOG + 201

"""Rail Data Marketplace feeds served from Confluent Cloud (Kafka).

One reader for all of them. Partitions are assigned by this process rather
than shared through a consumer group, so an overlapping deploy never splits a
feed between two instances, and each feed starts a few minutes back in its
topic, so the map fills at once after a restart.

Train steps (TD) and train movements (TRUST) replace Network Rail's own STOMP
copies while they are delivering; if one goes quiet, its STOMP copy takes over
again by itself.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

import certifi

from ..models import SourceStatus

FRESH_S = 120              # a feed counts as live for this long after a message
MAX_BACKLOG = 1000         # a replay pauses while this many of its own messages wait for the worker
CATCH_UP_S = 60            # records older than this are the start-up replay


def decode(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    return str(value)


def _broker_logger(name: str):
    """A logger for librdkafka that keeps its last few warnings and errors (no credentials are logged)."""
    lines: deque = deque(maxlen=5)

    class _Keep(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage()[:300])

    log = logging.getLogger(f"radar.kafka.{name}")
    log.setLevel(logging.WARNING)
    log.propagate = False
    log.handlers = [_Keep()]
    return log, lines


class KafkaFeed:
    """Subclasses name the feed's settings and say what to do with a record (``handle``)."""

    prefix = ""                    # settings are raildata_<prefix>_kafka_…; the source is "<prefix>_kafka"
    title = ""                     # "Rail Data Marketplace <title> connected"
    client_id = "uk-activity-radar"
    fallback = ""                  # what is used instead when this one is unavailable
    warm_start_s = 10 * 60         # how far back to start after a restart
    batch = 200
    read_ahead_kb = 8192           # librdkafka's own buffer, kept small: the server has 2 GB
    fetch_max_mb = 4

    def __init__(self, settings, state, consumer_factory=None) -> None:
        self.settings = settings
        self.state = state
        self._factory = consumer_factory
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_message_at = float("-inf")   # never: not live until a record arrives
        self.messages = 0
        self.error: str | None = None
        self.broker_error: str | None = None
        self.behind_s: float | None = None     # age of the newest record read
        self._log, self.broker_log = _broker_logger(type(self).__name__)

    def handle(self, value) -> None:
        raise NotImplementedError

    def held_back(self) -> bool:
        """Whether to leave records in the topic for now."""
        return False

    def _setting(self, name: str) -> str:
        return getattr(self.settings, f"raildata_{self.prefix}_kafka_{name}")

    @property
    def live(self) -> bool:
        return time.monotonic() - self.last_message_at < FRESH_S

    @property
    def catching_up(self) -> bool:
        return self.behind_s is None or self.behind_s > CATCH_UP_S

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"{self.prefix}-kafka", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)

    def report(self) -> dict:
        return {"server": self._setting("bootstrap"), "live": self.live, "messages": self.messages, "error": self.error,
                "behind_s": round(self.behind_s, 1) if self.behind_s is not None else None,
                "seconds_since_message": round(time.monotonic() - self.last_message_at) if self.messages else None,
                "broker_error": self.broker_error, "broker_log": list(self.broker_log)}

    def _config(self) -> dict:
        return {
            "bootstrap.servers": self._setting("bootstrap"),
            "security.protocol": "SASL_SSL",
            "sasl.mechanisms": "PLAIN",
            "sasl.username": self._setting("username"),
            "sasl.password": self._setting("password"),
            # RDM requires a valid certificate bundle. Supplying certifi
            # explicitly avoids platform-dependent CA discovery failures in
            # slim Linux containers such as Render's runtime.
            "ssl.ca.location": certifi.where(),
            "group.id": self._setting("group"),
            "enable.auto.commit": False,
            "auto.offset.reset": "latest",
            "queued.max.messages.kbytes": self.read_ahead_kb,
            "fetch.max.bytes": self.fetch_max_mb * 1024 * 1024,
            "client.id": self.client_id,
        }

    def _consumer(self):
        if self._factory:
            return self._factory()
        from confluent_kafka import Consumer
        # librdkafka's own errors say why a connection failed (DNS, TLS, refused,
        # SASL authentication); "Broker transport failure" alone does not.
        return Consumer({**self._config(), "error_cb": self._broker_error, "logger": self._log})

    def _broker_error(self, error) -> None:
        self.broker_error = str(error)[:300]

    def _assign(self, consumer) -> int:
        from confluent_kafka import TopicPartition
        topic = self._setting("topic")
        meta = consumer.list_topics(topic, timeout=20)
        partitions = sorted((meta.topics.get(topic).partitions or {}).keys()) if meta.topics.get(topic) else []
        if not partitions:
            raise RuntimeError(f"topic {topic} has no partitions visible to this account")
        since_ms = int((time.time() - self.warm_start_s) * 1000)
        try:
            found = consumer.offsets_for_times([TopicPartition(topic, p, since_ms) for p in partitions], timeout=20)
            # -1: nothing that old is kept; read from the end instead.
            starts = [TopicPartition(topic, tp.partition, tp.offset if tp.offset >= 0 else -1) for tp in found]
        except Exception:
            starts = [TopicPartition(topic, p, -1) for p in partitions]
        consumer.assign(starts)
        return len(partitions)

    def _connect(self, consumer) -> str:
        return f" • {self._assign(consumer)} partitions"

    def _note_age(self, record) -> None:
        try:
            kind, stamp = record.timestamp()
            if kind and stamp and stamp > 0:
                self.behind_s = max(0.0, time.time() - stamp / 1000)
        except Exception:
            pass

    def _run(self) -> None:
        delay = 15.0
        while not self._stop.is_set():
            consumer = None
            try:
                consumer = self._consumer()
                detail = self._connect(consumer)
                self.error = None
                self._status(f"Rail Data Marketplace {self.title} connected{detail}")
                delay = 15.0
                while not self._stop.is_set():
                    if self.held_back():
                        self._stop.wait(0.2)
                        continue
                    for record in consumer.consume(num_messages=self.batch, timeout=1.0) or []:
                        problem = record.error()
                        if problem is None:
                            self._note_age(record)
                            self.handle(record.value())
                        elif getattr(problem, "fatal", lambda: False)():
                            raise RuntimeError(str(problem))
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"[:300]
                self._status(f"Rail Data Marketplace {self.title} unavailable: {self.error}{self.fallback}")
            finally:
                try:
                    if consumer is not None:
                        if self.error:
                            consumer.poll(0.5)   # delivers librdkafka's log lines: why it failed
                        consumer.close()
                except Exception:
                    pass
            if self._stop.wait(delay):
                return
            delay = min(600.0, delay * 2)

    def _status(self, message: str) -> None:
        self.state.set_source(SourceStatus(name=f"{self.prefix}_kafka", enabled=True, connected=self.error is None,
                                           mode="live", message=message))


class _WorkerFeed(KafkaFeed):
    """A feed handled by the rail worker thread, in place of the same collector's STOMP copy."""

    def __init__(self, settings, state, collector, hub=None, consumer_factory=None) -> None:
        super().__init__(settings, state, consumer_factory)
        self.collector = collector
        self.hub = hub
        self.sample: str | None = None

    def handle(self, value) -> None:
        text = decode(value)
        if not text:
            return
        if self.sample is None:
            self.sample = text[:400]
        self.messages += 1
        self.last_message_at = time.monotonic()
        if self.hub is not None:
            self.hub.enqueue(self.collector, ("kafka", text))
        else:
            self.collector.handle_message(("kafka", text))

    def held_back(self) -> bool:
        # Its own messages only. This counted both feeds' together: with the
        # step queue full (it holds 1,500), train movements were never read
        # again and the map ran on reports a quarter of an hour old.
        return self.hub is not None and self.hub.backlog(self.collector) > MAX_BACKLOG

    def report(self) -> dict:
        return {**super().report(), "sample": self.sample,
                "worker_backlog": self.hub.backlog(self.collector) if self.hub is not None else None}


class TDKafkaFeed(_WorkerFeed):
    """Train Describer berth steps, as in Network Rail's TD_ALL_SIG_AREA."""

    prefix, title = "td", "TD"
    fallback = "; Network Rail TD in use"
    warm_start_s = 5 * 60

    def held_back(self) -> bool:
        # Only the start-up replay waits for the worker; live steps always go
        # in and the queue drops its oldest, so the map never falls behind.
        return self.catching_up and super().held_back()


class TrustKafkaFeed(_WorkerFeed):
    """TRUST train movements: the same JSON as Network Rail's TRAIN_MVT_ALL_TOC."""

    prefix, title = "trust", "train movements"
    client_id = "uk-activity-radar-trust"
    fallback = "; Network Rail TRUST in use"

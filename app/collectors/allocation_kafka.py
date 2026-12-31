"""Passenger train allocations and consists from Rail Data Marketplace."""
from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET

from .kafka_feed import KafkaFeed, decode

_UID_KEYS = ("trainUid", "trainUID", "train_uid", "uid", "cifTrainUid", "CIF_train_uid")
_HEADCODE_KEYS = ("headcode", "signallingId", "signalling_id", "serviceCode")
_VEHICLE_KEYS = {
    "unitnumber", "unit_number", "vehiclenumber", "vehicle_number",
    "vehicleid", "vehicle_id", "rollingstocknumber", "rolling_stock_number",
}


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _clean_vehicle(value) -> str | None:
    text = re.sub(r"[\s-]+", "", str(value or "").strip().upper())
    return text if re.fullmatch(r"[A-Z]{0,3}\d{4,8}", text) else None


def allocation_records(payload) -> list[dict]:
    """Normalise additive schema versions without guessing service identity."""
    records = []
    for node in _walk(payload):
        uid = next((str(node.get(key) or "").strip() for key in _UID_KEYS if node.get(key)), "")
        headcode = next((str(node.get(key) or "").strip().upper() for key in _HEADCODE_KEYS if node.get(key)), "")
        vehicles = []
        for child in _walk(node):
            for key, value in child.items():
                if str(key).replace("-", "").lower() in _VEHICLE_KEYS:
                    found = _clean_vehicle(value)
                    if found and found not in vehicles:
                        vehicles.append(found)
        if (uid or headcode) and vehicles:
            records.append({"uid": uid or None, "headcode": headcode or None, "vehicles": vehicles})
            break
    return records


def allocation_xml_records(text: str) -> list[dict]:
    """Normalise ERA TAF/TAP ``PassengerTrainConsistMessage`` XML.

    Rail Data Marketplace publishes this topic as namespace-qualified XML,
    despite some portal material describing the wider product as JSON.  A
    consist message can repeat vehicles across multiple allocation sections,
    so keep their document order while de-duplicating them.
    """
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, TypeError, ValueError):
        return []

    def local(element) -> str:
        return element.tag.rsplit("}", 1)[-1]

    headcode = next(
        (str(element.text or "").strip().upper() for element in root.iter()
         if local(element) == "OperationalTrainNumber" and str(element.text or "").strip()),
        "",
    )
    vehicles: list[str] = []
    for element in root.iter():
        if local(element) != "VehicleId":
            continue
        vehicle = _clean_vehicle(element.text)
        if vehicle and vehicle not in vehicles:
            vehicles.append(vehicle)
    if not headcode or not vehicles:
        return []
    return [{"uid": None, "headcode": headcode, "vehicles": vehicles}]


class AllocationKafkaFeed(KafkaFeed):
    prefix, title = "allocation", "train allocations"
    client_id = "uk-activity-radar-allocation"

    def __init__(self, settings, state, consumer_factory=None) -> None:
        super().__init__(settings, state, consumer_factory)
        self.allocations = 0
        self.enriched = 0
        self.malformed = 0

    def handle(self, value) -> None:
        text = decode(value)
        if not text:
            return
        if text.lstrip().startswith("<"):
            records = allocation_xml_records(text)
        else:
            try:
                payload = json.loads(text)
            except (TypeError, json.JSONDecodeError):
                self.malformed += 1
                return
            records = allocation_records(payload)
        if not records:
            self.malformed += 1
            return
        self.messages += 1
        self.last_message_at = time.monotonic()
        for record in records:
            self.allocations += 1
            train = None
            if record["uid"]:
                train = self.state.find_train_by_uid(record["uid"])
            if train is None and record["headcode"]:
                train = self.state.find_train_by_headcode(record["headcode"])
            if train is None:
                continue
            if self.state.patch_train(train.id, formation=record["vehicles"], vehicle_ref=record["vehicles"][0]):
                self.enriched += 1

    def report(self) -> dict:
        return {**super().report(), "topic": self._setting("topic"), "allocations": self.allocations,
                "enriched": self.enriched, "malformed": self.malformed}

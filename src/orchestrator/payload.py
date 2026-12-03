"""Build the pipeline payload for one stored record (P3-3).

The payload has the shape described in config/field_crosswalk.csv:
  {"metadata": {...}, "data": {"record": {...}, "incident": {...}, "journey": {...},
                               "victims": {...}, "perpetrators": {...}}}
All IDs are generated here from the record ID, never typed by a user (P1-1 decisions).
"""
import re
from datetime import date, datetime

import pandas as pd

# IDs and usernames that may appear in file names or IRIs (P2-3).
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

SCHEMA_VERSION = 2

# The places of an incident report: form slot -> category (SKOS notation in the HDS CDM, "Incident geographical
# context" specification). Journey end is split in the incident location and the detention location; the
# victims at the time of the report in the reporting location and the report detention location.
LOCATION_SLOTS = {
    "departure": "lastPlaceOfDeparture",
    "incident": "incidentLocation",
    "detention": "detentionLocation",
    "reporting": "reportingLocation",
    "report_detention": "reportDetentionLocation",
}
LOCATION_FIELDS = ("country", "region", "town", "latitude", "longitude", "details", "address", "precision",
                   "status", "shelter_type", "shelter_description")
SENSITIVE = "SensitiveDataInstance"
CLASSIFIED = "ClassifiedPrivacySensitiveDataInstance"
ARCHIVE_PARTS = 3


def is_safe_id(value):
    return isinstance(value, str) and bool(SAFE_ID.fullmatch(value))


def archive_string(topic_number, record_number, version):
    """TOPIC.RECORD.VERSION, three digits each: 001.002.001. None while a number is missing."""
    if not (topic_number and record_number and version):
        return None
    return ".".join(f"{n:0{ARCHIVE_PARTS}d}" for n in (topic_number, record_number, version))


def _clean(value):
    """JSON-safe copy: dates as ISO strings, empty text as None."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, str) and not value.strip():
        return None
    return value


def reported_at(incident):
    """(reported date, reported date and time). Exactly one is set: the date alone when no time was entered,
    otherwise the date and time ('2026-01-05T14:30:00'). A time is never invented for a date-only entry."""
    day, clock = incident.get("reported_date"), incident.get("reported_time")
    if not day:
        return None, None
    if clock and len(str(clock)) == 5:
        return None, f"{day}T{clock}:00"
    return str(day), None


def _items(entries, key="type"):
    """Keep only entries that have a value for `key` (drops half-filled rows)."""
    return [e for e in (entries or []) if isinstance(e, dict) and e.get(key)]


def _persons(entries):
    """People in a provenance role: an alias or short description (never a required real name), how they know
    it, and the marking that tells queries to treat the entry as sensitive."""
    return [{"alias": e["alias"], "basis": e.get("basis"), "sensitivity": SENSITIVE}
            for e in _items(entries, "alias")]


def _locations(slots):
    """One entry per place that has any value. An address makes the place a classified privacy sensitive instance."""
    out = []
    for slot, category in LOCATION_SLOTS.items():
        place = (slots or {}).get(slot) or {}
        if not any(place.get(k) not in (None, "") for k in LOCATION_FIELDS):
            continue
        out.append({"type": category, **{k: place.get(k) for k in LOCATION_FIELDS},
                    "sensitivity": CLASSIFIED if place.get("address") else None})
    return out


def _perpetrators(entries):
    out = []
    for e in _items(entries, "category"):
        out.append({"category": e["category"], "nationality": e.get("nationality"), "alias": e.get("alias"),
                    "sensitivity": CLASSIFIED if e.get("alias") else None})
    return out


def build_payload(record, topic=None):
    """`record` is a stored record dict (see ui/store.py); `topic` the topic dict (title, description, number)."""
    rid = record["id"]
    suffix = rid.split("-", 1)[-1]
    data = _clean(record["data"])
    inc = data.get("incident") or {}
    journey = data.get("journey") or {}
    victims = data.get("victims") or {}
    perps = data.get("perpetrators") or {}
    rec = data.get("record") or {}
    topic = topic or {}
    reported_day, reported_moment = reported_at(inc)
    author_alias = rec.get("author_alias")
    topic_number = topic.get("topic_number") or None

    return {
        "metadata": {"submitted_by": record["owner"], "submitted_at": record["submitted"].isoformat()},
        "data": {
            "record": {
                "record_id": rid,
                "source_id": record["owner"],       # the logged-in user: the data entry operator
                "author_id": f"author-{suffix}" if author_alias else record["owner"],
                "author_alias": author_alias,       # empty: the logged-in user is also the record author
                "author_sensitivity": SENSITIVE if author_alias else None,
                "topic_id": record["topic_id"],
                "topic_title": topic.get("title"),
                "topic_description": topic.get("description") or None,
                "topic_number": topic_number,
                "record_number": record.get("record_number") or None,
                "record_version": record.get("record_version") or None,
                "archive_string": archive_string(topic_number, record.get("record_number"),
                                                 record.get("record_version")),
                "date_recorded": record["submitted"].isoformat(timespec="seconds"),
                "corrects": record["corrects"],
                "correction_reason": record["reason"] or None,
            },
            "incident": {
                "incident_id": f"I-{suffix}",
                "reported_date": reported_day,
                "reported_at": reported_moment,
                "sources": _items(inc.get("sources")),
                "domains": [d for d in (inc.get("domains") or []) if d],
                "types": _items(inc.get("types")),
                "description": inc.get("description") or record.get("narrative") or None,
                "victim_descriptions": _items(inc.get("victim_descriptions")),
                "reporters": _persons(inc.get("reporters")),
                "source_persons": _persons(inc.get("source_persons")),
                "witnesses": _persons(inc.get("witnesses")),
                "locations": _locations(inc.get("locations")),
            },
            "journey": {"description": journey.get("description")},
            "victims": {
                "group_size": victims.get("group_size"), "male_count": victims.get("male"),
                "female_count": victims.get("female"), "other_gender_count": victims.get("other"),
                "age_ranges": [a for a in (victims.get("age_ranges") or []) if a],
                "nationalities": [n for n in (victims.get("nationalities") or []) if n],
                "description": victims.get("description"),
            },
            "perpetrators": {
                "categories": _perpetrators(perps.get("categories")),
                "description": perps.get("description"),
            },
        },
    }


def payload_to_frame(payload):
    """Flatten to one row with columns like data_victims_group_size (same rule as the cleaner).

    Lists (the multi-select fields) stay lists inside one cell; the mapping repeats per item.
    """
    return pd.json_normalize(payload, sep="_")

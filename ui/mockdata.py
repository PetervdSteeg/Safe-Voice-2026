"""Create synthetic records for demos, tests and the HDS portal. Nothing here is real data.

    python -m ui.mockdata --user alice --records 20            create and upload
    python -m ui.mockdata --user alice --records 20 --no-upload   create only (upload later with Retry)

The records go through the normal path (SQLite, cleaning, RDF, shape check, AllegroGraph), so they also
prove that the mapping produces valid HDS data. Every topic name starts with "[MOCK]" and every description says
it is synthetic. `--user` must be a user from SAFEVOICE_USERS to see the data in the app.
"""
import os
import random
import sys
from datetime import date, timedelta

import pandas as pd

from ui import store

DROPDOWNS = os.path.join("config", "UI_drop_downs.csv")
_FALLBACK = {"Country": ["Sudan", "Uganda", "Kenya", "Ethiopia"], "Nationality": ["Ethiopia", "Eritrea", "Sudan"],
             "Information source": ["WhatsApp", "Phone conversation", "Personal meeting"],
             "Incident type": ["Abduction", "Ransom payment", "Captivity", "Extortion"],
             "Victim description": ["Refugee", "Migrant", "Family"],
             "Shelter type": ["Refugee camp", "Prison", "Warehouse"],
             "Perpetrator category": ["Human trafficking agent(s)", "Transporters", "Police"],
             "Age range": ["Under 5", "12-17", "18-24", "25-39"],
             "Basis of knowledge": ["Direct observation", "Personal experience", "Received from another person"],
             "Location precision": ["Settlement", "District", "Region"],
             "Location status": ["Confirmed", "Approximate"]}
_TOWNS = ["Mock Town A", "Mock Town B", "Mock Village C", "Mock City D"]


def _options():
    try:
        frame = pd.read_csv(DROPDOWNS, dtype=str, encoding="utf-8-sig")
        return {c: frame[c].dropna().tolist() for c in _FALLBACK if c in frame.columns} | {
            c: v for c, v in _FALLBACK.items() if c not in frame.columns}
    except (OSError, ValueError):
        return dict(_FALLBACK)


def _place(rng, opts):
    return {"country": rng.choice(opts["Country"]), "region": "Mock Region", "town": rng.choice(_TOWNS),
            "latitude": round(rng.uniform(-5, 20), 3), "longitude": round(rng.uniform(25, 45), 3),
            "details": "Synthetic place.", "precision": rng.choice(opts["Location precision"]),
            "status": rng.choice(opts["Location status"])}


def _person(rng, opts, label):
    return [{"alias": f"Synthetic {label}", "basis": rng.choice(opts["Basis of knowledge"])}]


def _pick(rng, values, count, detail=""):
    return [{"type": v, "detail": detail} for v in rng.sample(values, min(count, len(values)))]


def make_data(rng, opts, full):
    """Structured data for one record (current schema); with full=False most optional fields stay empty."""
    if not full:
        return {"schema": 2, "record": {}, "incident": {"description": "Synthetic incident."}, "victims": {"group_size": rng.randint(1, 4)}}
    day = date(2026, 1, 1) + timedelta(days=rng.randint(0, 200))
    size = rng.randint(2, 8)
    male = rng.randint(0, size)
    return {
        "schema": 2,
        "record": {"author_alias": "Synthetic author" if rng.random() < 0.3 else ""},
        "incident": {"reported_date": day, "reported_time": f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}",
                     "sources": _pick(rng, opts["Information source"], 2, "Synthetic."),
                     "domains": ["humanTrafficking"], "types": _pick(rng, opts["Incident type"], 2),
                     "description": "Synthetic incident description. It is not based on a real case.",
                     "victim_descriptions": _pick(rng, opts["Victim description"], 2),
                     "reporters": _person(rng, opts, "reporter"), "source_persons": _person(rng, opts, "source"),
                     "witnesses": _person(rng, opts, "witness"),
                     "locations": {
                         "departure": _place(rng, opts), "incident": _place(rng, opts),
                         "detention": _place(rng, opts) | {"shelter_type": rng.choice(opts["Shelter type"]),
                                                          "shelter_description": "Synthetic shelter."},
                         "reporting": _place(rng, opts),
                         "report_detention": _place(rng, opts) | {"shelter_type": rng.choice(opts["Shelter type"]),
                                                                  "shelter_description": "Synthetic shelter."}}},
        "journey": {"description": "Synthetic journey."},
        "victims": {"group_size": size, "male": male, "female": size - male, "other": 0,
                    "age_ranges": rng.sample(opts["Age range"], 2),
                    "nationalities": rng.sample(opts["Nationality"], 2), "description": "Synthetic victims."},
        "perpetrators": {"categories": [{"category": c, "nationality": rng.choice(opts["Nationality"]),
                                         "alias": "Synthetic alias" if rng.random() < 0.3 else ""}
                                        for c in rng.sample(opts["Perpetrator category"], 2)],
                         "description": "Synthetic perpetrators."},
    }


def generate(user, records=20, seed=7, upload=True):
    """Create 2 topics and `records` synthetic records for `user`. Returns the list of stored records."""
    rng, opts = random.Random(seed), _options()
    if not upload:
        original, store.run_pipeline = store.run_pipeline, lambda df: (df, "Failed: Ingestion Error")
    try:
        topics = [store.create_topic(user, f"[MOCK] Topic {n}", "Synthetic topic for demos.") for n in "AB"]
        stored = []
        for i in range(1, records + 1):
            topic = topics[i % 2]
            corrects = None
            if i % 5 == 0 and stored:  # every fifth record corrects an earlier one in the same topic
                earlier = [r for r in stored if r["topic_id"] == topic["id"]]
                corrects = earlier[-1]["id"] if earlier else None
            stored.append(store.submit_record(
                user, topic["id"], "", "",
                make_data(rng, opts, full=i % 4 != 0), corrects=corrects,
                reason="Synthetic correction." if corrects else ""))
        return stored
    finally:
        if not upload:
            store.run_pipeline = original


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--user" not in argv:
        print(__doc__)
        return 2
    user = argv[argv.index("--user") + 1]
    count = int(argv[argv.index("--records") + 1]) if "--records" in argv else 20
    stored = generate(user, count, upload="--no-upload" not in argv)
    synced = sum(r["sync_status"] == store.SYNCED for r in stored)
    print(f"Created {len(stored)} synthetic records for {user}: {synced} in the database.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

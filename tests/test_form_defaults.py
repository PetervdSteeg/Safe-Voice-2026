"""W1-06: an untouched form must not submit plausible but false values (0.0 coordinates, first drop-down option)."""
from streamlit.testing.v1 import AppTest


def _form():
    from ui import views
    views.record_form("alice", {"id": "T-1", "title": "Topic"})


def test_untouched_form_has_no_default_values():
    at = AppTest.from_function(_form, default_timeout=60).run()
    assert not at.exception
    assert len(at.number_input) >= 7 and len(at.selectbox) >= 4
    assert all(n.value is None for n in at.number_input), [n.label for n in at.number_input if n.value is not None]
    assert all(s.value is None for s in at.selectbox), [s.label for s in at.selectbox if s.value is not None]
    assert all(d.value is None for d in at.date_input)


def test_empty_form_cannot_be_submitted():
    at = AppTest.from_function(_form, default_timeout=60).run()
    next(b for b in at.button if b.label == "Review and submit").click().run()
    assert any("Write the description of the incident." in e.value for e in at.error)


def test_multiselect_fields_start_empty_except_the_default_domain():
    at = AppTest.from_function(_form, default_timeout=60).run()
    values = {m.label: m.value for m in at.multiselect}
    assert values["Domain"] == ["humanTrafficking"]
    assert all(v == [] for label, v in values.items() if label != "Domain"), values


def test_choosing_an_option_shows_a_free_text_box_for_it():
    at = AppTest.from_function(_form, default_timeout=60).run()
    next(m for m in at.multiselect if m.label == "Channel of information").select("WhatsApp").run()
    assert any(t.label.startswith("WhatsApp:") for t in at.text_input)


def _record_page():
    import os, tempfile
    from ui import audit, store, views
    saved = store.DB_PATH, audit.AUDIT_LOG, store.run_pipeline  # AppTest runs in this process: put things back
    store.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    audit.AUDIT_LOG = os.path.join(tempfile.mkdtemp(), "audit.log")
    store.run_pipeline = lambda df: (df, "Success")
    topic = store.create_topic("alice", "Topic", "")
    data = {"schema": 2, "record": {"author_alias": "the editor"},
            "incident": {"description": "Incident text", "domains": ["humanTrafficking"],
                         "sources": [{"type": "WhatsApp", "detail": "voice"}],
                         "witnesses": [{"alias": "a neighbour", "basis": "Direct observation"}],
                         "locations": {"report_detention": {"town": "Kassala", "shelter_type": "Warehouse",
                                                            "address": "Hidden street 1"}}},
            "victims": {"group_size": 4}, "perpetrators": {"categories": [{"category": "Police", "nationality": "Libya"}]}}
    rec = store.submit_record("alice", topic["id"], "", "", data)
    try:
        views.record_page("alice", topic, rec)
    finally:
        store.DB_PATH, audit.AUDIT_LOG, store.run_pipeline = saved


def test_record_page_shows_the_new_layout():
    at = AppTest.from_function(_record_page, default_timeout=60).run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Incident text" in text and "WhatsApp (voice)" in text and "Police (Libya)" in text and "Record 1" in text
    assert "Archive 001.001.001" in text                                  # topic.record.version
    assert "the editor" in text and "a neighbour (direct observation)" in text
    assert "Report detention location" in text and "Classified privacy sensitive" in text

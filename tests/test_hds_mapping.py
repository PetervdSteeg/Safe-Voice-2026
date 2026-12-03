"""HDS mapping tests (P4): shared HDS terms in the core mapping, SafeVoice terms in the application
mapping, the HDS shapes check before upload, and the provenance of every record."""
import re
from datetime import date, datetime

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from src.cleaning import run_clean_pipeline
from src.orchestrator import pipeline
from src.orchestrator.payload import build_payload, payload_to_frame
from src.transform import mapper
from src.validation import shacl

HDS = Namespace("https://vodan-development.github.io/HDS-Centralized-Common-Data-Model/hds-cdm.ttl#")
EX = Namespace("https://w3id.org/dsip/eepa/")
SCHEMA = Namespace("http://schema.org/")
PROV = Namespace("http://www.w3.org/ns/prov#")
DCT = Namespace("http://purl.org/dc/terms/")

CDMX = Namespace("https://w3id.org/dsip/cdm/")


def _place(country=None, region=None, town=None, lat=None, lon=None, **more):
    return {"country": country, "region": region, "town": town, "latitude": lat, "longitude": lon, "details": None,
            "address": None, "precision": None, "status": None, "shelter_type": None, "shelter_description": None, **more}


FULL = {
    "schema": 2,
    "record": {"author_alias": "the editor"},
    "incident": {
        "reported_date": date(2026, 1, 5), "reported_time": "14:30",
        "sources": [{"type": "WhatsApp", "detail": "voice note"}, {"type": "Other", "detail": ""}],
        "domains": ["humanTrafficking", "migration"],
        "types": [{"type": "Abduction", "detail": "at night"}, {"type": "Ransom payment", "detail": ""}],
        "description": "Free text about the incident",
        "victim_descriptions": [{"type": "Family", "detail": ""}, {"type": "With infant(s)", "detail": "one baby"}],
        "reporters": [{"alias": "caller", "basis": "Received from another person"}],
        "source_persons": [{"alias": "an aunt", "basis": "Personal experience"}, {"alias": "", "basis": None}],
        "witnesses": [{"alias": "a fellow traveller", "basis": "Direct observation"}],
        "locations": {
            "departure": _place("Eritrea", None, "Asmara", precision="Settlement", status="Confirmed"),
            "incident": _place("Libya", None, "Tripoli", precision="District", status="Approximate"),
            "detention": _place("Libya", None, "Tripoli", shelter_type="Prison", precision="Named facility"),
            "reporting": _place("Sudan", "Kassala", "Kassala", 15.4512, 36.4, details="outskirts"),
            "report_detention": _place("Sudan", "Kassala", "Kassala", shelter_type="Warehouse",
                                       shelter_description="no windows", address="Hidden street 1"),
        }},
    "journey": {"description": "walked for days"},
    "victims": {"group_size": 5, "male": 2, "female": 3, "other": 0, "age_ranges": ["12-17", "25-39"],
                "nationalities": ["Eritrea", "Sudan"], "description": "mixed group"},
    "perpetrators": {"categories": [{"category": "Police", "nationality": "Libya", "alias": "the captain"},
                                    {"category": "Transporters", "nationality": None, "alias": ""}],
                     "description": "uniformed men"},
}


TOPIC = {"title": "Border crossing", "description": "About the border", "topic_number": 1}


def _record(data, corrects=None, reason="", rid="R-AB12CD34EF"):
    return {"id": rid, "topic_id": "T-1234567890", "owner": "alice", "title": "Record 1", "narrative": "",
            "submitted": datetime(2026, 3, 1, 12, 0, 0), "corrects": corrects, "reason": reason, "data": data,
            "record_number": 1, "record_version": 1}


def _graph(data, **kw):
    df = run_clean_pipeline(payload_to_frame(build_payload(_record(data, **kw), TOPIC)))
    nt = mapper.generate_triples(df)
    return nt, Graph().parse(data=nt, format="nt")


def test_core_terms_follow_the_hds_cdm():
    _, g = _graph(FULL)
    inc, rec, topic = EX["incident_R-AB12CD34EF"], EX["record_R-AB12CD34EF"], EX["topic_T-1234567890"]
    assert (inc, RDF.type, HDS.Incident) in g
    assert {str(o) for o in g.objects(inc, HDS.incidentDomain)} == {str(HDS.humanTrafficking), str(HDS.migration)}
    assert (EX.agent_alice, RDF.type, PROV.Agent) in g
    assert (inc, HDS.victimCount, Literal(5, datatype=XSD.integer)) in g
    assert (inc, HDS.reportedAt, Literal("2026-01-05T14:30:00", datatype=XSD.dateTime)) in g
    assert not list(g.objects(inc, SCHEMA.startDate)), "the reported time is not the time of the incident"
    assert (inc, DCT.description, Literal("Free text about the incident")) in g
    # topic (SafeVoice extension) and record: the record only holds metadata
    assert (topic, RDF.type, CDMX.Topic) in g and (topic, CDMX.hasRecord, rec) in g
    assert (topic, CDMX.topicNumber, Literal(1, datatype=XSD.integer)) in g
    assert (rec, CDMX.archiveString, Literal("001.001.001")) in g
    assert (topic, DCT.description, Literal("About the border")) in g
    assert (topic, DCT.title, Literal("Border crossing")) in g
    assert (rec, RDF.type, HDS.Record) in g and (rec, HDS.describesIncident, inc) in g
    assert (rec, HDS.recordNumber, Literal(1, datatype=XSD.integer)) in g
    assert (rec, HDS.recordVersion, Literal(1, datatype=XSD.integer)) in g
    assert (rec, HDS.enteredBy, EX.agent_alice) in g
    author = next(g.objects(rec, HDS.authoredBy))
    assert (author, RDF.type, HDS.Person) in g and (author, DCT.description, Literal("the editor")) in g
    assert g.value(rec, DCT.created).datatype == XSD.dateTime
    assert not any(g.objects(rec, DCT.description)), "a record holds no incident content"


def test_multi_select_fields_become_one_node_per_option():
    _, g = _graph(FULL)
    inc = EX["incident_R-AB12CD34EF"]
    sources = list(g.objects(inc, HDS.informationSource))
    assert len(sources) == 2
    details = {str(g.value(s, HDS.sourceType)): g.value(s, DCT.description) for s in sources}
    assert details == {"WhatsApp": Literal("voice note"), "Other": None}
    chars = {str(g.value(c, HDS.characteristic)) for c in g.objects(inc, HDS.incidentCharacteristic)}
    assert chars == {"Abduction", "Ransom payment"}
    cats = {str(g.value(c, HDS.victimCategory)) for c in g.objects(inc, HDS.victimDescriptor)}
    assert cats == {"Family", "With infant(s)"}


def _places(g, inc):
    return {str(t).split("#")[-1]: p for p in g.objects(inc, HDS.hasLocation) for t in g.objects(p, HDS.locationType)}


def test_location_shelter_journey_victims_and_perpetrators():
    _, g = _graph(FULL)
    inc = EX["incident_R-AB12CD34EF"]
    places = _places(g, inc)
    assert set(places) == {"lastPlaceOfDeparture", "incidentLocation", "detentionLocation", "reportingLocation",
                           "reportDetentionLocation"}
    assert all((p, RDF.type, HDS.LocationAssertion) in g for p in places.values())
    assert all((p, HDS.associatedEventOrStage, inc) in g for p in places.values())
    assert (places["reportDetentionLocation"], HDS.shelterType, Literal("Warehouse")) in g
    assert (places["detentionLocation"], HDS.shelterType, Literal("Prison")) in g
    assert (places["lastPlaceOfDeparture"], HDS.locationPrecision, Literal("Settlement")) in g
    assert (places["incidentLocation"], HDS.locationStatus, Literal("Approximate")) in g
    assert (places["reportingLocation"], SCHEMA.addressCountry, Literal("Sudan")) in g
    assert (places["reportingLocation"], SCHEMA.latitude, Literal(15.451, datatype=XSD.float)) in g  # rounded to 3 decimals
    journey = EX["journey_R-AB12CD34EF"]
    assert (inc, HDS.hasJourney, journey) in g and (journey, RDF.type, HDS.Journey) in g
    assert (journey, DCT.description, Literal("walked for days")) in g
    group = EX["victims_R-AB12CD34EF"]
    assert (inc, HDS.involves, group) in g and (group, RDF.type, HDS.VictimGroup) in g
    assert (group, HDS.groupSize, Literal(5, datatype=XSD.integer)) in g
    assert {str(o) for o in g.objects(group, HDS.ageRange)} == {"12-17", "25-39"}
    assert {str(o) for o in g.objects(group, HDS.nationality)} == {"Eritrea", "Sudan"}
    perps = EX["perpetrators_R-AB12CD34EF"]
    assert (inc, HDS.involves, perps) in g and (perps, RDF.type, HDS.PerpetratorGroup) in g
    members = list(g.subjects(DCT.isPartOf, perps))
    assert {str(g.value(m, HDS.perpetratorCategory)) for m in members} == {"Police", "Transporters"}
    police = next(m for m in members if str(g.value(m, HDS.perpetratorCategory)) == "Police")
    assert (police, HDS.nationality, Literal("Libya")) in g
    # an optional alias is marked as classified privacy sensitive; entries without one carry no marking
    assert (police, DCT.description, Literal("the captain")) in g
    assert (police, HDS.sensitivity, HDS.ClassifiedPrivacySensitiveDataInstance) in g
    transporter = next(m for m in members if str(g.value(m, HDS.perpetratorCategory)) == "Transporters")
    assert not list(g.objects(transporter, HDS.sensitivity))


def test_schema_org_uses_the_cdm_namespace_and_real_terms():
    nt, _ = _graph(FULL)
    assert "https://schema.org/" not in nt
    for wrong in ("schema.org/Nationality", "schema.org/Age", "schema.org/Gender", "schema.org/Identifier"):
        assert wrong not in nt


def test_graph_conforms_to_the_hds_shapes():
    _, g = _graph(FULL)
    assert shacl.validate_graph(g) == (True, "")


def test_minimal_record_has_no_empty_nodes_or_half_made_iris():
    nt, g = _graph({})
    assert shacl.validate_graph(g)[0]
    for absent in ("victims_R", "perpetrators_R", "journey_R", "loc_R", "source_R", "characteristic_R", "reporter_R",
                   "witness_R", "infosource_R"):
        assert absent not in nt, f"{absent} written for an empty record"
    assert not re.search(r"_>", nt), "an IRI was cut off after an empty placeholder"
    assert "prov:wasRevisionOf" not in nt and "wasRevisionOf" not in nt


def test_correction_links_to_the_corrected_incident():
    _, g = _graph(FULL, corrects="R-0000000001", reason="typo", rid="R-AB12CD34EE")
    inc = EX["incident_R-AB12CD34EE"]
    assert (inc, PROV.wasRevisionOf, EX["incident_R-0000000001"]) in g
    assert any(str(o) == "typo" for o in g.objects(inc, URIRef("https://w3id.org/dsip/cdm/correctionReason")))
    assert shacl.validate_graph(g)[0]


def test_provenance_activity_names_agent_time_and_mapping_version():
    _, g = _graph(FULL)
    act = EX["transformation_R-AB12CD34EF"]
    assert (act, RDF.type, PROV.Activity) in g
    assert (act, PROV.wasAssociatedWith, EX.agent_alice) in g
    assert (act, PROV.generated, EX["incident_R-AB12CD34EF"]) in g
    assert re.fullmatch(r"[0-9a-f]{12}", str(g.value(act, URIRef("https://w3id.org/dsip/cdm/mappingVersion"))))
    assert g.value(act, PROV.endedAtTime).datatype == XSD.dateTime
    assert (EX["incident_R-AB12CD34EF"], PROV.wasGeneratedBy, act) in g
    assert "EEPA" not in str(list(g.objects(None, PROV.wasAssociatedWith)))  # the old constant is gone


# ---------------------------------------------------------------- the shapes check itself

def test_shapes_reject_wrong_types_and_report_no_values():
    _, g = _graph(FULL)
    inc = EX["incident_R-AB12CD34EF"]
    g.set((inc, HDS.victimCount, Literal("secret text", datatype=XSD.string)))
    g.set((inc, SCHEMA.startDate, Literal("2026-01-05", datatype=XSD.date)))
    conforms, summary = shacl.validate_graph(g)
    assert not conforms and "victimCount" in summary and "startDate" in summary
    assert "secret text" not in summary


def test_agent_and_location_types_are_checked():
    _, g = _graph(FULL)
    g.add((EX["incident_R-AB12CD34EF"], SCHEMA.location, EX.not_a_location))
    assert not shacl.validate_graph(g)[0]


def test_validation_can_be_switched_off(monkeypatch, tmp_path):
    bad = tmp_path / "bad.nt"
    bad.write_text(f'<{EX.i}> <{HDS.victimCount}> "x" .\n<{EX.i}> <{RDF.type}> <{HDS.Incident}> .\n')
    assert shacl.validate_nt_file(str(bad))[0] is False
    monkeypatch.setenv("SAFEVOICE_VALIDATE_RDF", "off")
    assert shacl.validate_nt_file(str(bad)) == (True, "")


# ---------------------------------------------------------------- pipeline hookup

@pytest.fixture
def fake_pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(mapper, "INTERMEDIATE_DIR", str(tmp_path / "intermediate"))
    monkeypatch.setattr(pipeline, "PROCESSED_NT_DIR", str(tmp_path / "processed"))
    (tmp_path / "processed").mkdir()
    uploads = []
    monkeypatch.setattr(pipeline, "ingest_rdf_file", lambda path, source_id: uploads.append(path) or True)
    return uploads, tmp_path


def test_valid_record_is_uploaded(fake_pipeline):
    uploads, _ = fake_pipeline
    _, status = pipeline.run_full_pipeline(payload_to_frame(build_payload(_record(FULL), TOPIC)))
    assert status == "Success" and len(uploads) == 1


def test_record_that_fails_the_shapes_is_not_uploaded_and_leaves_no_file(fake_pipeline, monkeypatch):
    uploads, tmp = fake_pipeline
    monkeypatch.setattr(shacl, "last_report", "")
    monkeypatch.setattr(shacl, "validate_nt_file", lambda path: (False, "1 problem(s): victimCount (DatatypeConstraintComponent)"))
    _, status = pipeline.run_full_pipeline(payload_to_frame(build_payload(_record(FULL), TOPIC)))
    assert status == "Failed: Validation Error" and uploads == []
    assert not list((tmp / "intermediate").glob("*.nt"))


# ---------------------------------------------------------------- mapping files

def test_mapping_files_are_merged_and_duplicates_refused(tmp_path):
    (tmp_path / "a.yml").write_text("mappings:\n  one: {s: 'ex:a', po: []}\n")
    (tmp_path / "b.yml").write_text("mappings:\n  one: {s: 'ex:b', po: []}\n")
    (tmp_path / "main.yml").write_text("prefixes: {ex: 'http://e/'}\ninclude: [a.yml]\n")
    _, mappings = mapper.load_mapping_config(str(tmp_path / "main.yml"))
    assert list(mappings) == ["one"]
    (tmp_path / "main.yml").write_text("prefixes: {ex: 'http://e/'}\ninclude: [a.yml, b.yml]\n")
    with pytest.raises(ValueError):
        mapper.load_mapping_config(str(tmp_path / "main.yml"))


def test_core_and_application_layers_are_separate_files():
    prefixes, mappings = mapper.load_mapping_config()
    assert "hds" in prefixes and prefixes["schema"] == "http://schema.org/"
    core = mapper.yaml.safe_load(open("config/mapping_core.yml", encoding="utf-8"))["mappings"]
    app = mapper.yaml.safe_load(open("config/mapping_application.yml", encoding="utf-8"))["mappings"]
    assert set(core) | set(app) == set(mappings) and not set(core) & set(app)
    assert "hds:humanTrafficking" in str(app) and "humanTrafficking" not in str(core)  # the domain tag is application-specific


# ---------------------------------------------------------------- controlled terms and limits

def test_values_outside_the_controlled_lists_are_rejected():
    _, g = _graph(FULL)
    node = next(g.objects(EX["incident_R-AB12CD34EF"], HDS.informationSource))
    g.set((node, HDS.sourceType, Literal("Carrier pigeon")))
    conforms, summary = shacl.validate_graph(g)
    assert not conforms and "sourceType" in summary


def test_topic_description_is_limited_to_250_words():
    _, g = _graph(FULL)
    topic = EX["topic_T-1234567890"]
    g.set((topic, DCT.description, Literal(" ".join(["word"] * 250))))
    assert shacl.validate_graph(g)[0]
    g.set((topic, DCT.description, Literal(" ".join(["word"] * 251))))
    conforms, summary = shacl.validate_graph(g)
    assert not conforms and "description" in summary


def test_a_date_without_a_time_stays_a_date():
    data = {**FULL, "incident": {**FULL["incident"], "reported_time": None}}
    _, g = _graph(data)
    inc = EX["incident_R-AB12CD34EF"]
    assert list(g.objects(inc, HDS.reportedAt)) == [Literal("2026-01-05", datatype=XSD.date)]
    assert shacl.validate_graph(g) == (True, "")


def test_profile_shapes_require_generated_metadata_and_a_topic_title():
    for missing in ((HDS.enteredBy), (HDS.authoredBy), (CDMX.archiveString)):
        _, g = _graph(FULL)
        g.remove((EX["record_R-AB12CD34EF"], missing, None))
        assert not shacl.validate_graph(g)[0], missing
    _, g = _graph(FULL)
    g.remove((EX["topic_T-1234567890"], DCT.title, None))
    assert not shacl.validate_graph(g)[0]


def test_archive_string_follows_topic_record_version():
    from src.orchestrator.payload import archive_string
    assert archive_string(2, 1, 1) == "002.001.001"      # a new topic
    assert archive_string(1, 2, 1) == "001.002.001"      # a new record in topic 1
    assert archive_string(1, 1, 2) == "001.001.002"      # a new version of record 1
    assert archive_string(None, 1, 1) is None
    _, g = _graph(FULL)
    g.set((EX["record_R-AB12CD34EF"], CDMX.archiveString, Literal("1.1.1")))
    assert not shacl.validate_graph(g)[0]


def test_roles_are_separate_persons_marked_sensitive():
    _, g = _graph(FULL)
    inc = EX["incident_R-AB12CD34EF"]
    for role, alias, basis in ((HDS.reportedBy, "caller", "Received from another person"),
                               (HDS.hasInformationSource, "an aunt", "Personal experience"),
                               (HDS.hasWitness, "a fellow traveller", "Direct observation")):
        people = list(g.objects(inc, role))
        assert len(people) == 1, role                      # the half-filled row (no alias) is dropped
        person = people[0]
        assert (person, RDF.type, HDS.Person) in g
        assert (person, DCT.description, Literal(alias)) in g
        assert (person, HDS.basisOfKnowledge, Literal(basis)) in g
        assert (person, HDS.sensitivity, HDS.SensitiveDataInstance) in g
    assert len({next(g.objects(inc, r)) for r in (HDS.reportedBy, HDS.hasInformationSource, HDS.hasWitness)}) == 3


def test_a_place_with_an_address_is_classified_privacy_sensitive():
    _, g = _graph(FULL)
    places = _places(g, EX["incident_R-AB12CD34EF"])
    assert (places["reportDetentionLocation"], SCHEMA.streetAddress, Literal("Hidden street 1")) in g
    assert (places["reportDetentionLocation"], HDS.sensitivity, HDS.ClassifiedPrivacySensitiveDataInstance) in g
    assert not list(g.objects(places["incidentLocation"], HDS.sensitivity))


def test_the_author_is_the_user_unless_an_alias_is_given():
    data = {**FULL, "record": {"author_alias": ""}}
    _, g = _graph(data)
    rec = EX["record_R-AB12CD34EF"]
    assert (rec, HDS.authoredBy, EX.agent_alice) in g and (rec, HDS.enteredBy, EX.agent_alice) in g


def test_a_perpetrator_must_belong_to_a_perpetrator_group():
    _, g = _graph(FULL)
    member = next(g.subjects(HDS.perpetratorCategory, Literal("Police")))
    g.set((member, DCT.isPartOf, EX["victims_R-AB12CD34EF"]))
    assert not shacl.validate_graph(g)[0]


def test_location_geography_and_categories_are_checked():
    _, g = _graph(FULL)
    places = _places(g, EX["incident_R-AB12CD34EF"])
    g.set((places["reportingLocation"], SCHEMA.latitude, Literal(123.0, datatype=XSD.float)))
    assert not shacl.validate_graph(g)[0]
    _, g = _graph(FULL)
    g.set((places["incidentLocation"], HDS.locationPrecision, Literal("Somewhere")))
    assert not shacl.validate_graph(g)[0]

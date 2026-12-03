"""The screens of the SafeVoice UI prototype."""

from datetime import date, datetime, time

import pandas as pd
import streamlit as st

from src.orchestrator.payload import LOCATION_SLOTS, archive_string
from ui import audit, auth, store
from ui.nav import breadcrumb, flash, flash_error, go, show_flash

DROP_DOWN_FILE_PATH = "config/UI_drop_downs.csv"
NOT_PROVIDED = ":gray[Not provided]"


@st.cache_data
def _vocab():
    try:
        df = pd.read_csv(DROP_DOWN_FILE_PATH)
    except Exception:
        return pd.DataFrame()
    df.columns = df.columns.str.strip()
    return df.map(lambda x: x.strip() if isinstance(x, str) else x)


@st.cache_data
def domain_options():
    """{local name: label} of the incident domains in the HDS CDM (config/hds/hds-cdm.ttl)."""
    from rdflib import Graph, Namespace
    from rdflib.namespace import SKOS
    hds = Namespace("https://vodan-development.github.io/HDS-Centralized-Common-Data-Model/hds-cdm.ttl#")
    try:
        g = Graph().parse("config/hds/hds-cdm.ttl", format="turtle")
    except Exception:
        return {"humanTrafficking": "Human trafficking"}
    found = {str(c).split("#")[-1]: str(g.value(c, SKOS.prefLabel))
             for c in g.subjects(SKOS.inScheme, hds.incidentDomainScheme)}
    return dict(sorted(found.items(), key=lambda kv: kv[1]))


DEFAULT_DOMAIN = "humanTrafficking"


def options(column):
    df = _vocab()
    return df[column].dropna().unique().tolist() if column in df.columns else []


# Day without a leading zero. strftime("%-d") only works with glibc and raises ValueError on Windows.
def fmt_dt(dt):
    return f"{dt.day} {dt:%b %Y, %H:%M}"


def fmt_d(dt):
    return f"{dt.day} {dt:%b}"


# ---------------------------------------------------------------- login

def login_page():
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        st.markdown("## :material/shield_lock: SafeVoice")
        st.caption("Secure reporting for sources.")
        if notice := st.session_state.pop("notice", None):
            st.info(notice)
        with st.form("login"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Log in", type="primary", width="stretch")
        if submitted:
            user, status, wait = auth.attempt_login(username, password)
            if status == "ok":
                st.session_state.user = user
                audit.log(user, "login")
                go()
            elif status == "locked":
                audit.log(username.strip().lower()[:32], "login_locked")
                st.error(f"Too many failed attempts. Try again in {-(-wait // 60)} minute(s).")
            else:
                audit.log(username.strip().lower()[:32], "login_failed")
                st.error("Invalid username or password.")
        st.caption("Demo login: users are defined in the .env file.")


# ---------------------------------------------------------------- sidebar

def sidebar(user, active_topic):
    with st.sidebar:
        st.markdown("### :material/shield_lock: SafeVoice")
        with st.expander("Topics", expanded=True, icon=":material/folder:"):
            if st.button("All topics", key="sb_all", type="tertiary", width="stretch"):
                go()
            for t in store.get_topics(user):
                kind = "primary" if t["id"] == active_topic else "tertiary"
                if st.button(t["title"], key=f"sb_{t['id']}", type=kind, width="stretch"):
                    go(topic=t["id"])
        st.space("large")
        st.caption(f":material/person: {user}")
        if st.button("Log out", icon=":material/logout:", type="tertiary"):
            audit.log(user, "logout")
            auth.end_session(st.session_state)
            go()


# ---------------------------------------------------------------- topics

def topic_overview(user):
    show_flash()
    breadcrumb([("Topics", None)])
    head, btn = st.columns([4, 1], vertical_alignment="center")
    head.markdown("## Your topics")
    if btn.button("New topic", icon=":material/add:", type="primary", width="stretch"):
        go(view="new_topic")

    query = st.text_input("Search topics", placeholder="Search topics", label_visibility="collapsed",
                          icon=":material/search:")
    topics = [t for t in store.get_topics(user) if query.lower() in t["title"].lower()]
    if not topics:
        st.info("No topics yet. Create a topic to start adding records." if not query
                else "No topics match your search.")
        return

    cols = st.columns(3)
    for i, t in enumerate(topics):
        n = len(store.get_records(user, t["id"]))
        with cols[i % 3].container(border=True):
            if st.button(t["title"], key=f"open_{t['id']}", icon=":material/folder:", type="tertiary"):
                go(topic=t["id"])
            st.caption(f"Created {fmt_d(t['created'])} {t['created']:%Y}  \n"
                       f"{n} record{'s' if n != 1 else ''} · Updated {fmt_d(store.last_activity(t))}")


def new_topic_page(user):
    breadcrumb([("Topics", {}), ("New topic", None)])
    st.markdown("## New topic")
    with st.form("new_topic"):
        title = st.text_input("Name *", placeholder="Border crossing 2026")
        description = st.text_area("Description", placeholder="What this topic is about",
                                   help=f"Free text, at most {store.DESCRIPTION_MAX_WORDS} words.")
        c1, c2 = st.columns(2)
        create = c1.form_submit_button("Create topic", type="primary", width="stretch")
        cancel = c2.form_submit_button("Cancel", width="stretch")
    if cancel:
        go()
    if create:
        words = store.word_count(description)
        if not title.strip():
            st.error("Enter a name for the topic.")
        elif words > store.DESCRIPTION_MAX_WORDS:
            st.error(f"The description has {words} words; the maximum is {store.DESCRIPTION_MAX_WORDS}.")
        else:
            t = store.create_topic(user, title.strip(), description.strip())
            flash(f"Topic “{t['title']}” created.")
            go(topic=t["id"])


def topic_page(user, topic):
    show_flash()
    breadcrumb([("Topics", {}), (topic["title"], None)])
    head, btn = st.columns([4, 1], vertical_alignment="center")
    head.markdown(f"## {topic['title']}")
    if btn.button("New record", icon=":material/add:", type="primary", width="stretch"):
        go(view="new_record", topic=topic["id"])

    records = store.get_records(user, topic["id"])
    st.caption(f"Created {fmt_dt(topic['created'])} · {len(records)} record{'s' if len(records) != 1 else ''}"
               + (f"  \n{topic['description']}" if topic["description"] else ""))

    originals = [r for r in records if not r["corrects"]]
    if not originals:
        st.info("No records in this topic yet. Add the first record.")
        return

    widths = [3, 1.2, 1.4, 1.2]
    with st.container(border=True):
        for col, label in zip(st.columns(widths), ("Record", "ID", "Submitted", "Status")):
            col.caption(label)
        for r in sorted(originals, key=lambda r: r["submitted"], reverse=True):
            _record_row(user, r, widths, indent=False)
            for c in store.get_chain(user, r)[1:]:
                _record_row(user, c, widths, indent=True)


def _record_row(user, r, widths, indent):
    c1, c2, c3, c4 = st.columns(widths, vertical_alignment="center")
    number = f"#{r['record_number']}.{r['record_version']} " if r.get("record_number") else ""
    label = f"↳ {number}Correction: {r['reason'] or r['title']}" if indent else f"{number}{r['title']}"
    if c1.button(label, key=f"row_{r['id']}", type="tertiary"):
        go(topic=r["topic_id"], record=r["id"])
    c2.write(r["id"])
    c3.write(fmt_d(r["submitted"]))
    if not indent and store.get_corrections(user, r["id"]):
        c4.markdown(":orange-badge[Corrected]")


# ---------------------------------------------------------------- record detail

def _value(v, digits=None):
    if v is None or v == "":
        return NOT_PROVIDED
    if digits is not None and isinstance(v, (int, float)):
        return f"{v:.{digits}f}"
    if isinstance(v, date):
        return f"{v.day} {v:%b %Y}"
    return str(v)


def _card(title, rows):
    with st.container(border=True, height="stretch"):
        st.markdown(f"**:primary[{title}]**")
        st.markdown("  \n".join(f":gray[{k}:] {v}" for k, v in rows))


def _loc(d):
    d = d or {}
    place = ", ".join(x for x in (d.get("town"), d.get("country")) if x)
    return place or None


def _entries(entries, key="type"):
    """'Type (detail)' lines of a multi-select field."""
    lines = [f"{e.get(key)}" + (f" ({e['detail']})" if e.get("detail") else "") for e in (entries or []) if e.get(key)]
    return "; ".join(lines) or None


def _place_text(p):
    p = p or {}
    parts = [x for x in (p.get("town"), p.get("region"), p.get("country")) if x]
    return ", ".join(parts) or None


def _coords(p):
    p = p or {}
    if p.get("latitude") is None or p.get("longitude") is None:
        return None
    return f"{p['latitude']:.3f}, {p['longitude']:.3f}"


SLOT_TITLES = {
    "departure": "Last place of departure", "incident": "Incident location", "detention": "Detention location",
    "reporting": "Reporting location (where the victims were when reported)",
    "report_detention": "Report detention location (where the victims were held when reported)",
}


def _persons_text(entries):
    lines = [f"{e['alias']}" + (f" ({e['basis'].lower()})" if e.get("basis") else "") for e in entries or [] if e.get("alias")]
    return "; ".join(lines) or None


def _place_rows(slot, place):
    place = place or {}
    where = _place_text(place)
    rows = [("Place", _value(where)), ("Coordinates", _value(_coords(place))),
            ("Precision / status", _value(" / ".join(x for x in (place.get("precision"), place.get("status")) if x) or None)),
            ("Description", _value(place.get("details")))]
    if slot in ("detention", "report_detention"):
        rows += [("Shelter", _value(place.get("shelter_type"))), ("Shelter details", _value(place.get("shelter_description")))]
    if place.get("address"):
        rows.append(("Address", f"{place['address']} :orange-badge[Classified privacy sensitive]"))
    return rows


def _record_cards(record):
    d = record["data"]
    rec, inc, jr, vic, per = (d.get(k) or {} for k in ("record", "incident", "journey", "victims", "perpetrators"))
    places = inc.get("locations") or {}
    domains = domain_options()
    row1 = st.columns(2)
    with row1[0]:
        reported = inc.get("reported_date")
        _card("Incident", [
            ("Reported", _value(f"{_value(reported)} {inc.get('reported_time') or ''}".strip() if reported else None)),
            ("Domain", _value(", ".join(domains.get(x, x) for x in inc.get("domains") or []) or None)),
            ("Description", _value(inc.get("description"))),
            ("What happened", _value(_entries(inc.get("types")))),
            ("Channel of information", _value(_entries(inc.get("sources")))),
        ])
    with row1[1]:
        _card("People and roles", [
            ("Entered by", _value(record["owner"])),
            ("Record author", _value(rec.get("author_alias") or record["owner"])),
            ("Incident reporter", _value(_persons_text(inc.get("reporters")))),
            ("Information source", _value(_persons_text(inc.get("source_persons")))),
            ("Incident witness", _value(_persons_text(inc.get("witnesses")))),
        ])
    row2 = st.columns(2)
    with row2[0]:
        _card("Victims", [
            ("Group", _value(vic.get("group_size"))),
            ("Male / female / other", _value(" / ".join(str(vic.get(k) if vic.get(k) is not None else "-")
                                                        for k in ("male", "female", "other"))
                                              if any(vic.get(k) is not None for k in ("male", "female", "other")) else None)),
            ("Age ranges", _value(", ".join(vic.get("age_ranges") or []) or None)),
            ("Nationalities", _value(", ".join(vic.get("nationalities") or []) or None)),
            ("Described as", _value(_entries(inc.get("victim_descriptions")))),
            ("Description", _value(vic.get("description"))),
        ])
    with row2[1]:
        _card("Journey", [("Description", _value(jr.get("description")))]
              + [(SLOT_TITLES[k].split(" (")[0], _value(_place_text(places.get(k)))) for k in ("departure", "incident", "detention")])
    for slot in LOCATION_SLOTS:
        if places.get(slot) and any(v not in (None, "") for v in places[slot].values()):
            _card(SLOT_TITLES[slot], _place_rows(slot, places[slot]))
    with st.container(border=True):
        st.markdown("**:primary[Perpetrators]**")
        cats = [f"{c['category']}" + (f" ({c['nationality']})" if c.get("nationality") else "")
                + (f" · {c['alias']} :orange-badge[Classified privacy sensitive]" if c.get("alias") else "")
                for c in per.get("categories") or [] if c.get("category")]
        st.markdown(f":gray[Categories:] {_value('; '.join(cats) or None)}  \n"
                    f":gray[Description:] {_value(per.get('description'))}")


def record_page(user, topic, record):
    show_flash()
    breadcrumb([("Topics", {}), (topic["title"], {"topic": topic["id"]}), (record["title"], None)])
    head, btn = st.columns([4, 1.3], vertical_alignment="center")
    head.markdown(f"## {record['title']}")
    if btn.button("Submit correction", icon=":material/edit:", width="stretch"):
        go(view="correct", topic=topic["id"], record=record["id"])

    chain = store.get_chain(user, record)
    newer = [r for r in chain if r["submitted"] > record["submitted"]]
    archive = archive_string(topic.get("topic_number"), record.get("record_number"), record.get("record_version"))
    meta = (f":gray[{record['id']} · Archive {archive} · "
            f"{record['owner']} · {fmt_dt(record['submitted'])}]") if archive else \
        f":gray[{record['id']} · Submitted {fmt_dt(record['submitted'])}]"
    if record["corrects"]:
        meta += f" :blue-badge[Correction of {record['corrects']}]"
    if newer:
        meta += f" :orange-badge[Corrected by {newer[-1]['id']}]"
    if record["sync_status"] != store.SYNCED:
        meta += " :red-badge[Not yet in the database]"
    st.markdown(meta)
    if record["sync_status"] != store.SYNCED:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"{record['sync_message'] or 'Waiting to be sent.'} Your record is saved and nothing is lost.")
            if st.button("Retry", icon=":material/sync:", type="tertiary", key="retry"):
                done = store.retry_sync(user, record["id"])
                if done["sync_status"] == store.SYNCED:
                    flash("Record saved to the database.")
                else:
                    flash_error(f"Still not in the database. {done['sync_message']}")
                go(topic=topic["id"], record=record["id"])
    if not store.verify_record(record):
        st.error("Integrity check failed: this record's content no longer matches what was submitted.")
    if newer:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption("You are viewing an older version of this record.")
            if st.button("Open latest version", type="tertiary", key="latest"):
                go(topic=topic["id"], record=newer[-1]["id"])

    if record["reason"]:
        st.caption(f"Reason for correction: {record['reason']}")
    _record_cards(record)

    with st.container(border=True):
        st.markdown(":gray[:material/attach_file: Documents]")
        st.caption("Document upload is not part of this prototype yet.")

    with st.container(border=True):
        st.markdown(":gray[:material/history: History]")
        for r in reversed(chain):
            kind = "Correction" if r["corrects"] else "Original record"
            here = " · viewing" if r["id"] == record["id"] else ""
            c1, c2 = st.columns([3, 2], vertical_alignment="center")
            if c1.button(f"{r['id']} {kind}", key=f"hist_{r['id']}", type="tertiary",
                         disabled=r["id"] == record["id"]):
                go(topic=topic["id"], record=r["id"])
            c2.caption(f"{fmt_dt(r['submitted'])}{here}" + (f"  \n{r['reason']}" if r["reason"] else ""))


# ---------------------------------------------------------------- record form

def _select(label, column, key, current):
    opts = options(column)
    if current and current not in opts:
        opts = [current] + opts
    return st.selectbox(label, opts, index=opts.index(current) if current in opts else None,
                        placeholder="Select…", key=key)


def _multi(label, column, key, current, detail_label="Details (optional)"):
    """Multi-select with a free text box after every chosen option -> [{"type": ..., "detail": ...}]."""
    opts = options(column)
    old = {e.get("type"): e.get("detail") or "" for e in (current or []) if isinstance(e, dict) and e.get("type")}
    opts = opts + [o for o in old if o not in opts]
    chosen = st.multiselect(label, opts, default=[o for o in old if o in opts], key=key, placeholder="Select…")
    out = []
    for option in chosen:
        detail = st.text_input(f"{option}: {detail_label.lower()}", value=old.get(option, ""),
                               key=f"{key}_d_{option}")
        out.append({"type": option, "detail": detail.strip()})
    return out


def _location_fields(prefix, title, cur, shelter=False):
    """One location assertion: place, precision and status, optional address, and (for places where people are
    held) the shelter. Latitude and longitude are kept to 3 decimals (about 110 m); see store.COORD_DECIMALS."""
    cur = cur or {}
    st.markdown(f"**{title}**")
    c1, c2, c3 = st.columns(3)
    with c1:
        country = _select("Country", "Country", f"{prefix}_country", cur.get("country"))
    with c2:
        region = st.text_input("Region", value=cur.get("region") or "", key=f"{prefix}_region")
    with c3:
        town = st.text_input("City or village", value=cur.get("town") or "", key=f"{prefix}_town")
    c4, c5 = st.columns(2)
    with c4:
        lat = st.number_input("Latitude", value=cur.get("latitude"), format="%.3f", key=f"{prefix}_lat",
                              placeholder="Not provided")
    with c5:
        lon = st.number_input("Longitude", value=cur.get("longitude"), format="%.3f", key=f"{prefix}_lon",
                              placeholder="Not provided")
    c6, c7 = st.columns(2)
    with c6:
        precision = _select("Precision", "Location precision", f"{prefix}_prec", cur.get("precision"))
    with c7:
        status = _select("Status", "Location status", f"{prefix}_status", cur.get("status"))
    details = st.text_input("Description of the place", value=cur.get("details") or "", key=f"{prefix}_details",
                            help="Describe the place in general terms.")
    address = st.text_input("Address (optional)", value=cur.get("address") or "", key=f"{prefix}_address",
                            help="Optional. A place with an address is marked as classified privacy sensitive "
                                 "and is withheld from queries unless access is granted.")
    shelter_type = shelter_desc = None
    if shelter:
        s1, s2 = st.columns(2)
        with s1:
            shelter_type = _select("Nature of the shelter", "Shelter type", f"{prefix}_shelter", cur.get("shelter_type"))
        shelter_desc = s2.text_input("Shelter description", value=cur.get("shelter_description") or "",
                                     key=f"{prefix}_shelter_desc").strip()
    lat = None if lat is None else round(lat, 3)
    lon = None if lon is None else round(lon, 3)
    return {"country": country, "region": region.strip(), "town": town.strip(), "latitude": lat,
            "longitude": lon, "details": details.strip(), "address": address.strip(), "precision": precision,
            "status": status, "shelter_type": shelter_type, "shelter_description": shelter_desc}


def _persons(label, key, current, help_text):
    """A repeatable list of people in one role: an alias or short description, and the basis of knowledge."""
    st.markdown(f"**{label}**")
    st.caption(help_text)
    frame = pd.DataFrame([{"alias": e.get("alias"), "basis": e.get("basis")} for e in current or []],
                         columns=["alias", "basis"]).astype(object)
    edited = st.data_editor(
        frame, key=key, num_rows="dynamic", hide_index=True, width="stretch",
        column_config={"alias": st.column_config.TextColumn("Alias or description"),
                       "basis": st.column_config.SelectboxColumn("Basis of knowledge", options=options("Basis of knowledge"))})
    out = []
    for row in edited.itertuples(index=False):
        if isinstance(row.alias, str) and row.alias.strip():
            out.append({"alias": row.alias.strip(), "basis": row.basis if isinstance(row.basis, str) else None})
    return out


def _validate(data):
    errors = []
    inc, vic = data["incident"], data["victims"]
    if not inc["description"]:
        errors.append("Write the description of the incident.")
    now = datetime.now()
    if inc["reported_date"]:
        if inc["reported_date"] > now.date():
            errors.append("The reported date can't be in the future.")
        elif inc["reported_time"] and inc["reported_date"] == now.date() and inc["reported_time"] > now.strftime("%H:%M"):
            errors.append("The reported time can't be in the future.")
    if inc["reported_time"] and not inc["reported_date"]:
        errors.append("Enter the reported date together with the time.")
    for slot, loc in inc["locations"].items():
        name = SLOT_TITLES[slot].split(" (")[0]
        lat, lon = loc["latitude"], loc["longitude"]
        if lat is not None and not -90 <= lat <= 90:
            errors.append(f"{name}: latitude must be between -90 and 90.")
        if lon is not None and not -180 <= lon <= 180:
            errors.append(f"{name}: longitude must be between -180 and 180.")
        if (lat is None) != (lon is None):
            errors.append(f"{name}: enter both latitude and longitude, or neither.")
    size = vic["group_size"]
    split = [vic[k] for k in ("male", "female", "other") if vic[k] is not None]
    if size is not None and sum(split) > size:
        errors.append("The numbers of males, females and others add up to more than the group size.")
    if size is None and split:
        errors.append("Enter the number of people in the group.")
    return errors


@st.dialog("Submit this record?")
def _confirm(user, topic, payload):
    st.write("Submitted records can't be changed afterwards. To fix a mistake later, "
             "you can submit a correction. The archive number, version, date and who entered it are set automatically.")
    st.markdown(f"**Topic: {topic['title']}**")
    c1, c2 = st.columns(2)
    if c1.button("Submit", type="primary", width="stretch"):
        rec = store.submit_record(user, topic["id"], **payload)
        if rec["sync_status"] == store.SYNCED:
            flash(f"Record {rec['record_number']} ({rec['id']}) submitted and saved to the database.")
        else:
            flash_error(f"Record {rec['record_number']} ({rec['id']}) is saved, but not yet in the database. "
                        f"{rec['sync_message']} You can retry from the record page.")
        go(topic=topic["id"], record=rec["id"])
    if c2.button("Go back", width="stretch"):
        st.rerun()


def record_form(user, topic, original=None):
    """New record form. With `original`, it becomes a pre-filled correction form."""
    fid = f"corr_{original['id']}" if original else f"new_{topic['id']}"
    if original:
        breadcrumb([("Topics", {}), (topic["title"], {"topic": topic["id"]}),
                    (original["title"], {"topic": topic["id"], "record": original["id"]}), ("Correction", None)])
        st.markdown("## Submit a correction")
        st.caption(f"Correcting {original['id']}. The original record stays unchanged; "
                   "your correction is saved as a new record linked to it (new record number, next version).")
    else:
        breadcrumb([("Topics", {}), (topic["title"], {"topic": topic["id"]}), ("New record", None)])
        st.markdown("## New record")
        st.caption(f"Topic: {topic['title']} · Fields marked * are required. Leave anything you don't know empty. "
                   "Archive number, version, date and time and entered-by are added automatically.")

    cur = (original or {}).get("data", {})
    cr, ci, cj, cv, cp = (cur.get(k) or {} for k in ("record", "incident", "journey", "victims", "perpetrators"))
    places = ci.get("locations") or {}

    reason = ""
    if original:
        reason = st.text_input("Reason for correction", key=f"{fid}_reason",
                               placeholder="What was wrong in the original record?")

    with st.expander("Incident", icon=":material/report:", expanded=True):
        c1, c2 = st.columns(2)
        reported_date = c1.date_input("Reported date", value=ci.get("reported_date"), key=f"{fid}_rdate",
                                      format="DD/MM/YYYY", help="When the incident was reported. It can differ from the time of recording.")
        rtime = ci.get("reported_time")
        reported_time = c2.time_input("Reported time", value=time.fromisoformat(rtime) if rtime else None,
                                      key=f"{fid}_rtime", step=60)
        description = st.text_area("Description of the incident *", value=ci.get("description") or "",
                                   key=f"{fid}_desc", height=140,
                                   placeholder="Describe what happened. Non-identifying details only.")
        domains_all = domain_options()
        current_domains = [x for x in (ci.get("domains") if ci else None) or ([DEFAULT_DOMAIN] if not original else [])
                           if x in domains_all]
        domains = st.multiselect("Domain", list(domains_all), default=current_domains, key=f"{fid}_domains",
                                 format_func=lambda x: domains_all[x], placeholder="Select…")
        types = _multi("What happened", "Incident type", f"{fid}_types", ci.get("types"))
        sources = _multi("Channel of information", "Information source", f"{fid}_src", ci.get("sources"),
                         "How the information reached you, for example a phone conversation")
        vdesc = _multi("Who the victims are", "Victim description", f"{fid}_vdesc", ci.get("victim_descriptions"))
    with st.expander("People and roles", icon=":material/badge:"):
        st.caption(f"Entered by: {user} (set automatically). The roles below are separate: none of them means the "
                   "information was verified. Use an alias or a short description, not a real name, unless it is safe to do so. "
                   "Every entry is marked as sensitive.")
        author_alias = st.text_input("Record author (leave empty if you are the author)", value=cr.get("author_alias") or "",
                                     key=f"{fid}_author", help="The person who compiled the record and is responsible for its content.")
        reporters = _persons("Incident reporter", f"{fid}_reporters", ci.get("reporters"),
                             "The person who reported the incident to you.")
        source_persons = _persons("Information source", f"{fid}_sourcepersons", ci.get("source_persons"),
                                  "The person the information originates from, if that is not the reporter.")
        witnesses = _persons("Incident witness", f"{fid}_witnesses", ci.get("witnesses"),
                             "A person who saw or experienced the incident.")
    with st.expander("Journey", icon=":material/route:"):
        j_desc = st.text_area("Description of the journey", value=cj.get("description") or "", key=f"{fid}_jdesc")
        departure = _location_fields(f"{fid}_departure", SLOT_TITLES["departure"], places.get("departure"))
        st.divider()
        incident_loc = _location_fields(f"{fid}_incloc", SLOT_TITLES["incident"], places.get("incident"))
        st.divider()
        detention = _location_fields(f"{fid}_detention", SLOT_TITLES["detention"], places.get("detention"), shelter=True)
    with st.expander("Victims", icon=":material/groups:"):
        c1, c2, c3, c4 = st.columns(4)
        size = c1.number_input("Number in the group", min_value=1, step=1, value=cv.get("group_size"),
                               key=f"{fid}_size", placeholder="Not provided")
        male = c2.number_input("Male", min_value=0, step=1, value=cv.get("male"), key=f"{fid}_male", placeholder="Not provided")
        female = c3.number_input("Female", min_value=0, step=1, value=cv.get("female"), key=f"{fid}_female", placeholder="Not provided")
        other = c4.number_input("Other gender", min_value=0, step=1, value=cv.get("other"), key=f"{fid}_other", placeholder="Not provided")
        ages_all = options("Age range")
        ages = st.multiselect("Age ranges", ages_all, default=[a for a in cv.get("age_ranges") or [] if a in ages_all],
                              key=f"{fid}_ages", placeholder="Select…")
        nats_all = options("Nationality")
        nats = st.multiselect("Nationalities", nats_all + [n for n in cv.get("nationalities") or [] if n not in nats_all],
                              default=cv.get("nationalities") or [], key=f"{fid}_nats", placeholder="Select…")
        v_desc = st.text_area("Description of the victims", value=cv.get("description") or "", key=f"{fid}_vtext",
                              placeholder="Non-identifying details only.")
        st.divider()
        reporting = _location_fields(f"{fid}_reploc", SLOT_TITLES["reporting"], places.get("reporting"))
        st.divider()
        report_detention = _location_fields(f"{fid}_repdet", SLOT_TITLES["report_detention"],
                                            places.get("report_detention"), shelter=True)
    with st.expander("Perpetrators", icon=":material/person_alert:"):
        old = {c.get("category"): c for c in cp.get("categories") or [] if c.get("category")}
        cat_all = options("Perpetrator category")
        chosen = st.multiselect("Who is involved", cat_all, default=[c for c in old if c in cat_all],
                                key=f"{fid}_pcats", placeholder="Select…")
        cats = []
        for cat in chosen:
            nat = _select(f"{cat}: nationality", "Nationality", f"{fid}_pnat_{cat}", old.get(cat, {}).get("nationality"))
            alias = st.text_input(f"{cat}: name or alias (optional)", value=old.get(cat, {}).get("alias") or "",
                                  key=f"{fid}_palias_{cat}",
                                  help="Optional. An entry is marked as classified privacy sensitive.")
            cats.append({"category": cat, "nationality": nat, "alias": alias.strip()})
        p_desc = st.text_area("Description of the perpetrators", value=cp.get("description") or "",
                              key=f"{fid}_ptext", placeholder="Non-identifying details only.")

    data = {
        "schema": 2,
        "record": {"author_alias": author_alias.strip()},
        "incident": {"reported_date": reported_date, "reported_time": reported_time.strftime("%H:%M") if reported_time else None,
                     "sources": sources, "domains": domains, "types": types, "description": description.strip(),
                     "victim_descriptions": vdesc, "reporters": reporters, "source_persons": source_persons,
                     "witnesses": witnesses,
                     "locations": {"departure": departure, "incident": incident_loc, "detention": detention,
                                   "reporting": reporting, "report_detention": report_detention}},
        "journey": {"description": j_desc.strip()},
        "victims": {"group_size": size, "male": male, "female": female, "other": other, "age_ranges": ages,
                    "nationalities": nats, "description": v_desc.strip()},
        "perpetrators": {"categories": cats, "description": p_desc.strip()},
    }

    st.write("")
    c1, c2, _ = st.columns([1.3, 1, 3])
    submit = c1.button("Review and submit", type="primary", width="stretch")
    if c2.button("Cancel", width="stretch"):
        if original:
            go(topic=topic["id"], record=original["id"])
        go(topic=topic["id"])
    if submit:
        errors = _validate(data)
        if errors:
            st.error("Some fields need attention:\n\n" + "\n".join(f"- {e}" for e in errors))
        else:
            _confirm(user, topic, {"title": "", "narrative": "", "data": data,
                                   "corrects": original["id"] if original else None,
                                   "reason": reason.strip()})

"""Symptoms, measurements/labs, documents, review queue, search."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..db.connection import tx
from ..domain.timeutil import Stamp, resolve


def _origin(con, table: str, record_id: int, source_type: str, *, source_ref=None) -> None:
    con.execute(
        """insert into provenance (record_table,record_id,field,change_type,source_type,
           source_ref,actor) values (?,?,'*','origin',?,?,'local_user')""",
        (table, record_id, source_type, source_ref))


def log_symptom(con, name, when, tz_name, *, severity=None, category=None,
                body_regions=None, quality=None, course=None, intervention=None,
                response=None, notes=None) -> int:
    stamp = when if isinstance(when, Stamp) else resolve(when, tz_name)
    with tx(con):
        cur = con.execute(
            """insert into health_event (event_type,occurred_at_utc,tz_offset_minutes,
               tz_name,local_date,local_time,source_type,verification_status,notes)
               values ('symptom',?,?,?,?,?,'user_entered','confirmed',?)""",
            (stamp.occurred_at_utc, stamp.tz_offset_minutes, stamp.tz_name,
             stamp.local_date, stamp.local_time, notes))
        eid = int(cur.lastrowid)
        cur2 = con.execute(
            """insert into symptom_event (event_id,symptom_name,category,severity,
               body_regions_json,quality,course,intervention_text,response_text)
               values (?,?,?,?,?,?,?,?,?)""",
            (eid, name, category, severity, json.dumps(body_regions or []), quality,
             course, intervention, response))
        _origin(con, "symptom_event", int(cur2.lastrowid), "user_entered")
    return eid


def add_measurement(con, analyte, value, unit, when, tz_name, *, kind="lab", panel=None,
                    ref_low=None, ref_high=None, ref_text=None, ref_unit=None,
                    abnormal_flag=None, flag_source=None, lab_name=None, facility=None,
                    document_id=None, document_page=None,
                    verification_status="confirmed", value_text=None,
                    analyte_code=None, method_device=None) -> int:
    if ref_unit is not None and ref_unit != unit:
        raise ValueError("reference range unit must equal the result unit; "
                         "convert the value, never the range")
    stamp = when if isinstance(when, Stamp) else resolve(when, tz_name)
    source = "ocr" if verification_status == "unverified" else "user_entered"
    with tx(con):
        cur = con.execute(
            """insert into health_event (event_type,occurred_at_utc,tz_offset_minutes,
               tz_name,local_date,local_time,source_type,verification_status)
               values ('measurement',?,?,?,?,?,?,?)""",
            (stamp.occurred_at_utc, stamp.tz_offset_minutes, stamp.tz_name,
             stamp.local_date, stamp.local_time, source, verification_status))
        eid = int(cur.lastrowid)
        cur2 = con.execute(
            """insert into measurement (event_id,kind,analyte,analyte_code,panel,value_num,
               value_text,unit,ref_low,ref_high,ref_text,ref_unit,abnormal_flag,flag_source,
               lab_name,facility,method_device,document_id,document_page,verification_status)
               values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, kind, analyte, analyte_code, panel, value, value_text, unit, ref_low,
             ref_high, ref_text, ref_unit, abnormal_flag, flag_source, lab_name,
             facility, method_device, document_id, document_page, verification_status))
        _origin(con, "measurement", int(cur2.lastrowid), source,
                source_ref=f"document:{document_id}" + (f" p.{document_page}" if document_page else "")
                if document_id else None)
    return eid


def trend(con, analyte: str):
    return con.execute(
        """select e.local_date, m.value_num, m.unit, m.ref_low, m.ref_high, m.ref_text,
                  m.abnormal_flag, m.lab_name, m.verification_status
           from measurement m join health_event e on e.event_id=m.event_id
           where m.analyte=? and e.deleted_at_utc is null order by e.occurred_at_utc""",
        (analyte,)).fetchall()


def import_document(con, path, store_dir, *, title=None, kind="report", doc_date=None,
                    provider=None, facility=None, ocr_text=None,
                    extraction_model=None) -> dict:
    src = Path(path)
    data = src.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    existing = con.execute("select document_id from document where sha256=?",
                           (sha,)).fetchone()
    if existing:
        return {"document_id": int(existing["document_id"]), "created": False}
    rel = f"{sha[:2]}/{sha}{src.suffix.lower()}"
    target = Path(store_dir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, target)
    state = "extracted" if ocr_text else "none"
    with tx(con):
        cur = con.execute(
            """insert into document (kind,title,doc_date,provider,facility,file_name,
               stored_relpath,mime_type,byte_size,sha256,ocr_text,extraction_state,
               extraction_model,extracted_at_utc) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (kind, title or src.stem, doc_date, provider, facility, src.name, rel,
             "application/pdf" if src.suffix.lower() == ".pdf" else None, len(data),
             sha, ocr_text, state, extraction_model,
             None if not ocr_text else datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")))
        did = int(cur.lastrowid)
        _origin(con, "document", did, "file_import", source_ref=f"sha256:{sha[:12]}")
    return {"document_id": did, "created": True, "stored_relpath": rel}


def review_queue(con):
    return con.execute("select * from v_review_queue").fetchall()


def set_verification(con, table: str, record_id: int, status: str, *,
                     actor="local_user", field="*", note=None) -> None:
    if status not in ("confirmed", "unverified", "rejected"):
        raise ValueError("invalid verification status")
    pk = {"measurement": "measurement_id", "meal_item": "meal_item_id",
          "document": "document_id", "condition": "condition_id",
          "procedure": "procedure_id", "activity_session": "activity_id",
          "sleep_record": "sleep_id"}[table]
    #: these two tables have no verification column of their own: the claim
    #: lives on the event they hang from, so that is what gets updated
    via_event = {"activity_session": "activity_id", "sleep_record": "sleep_id"}
    with tx(con):
        if table == "document":
            con.execute("update document set verified_at_utc=? where document_id=?",
                        (datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                         if status == "confirmed" else None, record_id))
        elif table in via_event:
            con.execute(
                f"""update health_event set verification_status=? where event_id =
                    (select event_id from {table} where {pk} = ?)""",
                (status, record_id))
        else:
            con.execute(f"update {table} set verification_status=? where {pk}=?",
                        (status, record_id))
        con.execute(
            """insert into provenance (record_table,record_id,field,change_type,source_type,
               value_after_json,actor,note) values (?,?,?,?,'user_entered',?,?,?)""",
            (table, record_id, field,
             "verification" if status == "confirmed" else "rejection",
             json.dumps(status), actor, note))


def search(con, term: str, limit=50):
    like = f"%{term}%"
    return con.execute(
        """select 'document' as kind, document_id as id, title as label
             from document where deleted_at_utc is null
               and (title like ? or ocr_text like ? or provider like ?)
           union all
           select 'measurement', m.measurement_id, m.analyte
             from measurement m where m.analyte like ?
           union all
           select 'symptom', s.symptom_event_id, s.symptom_name
             from symptom_event s where s.symptom_name like ?
           union all
           select 'substance', s.substance_id, s.name
             from substance s where s.deleted_at_utc is null and s.name like ?
           union all
           select 'food', f.food_id, f.name
             from food f where f.deleted_at_utc is null and f.name like ?
           limit ?""",
        (like, like, like, like, like, like, like, limit)).fetchall()


# ---------------------------------------------------------------------------
# Reads behind the Records / Review screens
# ---------------------------------------------------------------------------
def documents_dir(con) -> Path:
    """Original files sit next to the database, so the pair stays portable."""
    for row in con.execute("pragma database_list"):
        if row[1] == "main" and row[2]:
            return Path(row[2]).parent / "documents"
    raise RuntimeError("an in-memory database has no document store")


def document_path(con, document_id: int):
    row = con.execute("select stored_relpath from document where document_id=?",
                      (document_id,)).fetchone()
    if row is None:
        return None
    return documents_dir(con) / row["stored_relpath"]


def list_documents(con, kind=None, limit=500):
    sql = """select d.document_id, d.title, d.kind, d.doc_date, d.provider,
                    d.facility, d.file_name, d.byte_size, d.extraction_state,
                    d.verified_at_utc, d.stored_relpath
             from document d
             where d.deleted_at_utc is null"""
    args = []
    if kind and kind != "all":
        sql += " and d.kind = ?"
        args.append(kind)
    sql += (" order by coalesce(d.doc_date, substr(d.created_at_utc, 1, 10)) desc,"
            " d.document_id desc limit ?")
    args.append(limit)
    return con.execute(sql, args).fetchall()


def document_count(con) -> int:
    return int(con.execute("select count(*) from document where deleted_at_utc is null"
                           ).fetchone()[0])


def document_detail(con, document_id: int):
    return con.execute(
        """select d.*, (select count(*) from measurement m
                        where m.document_id = d.document_id) as linked_labs
           from document d where d.document_id = ? and d.deleted_at_utc is null""",
        (document_id,)).fetchone()


def list_measurements(con, limit=500):
    return con.execute(
        """select m.measurement_id, m.analyte, m.value_num, m.value_text, m.unit,
                  m.ref_low, m.ref_high, m.ref_text, m.abnormal_flag, m.flag_source,
                  m.lab_name, m.facility, m.document_id, m.document_page,
                  m.verification_status, e.local_date, e.event_id
           from measurement m join health_event e on e.event_id = m.event_id
           where e.deleted_at_utc is null
           order by e.occurred_at_utc desc, m.measurement_id desc limit ?""",
        (limit,)).fetchall()


def measurement_detail(con, measurement_id: int):
    return con.execute(
        """select m.*, e.local_date, e.event_id from measurement m
           join health_event e on e.event_id = m.event_id
           where m.measurement_id = ?""", (measurement_id,)).fetchone()


def review_count(con) -> int:
    return int(con.execute("select count(*) from v_review_queue").fetchone()[0])


def review_items(con):
    """The queue with enough context to decide without opening the document."""
    return con.execute(
        """select q.record_table, q.record_id, q.label, q.value, q.unit,
                  q.document_id, q.doc_title, q.seen_on, q.verification_status
           from v_review_queue q
           order by q.record_table, q.seen_on desc, q.record_id""").fetchall()


def symptom_list(con, limit=200):
    return con.execute(
        """select s.symptom_event_id, s.symptom_name, s.category, s.severity,
                  s.body_regions_json, s.quality, s.course, s.intervention_text,
                  s.response_text, s.resolved_at_utc, e.event_id, e.local_date,
                  e.local_time, e.notes
           from symptom_event s join health_event e on e.event_id = s.event_id
           where e.deleted_at_utc is null
           order by e.occurred_at_utc desc limit ?""", (limit,)).fetchall()


def symptom_detail(con, symptom_event_id: int):
    return con.execute(
        """select s.*, e.local_date, e.local_time, e.notes, e.tz_name
           from symptom_event s join health_event e on e.event_id = s.event_id
           where s.symptom_event_id = ?""", (symptom_event_id,)).fetchone()


def symptom_series(con, days: int, end_date: str):
    """Max severity per local day for the trailing window.

    A day with no row is returned as absent, never as severity 0: 'did not
    record' and 'recorded as none' are different facts (rule R1).
    """
    return con.execute(
        """select e.local_date, max(s.severity) as max_severity,
                  count(*) as episodes
           from symptom_event s join health_event e on e.event_id = s.event_id
           where e.deleted_at_utc is null and e.local_date <= ?
             and e.local_date > date(?, ?)
           group by e.local_date""",
        (end_date, end_date, f"-{days} days")).fetchall()


def symptom_names(con, limit=12):
    return [r[0] for r in con.execute(
        """select s.symptom_name, count(*) c from symptom_event s
           join health_event e on e.event_id = s.event_id
           where e.deleted_at_utc is null
           group by s.symptom_name order by c desc, symptom_name limit ?""", (limit,))]

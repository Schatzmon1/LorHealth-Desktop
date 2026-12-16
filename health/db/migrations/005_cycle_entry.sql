-- =====================================================================
-- Migration 005 — reproductive health: one cycle entry per logged day.
--
-- Additive. health_event already reserves event_type 'reproductive', so the
-- spine is untouched. Provenance for an entry is written against its
-- health_event row, which keeps the provenance vocabulary closed and avoids
-- rebuilding that table.
--
-- Periods and cycle lengths are never stored: they are worked out from the
-- logged days each time, so correcting one day corrects every figure.
-- =====================================================================

CREATE TABLE cycle_entry (
    cycle_entry_id      INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL UNIQUE
                            REFERENCES health_event(event_id) ON DELETE RESTRICT,
    -- NULL means flow was not recorded for the day, which is not 'none'
    flow                TEXT CHECK (flow IS NULL OR flow IN
                            ('none','spotting','light','medium','heavy')),
    symptoms_json       TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(symptoms_json)),
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT
) STRICT;

CREATE INDEX ix_cycle_entry_live ON cycle_entry(event_id) WHERE deleted_at_utc IS NULL;

CREATE TRIGGER trg_cycle_entry_type
BEFORE INSERT ON cycle_entry FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'reproductive'
BEGIN
    SELECT RAISE(ABORT, 'cycle_entry requires health_event.event_type = reproductive');
END;

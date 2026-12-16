-- =====================================================================
-- Migration 002 — clinical history, activity, sleep.
--
-- Additive in the spine (event_type already reserved 'clinical_fact',
-- 'activity', 'sleep' in v1) but NOT additive in provenance: its
-- record_table CHECK is a closed vocabulary, so four new record tables
-- mean rebuilding that table. Rebuild is the 12-step procedure: the
-- append-only triggers come off, rows are copied verbatim, the triggers
-- and the v_current_provenance view go back on.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. provenance — rebuild ONLY to widen the record_table vocabulary.
-- ---------------------------------------------------------------------
DROP TRIGGER IF EXISTS trg_provenance_no_update;
DROP TRIGGER IF EXISTS trg_provenance_no_delete;
DROP VIEW IF EXISTS v_current_provenance;

ALTER TABLE provenance RENAME TO provenance_v1;

CREATE TABLE provenance (
    provenance_id       INTEGER PRIMARY KEY,
    record_table        TEXT NOT NULL CHECK (record_table IN (
                            'profile','health_event','food','meal_item','substance',
                            'regimen','dose_event','symptom_event','measurement','document',
                            -- added in 002
                            'condition','procedure','activity_session','sleep_record')),
    record_id           INTEGER NOT NULL,
    field               TEXT NOT NULL,
    change_type         TEXT NOT NULL CHECK (change_type IN (
                            'origin','correction','verification','rejection','deletion')),
    source_type         TEXT NOT NULL CHECK (source_type IN (
                            'user_entered','file_import','ocr','ai_proposal','device',
                            'reference_db','calculated','migration')),
    source_ref          TEXT,
    confidence          REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    value_before_json   TEXT CHECK (value_before_json IS NULL OR json_valid(value_before_json)),
    value_after_json    TEXT CHECK (value_after_json IS NULL OR json_valid(value_after_json)),
    actor               TEXT,
    recorded_at_utc     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    note                TEXT
) STRICT;

INSERT INTO provenance (provenance_id, record_table, record_id, field, change_type,
                        source_type, source_ref, confidence, value_before_json,
                        value_after_json, actor, recorded_at_utc, note)
SELECT provenance_id, record_table, record_id, field, change_type,
       source_type, source_ref, confidence, value_before_json,
       value_after_json, actor, recorded_at_utc, note
FROM provenance_v1;

DROP TABLE provenance_v1;

CREATE INDEX ix_prov_record ON provenance(record_table, record_id, field, recorded_at_utc DESC);
CREATE INDEX ix_prov_source ON provenance(source_type, recorded_at_utc);

CREATE TRIGGER trg_provenance_no_update
BEFORE UPDATE ON provenance FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'provenance is append-only'); END;

CREATE TRIGGER trg_provenance_no_delete
BEFORE DELETE ON provenance FOR EACH ROW
BEGIN SELECT RAISE(ABORT, 'provenance is append-only'); END;

CREATE VIEW v_current_provenance AS
SELECT record_table, record_id, field, change_type, source_type, source_ref,
       confidence, value_after_json, actor, recorded_at_utc
FROM (
    SELECT p.*,
           ROW_NUMBER() OVER (
               PARTITION BY p.record_table, p.record_id, p.field
               ORDER BY p.recorded_at_utc DESC, p.provenance_id DESC
           ) AS rn
    FROM provenance p
) WHERE rn = 1;

-- ---------------------------------------------------------------------
-- 2. condition — a diagnosis as DOCUMENTED, never as inferred.
--    event_id is nullable on purpose: history with no known onset date is
--    still history. Inventing a date to satisfy a NOT NULL would be worse.
-- ---------------------------------------------------------------------
CREATE TABLE condition (
    condition_id        INTEGER PRIMARY KEY,
    event_id            INTEGER REFERENCES health_event(event_id) ON DELETE RESTRICT,
    name                TEXT NOT NULL,
    code_system         TEXT CHECK (code_system IS NULL OR code_system IN
                            ('ICD-10-CM','SNOMED','other')),
    code                TEXT,
    category            TEXT,
    onset_date          TEXT CHECK (onset_date IS NULL OR date(onset_date) IS NOT NULL),
    onset_precision     TEXT CHECK (onset_precision IS NULL OR onset_precision IN
                            ('day','month','year','unknown')),
    resolved_date       TEXT CHECK (resolved_date IS NULL OR date(resolved_date) IS NOT NULL),
    status              TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active','in_remission','resolved',
                                              'historical','suspected')),
    severity            TEXT,
    laterality          TEXT,
    provider            TEXT,
    facility            TEXT,
    document_id         INTEGER REFERENCES document(document_id) ON DELETE RESTRICT,
    verification_status TEXT NOT NULL DEFAULT 'confirmed'
                            CHECK (verification_status IN ('confirmed','unverified','rejected')),
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT,
    CHECK (resolved_date IS NULL OR onset_date IS NULL OR resolved_date >= onset_date),
    CHECK (code_system IS NULL OR code IS NOT NULL)
) STRICT;

CREATE INDEX ix_condition_name   ON condition(name) WHERE deleted_at_utc IS NULL;
CREATE INDEX ix_condition_status ON condition(status) WHERE deleted_at_utc IS NULL;

-- ---------------------------------------------------------------------
-- 3. procedure — performed events: surgery, endoscopy, imaging, biopsy.
-- ---------------------------------------------------------------------
CREATE TABLE procedure (
    procedure_id        INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL UNIQUE
                            REFERENCES health_event(event_id) ON DELETE RESTRICT,
    name                TEXT NOT NULL,
    category            TEXT CHECK (category IS NULL OR category IN
                            ('surgery','endoscopy','imaging','biopsy','test',
                             'therapy','other')),
    facility            TEXT,
    provider            TEXT,
    body_site           TEXT,
    findings_text       TEXT,
    outcome_text        TEXT,
    anesthesia          TEXT,
    specimens_taken     INTEGER CHECK (specimens_taken IS NULL OR specimens_taken >= 0),
    document_id         INTEGER REFERENCES document(document_id) ON DELETE RESTRICT,
    verification_status TEXT NOT NULL DEFAULT 'confirmed'
                            CHECK (verification_status IN ('confirmed','unverified','rejected')),
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT
) STRICT;

CREATE INDEX ix_procedure_cat ON procedure(category, event_id);

-- ---------------------------------------------------------------------
-- 4. activity_session — duration/energy only when the source gave it.
--    energy_source distinguishes measured from estimated: a number with
--    no provenance would be indistinguishable from a guess.
-- ---------------------------------------------------------------------
CREATE TABLE activity_session (
    activity_id         INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL UNIQUE
                            REFERENCES health_event(event_id) ON DELETE RESTRICT,
    activity_type       TEXT NOT NULL,
    intensity           TEXT CHECK (intensity IS NULL OR intensity IN
                            ('light','moderate','vigorous','unknown')),
    duration_minutes    INTEGER CHECK (duration_minutes IS NULL OR duration_minutes > 0),
    distance_m          REAL CHECK (distance_m IS NULL OR distance_m > 0),
    steps               INTEGER CHECK (steps IS NULL OR steps >= 0),
    energy_kcal         REAL CHECK (energy_kcal IS NULL OR energy_kcal >= 0),
    energy_source       TEXT CHECK (energy_source IS NULL OR energy_source IN
                            ('reported','device','calculated','unknown')),
    avg_heart_rate      INTEGER CHECK (avg_heart_rate IS NULL
                            OR avg_heart_rate BETWEEN 20 AND 260),
    source              TEXT NOT NULL DEFAULT 'user_entered'
                            CHECK (source IN ('user_entered','device','file_import')),
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT,
    -- an energy figure without a stated source is an unattributed claim
    CHECK (energy_kcal IS NULL OR energy_source IS NOT NULL)
) STRICT;

CREATE INDEX ix_activity_type ON activity_session(activity_type, event_id);
CREATE INDEX ix_activity_day  ON activity_session(event_id);

-- ---------------------------------------------------------------------
-- 5. sleep_record — one night, wall clock at both ends.
--    The instant lives on health_event (occurred/ended); minutes here are
--    what the source reported, which may differ from the clock span
--    (time in bed vs time asleep is exactly that difference).
-- ---------------------------------------------------------------------
CREATE TABLE sleep_record (
    sleep_id            INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL UNIQUE
                            REFERENCES health_event(event_id) ON DELETE RESTRICT,
    sleep_kind          TEXT NOT NULL DEFAULT 'night'
                            CHECK (sleep_kind IN ('night','nap')),
    -- The event's local_date is the BEDTIME date. A night is discussed by the
    -- morning it ended, so the wake date is stored rather than derived from a
    -- UTC instant that may sit in another offset.
    wake_local_date     TEXT CHECK (wake_local_date IS NULL
                            OR date(wake_local_date) IS NOT NULL),
    minutes_asleep      INTEGER CHECK (minutes_asleep IS NULL OR minutes_asleep > 0),
    minutes_in_bed      INTEGER CHECK (minutes_in_bed IS NULL OR minutes_in_bed > 0),
    awakenings          INTEGER CHECK (awakenings IS NULL OR awakenings >= 0),
    quality             INTEGER CHECK (quality IS NULL OR quality BETWEEN 1 AND 5),
    stages_json         TEXT CHECK (stages_json IS NULL OR
                            (json_valid(stages_json) AND json_type(stages_json) = 'array')),
    source              TEXT NOT NULL DEFAULT 'user_entered'
                            CHECK (source IN ('user_entered','device','file_import')),
    notes               TEXT,
    created_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_at_utc      TEXT,
    -- asleep cannot exceed in bed; a record that says otherwise is a data error
    CHECK (minutes_asleep IS NULL OR minutes_in_bed IS NULL
           OR minutes_asleep <= minutes_in_bed)
) STRICT;

CREATE INDEX ix_sleep_event ON sleep_record(event_id);

-- ---------------------------------------------------------------------
-- 6. Detail rows may only attach to an event of their own type.
-- ---------------------------------------------------------------------
CREATE TRIGGER trg_condition_event_type
BEFORE INSERT ON condition FOR EACH ROW
WHEN NEW.event_id IS NOT NULL
 AND (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'clinical_fact'
BEGIN
    SELECT RAISE(ABORT, 'condition event must be event_type = clinical_fact');
END;

CREATE TRIGGER trg_procedure_event_type
BEFORE INSERT ON procedure FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'clinical_fact'
BEGIN
    SELECT RAISE(ABORT, 'procedure requires health_event.event_type = clinical_fact');
END;

CREATE TRIGGER trg_activity_event_type
BEFORE INSERT ON activity_session FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'activity'
BEGIN
    SELECT RAISE(ABORT, 'activity_session requires health_event.event_type = activity');
END;

CREATE TRIGGER trg_sleep_event_type
BEFORE INSERT ON sleep_record FOR EACH ROW
WHEN (SELECT event_type FROM health_event WHERE event_id = NEW.event_id) IS NOT 'sleep'
BEGIN
    SELECT RAISE(ABORT, 'sleep_record requires health_event.event_type = sleep');
END;

-- ---------------------------------------------------------------------
-- 7. Soft delete only, same as every other clinical detail table.
-- ---------------------------------------------------------------------
CREATE TRIGGER trg_condition_no_hard_delete BEFORE DELETE ON condition
BEGIN SELECT RAISE(ABORT, 'delete condition by setting deleted_at_utc'); END;
CREATE TRIGGER trg_procedure_no_hard_delete BEFORE DELETE ON procedure
BEGIN SELECT RAISE(ABORT, 'delete procedure by setting deleted_at_utc'); END;
CREATE TRIGGER trg_activity_no_hard_delete BEFORE DELETE ON activity_session
BEGIN SELECT RAISE(ABORT, 'delete activity by setting deleted_at_utc'); END;
CREATE TRIGGER trg_sleep_no_hard_delete BEFORE DELETE ON sleep_record
BEGIN SELECT RAISE(ABORT, 'delete sleep by setting deleted_at_utc'); END;

CREATE TRIGGER trg_condition_touch AFTER UPDATE ON condition FOR EACH ROW
BEGIN UPDATE condition SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE condition_id = NEW.condition_id; END;
CREATE TRIGGER trg_procedure_touch AFTER UPDATE ON procedure FOR EACH ROW
BEGIN UPDATE procedure SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE procedure_id = NEW.procedure_id; END;
CREATE TRIGGER trg_activity_touch AFTER UPDATE ON activity_session FOR EACH ROW
BEGIN UPDATE activity_session SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE activity_id = NEW.activity_id; END;
CREATE TRIGGER trg_sleep_touch AFTER UPDATE ON sleep_record FOR EACH ROW
BEGIN UPDATE sleep_record SET updated_at_utc = strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE sleep_id = NEW.sleep_id; END;

-- ---------------------------------------------------------------------
-- 8. Reads. Every one of them excludes soft-deleted rows explicitly, so a
--    deleted record cannot reappear through a view.
-- ---------------------------------------------------------------------
CREATE VIEW v_clinical_history AS
SELECT 'condition' AS kind, c.condition_id AS record_id, c.name AS label,
       c.onset_date AS sort_date, c.status AS state, c.provider, c.facility,
       c.document_id, c.verification_status
  FROM condition c WHERE c.deleted_at_utc IS NULL
UNION ALL
SELECT 'procedure', p.procedure_id, p.name,
       e.local_date, p.category, p.provider, p.facility,
       p.document_id, p.verification_status
  FROM procedure p JOIN health_event e ON e.event_id = p.event_id
 WHERE p.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL;

-- Activity: minutes are summed only where a duration was actually recorded.
CREATE VIEW v_activity_daily AS
SELECT e.local_date,
       COUNT(*)                                        AS sessions,
       SUM(a.duration_minutes)                         AS minutes_recorded,
       COUNT(a.duration_minutes)                       AS sessions_with_duration,
       SUM(a.steps)                                    AS steps_recorded
  FROM activity_session a JOIN health_event e ON e.event_id = a.event_id
 WHERE a.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL
 GROUP BY e.local_date;

-- Sleep: attributed to the WAKE date (the morning), which is how a night is
-- discussed clinically. bed_time is kept so the other reading stays possible.
CREATE VIEW v_sleep_daily AS
SELECT coalesce(s.wake_local_date, e.local_date) AS wake_date,
       COUNT(*)                                   AS nights,
       SUM(s.minutes_asleep)                      AS minutes_asleep_recorded,
       COUNT(s.minutes_asleep)                    AS nights_with_duration,
       AVG(s.quality)                             AS avg_quality
  FROM sleep_record s JOIN health_event e ON e.event_id = s.event_id
 WHERE s.deleted_at_utc IS NULL AND e.deleted_at_utc IS NULL AND s.sleep_kind = 'night'
 GROUP BY coalesce(s.wake_local_date, e.local_date);

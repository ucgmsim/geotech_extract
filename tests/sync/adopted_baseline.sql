-- The sync store that gex sync baseline left, at the tag
-- last-with-sync-baseline of this repository (commit ee3c5f4, for as long as
-- the history that holds it is kept), the last version that had the command:
-- the folder of every outcome of that version's tests
-- (tests/sync/test_baseline_run.py, _every_outcome) adopted by its dry run,
-- then by --apply 60 seconds later on the made-up clock. Written by
-- sqlite3's iterdump of state/sync.sqlite, line for line, nothing edited;
-- the folder it was adopted from was /dev/shm/made-up/held. The files it left
-- beside the store are in adopted_baseline.json.
BEGIN TRANSACTION;
CREATE TABLE action (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    seq INTEGER NOT NULL CHECK (typeof(seq) = 'integer' AND seq >= 1),
    kind TEXT NOT NULL CHECK (kind IN ('archive', 'rename', 'fetch', 'mark')),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    file_id TEXT CHECK (file_id IS NULL OR (typeof(file_id) = 'text' AND length(file_id) > 0)),
    source TEXT CHECK (source IS NULL OR (typeof(source) = 'text' AND length(source) > 0)),
    target TEXT CHECK (target IS NULL OR (typeof(target) = 'text' AND length(target) > 0)),
    reason TEXT NOT NULL CHECK (typeof(reason) = 'text' AND length(reason) > 0),
    done_at TEXT CHECK (done_at IS NULL OR (typeof(done_at) = 'text' AND done_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    PRIMARY KEY (run_id, seq)
) WITHOUT ROWID;
INSERT INTO "action" VALUES(1,1,'archive',0,NULL,'mirror/loose.txt',NULL,'record in no catalog','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,2,'archive',1,'000000a2-0000-4000-8000-0000000000a2','mirror/1/c.pdf',NULL,'second copy of a file id','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,3,'archive',1,'000000a3-0000-4000-8000-0000000000a3','mirror/1/d.pdf',NULL,'empty copy of a file that is not empty','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,4,'archive',1,NULL,'mirror/1/e.pdf',NULL,'one file for two file ids','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,5,'archive',1,NULL,'mirror/1/report v1.pdf',NULL,'not listed for its record','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,6,'rename',1,'000000a1-0000-4000-8000-0000000000a1','mirror/1/old b.pdf','mirror/1/b.pdf','adopted under the listed name','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,7,'rename',1,'000000a2-0000-4000-8000-0000000000a2','mirror/1/new c.pdf','mirror/1/c.pdf','adopted under the listed name','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,8,'fetch',1,'000000a3-0000-4000-8000-0000000000a3',NULL,'mirror/1/d.pdf','listed and not held',NULL);
INSERT INTO "action" VALUES(1,9,'fetch',1,'000000a4-0000-4000-8000-0000000000a4',NULL,'mirror/1/e.pdf','listed and not held',NULL);
INSERT INTO "action" VALUES(1,10,'fetch',1,'000000a5-0000-4000-8000-0000000000a5',NULL,'mirror/1/f.pdf','listed and not held',NULL);
INSERT INTO "action" VALUES(1,11,'fetch',2,'000000a6-0000-4000-8000-0000000000a6',NULL,'mirror/2/g.pdf','listed and not held',NULL);
INSERT INTO "action" VALUES(1,12,'archive',4,NULL,'mirror/4/x.pdf',NULL,'record no longer listed','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,13,'archive',5,NULL,'mirror/5/y.pdf',NULL,'record no longer listed','2025-11-24T16:01:00Z');
INSERT INTO "action" VALUES(1,14,'archive',77,NULL,'mirror/77/z.pdf',NULL,'record in no catalog','2025-11-24T16:01:00Z');
CREATE TABLE event (
    event_id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    at TEXT NOT NULL CHECK (typeof(at) = 'text' AND at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    kind TEXT NOT NULL CHECK (typeof(kind) = 'text' AND length(kind) > 0),
    record_id INTEGER CHECK (record_id IS NULL OR (typeof(record_id) = 'integer')),
    file_id TEXT CHECK (file_id IS NULL OR (typeof(file_id) = 'text' AND length(file_id) > 0)),
    words TEXT NOT NULL CHECK (typeof(words) = 'text')
);
INSERT INTO "event" VALUES(1,1,'2025-11-24T16:00:00Z','inputs',NULL,NULL,'the folder: /dev/shm/made-up/held; other names: /dev/shm/made-up/other_names.tsv; the earlier catalog: /dev/shm/made-up/earlier.csv.gz; seen: 11 entries in the folder, 3 other names, 4 records in the earlier catalog');
INSERT INTO "event" VALUES(2,1,'2025-11-24T16:00:00Z','listed',NULL,NULL,'3 records listed; the API counted 3 before the listing and 3 after');
INSERT INTO "event" VALUES(3,1,'2025-11-24T16:01:00Z','taken up',NULL,NULL,'at phase plan, to apply its plan');
INSERT INTO "event" VALUES(4,1,'2025-11-24T16:01:00Z','applying',NULL,NULL,'the plan made again from /dev/shm/made-up/held is the plan of the dry run: its 10 moves are carried out, and the rows the store is to know are kept in rows.json until they are written');
INSERT INTO "event" VALUES(5,1,'2025-11-24T16:01:00Z','folder moved',NULL,NULL,'the folder /dev/shm/made-up/held became the mirror /dev/shm/made-up/data/nzgd/mirror, by one rename');
INSERT INTO "event" VALUES(6,1,'2025-11-24T16:01:00Z','rows written',NULL,NULL,'5 records and 7 files written to the store: 3 held, 4 to fetch');
CREATE TABLE file (
    file_id TEXT NOT NULL CHECK (typeof(file_id) = 'text' AND length(file_id) > 0),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer') REFERENCES record (record_id),
    listed_name TEXT NOT NULL CHECK (typeof(listed_name) = 'text'),
    original_name TEXT CHECK (original_name IS NULL OR (typeof(original_name) = 'text')),
    listed_size INTEGER CHECK (listed_size IS NULL OR (typeof(listed_size) = 'integer')),
    created_on TEXT CHECK (created_on IS NULL OR (typeof(created_on) = 'text')),
    last_modified_on TEXT CHECK (last_modified_on IS NULL OR (typeof(last_modified_on) = 'text')),
    is_deleted INTEGER NOT NULL CHECK (is_deleted IN (0, 1)),
    listed INTEGER NOT NULL CHECK (listed IN (0, 1)),
    stored_name TEXT CHECK (stored_name IS NULL OR (typeof(stored_name) = 'text' AND length(stored_name) > 0)),
    status TEXT NOT NULL CHECK (status IN ('held', 'to fetch', 'archived', 'not held')),
    bytes INTEGER CHECK (bytes IS NULL OR (typeof(bytes) = 'integer' AND bytes >= 0)),
    sha256 TEXT CHECK (sha256 IS NULL OR (typeof(sha256) = 'text' AND length(sha256) = 64 AND NOT sha256 GLOB '*[^0-9a-f]*')),
    etag TEXT CHECK (etag IS NULL OR (typeof(etag) = 'text' AND length(etag) > 0)),
    fetched_at TEXT CHECK (fetched_at IS NULL OR (typeof(fetched_at) = 'text' AND fetched_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    origin TEXT CHECK (origin IS NULL OR (typeof(origin) = 'text' AND length(origin) > 0)),
    held_modified_at TEXT CHECK (held_modified_at IS NULL OR (typeof(held_modified_at) = 'text' AND held_modified_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    checked_at TEXT CHECK (checked_at IS NULL OR (typeof(checked_at) = 'text' AND checked_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    place TEXT CHECK (place IS NULL OR (typeof(place) = 'text' AND length(place) > 0)),
    PRIMARY KEY (record_id, file_id)
) WITHOUT ROWID;
INSERT INTO "file" VALUES('000000a0-0000-4000-8000-0000000000a0',1,'a.pdf','original a.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,'a.pdf','held',7,'48168fa99cb7e014e77dbf4af79fc5b2a50caac8e820883ea7326f88bc713ac9',NULL,NULL,NULL,'2020-09-13T12:26:40Z',NULL,'mirror/1/a.pdf');
INSERT INTO "file" VALUES('000000a1-0000-4000-8000-0000000000a1',1,'b.pdf','original b.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,'b.pdf','held',7,'48168fa99cb7e014e77dbf4af79fc5b2a50caac8e820883ea7326f88bc713ac9',NULL,NULL,NULL,'2020-09-13T12:26:40Z',NULL,'mirror/1/b.pdf');
INSERT INTO "file" VALUES('000000a2-0000-4000-8000-0000000000a2',1,'c.pdf','original c.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,'c.pdf','held',14,'32b21310544a077647d4a4d7971e1f13131523bcb5a23561e2b072930e37c9c1',NULL,NULL,NULL,'2023-11-14T22:13:20Z',NULL,'mirror/1/c.pdf');
INSERT INTO "file" VALUES('000000a3-0000-4000-8000-0000000000a3',1,'d.pdf','original d.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,NULL,'to fetch',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "file" VALUES('000000a4-0000-4000-8000-0000000000a4',1,'e.pdf','original e.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,NULL,'to fetch',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "file" VALUES('000000a5-0000-4000-8000-0000000000a5',1,'f.pdf','original f.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,NULL,'to fetch',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "file" VALUES('000000a6-0000-4000-8000-0000000000a6',2,'g.pdf','original g.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0,1,NULL,'to fetch',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE hold_off (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    not_before REAL NOT NULL CHECK (typeof(not_before) = 'real')
);
CREATE TABLE listed_file (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer'),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    position INTEGER NOT NULL CHECK (typeof(position) = 'integer' AND position >= 0),
    file_id TEXT NOT NULL CHECK (typeof(file_id) = 'text' AND length(file_id) > 0),
    entry_id TEXT CHECK (entry_id IS NULL OR (typeof(entry_id) = 'text' AND length(entry_id) > 0)),
    name TEXT NOT NULL CHECK (typeof(name) = 'text'),
    original_name TEXT CHECK (original_name IS NULL OR (typeof(original_name) = 'text')),
    size INTEGER CHECK (size IS NULL OR (typeof(size) = 'integer')),
    created_on TEXT CHECK (created_on IS NULL OR (typeof(created_on) = 'text')),
    last_modified_on TEXT CHECK (last_modified_on IS NULL OR (typeof(last_modified_on) = 'text')),
    is_deleted INTEGER NOT NULL CHECK (is_deleted IN (0, 1)),
    PRIMARY KEY (run_id, record_id, position),
    FOREIGN KEY (run_id, record_id) REFERENCES listed_record (run_id, record_id)
) WITHOUT ROWID;
INSERT INTO "listed_file" VALUES(1,1,0,'000000a0-0000-4000-8000-0000000000a0','3820936839','a.pdf','original a.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
INSERT INTO "listed_file" VALUES(1,1,1,'000000a1-0000-4000-8000-0000000000a1','3455563819','b.pdf','original b.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
INSERT INTO "listed_file" VALUES(1,1,2,'000000a2-0000-4000-8000-0000000000a2','1252832543','c.pdf','original c.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
INSERT INTO "listed_file" VALUES(1,1,3,'000000a3-0000-4000-8000-0000000000a3','2439345523','d.pdf','original d.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
INSERT INTO "listed_file" VALUES(1,1,4,'000000a4-0000-4000-8000-0000000000a4','1793789942','e.pdf','original e.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
INSERT INTO "listed_file" VALUES(1,1,5,'000000a5-0000-4000-8000-0000000000a5','1151494490','f.pdf','original f.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
INSERT INTO "listed_file" VALUES(1,2,0,'000000a6-0000-4000-8000-0000000000a6','3287901294','g.pdf','original g.pdf',1234,'2024-11-22T01:02:03.45','2025-01-02T03:04:05.6',0);
CREATE TABLE listed_record (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer' AND record_id >= 1),
    type TEXT NOT NULL CHECK (typeof(type) = 'text' AND length(type) > 0),
    fields TEXT NOT NULL CHECK (typeof(fields) = 'text' AND json_valid(fields)),
    PRIMARY KEY (run_id, record_id)
) WITHOUT ROWID;
INSERT INTO "listed_record" VALUES(1,1,'CPT','{"Id":1,"State":"Published","InvestigationId":"MADEUP_1","Type":"CPT","TypeDisplay":"Made-up type CPT","Latitude":-43.49999,"Longitude":172.625,"Northings":5180000.5,"Eastings":1570000.25,"EpsgCode":2193,"FinalDepth":12.5,"GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":false,"HasReportedIssues":false,"ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 1","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":7,"EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}');
INSERT INTO "listed_record" VALUES(1,2,'CPT','{"Id":2,"State":"Published","InvestigationId":"MADEUP_2","Type":"CPT","TypeDisplay":"Made-up type CPT","Latitude":-43.49998,"Longitude":172.625,"Northings":5180000.5,"Eastings":1570000.25,"EpsgCode":2193,"FinalDepth":12.5,"GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":false,"HasReportedIssues":false,"ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 2","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":7,"EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}');
INSERT INTO "listed_record" VALUES(1,3,'BH','{"Id":3,"State":"Published","InvestigationId":"MADEUP_3","Type":"BH","TypeDisplay":"Made-up type BH","Latitude":-43.49997,"Longitude":172.625,"Northings":5180000.5,"Eastings":1570000.25,"EpsgCode":2193,"FinalDepth":12.5,"GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":false,"HasReportedIssues":false,"ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 3","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":7,"EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}');
CREATE TABLE miss (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    answered INTEGER NOT NULL CHECK (answered IN (0, 1)),
    PRIMARY KEY (run_id, record_id)
) WITHOUT ROWID;
INSERT INTO "miss" VALUES(1,5,0);
CREATE TABLE record (
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer' AND record_id >= 1),
    type TEXT NOT NULL CHECK (typeof(type) = 'text' AND length(type) > 0),
    fields TEXT NOT NULL CHECK (typeof(fields) = 'text' AND json_valid(fields)),
    created_at TEXT CHECK (created_at IS NULL OR (typeof(created_at) = 'text' AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    status TEXT NOT NULL CHECK (status IN ('listed', 'not listed')),
    first_seen_run INTEGER CHECK (first_seen_run IS NULL OR (typeof(first_seen_run) = 'integer')) REFERENCES run (run_id),
    last_seen_run INTEGER CHECK (last_seen_run IS NULL OR (typeof(last_seen_run) = 'integer')) REFERENCES run (run_id),
    first_missed_run INTEGER CHECK (first_missed_run IS NULL OR (typeof(first_missed_run) = 'integer')) REFERENCES run (run_id),
    PRIMARY KEY (record_id)
) WITHOUT ROWID;
INSERT INTO "record" VALUES(1,'CPT','{"Id":1,"State":"Published","InvestigationId":"MADEUP_1","Type":"CPT","TypeDisplay":"Made-up type CPT","Latitude":-43.49999,"Longitude":172.625,"Northings":5180000.5,"Eastings":1570000.25,"EpsgCode":2193,"FinalDepth":12.5,"GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":false,"HasReportedIssues":false,"ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 1","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":7,"EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}',NULL,'listed',1,1,NULL);
INSERT INTO "record" VALUES(2,'CPT','{"Id":2,"State":"Published","InvestigationId":"MADEUP_2","Type":"CPT","TypeDisplay":"Made-up type CPT","Latitude":-43.49998,"Longitude":172.625,"Northings":5180000.5,"Eastings":1570000.25,"EpsgCode":2193,"FinalDepth":12.5,"GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":false,"HasReportedIssues":false,"ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 2","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":7,"EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}',NULL,'listed',1,1,NULL);
INSERT INTO "record" VALUES(3,'BH','{"Id":3,"State":"Published","InvestigationId":"MADEUP_3","Type":"BH","TypeDisplay":"Made-up type BH","Latitude":-43.49997,"Longitude":172.625,"Northings":5180000.5,"Eastings":1570000.25,"EpsgCode":2193,"FinalDepth":12.5,"GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":false,"HasReportedIssues":false,"ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 3","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":7,"EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}',NULL,'listed',1,1,NULL);
INSERT INTO "record" VALUES(4,'CPT','{"Id":"4","State":"no_longer_in_nzgd","InvestigationId":"MADEUP_4","Type":"CPT","TypeDisplay":"Made-up type CPT","Latitude":"-43.49996","Longitude":"172.625","Northings":"5180000.5","Eastings":"1570000.25","EpsgCode":"2193","FinalDepth":"12.5","GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":"False","HasReportedIssues":"False","ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 4","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":"7","EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}',NULL,'not listed',NULL,NULL,NULL);
INSERT INTO "record" VALUES(5,'CPT','{"Id":"5","State":"Published","InvestigationId":"MADEUP_5","Type":"CPT","TypeDisplay":"Made-up type CPT","Latitude":"-43.49995","Longitude":"172.625","Northings":"5180000.5","Eastings":"1570000.25","EpsgCode":"2193","FinalDepth":"12.5","GroundLevel":null,"MethodOfGroundLevel":"MadeUp","MethodOfGroundLevelDisplay":"Made up","HasGroundImprovementConducted":"False","HasReportedIssues":"False","ElevationDatum":null,"ElevationDatumDisplay":null,"Remarks":"made up, with a comma","LocationDescription":"a made-up street 5","MethodOfLocation":"MadeUp","MethodOfLocationDisplay":"Made up","ProjectId":"7","EndDate":"2020-01-02T00:00:00","CreatedOn":"2020-01-03T04:05:06.789","LastModifiedOn":"2021-02-03T04:05:06.789"}',NULL,'not listed',NULL,NULL,NULL);
CREATE TABLE request (
    at REAL NOT NULL CHECK (typeof(at) = 'real')
);
INSERT INTO "request" VALUES(1764000000.0);
INSERT INTO "request" VALUES(1764000000.0);
INSERT INTO "request" VALUES(1764000000.0);
INSERT INTO "request" VALUES(1764000000.0);
INSERT INTO "request" VALUES(1764000000.0);
CREATE TABLE run (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('run', 'baseline', 'verify')),
    package_version TEXT NOT NULL CHECK (typeof(package_version) = 'text' AND length(package_version) > 0),
    started_at TEXT NOT NULL CHECK (typeof(started_at) = 'text' AND started_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    ended_at TEXT CHECK (ended_at IS NULL OR (typeof(ended_at) = 'text' AND ended_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    phase TEXT NOT NULL CHECK (phase IN ('list', 'compare', 'plan', 'fetch', 'apply', 'catalog', 'planned', 'done', 'stopped')),
    count_before INTEGER CHECK (count_before IS NULL OR (typeof(count_before) = 'integer' AND count_before >= 0)),
    count_after INTEGER CHECK (count_after IS NULL OR (typeof(count_after) = 'integer' AND count_after >= 0)),
    note TEXT NOT NULL CHECK (typeof(note) = 'text'),
    types TEXT NOT NULL CHECK (typeof(types) = 'text' AND json_valid(types) AND json_type(types) = 'array'),
    CHECK ((ended_at IS NULL) = (phase IN ('list', 'compare', 'plan', 'fetch', 'apply', 'catalog')))
);
INSERT INTO "run" VALUES(1,'baseline','0.0.1.dev167+g0b60b493a.d20261126','2025-11-24T16:00:00Z','2025-11-24T16:01:00Z','done',3,3,'','["CPT"]');
CREATE TABLE staged (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    file_id TEXT NOT NULL CHECK (typeof(file_id) = 'text' AND length(file_id) > 0),
    bytes INTEGER NOT NULL CHECK (typeof(bytes) = 'integer' AND bytes >= 0),
    sha256 TEXT NOT NULL CHECK (typeof(sha256) = 'text' AND length(sha256) = 64 AND NOT sha256 GLOB '*[^0-9a-f]*'),
    etag TEXT NOT NULL CHECK (typeof(etag) = 'text' AND length(etag) > 0),
    md5_checked INTEGER NOT NULL CHECK (md5_checked IN (0, 1)),
    fetched_at TEXT NOT NULL CHECK (typeof(fetched_at) = 'text' AND fetched_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    PRIMARY KEY (run_id, record_id, file_id)
) WITHOUT ROWID;
CREATE TABLE store_info (
    schema_version INTEGER NOT NULL CHECK (typeof(schema_version) = 'integer')
);
INSERT INTO "store_info" VALUES(2);
CREATE UNIQUE INDEX run_unfinished_of_kind ON run (kind) WHERE ended_at IS NULL;
CREATE INDEX event_of_run ON event (run_id);
CREATE INDEX request_at ON request (at);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('run',1);
COMMIT;

# Moving from the old database to the new one

This note is for people who query the database with their own code. It says
what changed, where each old table went, and how the queries people run most
look now.

## What changed, and why

The old database was one file with a row for each *report*: every file and
sheet that the extraction read was a row, a borehole read from its AGS file
and from its PDF log was two rows, and a second file deleted the copies. Its
ids were given afresh by every build, its lookup tables were numbered afresh
too, and a column such as `extracted_gwl_m` held whatever number stood near
the word "water".

The new database has a row for each *physical test*, keeps every id from one
build to the next, says in words what each value is, and records every
decision that was made on the way.

There are three files, all SQLite, all of one build (`build_info.build_id`
is the same in each):

| File | What it holds | Who it is for |
| --- | --- | --- |
| `curated.db` | One row for each sounding, borehole, velocity profile and dilatometer test, with its readings | Everyone: this is the database to use |
| `site_context.db` | The region, district, city and suburb of each record, and the value of each model (groundwater depth, Vs30) at its place | Whoever wants them; it joins to the others by `record_id` |
| `as_extracted.db` | Every reading of every file before anything was merged or left out, with the same ids | Whoever wants to check a decision |

`as_extracted.db` does not come with the other two when the databases are
handed over: it is not the data to use. The people who look after the data
give it to a person who asks why a decision was made. A version may bring
one more file, `vs30_estimates.db`, with Vs30 estimated from the tests: see
the last row of the next table.

`gex combine` puts the first two into one file if you want one file to hand
on. Each file describes itself: the table `data_dictionary` has a sentence
and a unit for every column, and `vocabulary` lists every word that a column
of words can hold, with its meaning.

## Where each old table went

| Old | New |
| --- | --- |
| `nzgdrecord` | `record`. `nzgd_id` is `source_record_id` (text) with `source = 'nzgd'`; our own `record_id` is the key. Place names and model values are in `site_context.db` |
| `cptreport` | `cpt`: only soundings that have a trace. A sheet that gave values and no trace is no row any more; its values are in `finding` |
| `cptmeasurements` | `cpt_reading` (`qc_mpa`, `fs_mpa`, `u2_mpa`: units are in lower case) |
| `sptreport` | `borehole`: one for each borehole record, whichever files it was read from |
| `sptmeasurements` | `spt_test` |
| `soilmeasurements`, `soilmeasurementsoiltype`, `soiltypes` | `soil_layer`, `soil_layer_type` |
| `densitymeasurements` | `density_layer` |
| `velocityprofile`, `velocitymeasurements` | `velocity_profile`, `velocity_reading` |
| `region`, `district`, `city`, `suburb` | `record_place_name` of `site_context.db`, as text |
| `type`, `terminationreason`, `cptgroundwaterlevelmethod` and the other lookup tables | Gone. The word is in the column itself (`record.source_type`, `cpt.termination_class`, `cpt.measured_gwl_kind`), and `vocabulary` lists the words |
| `dedup_run`, `dedup_audit`, `quality_reject`, `quality_reject_record`, `nzgdrecord.merged_into_nzgd_id` | `curation_run`, `merged_record`, `merged_test`, `rejected_test`, `rejected_record`, `emptied_channel`, `record.merged_into_record_id` |
| The main database beside the deduplicated one | `as_extracted.db` beside `curated.db` |
| `cptvs30estimates`, `sptvs30estimates` and their lookup tables | Not in these files. Vs30 estimated from the tests is in a file of its own, `vs30_estimates.db` (`vs30_estimate`, `vs30_input`, `vs30_method`, `vs30_run`). Its values are not those of the old tables: each correlation is now computed as its paper prints it. See [Vs30 estimates (optional)](../README.md#vs30-estimates-optional) in the README, and [why they are the way they are](methods/vs30.md) |

New, with nothing like them before: `finding` (every value that was read
beside a test, with its file, sheet, label and kind) and `value_source`
(which finding each stored value is); `cpt_trace_source` (the headers and
unit conversions of each trace); `id_registry` and `retired_id` (every id
ever given, and what became of those that are gone).

## The queries people run most

The Python examples use the small read module of the package, which returns
pandas tables and follows merged records for you. It reads the new databases
only: given the old one, it says that the file has no `build_info`, as the old
layout has none, and that the old one is read with SQL as before.

```python
from geotech_extract import read

con = read.open_database("curated.db", "site_context.db")
```

In SQL, attach the site context to use its tables beside the others:
`ATTACH DATABASE 'site_context.db' AS context;`

### The traces of a record

Before:

```text
SELECT m.depth_m, m.qc_MPa, m.fs_MPa, m.u2_MPa
FROM cptreport r JOIN cptmeasurements m USING (cpt_id)
WHERE r.nzgd_id = 2;
```

Now. A record that was found to be the same investigation as another keeps
its row and points at the record that holds the data, so the join goes
through `COALESCE(merged_into_record_id, record_id)`:

```sql
SELECT c.cpt_id, c.source_file, c.source_sheet,
       m.depth_m, m.qc_mpa, m.fs_mpa, m.u2_mpa
FROM record r
JOIN cpt c ON c.record_id = COALESCE(r.merged_into_record_id, r.record_id)
JOIN cpt_reading m ON m.cpt_id = c.cpt_id
WHERE r.source_record_id = '2'
ORDER BY c.cpt_id, m.reading_number;
```

```python
read.cpt_readings(con, source_record_id=2)
```

### The soundings near a place, with their groundwater level

Before, `extracted_gwl_m` with a method id. Now the level that was measured
and the level that the investigator assumed are two columns, each with its
kind in words:

```sql
SELECT r.source_record_id, c.cpt_id, r.latitude, r.longitude, c.max_depth_m,
       c.measured_gwl_m, c.measured_gwl_kind, c.assumed_gwl_m, c.assumed_gwl_kind
FROM cpt c
JOIN record r ON r.record_id = c.record_id
WHERE r.latitude BETWEEN -43.56 AND -43.50
  AND r.longitude BETWEEN 172.45 AND 172.75
ORDER BY r.source_record_id, c.cpt_id;
```

By place name and with the models' groundwater depth and Vs30, from the site
context:

```sql
SELECT r.source_record_id, c.cpt_id, p.district, p.suburb,
       c.measured_gwl_m, v.nlm_2025_gwl, v.westerhoff_2018_gwl, v.foster_2019_vs30
FROM cpt c
JOIN record r ON r.record_id = c.record_id
JOIN record_place_name p ON p.record_id = r.record_id
LEFT JOIN record_model_values v ON v.record_id = r.record_id
WHERE p.district = 'Christchurch City'
ORDER BY r.source_record_id, c.cpt_id;
```

```python
soundings = read.soundings(con)
near = soundings[
    soundings["latitude"].between(-43.56, -43.50)
    & soundings["longitude"].between(172.45, 172.75)
]
with_names = soundings.merge(
    read.place_names(con), on=["record_id", "source", "source_record_id"]
)
```

### The SPT tests of a borehole

Before, `ISPT_MAIN`, `ISPT_NVAL` and `ISPT_REP` of `sptmeasurements` as text.
Now `n_value` is the count to use and `refusal` says where the ground
stopped a test; what the file wrote is kept beside them:

```sql
SELECT b.borehole_id, t.depth_m, t.n_value, t.refusal,
       t.main_drive_blows, t.main_drive_penetration_mm,
       t.main_as_written, t.nval_as_written, t.reported_as_written
FROM record r
JOIN borehole b ON b.record_id = COALESCE(r.merged_into_record_id, r.record_id)
JOIN spt_test t ON t.borehole_id = b.borehole_id
WHERE r.source_record_id = '3'
ORDER BY b.borehole_id, t.depth_m;
```

The soil layers of the same borehole, with their soil types on one line:

```sql
SELECT l.borehole_id, l.top_depth_m, l.bottom_depth_m,
       group_concat(s.soil_type, ', ') AS soil_types
FROM record r
JOIN borehole b ON b.record_id = COALESCE(r.merged_into_record_id, r.record_id)
JOIN soil_layer l ON l.borehole_id = b.borehole_id
LEFT JOIN soil_layer_type s
       ON s.borehole_id = l.borehole_id AND s.layer_number = l.layer_number
WHERE r.source_record_id = '3'
GROUP BY l.borehole_id, l.layer_number
ORDER BY l.borehole_id, l.top_depth_m;
```

```python
read.spt_tests(con, source_record_id=3)
read.soil_layers(con, source_record_id=3)
```

### The measured velocity profiles

```sql
SELECT r.source_record_id, p.velocity_profile_id, p.depth_kind,
       v.depth_m, v.top_depth_m, v.bottom_depth_m, v.velocity_m_per_s
FROM velocity_profile p
JOIN record r ON r.record_id = p.record_id
JOIN velocity_reading v ON v.velocity_profile_id = p.velocity_profile_id
WHERE p.wave_type = 'S'
ORDER BY p.velocity_profile_id, v.reading_number;
```

```python
profiles = read.velocity_profiles(con)
read.velocity_readings(con, velocity_profile_id=profiles["velocity_profile_id"].iloc[0])
```

### Where a value came from

A value that was read beside a sounding (a groundwater level, a predrill
depth, the reason it ended) or beside a borehole (its groundwater level, its
hammer efficiency) is linked to the cell it was read from:

```sql
SELECT v.quantity, f.value, f.kind, f.source_file, f.source_sheet,
       f.label_as_written, f.value_as_written
FROM value_source v
JOIN finding f ON f.finding_id = v.finding_id
WHERE v.test_kind = 'cpt' AND v.test_id = 20000001;
```

```python
read.findings(con, cpt_id=20000001)  # the CPT findings of its record, with is_chosen
```

### What became of an id

An id that has no row was merged into another, left out, or belongs to a
reading that this build no longer has. One query says which:

```sql
SELECT 'merged into ' || into_test_id AS what_became_of_it, rule AS why
FROM merged_test WHERE test_kind = 'cpt' AND merged_test_id = 20000002
UNION ALL
SELECT 'left out', reason
FROM rejected_test WHERE test_kind = 'cpt' AND test_id = 20000002
UNION ALL
SELECT 'not in this build', reason
FROM retired_id WHERE kind = 'cpt' AND id = 20000002;
```

```python
read.resolve(con, "cpt", 20000002)
read.resolve_record(con, 2)
```

## What changed meaning

- **Ids are kept.** `record_id` starts at 10,000,001, `cpt_id` at
  20,000,001, `borehole_id` at 30,000,001 and `velocity_profile_id` at
  40,000,001, so an id says what it is of. A reading has the same id in
  every build and in both databases; an id that is retired is never given
  to another reading: the same reading takes it again if a later build
  finds it again. The old `cpt_id` and `spt_id` were renumbered by every
  build: do not carry them over. The file of old ids against new ones that
  comes with the first build of the new shape translates the ids of the
  last old database.
- **A record is known by `source` and `source_record_id`.** The number of
  the record at NZGD is `source_record_id`, as text, where `source` is
  `nzgd`.
- **Groundwater beside a sounding.** `extracted_gwl_m` used to hold assumed
  and estimated levels, zeros left by logging programs and collapse depths
  among the measured levels. Now `measured_gwl_m` holds only a level that
  the file says was measured, derived or stated (`measured_gwl_kind`),
  `assumed_gwl_m` a level that the investigator estimated or assumed
  (`assumed_gwl_kind`), and `collapse_depth_m` the depth at which the hole
  collapsed. Far fewer soundings have a measured level than before.
- **Why a sounding ended.** `termination_class` is one of a short list of
  words and `termination_as_written` is what the file says.
  `tip_net_area_ratio` is `cone_area_ratio`.
- **One borehole for each borehole record.** The AGS file and the PDF log
  of a record are two readings of one borehole. `borehole` has one row for
  it; `spt_source_file` and `soil_source_file` say which file each part was
  taken from, and `merged_test` names the reading that was folded into it.
  Both readings are in `as_extracted.db`.
- **SPT counts.** `n_value` is the blows of a complete main drive of 300 mm
  where the file gives its blows by increment, else the total the file
  gives. It is empty where the file says or shows that the test was
  refused, and `refusal` then says where (`in the seating drive`,
  `in the main drive`, `reported`). A total of 50 or more that comes with
  no word of refusal is kept as written. `main_as_written`,
  `nval_as_written` and `reported_as_written` are the old `ISPT_MAIN`,
  `ISPT_NVAL` and `ISPT_REP`.
- **Merged records keep a row.** A record that is the same investigation as
  another has `merged_into_record_id`; its tests are under the other
  record. A sheet without a trace is no row.
- **No placeholder.** An empty cell means not given. No 0, no -999 and no
  "unclassified" stands for a missing value.
- **Place names** are written as the boundary files write them
  (`Christchurch City`, `Arthur's Pass`,
  `Christchurch City, Selwyn District`), where the earlier databases wrote
  an underscore for a space, an apostrophe, a comma and a slash. `region`
  is the land district of LINZ, `district` the territorial authority (all
  of them, joined by commas, where a locality lies in several), `city` the
  major locality and `suburb` the locality.
- **Model values are those of the record's own place.** The old
  deduplication filled a model value that a record lacked from a record
  merged into it; the new files never do.

## The summary

`reports/record_summary.csv` has one row for each record of the source's
catalog, with or without data: `availability` (`has data`, `merged`,
`rejected`, `no data`), `source_status` (`listed`, `no longer listed`;
empty for a record without data in a state of the catalog that is not known),
what the record holds, the values chosen for it, its place names and model
values, and the columns of the catalog. It replaces `metadata_summary.csv`;
its columns have the names of the new database.

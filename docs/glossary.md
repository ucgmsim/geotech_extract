# Glossary

- **What this page is for:** it says what each word of the package means,
  and gives the other names of the same thing in tables, files and options.
- **When you need it:** when a word in the README, in the output of a
  command, in a table or in a result file is not clear to you.
- **Before you start:** nothing. The words are in groups. The list below
  links every entry.

Each entry says what the word means. "Also written as" gives the names of
the same thing in tables, columns, files and options. At the end
of the page, [one quantity, many names](#one-quantity-many-names) puts the
names of each value side by side.

## The entries

- **The source and its records:** [source](#source), [NZGD](#nzgd),
  [record](#record), [investigation name](#investigation-name),
  [type](#type), [catalog](#catalog), [source file](#source-file), [AGS
  file](#ags-file), [PDF log](#pdf-log), [sheet](#sheet), [sheet of
  values](#sheet-of-values).
- **Ids:** [record id](#record-id), [NZGD's id](#nzgds-id), [test
  id](#test-id), [registry of ids](#registry-of-ids), [retired
  id](#retired-id), [provisional id](#provisional-id), [first
  build](#first-build), [mass retirement](#mass-retirement).
- **Tests and readings:** [test](#test), [physical test](#physical-test),
  [sounding](#sounding), [push](#push), [trace](#trace), [cone
  resistance](#cone-resistance), [sleeve friction](#sleeve-friction), [pore
  pressure](#pore-pressure), [channel](#channel), [reading](#reading),
  [column name combination](#column-name-combination), [layout](#layout),
  [unit conversion](#unit-conversion), [placeholder](#placeholder),
  [borehole](#borehole), [SPT test](#spt-test), [N value](#n-value),
  [seating drive, main drive and
  increment](#seating-drive-main-drive-and-increment), [refusal](#refusal),
  [soil layer](#soil-layer), [density layer](#density-layer), [hammer
  efficiency](#hammer-efficiency), [velocity profile](#velocity-profile),
  [dilatometer test](#dilatometer-test), [sounding match](#sounding-match).
- **Supplemental values:** [supplemental value](#supplemental-value),
  [groundwater level](#groundwater-level), [assumed groundwater
  level](#assumed-groundwater-level), [collapse depth](#collapse-depth),
  [predrill depth](#predrill-depth), [cone area ratio](#cone-area-ratio),
  [termination reason](#termination-reason), [finding](#finding),
  [label](#label), [kind of a value](#kind-of-a-value), [value
  source](#value-source).
- **A workspace and its steps:** [workspace](#workspace),
  [configuration](#configuration), [parameters](#parameters), [step](#step),
  [record index](#record-index), [location
  assignments](#location-assignments), [place names](#place-names),
  [model](#model), [site context](#site-context), [stage](#stage),
  [results](#results), [statement](#statement), [chosen
  records](#chosen-records), [build](#build), [trial build](#trial-build),
  [as-extracted database](#as-extracted-database), [curation](#curation),
  [pass](#pass), [curated database](#curated-database), [stands](#stands),
  [merged record](#merged-record), [folded copy](#folded-copy),
  [cluster](#cluster),
  [rejected](#rejected), [emptied channel](#emptied-channel), [value
  conflict](#value-conflict), [combined database](#combined-database),
  [published database](#published-database), [summary](#summary),
  [Vs30 estimate](#vs30-estimate), [report](#report),
  [data dictionary](#data-dictionary), [vocabulary](#vocabulary),
  [build_info](#build_info), [refused](#refused).
- **The sync:** [sync](#sync), [root](#root), [data
  folder](#data-folder), [the owner](#the-owner), [mirror](#mirror),
  [archive](#archive), [staging](#staging), [store](#store), [run](#run),
  [call](#call), [phase](#phase), [under way](#under-way),
  [listing](#listing), [known and listed](#known-and-listed),
  [held](#held), [plan](#plan), [safeguard](#safeguard), [take
  up](#take-up), [abandon](#abandon), [half applied](#half-applied), [held
  back](#held-back), [not fetched](#not-fetched), [passed by](#passed-by),
  [verify](#verify), [API](#api), [file store and
  blob](#file-store-and-blob), [API key](#api-key), [no longer
  listed](#no-longer-listed), [lock](#lock), [baseline](#baseline),
  [practice data folder](#practice-data-folder).
- **The bot:** [bot](#bot), [firing](#firing), [needs a
  person](#needs-a-person).


## The source and its records

### source

The place the records and their files come from. The package knows two
kinds: NZGD, which `gex sync` copies to your disk, and a plain folder of
files with a catalog.

Also written as: `[source]` and its `name` in `config.toml`; the column
`source` of the table `record`. The practice workspace names its source
`local`.

### NZGD

The New Zealand Geotechnical Database. It lists investigations, each with
its files. The sync asks NZGD's [API](#api) for the list, and fetches the
files from NZGD's file store.

Also written as: `nzgd` (the name of the source in `config.toml`).

### record

One investigation as the source lists it: one row of the catalog, with its
files in one folder. A record can hold several [tests](#test), or none. The
databases hold the records that gave data; the summary has a row for every
record of the catalog.

Also written as: the table `record`; the folder `files/<NZGD id>/` of a
workspace, or `mirror/<NZGD id>/` of the sync.

### investigation name

The name the source gives the investigation of a record, such as `CPT 1`
in the practice workspace. It is a name, not a number.

Also written as: `InvestigationId` (catalog, record index);
`investigation_name` (table `record`, summary).

### type

What sort of investigation a record is, as a code of the source. For
example, `DMT` is a flat dilatometer test.

Also written as: `Type` (catalog), `TypeDisplay` (the type in words);
`source_type` (table `record`, summary); `types` under `[source]` (the
types whose files the sync copies); `record_types` under
`[parameters.borehole]` (the types, in words, whose records the stage
`spt` reads).

### catalog

The list of every record of the source, with the fields of each record:
its place, type, dates and more. The sync writes it. For a plain folder of
files you name it yourself.

Also written as: `investigation_catalog` under `[source]`;
`state/investigation_catalog.csv.gz` in the sync's folder. Its columns
have the names of NZGD's API (`Id`, `Type`, `Latitude`, ...).

### source file

A file of a record as the source gives it: a workbook, a text file, an AGS
file or a PDF.

Also written as: `source_file` (database tables); `file_name` (result
files); `files_dir` under `[source]` (the folder of the files).

### AGS file

A file in the AGS format, in which investigators exchange their data. The
package reads the SPT tests, soil layers and water readings of a borehole
from it. It reads a CPT [trace](#trace) from an AGS file only when no
other file of the record gives one.

An AGS file holds **groups**, one for each kind of data: `ISPT` for the SPT
tests, `GEOL` for the soil layers. A **heading** is the name of a column of a
group, such as `ISPT_TOP`. Each row names its **hole**, the borehole or
sounding it is of, under `LOCA_ID` (AGS 4) or `HOLE_ID` (AGS 3); a file may
hold several holes. In the names of the code, a group is often a table and a
heading a column.

Also written as: `AGS` (`borehole.source_file_kind`); `AGS file` and `AGS
file digitised by the source` (`cpt.trace_origin`); `AGS_file_name` (files
of `results/spt/`).

### PDF log

The log of a borehole as a PDF file. The package reads the words of each
page and where each word stands on the page.

A **form** is one way in which a log writes a thing, such as a blow count
written `N = 12` or `N>50`. Each form that the package reads is one pattern
of the code (see the top of `geotech_extract/borehole/pdf_log.py`). A form
that no pattern reads is passed over, and often nothing says so.

Also written as: `PDF` (`borehole.source_file_kind`).

### sheet

One sheet of a workbook. In the CPT [stage](#stage), a text file and an AGS file
are each read as one sheet named `0`, and a hyphen in the name of a sheet
is stored as an underscore.

Also written as: `source_sheet` (database); `sheet_name` (result files).

### sheet of values

A [sheet](#sheet) that states [supplemental
values](#supplemental-value), such as a groundwater level, but gave no
trace: no sounding was read from it. Curation compares its values with
those of a sounding of its record
(`geotech_extract/curate/ties.py::weighed_with`), and the summary with
those of all the other sheets of the record.

Also written as: a sheet whose `cpt_id` is None, in
`geotech_extract/curate/picture.py::Sheet`. Its findings are in the table
`finding`, and no row of the table `cpt` of `as_extracted.db` has its
record, file and sheet.

## Ids

### record id

The package's own number for a record. Records are numbered from
10,000,001. A record keeps its number from one [build](#build) to the
next. It is not NZGD's number.

Also written as: `record_id` (every table of a record);
`merged_into_record_id` and `into_record_id` (the record that
[stands](#stands)).

### NZGD's id

The number NZGD gives a record. The folder of a record's files is named
by it.

Also written as: `Id` (NZGD's API, the catalog); `nzgd_id` (record index,
result files, `location_assignments.csv.gz`); `source_record_id` (database
and summary, written as text); the folder `files/<NZGD id>/` or
`mirror/<NZGD id>/`; the files `results/cpt_trace/<NZGD id>.parquet`.

### test id

The package's own number for a test. Each kind has its own range:
soundings from 20,000,001, boreholes from 30,000,001, velocity profiles
from 40,000,001 and dilatometer tests from 50,000,001. A table that holds
several kinds of test names the test by two columns: the kind and the
number.

Also written as: `cpt_id`, `borehole_id`, `velocity_profile_id`,
`dilatometer_id`; `test_kind` with `test_id` (tables `value_source` and
`rejected_test`); `merged_test_id` and `into_test_id` (table
`merged_test`).

### registry of ids

The file that holds every id that a build ever gave. Each build reads it
and adds to it, so that the same record or test gets the same id in every
build. Never hand it over as data, and never delete it: without it the
next build cannot give the same ids.

Also written as: `state/id_registry.db` (in a workspace, or in the sync's
folder when `[source]` sets `root`); `id_registry` under `[source]` (to
name another file); the table `id_registry` in `as_extracted.db` and
`curated.db` (a copy).

### retired id

An id whose record or test a build no longer finds, for example because
its file left the source. A retired id is never given to another record or
test. The same one takes it again if a later build finds it again: under
its old name, or renamed with the same readings.

Also written as: the table `retired_id`, with its `reason`.

### provisional id

An id that a build gives with a copy of the shared registry of ids, in a
workspace of your own, to a test that the shared registry has not
numbered. The next shared build may give the same test another id, so a
database that holds provisional ids is for checking a change, never to
hand over. See
[A workspace of your own on the shared data](tasks/a-workspace-of-your-own.md).

### first build

The build that begins a registry of ids. Every later build needs the
registry of the build before it. The real data of NZGD has a registry
already, under the sync's root.

If that registry is missing, it is lost. Do not begin a new one. Make it
again with `gex restore-registry`, in the workspace of the last build: the
command reads that build's `databases/as_extracted.db`. If you work in a
new workspace, first copy that file into its `databases/` folder. Where
that file is lost too, a copy of the build's `curated.db` under that name
serves: it holds the same copy of the registry. The
database of an older build lacks the ids given since, and a build would
give them a second time.

Only where no registry was ever made for these data, give `gex build-db`
the option `--first-build`: the practice workspace, a new set of data, or
the first build of part of NZGD with a new registry of its own, set under
`id_registry` before it (never a copy of the shared registry; read the
box at the top of [Run a sync and a build](tasks/run-a-sync-and-a-build.md)).
It begins a new registry. Never give it only because a build said that no
registry is there: the registry may be lost, or the configuration may
name the wrong place.

### mass retirement

A build that would retire more than one in twenty of the ids of a kind.
Such a build is refused, because so many tests gone at once can mean that
the results of the extraction are incomplete. Find the cause first: a
stage that stopped, a wrong folder of files, or a build of only part of
the source. Only when you have checked that the tests are really gone from
the source, give `gex build-db` the option `--allow-mass-retirement`. It
lets the build go on, and retires those ids.

A build of only part of the source (some types or records, or a test) must
name a registry of its own, with `id_registry` under `[source]`. Every
build in a workspace whose `[source]` sets `root` writes its ids into the
shared registry under the root. There, a build of part of the source is
refused, and `--allow-mass-retirement` would retire every other id of the
source.

## Tests and readings

### test

One investigation in the ground of a kind that the package stores: a
sounding, a borehole, a velocity profile or a dilatometer test. Each test
has its own id.

Also written as: `test_kind`, with the words `cpt`, `borehole`,
`velocity_profile` and `dilatometer`.

### physical test

One test as it was done in the ground, however many files or records hold
it. The curated database has one row for each physical test.

### sounding

One push of a cone into the ground, with its trace. A CPT record can hold
several soundings.

Also written as: the table `cpt`; `cpt_id`; `test_kind` `cpt`; the stage
`cpt` (`gex extract --only cpt`); `sounding_count` (summary).

### push

One time that the cone, or the dilatometer blade, is pushed down a hole,
from where it starts to where it stops. A hole can have several pushes,
one below the other. The
[supplemental values](#supplemental-value) of a sounding belong to one
push.

Also written as: `push` (table `dilatometer`, files of
`results/dilatometer/`).

### trace

The readings of a sounding by depth: the depth, the cone resistance, the
sleeve friction and the pore pressure. They are stored in metres and MPa,
in order of depth.

Also written as: the table `cpt_reading`; the files
`results/cpt_trace/<NZGD id>.parquet`; the table `cpt_trace_source` (the
header, unit and factor of each column of a trace). In the column
`outcome` of `results/cpt_sheets.csv`, a sheet that gave a trace has
`trace`, one that gave none has `no trace`, and an AGS file that was not
read because another file gave the trace has `not used`.

### cone resistance

The force on the tip of the cone, per area, in MPa.

Also written as: `qc_mpa` (table `cpt_reading`); `qc_column`, `qc_header`,
`qc_unit_stated`, `qc_factor` (`results/cpt_sheets.csv`); `qc` in a header.

### sleeve friction

The friction on the sleeve of the cone, in MPa.

Also written as: `fs_mpa` (table `cpt_reading`); `fs_column`, `fs_header`,
`fs_unit_stated`, `fs_factor` (`results/cpt_sheets.csv`); `fs` in a header.

### pore pressure

The water pressure measured just behind the cone (at the shoulder, u2),
in MPa. A trace without it is stored with the pore pressure empty.

Also written as: `u2_mpa` (table `cpt_reading`); `u_column`, `u_header`,
`u_unit_stated`, `u_factor` (`results/cpt_sheets.csv`); `pore pressure`
(`emptied_channel.channel`).

### channel

One quantity of a trace: the cone resistance, the sleeve friction or the
pore pressure.

Also written as: `channel` (table `emptied_channel`).

### reading

This word has two meanings. Read the words around it to know which one.

1. One measurement at one depth: a row of a trace, of a velocity profile
   or of a dilatometer test. Also written as: the tables `cpt_reading`,
   `velocity_reading`, `dilatometer_reading`, and `reading_number`.
2. What one file or sheet gives of a test, before curation. One sounding
   in two sheets is two readings. The registry of ids gives each reading
   an id. Also written as: a row of `as_extracted.db`; `kind` in the table
   `id_registry` ("a reading of a sounding").

### column name combination

The names of the columns of a CPT table that are known to stand together
in one header, such as `depth`, `qc`, `fs`, `u2`. A table is read only if
its header names a listed combination. Where a sheet gives no trace for
this reason, its row of `results/cpt_sheets.csv` gives the names it found.

Also written as: `column_name_combinations` under `[parameters.cpt]`;
`combination` and `combination_listed` (`results/cpt_sheets.csv`).

### layout

This word has three meanings. Read the words around it to know which one.

1. The names of the header of a CPT table, as a [column name
   combination](#column-name-combination) lists them.
2. Where a [supplemental value](#supplemental-value) stands from its
   [label](#label), such as under it, or as a yes beside a reason.
3. A logger's rows of pairs, each value beside its name, such as
   `D, 0.01, QC, 5.8`, which the package reads as a table.

### unit conversion

A change of the unit of a column of a trace into metres or MPa. It is
stated when the header of the column gives the unit. It is judged when the
package works out the unit from the values.

Also written as: `stated_conversions` and `judged_conversions` (table
`cpt_trace_source`, `results/cpt_sheets.csv`);
`explicit_unit_conversions` and `inferred_unit_conversions` (the files of
`results/cpt_trace/`).

### placeholder

A number that a file writes to mean "no measurement", such as -9999. It is
stored as an empty value.

Also written as: `known_missing_value_placeholders` under
`[parameters.cpt]`.

### borehole

A hole drilled to log the soil, with its SPT tests, its soil layers and
its terms of density. A borehole record gives one borehole in the curated
database, whether the package read its AGS file, its PDF log or both.

Also written as: the table `borehole`; `borehole_id`; the stage `spt`
(`gex extract --only spt`) and its folder `results/spt/`;
`borehole_count` (summary).

### SPT test

A standard penetration test: the blows of a hammer needed to drive a
sampler into the soil at the bottom of a borehole.

Also written as: the table `spt_test`; the group `ISPT` of an AGS file.

### N value

The count of blows of an SPT test that the package stores as its result:
the blows of the main drive. Where a file gives the blows of each
increment, it is their sum over a complete main drive of 300 mm; else it
is the total the file gives. It is empty where the test was refused, where
the main drive stopped short, and where the file does not let the count be
known.

Also written as: `n_value` (table `spt_test`); `ISPT_MAIN`, else
`ISPT_NVAL` (AGS file); `nval_as_written` (as the file writes it); `N =`
in a PDF log.

### seating drive, main drive and increment

An SPT test drives the sampler 450 mm. The seating drive is the first
150 mm. The main drive is the next 300 mm, and its blows give the N value.
An increment is one step of 75 mm (sometimes 150 mm) of the drive. Some
files give the blows of each increment separately.

Also written as: `ISPT_SEAT`, `ISPT_MAIN`, `ISPT_INC1` to `ISPT_INC6`,
`ISPT_PEN1` to `ISPT_PEN6` (AGS file); `main_drive_blows`,
`main_drive_penetration_mm`, `main_as_written` (table `spt_test`).

### refusal

Where the ground stopped an SPT test before the end of its drive. It is not
the same as a refused command or a refused value (see
[refused](#refused)).

Also written as: `refusal` (table `spt_test`), with the words `in the
seating drive`, `in the main drive` and `reported`.

### soil layer

A depth range of a borehole log with its description of the soil.

Also written as: the tables `soil_layer` and `soil_layer_type` (the soil
types named in the layer, such as `sand` or `clay`); `soil_source_file`
(table `borehole`).

### density layer

A depth range of a borehole log with a term of density or stiffness, such
as `dense` or `loose`, as the log words it.

Also written as: the table `density_layer` and its `density_term`;
`density_related_keywords` under `[parameters.borehole]`.

### hammer efficiency

The energy ratio of the SPT hammer, in percent.

Also written as: `hammer_efficiency_percent` (tables `borehole` and
`spt_test`, summary); `hammer efficiency` (`finding.quantity`);
`ISPT_ERAT` (AGS file).

### velocity profile

Wave velocities against depth, measured in a seismic CPT, a crosshole
test or a downhole test. A profile of shear waves gives Vs, a profile of
pressure waves gives Vp.

Also written as: the tables `velocity_profile` and `velocity_reading`;
`velocity_profile_id`; `wave_type` (`S` or `P`); the stage `velocity`;
`vs_profile_count` and `vp_profile_count` (summary).

### dilatometer test

A test in which a flat steel blade is pushed into the ground. At each
depth, a thin membrane on one face of the blade is pressed out against the
soil. The test gives three readings of pressure at each depth (A, B and C), and the
corrected pressures (p0, p1 and p2).

Also written as: the tables `dilatometer` and `dilatometer_reading`;
`dilatometer_id`; the type `DMT`; the stage `dilatometer`;
`dilatometer_test_count` (summary).

### sounding match

How sure the package is that a velocity profile or a dilatometer test is
of the record's own investigation. `matched`: a name in the file agrees
with the investigation name (the name of the sheet, the name the file
gives the test, or the location of an AGS file). `only`: the names say
nothing, and the file gives no other profile or test. `unmatched`: the
names say nothing, and the file gives others too. The table `vocabulary`
gives the exact meaning for each table.

Also written as: `sounding_match` (tables `velocity_profile` and
`dilatometer`, and the files of `results/velocity/` and
`results/dilatometer/`).

## Supplemental values

### supplemental value

A value that a file states beside the readings of a test, and not as one
of them, whichever kind the test is: a sounding, a borehole or a
dilatometer test. The supplemental values are exactly the values that the
table [`value_source`](#value-source) covers: the groundwater level (with
the assumed groundwater level), the collapse depth, the predrill depth,
the cone area ratio, the termination reason and the hammer efficiency. A
sounding has the first six of these. A dilatometer test has the
groundwater level, the assumed groundwater level, the collapse depth and
the predrill depth. A borehole has its groundwater level and its hammer
efficiency.

Also called: a value beside a test. The README calls those of a sounding
the values beside the trace.

Also written as: the folder `results/supplemental_values/` (those of
soundings); the columns of these values in the tables `cpt`,
`dilatometer` and `borehole`. The labels the package knows are listed in
`geotech_extract/cpt/supplemental_labels.py`.

### groundwater level

The depth of the groundwater below the ground, as a file states it. It is
measured, derived or stated; never assumed or estimated (see
[kind of a value](#kind-of-a-value)). A borehole's groundwater level comes
from the water readings of its AGS file.

Also written as: see [one quantity, many names](#one-quantity-many-names).
The depth of the groundwater that a model gives is another thing: see
[model](#model).

### assumed groundwater level

The depth of the groundwater that the investigators assumed or estimated.
It is stored apart from the groundwater level, so a sounding can hold
both.

Also written as: see [one quantity, many names](#one-quantity-many-names).

### collapse depth

The depth at which the hole was found collapsed. It is not a groundwater
level.

### predrill depth

The depth to which the ground was drilled out before the sounding or the
dilatometer test.

### cone area ratio

The net area ratio of the cone, between 0 and 1.

### termination reason

Why the sounding ended. The package keeps the words of the file, and a
class: `target depth`, `tip resistance`, `refusal`, and others that the
table `vocabulary` lists.

### finding

One value that the package found in a file, with the place it found it:
the file, the sheet, the cell of its label, the label and the value as the
file writes them, its kind and a note. Every finding is kept, whether or
not it became the value stored. The row and the column count from 0, and
they give the cell of the label, not of the value. The value stands to the
right of the label, under it, or in the same cell. A finding of a borehole
or of an AGS file has no row and no column.

A finding's number, `finding_id`, is not kept from one build to the
next: to name a finding to someone, give its file, sheet and cell.

The sync uses the word in another sense. In the sync's code, a finding
is one line that names a safeguard the plan trips
(`geotech_extract/sync/plan.py::findings`). See
[safeguard](#safeguard).

Also written as: the table `finding`, with `finding_id`, `label_row` and
`label_column`; the files `supplemental_findings.csv` (columns `row` and
`column`) and `dilatometer_findings.csv`; `read.findings`.

### label

The words in a cell that say what the value near them is, such as
`Water level (m)`. A value is read only beside a label that the package
lists for its quantity.

Also written as: `label_as_written` (table `finding`); `label` (files of
findings).

### kind of a value

What a file says about how a value was obtained. A groundwater level is one
of these kinds:

- `measured`: the file says the level was measured (dipped) in the hole.
- `derived`: the file says the level was derived, for example from the
  pore pressures.
- `stated`: the file gives the level and does not say how it was
  obtained.
- `estimated`: the file says the investigators estimated the level.
- `assumed`: the file says the investigators assumed the level.

The first three can become the groundwater level, in that order. The last
two can only become the assumed groundwater level. Where a file gives no
value, the finding has one of these kinds instead: `not given`, `not
encountered` (no groundwater was met) or `refused` (a value was read and
not accepted; the note says why). For a termination reason, the kind is
its class.

Also written as: `measured_gwl_kind` and `assumed_gwl_kind` (tables `cpt`
and `dilatometer`); `kind` (table `finding`, files of findings);
`gwl_method` and `assumed_gwl_method` (`cpt_supplemental_values.csv`);
`groundwater_level_kind` (`supplemental_values.csv`).

### value source

The table that says which finding gave each
[supplemental value](#supplemental-value) of a test: a groundwater level, a
collapse depth, a predrill depth, a cone area ratio, a termination reason or
a hammer efficiency. A row names the test by
`test_kind` and `test_id`, the quantity, and the `finding_id`. The
groundwater level and the assumed groundwater level both have the quantity
`groundwater level`: the kind of the finding tells them apart.

The readings of a trace, the N values of SPT tests and the velocities of a
profile have no row here. The file and sheet of a trace are in
`cpt.source_file` and `cpt.source_sheet`, with its columns in the table
`cpt_trace_source`; the file of the SPT tests of a borehole is in
`borehole.spt_source_file`; the file and column of a velocity profile are
in `velocity_profile.source_file` and `velocity_profile.source_column`.

Also written as: the table `value_source`.

## A workspace and its steps

### workspace

A folder that holds one project: its configuration, its results, its
databases and its reports. You give a workspace to every `gex` command.
`gex init` makes one. The [practice workspace](#practice-workspace) is a
workspace of made-up records. The examples of the README name a workspace
`my-workspace`.

### practice workspace

A small workspace of nine made-up records, with files of every kind that
the package reads, to try each step and each recipe without the real data.
The command `uv run python -m tests.synthetic_workspace <folder>`, given
in the folder of the repository, makes it in a new or empty folder.
[Getting started](getting-started.md) makes it and builds it.

Also written as: `tests/synthetic_workspace.py::make_practice`, which the
command runs. Most tests use its records 1 to 8.

### configuration

The file `config.toml` in a workspace. It names the source, where its
files are, the files of the site context, and any setting that differs
from the defaults. It never holds a secret.

Also written as: the sections `[source]`, `[source.sync]`, `[context]`,
`[context.models]` and `[parameters]`.

### parameters

The settings of the methods of extraction, curation and Vs30. Their
defaults are in `geotech_extract/resources/defaults.toml`. A workspace
changes one under `[parameters]` in its `config.toml`.

Also written as: `build_info.settings`, `curation_run.settings` and
`vs30_run.settings` (the settings a database was made with); `parameters`
in the statement of each stage of `gex extract`.

### step

One command of a [build](#build): `gex index`, `gex extract`,
`gex build-db` or `gex curate`. The optional `gex combine`, `gex summary`
and `gex vs30` are steps after a build. Each step reads what the step
before it wrote.

The recipes, the guides that each do one task, number their own steps:
there, a step is a numbered step of the page, and `gex index` and the
others are called commands.

### record index

The table of every record of the catalog, with the place names and model
values of each. `gex index` makes it, and `gex extract`, `gex build-db`
and `gex summary` read it.

Also written as: `results/record_index.csv.gz`; `build_info.catalog` (the
name and SHA-256 of the record index that `gex build-db` read).

### location assignments

The region, district, city and suburb that `gex index` gave each record.
A record keeps them from one build to the next. Copy the file from the
workspace of the last build into a new workspace.

Also written as: `location_assignments.csv.gz` in the workspace;
"sidecar" (in the code of `gex index`); `--new-location-assignments` of
`gex index` (to start the file anew).

### place names

The region, district, city and suburb of a record. In the record index
and in `location_assignments.csv.gz`, a record outside the boundary files,
or with no place, has the names `unclassified`. In `site_context.db` such a
record has no row, and in the summary its place columns are empty. The
summary also leaves the place columns empty for a record with no data.

Also written as: the table `record_place_name` (`site_context.db`);
`read.place_names`; the columns `region`, `district`, `city`, `suburb`
(record index, summary).

### model

A published map of a quantity: the depth of the groundwater, or Vs30.
`gex index` reads the value of each model at the place of each record. A
model value is not a measurement of the record.

Also written as:

| Model | `[context.models]` key | Column of the record index | Model in `site_context.db` and summary |
| --- | --- | --- | --- |
| Groundwater depth, Westerhoff 2018 | `westerhoff_2018_gwl` | `model_gwl_westerhoff_2018_m` | `westerhoff_2018_gwl` |
| Groundwater depth, NLM 2025 | `nlm_2025_gwd` | `model_gwl_nlm_2025_m` | `nlm_2025_gwl` |
| Its standard deviation | `nlm_2025_gw_std` | `model_gwl_nlm_2025_stddev_m` | `nlm_2025_gwl_stddev` |
| Vs30, Foster 2019 | `foster_2019_vs30` | `model_vs30_foster_2019_m_per_s` | `foster_2019_vs30` |
| Its standard deviation of ln Vs30 | `foster_2019_vs30` (the same file) | `model_vs30_stddev_foster_2019_ln` | `foster_2019_vs30_stddev` |

The tables are `model`, `record_model_value` and the view
`record_model_values`; `read.model_values`.

### site context

The place names and model values of each record of a build.

Also written as: `databases/site_context.db`; `[context]` in
`config.toml`.

### stage

One of the four parts of `gex extract`, each for one kind of data: `cpt`
(traces and supplemental values), `spt` (boreholes), `velocity` (velocity
profiles) and `dilatometer`.

Also written as: `--only` of `gex extract`; "kind of extraction" (the
help of `gex extract`); `results/statements/<stage>.json`.

### results

The files that `gex index` and `gex extract` write under `results/` in the
workspace. `gex build-db` reads them. Do not hand them over as the data: hand
over the databases. [How the package works](how-it-works.md#4-the-results-gex-extract)
lists the files.

### statement

A file that `gex index`, and each stage of `gex extract`, writes when it
ends. It says what the results were made from, and the version and commit
of the package. For a stage of
`gex extract` that is the record index, the state of the source files and
the settings. A step that stops leaves no statement, and `gex build-db`
refuses results without one.

Also written as: `results/statements/index.json`, `cpt.json`, `spt.json`,
`velocity.json` and `dilatometer.json`.

### chosen records

Records that `gex extract` extracts alone, into a folder of their own,
to try a change on them in minutes. Each gives there the results that
the whole extraction gives it. The folder has no
[statement](#statement), no database and no configuration, so no build
takes it: `gex compare` compares it with the results of the workspace.
The README says how, in [Trying a change on a few
records](../README.md#trying-a-change-on-a-few-records).

Also written as: `--record` and `--to` of `gex extract`;
`results/chosen_records.json` in the folder.

### build

The steps from `gex index` to `gex curate`, in one workspace: `gex index`,
`gex extract`, `gex build-db` and `gex curate`. The databases of one build
share one build id.

Also written as: `build_info.build_id`. It is made of three parts: the
time of the build, to the second; the six digits of that time's
microseconds, then eight random hexadecimal digits; and the first seven
characters of the commit (for example
`2026-12-13T01:02:03Z-123456a1b2c3d4-2864cb9`). For a build by an installed
release, the last part is the whole of `v` and the version, the name of the
release's tag (for example `2026-12-22T03:15:00Z-123456a1b2c3d4-v1.10.12`).
The last part is `unknown` where neither the commit nor a release can be
found, as for a copy of the package that is not a checkout and is no release
(a development version, or an unpacked source with no git). Take a build id as the
name of one build, and compare the whole of it: two builds have the same
id only if they are stamped in the same microsecond, with the same
commit, and draw the same random number of 4,294,967,296. An id made
before 13 December 2026 has no middle part (for example
`2026-12-10T01:38:36Z-2864cb9`).

### trial build

A build of the real data made only to compare: its results and databases
are compared with those of a build before a change of the code. It is
never handed over. In a workspace whose `id_registry` names a copy of the
registry of ids, it leaves the shared registry as it is; without a copy,
the ids it gives are given for good. Rule 8 of
[AGENTS.md](../AGENTS.md) says when one may be run.

### as-extracted database

The database of every reading of every file, before curation. It is there
so that you can check a decision of curation. It is not the data to use.

Also written as: `databases/as_extracted.db`; the role `as extracted`
(`build_info.role`).

### curation

The step that makes the curated database from the as-extracted one. It
merges what is the same test, leaves out what is broken, and records each
decision in a table with its reason.

Also written as: `gex curate`; the table `curation_run`; the folder
`reports/curation/`.

### pass

One step of [curation](#curation). `gex curate` runs its passes in a
fixed order, and each pass decides on what the passes before it left, so
the order is part of the result. The passes are: the quality filter; the
predrill depth chosen again by the trace; the copies of a sounding in one
record; the merges of records, first of soundings, then of boreholes; the
readings of a borehole joined into one; the values that the sheets of a
record agree on; the velocity profiles; the dilatometer tests.

Also written as: the numbered list at the head of
`geotech_extract/curate/run.py`; "the quality filter" is the first pass.
The sync uses the word for another thing: a pass of `gex sync verify` is
one round of checks of the files (see [abandon](#abandon)).

### curated database

The database with one row for each physical test. This is the database to
use.

Also written as: `databases/curated.db`; the role `curated`
(`build_info.role`).

### stands

Of several records, tests or copies that hold one test, the one that is
kept "stands". The others point at it.

Also written as: `merged_into_record_id` (table `record`);
`into_record_id` (table `merged_record`); `into_test_id` (table
`merged_test`); "survivor", the record that stands, in the code of
curation (`geotech_extract/curate/survivor.py`).

### merged record

A record whose test another record also holds. It keeps its row in the
table `record`, and `merged_into_record_id` names the record that stands.

Also written as: the table `merged_record`, with its `rule`
(`identical readings` or `near-identical readings`); `merged` in the
column `availability` of the summary.

### folded copy

A second reading of one test in the same record, such as one sounding in
two sheets, or the AGS file and the PDF log of one borehole. It is folded
into the test that stands.

Also written as: the rows of the table `merged_test` whose `rule` is
`same sounding in one record`, `AGS and PDF of one borehole`,
`same profile in one record` or `same dilatometer test in one record` (a
row of the rule `same test in a merged record` is a test of a
[merged record](#merged-record), not a folded copy); `folded_copies` in the
`evidence` of a `merged_record`, where a folded copy shows that two
records hold one sounding; "folded" in the output of `gex curate`. `reports/curation/borehole_readings_apart.csv`
lists the boreholes whose two readings put their tests more than 0.5 m
apart.

### cluster

The sheets of one record that hold one sounding: the soundings whose
traces match, directly or through others, and the [sheets of
values](#sheet-of-values) weighed with one of them. The sheets of values
of one file that are weighed with no sounding are a cluster of their own.
Curation folds into the sounding that stands the copies that match it and
lie within its depths; a copy that reaches above or below it stays a
sounding. It chooses each value beside that sounding among its own sheet
and the sheets folded into it.

Also written as: `geotech_extract/curate/soundings.py::clusters`;
`geotech_extract/curate/values.py::of_the_cluster`.

### rejected

A test that curation left out because its data are broken, for example a
trace whose cone resistance has one value in every reading. A record
whose every test was left out is rejected too.

Also written as: the tables `rejected_test` and `rejected_record`;
`rejected` in the column `availability` of the summary; "quality filter"
(the pass of curation that rejects, in the output of `gex curate` and
under `[parameters.curation.quality_filter]`).

### emptied channel

A pore pressure that has one value in every reading of a trace, so it was
not measured. Curation stores it empty and keeps the sounding.

Also written as: the table `emptied_channel`; "pore pressures held empty"
(in the output of `gex curate`).

### value conflict

A value that two copies of a sounding, or two sheets of its record, give
differently.

Also written as: `reports/curation/value_conflicts.csv`.

### combined database

The curated database and the site context in one file. `gex combine`
makes it from the two. It is the curated database to use, with its site
context, for whoever wants one file.

Also written as: `databases/combined.db`; the role `combined`
(`build_info.role`); `databases/combined_with_vs30.db` (with the Vs30
estimates, from `gex combine --with-vs30`; its role is
`combined with vs30 estimates`).

### published database

The databases of a shared build that are handed over to the users of the
data: the [curated database](#curated-database) and the
[site context](#site-context), or the
[combined database](#combined-database) that holds both. The Vs30
estimates and the [as-extracted database](#as-extracted-database) are
not part of it. [What to hand
over](tasks/run-a-sync-and-a-build.md#what-to-hand-over-and-what-never-leaves-the-group)
lists each file.

Also written as: `curated.db` and `site_context.db`, or `combined.db`.

### summary

A table with one row for each record of the catalog, with or without
data. Its column `availability` says what became of the record: `has
data`, `merged`, `rejected` or `no data`.

Also written as: `reports/record_summary.csv`; `gex summary`.

### Vs30 estimate

An estimate of Vs30, the time-averaged shear wave velocity of the top
30 m, from a sounding or from the SPT tests of a borehole, by a published
correlation. The estimates are not part of the published database.

Also written as: `databases/vs30_estimates.db`, whose role is
`vs30 estimates`; `gex vs30`; the tables `vs30_estimate`, `vs30_input`,
`vs30_method` and `vs30_run`. The `outcome` of an estimate is `estimated`,
`not eligible` or `failed`; only `estimated` has a value.

### report

A file that the package writes for a person to read. Examples:
`results/cpt_sheets.csv` (each sheet of a CPT record and what it gave),
the files of `reports/curation/`, and the `report.txt` of a run of the
sync. Two other meanings: a PDF document among the files of a record, and,
in the borehole stage, what the AGS file or the PDF logs of a record give
of its borehole (the files `results/spt/records/ags/<NZGD id>.json` and
`results/spt/records/pdf/<NZGD id>.json`).

### data dictionary

A table in every database with the unit and a sentence for every column.

Also written as: the table `data_dictionary`.

### vocabulary

A table in every database with every word that a column of words can hold,
and its meaning.

Also written as: the table `vocabulary`.

### build_info

A table in every database that says which build the file is of, its role,
the commit of the package that made it, and the settings.

### refused

This word has three uses.

1. A command is refused when it cannot do what it was asked safely, or
   would give a wrong result. It prints one line that begins `Error:`
   and says why (only the build, when some stages must be extracted
   again, adds a line for each further cause and a last line with the
   command). Read that line before you add an option.
2. A value is refused when the package read it and did not accept it,
   such as a groundwater level deeper than 100 m. It is a finding of kind
   `refused`, and its note says why.
3. An SPT test is refused when the ground stopped it: see
   [refusal](#refusal). A termination reason of the class `refusal` means
   the file says the sounding was refused and not by what.

## The sync

### sync

The commands `gex sync run` and `gex sync verify`. They keep a copy of
NZGD's files on your disk, for the types of record in `types`, equal to
what NZGD lists. `gex sync status` says how the sync stands, and what the
next `gex sync run` will do.

### root

The folder under which the sync keeps a folder for each source. The
folder of NZGD is `<root>/nzgd/`: it holds the mirror, the archive,
staging and the state.

Also written as: `root` under `[source]` in `config.toml`.

### data folder

The folder of one source under the [root](#root): `<root>/nzgd/` for
NZGD. It holds the mirror, the archive, staging and `state/`, with the
sync's store, the catalog, the registry of ids, the lock and a folder for
each run. The shared data folder is the one that the group's sync keeps,
and that the shared builds read.

Also written as: `<root>/nzgd/`; the sync's folder.

### the owner

The account that owns the shared data folder. It runs the sync and the
shared builds, and only it writes in that folder. Another account may
read the folder, and builds in [a workspace of its
own](tasks/a-workspace-of-your-own.md). Of a file or a folder, its owner
is the account that `ls -l` shows in its third column.

### mirror

The copy of NZGD's files: a folder for each record, with the files NZGD
lists for it. `gex extract` reads the files from here. The files hold
personal data: never hand them over.

Also written as: `<root>/nzgd/mirror/<NZGD id>/<file>`.

### archive

The files that a run took out of the mirror: files that NZGD replaced,
flagged deleted or no longer lists. The sync never writes over a file and
never deletes one: it moves it here.

Also written as: `<root>/nzgd/archive/<run>/`, with a folder for each
record and the file `manifest.tsv`.

### staging

The folder where a run puts the files it fetches, before they join the
mirror. A file fetched there that the store noted, with its length and
its SHA-256, is a staged copy: only those go into the mirror. At the start
of each call (but a call with `--plan-only`), the sweep removes from
staging everything that is not a staged copy of the run.

Also written as: `<root>/nzgd/staging/`; staged copy and sweep (in the
code and in some messages, such as
`the sweep at the start of the next call removes it`).

### store

The sync's own database. It knows each record and file of the source,
each run, and what each run did.

Also written as: `<root>/nzgd/state/sync.sqlite`.

### run

The work that brings the mirror to what NZGD lists, from the listing to
the catalog. A run can need several `gex sync run` commands: a run that
stops is taken up by the next command. A run is
named by the time it began and a number, such as `20261201T102030Z-3`.

Also written as: the folder `<root>/nzgd/state/runs/<run>/`, with
`plan.tsv`, `report.txt` and `run.log`.

### call

One `gex sync run` or `gex sync verify` command, from its start to its
end. A run can take several calls: a run that stops is left unfinished,
and the next call takes it up. The code and some messages say "call"
where the guides say "command". In a message, "the next run" often means
the next call.

Also written as: "call" in the code of the sync, and in the words of
some events, such as `it stopped an earlier call too`.

### phase

How far a run has come. The phases are, in order: `list`, `compare`,
`plan`, `fetch`, `apply` and `catalog`. A run ends as `planned` (a run
with `--plan-only`), `done` or `stopped`.

### under way

What the report of a run says while the run works. A call writes it at
its start (but a call with `--plan-only`), and when the run begins its
fetch, its apply and its catalog; the report of a plan says it too. If no
`gex sync run` is running, the call was cut off without a chance to write
why (a crash, a kill), and `run.log` may tell more. The report then says
what the next `gex sync run` does with the run.

Also written as: `is under way at phase <phase>` (in `report.txt`).

### listing

The list of every record of NZGD with its files, which a run gets from
NZGD's API. A listing of all of NZGD takes about 90 minutes.

### known and listed

A record or a file is known when the sync's store has a row for it, from
earlier runs. It is listed when the listing of this run has it. A known
record that the listing lacks is asked for directly. One that still
answers is kept as it is, its files with it, and the plan stops at a
safeguard, since the listing may be wrong.

Also written as: `known records missing from the listing that answer when
asked for directly` (a safeguard); `record listed again` and
`listed again` (reasons in a plan).

### held

A file is held when the mirror holds its copy and the sync's store knows
it there: its status in the store is `held`. A file's other statuses are
`to fetch`, `archived` and `not held`. A held file that a plan would take
out of the mirror, but that is not in its folder, was lost with no copy,
and the plan stops at a safeguard.

Also written as: `held files lost without a copy` (a safeguard);
`held file missing` (the reason in a plan of a held file, still listed,
that is not in its folder; and the event of a held file not found when it
is checked).

### plan

The list of actions a run will carry out: files to fetch, to rename and to
take to the archive, and records to mark. You can read it before anything
moves.

From the fetch on, the plan is final: no call makes it again, the run
keeps the types it began with, and `--plan-only` is refused until the run
ends.

Also written as: `plan.tsv` and `report.txt` in the folder of the run;
`--plan-only` of `gex sync run` (stop after the plan); `its plan is final`
(in the words of a refusal).

### safeguard

A check on a plan before it is carried out. If a plan fails the check
(the report says that the plan "trips" the safeguard), the run stops
before anything is fetched or moved, so that a person can read `plan.tsv`
and `report.txt`. Two examples: more files would go to the archive than
`max_archived_files`; or a type in `types` has no record (often a typo).

When a run stops at a safeguard, first read `plan.tsv` and `report.txt`,
and find out why the plan is large. If the configuration is wrong, fix it.
Only when a person has found every action of the plan right, and within
24 hours of the start of the run, give `gex sync run` the option
`--allow-large-plan`. It takes the run up and makes the plan again from the
same listing. If that plan is the same as the one you read, action for
action, it carries it out: it fetches, archives and renames every file the
plan names. If not, it writes the new plan and stops again.

`gex sync status` shows a run stopped at a safeguard as
`waits_for_a_person`, and the first sentence of the stop after `Why:`.
Once `types` is changed, or 24 hours after the run began, it shows
`next_run_ends_it`: the next `gex sync run` ends the run and lists NZGD
again.

Also written as: `max_archived_files`, `max_records_gone` and
`max_fetched_files` under `[source.sync]`; `safeguards let through` (the
event of each safeguard that `--allow-large-plan` let through, which the
report names too).

### take up

A run that stops is left unfinished. The next `gex sync run` takes it up:
it goes on from where the run stopped. A run that has not reached its
fetch is taken up only within 24 hours of its start, and only under the
same `types`: otherwise the next `gex sync run` ends it and begins a new
run. `gex sync status` says which the next run will do (`take_it_up`, or
`end_it_and_begin_a_new_run` in the state `next_run_ends_it`), and until
when a run is taken up.

Also written as: `taken up` (events of the store and the run's log).

### abandon

To end, by hand, a run that has not yet begun to change the mirror
(before its `apply` phase), with no request to NZGD and no file moved. The
next run lists NZGD again from the start. This is right when the listing
may be wrong and you want a new one: for example, a run stopped at its
plan because known records missing from the listing still answer. It does
not help a stop that a new run meets again in the same way, such as a
plan that the apply would refuse, or folders that cannot take the run's
moves: a new run lists NZGD again and stops in the same way. Fix the
folder that the message names; then `gex sync run` goes on.
A run in its `apply` or `catalog` phase cannot be abandoned: the next
`gex sync run` finishes it.

A verify can be abandoned too, at any point, since a verify moves nothing.
What it marked stays marked, and the next `gex sync verify` begins a new
pass.

The note `abandoned` alone is another thing. The next `gex sync run`
writes it on a run that it ends because the run began 24 hours or more
before and had not reached its fetch (see [take up](#take-up)). Nobody
abandoned that run by hand.

Also written as: `--abandon` of `gex sync run` and of `gex sync verify`;
`abandoned by hand` (the note of the run). Not to be mixed up with
`abandoned` (the note of a run ended by the next run after 24 hours).

### half applied

A run that stopped in its `apply` or `catalog` phase. The mirror is only
partly changed and the catalog is old. `gex index` and `gex extract` are
refused until `gex sync run` finishes the run.

Also written as: `half_applied` (the state that `gex sync status` shows).

### held back

A record whose actions a run did not carry out, for example because a
file to archive was taken away by hand. The next run plans it again. It
does not make the command fail.

### not fetched

A file that a run could not get. The next run plans it again. It does not
make the command fail; the report names it.

### passed by

Skipped. When NZGD or its file store fails 10 times in a row while a run
fetches (its `fetch` phase) or a verify checks, the call stops, and the
record it was working on is noted. If, in a later call of the same run,
the tenth failure in a row comes again at that record, that call passes
the record by: it skips the record and goes on with the next. That call
does not fetch the files of the record that are still to fetch (or check
them, in a verify); files that an earlier call fetched stay. A later run
(or verify) asks for them again. So a record that always fails stops a run
only once. While a run lists or compares, no record is noted: every call
that meets 10 failures in a row stops.

The reports also say that an upload as it was is passed by: a held PDF
of the size that NZGD lists, whose blob has another length, because NZGD
wrote its PDFs anew in November 2024. The check of held files checks that
copy and keeps it, rather than marking it to fetch, unless
`gex sync verify` is given `--replace-uploads`.

Also written as: the words of an event that end
`it stopped an earlier call too: passed by`;
`geotech_extract/sync/stops.py::once`.

### verify

`gex sync verify` checks files that were never checked against NZGD's
file store, by their length, and by their MD5 where the file store gives
one. A file that differs is only marked: the next `gex sync run` takes its
copy to the archive and fetches it again. A verify moves no file.

### API

The way in which a program, such as the sync, asks NZGD over the web for
its list of records and for the links to their files. It needs a key.

### file store and blob

NZGD keeps the files themselves in a file store apart from its API. A
file there is a blob. The API gives a signed link to each blob, which
works for a few minutes.

### API key

The key that NZGD's API asks for. The sync reads it from the environment
variable `NZGD_API_KEY` only. Never write it in a file.

### no longer listed

A record that NZGD listed before and no longer lists. The first run that
does not find it only notes that it is missing. When the next run does not
find it either, it is no longer listed, and its files go to the archive.
A record that the listing lacks but that answers when asked for directly
is not missed: see [known and listed](#known-and-listed).

Also written as: `record first missed` (the reason of the first run's
plan; the report's `Records first missed`); `no longer listed`
(`record.source_status`);
`no_longer_in_nzgd` (`State` in the catalog).

### lock

A small file that one command holds while it works, so that two commands
do not change the same files at once. A command that finds a lock held is
refused, and its line names the holder.

Also written as: `<root>/nzgd/state/lock` (the source); `id_registry.lock`
beside the registry of ids; `.lock` in a workspace. Beside a lock that
several commands may hold at once, a folder such as
`state/id_registry.lock.holders/` holds a note for each holder.

### baseline

A run of the kind `baseline`: the adoption, once, of a folder of files
that was held before the sync. The command gex sync baseline of an
earlier version of the package made it; that command has been removed
(CHANGELOG.md, under Removed). A store may still hold a baseline. One
that has ended is read as any run. One that has not ended makes
`gex sync run` and `gex sync verify` refuse, and only the earlier
version can end it.

Also written as: `geotech_extract/sync/model.py::KIND_BASELINE`.

### practice data folder

A data folder of the sync, `<root>/nzgd/`, of made-up records, to
practise the recipes of the sync without NZGD. The command
python -m tests.sync.practice make, given in the folder of the
repository, makes a practice sync: a workspace and a practice data
folder, made by real runs of the sync on a made-up NZGD that is part of
the tests. The data folder holds the file practice-folder.txt, beside
`state/`. `gex sync run` and `gex sync verify` never read the API key for
it: where they would, they are refused, and
python -m tests.sync.practice run gives their runs against the made-up
NZGD. Its files are made-up bytes, which no step of a build can read. To
practise a build, use the
[practice workspace](#practice-workspace). Never delete the file
practice-folder.txt, and never copy it into another folder: it is the
only thing that keeps gex sync from asking NZGD for this folder, and a
copy makes another folder look like one for practice.

Also written as: practice sync (the folder that the command makes, with
its workspace and its data folder); `practice` in the output of
`gex sync status --json`; `geotech_extract/sync/common.py::PRACTICE_MARKER`
(the file); `tests/sync/practice.py` (the command).

## The bot

### bot

The program that a timer starts once a week, with no person at the screen.
It runs the [sync](#sync), and after a run that ended as done it builds a
new version of the databases when one is due, checks it, and puts it up on
the team's storage. It never mends anything: when it cannot go on safely it
stops, and it [needs a person](#needs-a-person).

Also written as: `gex bot` (the commands `gex bot run`, `gex bot status` and
`gex bot resume`); `bot.toml` (its settings); `geotech_extract/bot/` (its
code).

### firing

One start of the [bot](#bot), from its lock to its end. A firing gives
the sync the runs that the rules ask for, and, after a run that ended as
done, a build if one is due. Every firing ends with a line that says what it
did, and with an exit status: 0 for a firing that ended well or quietly, 1
where a person is needed, 143 where the bot was told to stop.

Also written as: `gex bot run` (the command); `last_firing` in `gex bot
status --json`; `firings_held` and `firings_waiting` (the firings counted
in a row).

### needs a person

The state of the [bot](#bot) when it cannot go on safely. It writes the
note `NEEDS_A_PERSON` in its folder, with the reason, the state of the sync
and the page to read; ends every firing with status 1; and gives no command
until a person has read the note, mended the cause and given `gex bot
resume`.

Also written as: `NEEDS_A_PERSON` (the note); `waits_for_a_person` in `gex
bot status --json`; `needs_a_person` in `gex sync status --json` is the
sync's own key: where it is true, the bot needs a person too.

## One quantity, many names

The same value has a different name in each place. The rows of this
table are the supplemental values. Each cell gives the name in one
place.

| Quantity | Database (`cpt`, summary) | `finding.quantity`, `value_source.quantity` | `supplemental_findings.csv`, column `quantity` | `cpt_supplemental_values.csv` | `supplemental_values.csv` | As a file may write it |
| --- | --- | --- | --- | --- | --- | --- |
| groundwater level | `measured_gwl_m`, `measured_gwl_kind` | `groundwater level` | `groundwater_level` | `ground_water_level`, `gwl_method` | `groundwater_level`, `groundwater_level_kind` | `Water level (m)`, `GWL`, `SWL` |
| assumed groundwater level | `assumed_gwl_m`, `assumed_gwl_kind` | `groundwater level` (kind `assumed` or `estimated`) | `groundwater_level` (kind `assumed` or `estimated`) | `assumed_ground_water_level`, `assumed_gwl_method` | `assumed_groundwater_level`, `assumed_groundwater_level_kind` | `Assumed GWL` |
| collapse depth | `collapse_depth_m` | `collapse depth` | `collapse_depth` | `collapse_depth` | `collapse_depth` | `hole collapsed at 1.8 m` |
| predrill depth | `predrill_depth_m` | `predrill depth` | `predrill_depth` | `predrill_depth` | `predrill_depth` | `predrill depth`, `Predrill: 1.2 m` |
| cone area ratio | `cone_area_ratio` | `cone area ratio` | `cone_area_ratio` | `tip_net_area_ratio` | `cone_area_ratio` | `cone area ratio` |
| termination reason | `termination_class`, `termination_as_written` | `termination reason` | `termination_reason` | `termination_reason`, `termination_reason_as_written` | `termination_reason`, `termination_reason_kind` | `Termination Reason` |

A dilatometer test has the same columns as a sounding for the groundwater
level, the assumed groundwater level, the collapse depth and the predrill
depth (table `dilatometer`). A borehole has its own groundwater level,
`borehole.measured_gwl_m`, which the summary calls
`borehole_measured_gwl_m`.

The ids of a record have their own names: see [NZGD's id](#nzgds-id) and
[record id](#record-id).

# geotech_extract

**New here? Start with [docs/README.md](docs/README.md).** It tells you
which page to read for your task. This README is the reference: it
describes every command, rule and table.

**Only want to read a built database?** Then you do not need the rest of
this page. The repository holds no data: the group gives you the
databases. Install a release of the package. It needs Python 3.12 or newer,
and git:

```bash
pip install "git+https://github.com/ucgmsim/geotech_extract@v1.0.3"
```

Then read only [Reading the databases](#reading-the-databases). The reader
gives each table as a pandas table, and it follows a merged record or a
folded copy to the row that holds the data.

- **Which release.** The newest release reads the newest databases: put
  its number in place of 1.0.3. If the reader says that a database was made
  with another schema version, install the release that built it. The
  database's table `build_info` names it, in `package_version`.
- **What the install brings.** It also brings the libraries that the
  extraction needs, which a reader does not use. To install nothing, read
  the databases with SQL.
- **Where it is tested.** The reader is tested on Linux. It uses none of
  the parts of the package that need Linux or macOS, but it is not tested
  on Windows.
- **This install is for reading.** It takes the newest version of each
  library, and for reading that changes nothing: the numbers are stored in
  the database. A build is another matter. To build databases, clone the
  repository as [Getting started](docs/getting-started.md) says: its lock
  file fixes the version of every library.

Tools for extracting Cone Penetration Test (CPT) traces, borehole and SPT
data, measured velocity profiles and flat dilatometer tests from heterogeneous
investigation source files (XLS, XLSX, CSV, TXT, AGS and PDF) into
standardised SQLite databases. The package is not tied to one data
provider: the [New Zealand Geotechnical Database](https://www.nzgd.org.nz/)
is one supported data source, and a plain folder of files is another.

## Contents

- [Status](#status)
- [Usage](#usage): the commands, the configuration, and how each kind of
  data is read, in the order of a run.
  - [A workspace and the commands of a build](#a-workspace-and-the-commands-of-a-build)
  - [The configuration: `config.toml`](#the-configuration-configtoml)
  - [The record index: `gex index`](#the-record-index-gex-index)
  - [CPT traces](#cpt-traces)
  - [The values beside a CPT trace](#the-values-beside-a-cpt-trace)
  - [Boreholes from AGS files](#boreholes-from-ags-files)
  - [Boreholes from PDF logs](#boreholes-from-pdf-logs)
  - [Velocity profiles](#velocity-profiles)
  - [Dilatometer tests](#dilatometer-tests)
  - [The statements of each step](#the-statements-of-each-step)
  - [Trying a change on a few records](#trying-a-change-on-a-few-records)
  - [Comparing two extractions: `gex compare`](#comparing-two-extractions-gex-compare)
- [Keeping a mirror of NZGD](#keeping-a-mirror-of-nzgd): the sync.
  - [How the sync stands: `gex sync status`](#how-the-sync-stands-gex-sync-status)
  - [Checking held files against NZGD's file store](#checking-held-files-against-nzgds-file-store)
  - [The bot: `gex bot`](#the-bot-gex-bot)
- [The databases](#the-databases): the files of a build, and which to use.
  - [Ids](#ids)
  - [What curation decides](#what-curation-decides)
  - [Reading the databases](#reading-the-databases)
  - [Vs30 estimates (optional)](#vs30-estimates-optional)
  - [The summary and the reports](#the-summary-and-the-reports)
  - [Earlier versions](#earlier-versions)
- [Development](#development)
- [Licence](#licence)

## Status

Version 1.0.3, of 19 December 2026, is the newest release. The bot, which runs
the sync and the builds with no one at the screen, posts a message in Slack
after each weekly start, and can now name people there when it needs a person.
Nothing that the package stores changed since version 1.0.0, the first
release. A release is a tag of this repository, named `v` and the version,
such as v1.0.3.
[CHANGELOG.md](CHANGELOG.md) says what each release changed, and what the
three numbers of a version mean. The package needs a POSIX
system (Linux or macOS): its locks are fcntl locks, and it moves files by
hard links. It is built and tested for one Linux machine and a local
filesystem: the commands that share a mirror or a registry of ids are to run
on that one machine, since a lock names its holder by the process's id there.

## Usage

Step by step: a first build on made-up records, in
[Getting started](docs/getting-started.md) (the same steps build your own
folder of files); an update of the NZGD data, in
[Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md).

### A workspace and the commands of a build

Everything a run reads and writes lives in a *workspace*: a directory of your
choosing, outside the package.

```bash
gex init my-workspace       # create the directory and a starter config.toml
gex index my-workspace      # build the record index from the source's catalog
gex extract my-workspace    # CPT traces and values, borehole data, velocity profiles, dilatometer tests
gex build-db my-workspace   # the as-extracted database and the site context; a first build: read below
gex curate my-workspace     # one row for each physical test: the database to use
gex vs30 my-workspace       # optional: Vs30 estimates, not part of the published database
gex combine my-workspace    # optional: the curated database and the site context in one file
gex summary my-workspace    # one row per record, as CSV
```

`--first-build` begins a new registry of ids, at the place that the
configuration names. Give it only where no registry was ever made for
these data: the practice workspace, a new set of data, or the first build
of part of NZGD with a new registry of its own, set under `id_registry`
before it (never a copy of the shared registry; see [Ids](#ids)). Every
later build needs that registry. Never give it only
because a build said that no registry is there: the registry may be
lost, or the configuration may name the wrong place (read [The registry of ids is
missing](docs/tasks/run-a-sync-and-a-build.md#the-registry-of-ids-is-missing)).
The databases are described under
[The databases](#the-databases); people who used the earlier, single
database will find what moved where in
[docs/migrating-from-the-old-shape.md](docs/migrating-from-the-old-shape.md).

`gex --version` prints the version of the package. `gex init` makes a new
workspace that its owner and its group can read, and no other account
(mode 750, or tighter under your umask), because its results hold personal
data; a workspace that exists keeps its mode. It writes a
starter `config.toml` only where the workspace has none; with
`--source <name>` it names that source in it (`local` if not given; letters,
digits, `_`, `.` and `-` only). `gex extract --workers <n>` sets how many
processes a stage runs at once; without it, each stage has its own number.

### The configuration: `config.toml`

`config.toml` names the data source and, under `[source]`, where its files are
(`files_dir`, with one sub-folder per record), its catalog of records
(`investigation_catalog`) and its registry of ids (`id_registry`; see
[Ids](#ids)). A relative path is taken from the workspace. What is not named
is found as follows:

| Setting | With `root` set | Without `root` |
| --- | --- | --- |
| `files_dir` | `<root>/<name>/mirror` | the workspace's own `files/` |
| `investigation_catalog` | `<root>/<name>/state/investigation_catalog.csv.gz` | none: it must be named |
| `id_registry` | `<root>/<name>/state/id_registry.db` | the workspace's own `state/id_registry.db` |

`root` is the folder under which `gex sync` keeps the source, `<name>` the
source's `name` (see [Keeping a mirror of NZGD](#keeping-a-mirror-of-nzgd)).
So a build workspace whose `[source]` sets `root` and names none of the three
reads the mirror and the catalog that the sync keeps, and numbers with the
one registry of ids of the source, which every build of the source shares
(see [Ids](#ids)). A build workspace needs only `name` and `root` under
`[source]`: `types` is read by `gex sync` alone. The
known keys of `[source]` are `name`, `root`, `types`, `files_dir`,
`investigation_catalog`, `id_registry` and a `sync` table of limits
(`max_archived_files`, `max_records_gone`, `max_fetched_files`); any other key
is refused, so that a typo cannot send a command to a wrong folder.
Secrets never go in this file.

Any algorithm parameter can be overridden under `[parameters]`; the defaults
are in `geotech_extract/resources/defaults.toml`. An override must replace a
parameter that exists, with a value of the same kind as the default (a whole
number stays a whole number, but a setting in metres takes a decimal whatever
the form of its default: `min_allowed_gwl`, `max_allowed_gwl`,
`spatial_radius_m`, and so does the score `name_similarity_min`), and within
the range that makes sense: a count a whole
number of 0 or more, a length, a radius, a pressure or a ratio not below 0
(a groundwater level may be: it is above the ground), a share from 0 to 1, a
pair of bounds the smaller first; anything else is reported before a step
starts, with the setting and what it must be.
A list of entries, which grows with what is seen in source files, is added
to: `column_name_combinations` and `known_missing_value_placeholders` under
`[parameters.cpt]`, `record_types` and `density_related_keywords` under
`[parameters.borehole]`. The entries a workspace gives follow the packaged
ones, each once, and no packaged entry can be taken out from a workspace.
Of two combinations of column names that one header holds, the one listed
first is taken: a packaged one before one a workspace adds, so that an added
combination cannot override what a packaged one picks. A column name stands
for one quantity: a name listed for two, packaged or added, is reported
before a step starts, with the two names as they are written and the
quantity of each.
Every other list is replaced whole by the one given: a pair of bounds
(`hammer_efficiency_bounds_percent`, `s_wave_bounds_m_per_s`,
`p_wave_bounds_m_per_s`, `vs_bounds_m_per_s`), the two unit weights of a soil
(`[parameters.vs30.soil_unit_weights_kn_per_m3]`), and the columns that the
quality filter of curation judges (`constant_columns`,
`emptied_if_constant`). The settings a database and a stage record
(`build_info.settings`, the statements of `gex extract`) are the lists in
force, the packaged entries with the workspace's.

### The record index: `gex index`

`gex index` also needs the boundary files and model rasters named under
`[context]` (`district_boundaries`, `suburb_boundaries`, and the four rasters
of `[context.models]`), and the optional geospatial dependencies, installed
with the `context` extra. Each file is read in the coordinate system it
states, and a record's place is taken into that system before it is placed
in a boundary or a raster is sampled at it (not where the two systems are
one); a file that states no system (a shapefile without its `.prj`) is
refused.

The index reads an investigation name that is one of pandas' words for a
missing value (`N/A`, `NA`, `None`, `NULL`, `null`, `nan` and others) as no
name. This is kept: in the catalog of December 2026, 8 of 220,899 records
have such a name (`N/A` or `NA`), and each is a placeholder for "no name".

The index build gives each record its region, district, city and suburb,
each name as the boundary file writes it, and
keeps them in `location_assignments.csv.gz` in the workspace root. A record
that has names in that file keeps them; only new records, and records that
the file holds with no name at all, are classified from the boundary files. A workspace therefore has to be told where its
assignments come from before its first `gex index`. Copy
`location_assignments.csv.gz` of the last build into the new workspace.
Only for data that has no build yet, or if the location assignments of the
last build are lost, run `gex index my-workspace --new-location-assignments`
instead, to classify every record afresh. Without one or the other the
command stops and says so.

A record's place is the latitude and longitude that the catalog lists. Where
the catalog gives 0 for both, as NZGD does for the records made since
November 2024, the record is placed by its `Northings` and `Eastings`, read
as New Zealand Transverse Mercator 2000, and the index holds the latitude
and longitude worked out from them. `gex index` says how many records it
placed this way and names any record that has no place either way.

### CPT traces

Step by step: a sheet that gave no trace, in
[Add a column name or a layout](docs/tasks/add-a-column-name-or-layout.md);
where a value came from, in [Trace a value](docs/tasks/trace-a-value.md).

A CPT trace is read from every sheet of a CPT record's workbooks and text
files (a logger's own `.cpt` file among them) that holds the table of a
sounding. An AGS file is read only where none of those gives a trace. NZGD
made most of the AGS files of its CPT records itself, by digitising the
other files of the record, and says so in them; such a copy can hold rounded
depths, a pore pressure of zero where the file it was made of has one, or a
value of that file's preamble among the readings. A trace that is from an
AGS file says so in `source_note` of `results/cpt_sheets.csv`: whether NZGD
made the file, and whether the record holds no other file of readings, in
which case the readings may have been read off the plot of a report. In the
database `cpt.trace_origin` says which kind of file a trace is from. A table is known by its
header: a column is taken as the depth, the cone resistance, the sleeve
friction or the pore pressure only if its header, with the unit taken off,
is exactly one of the names listed for it (`qc`, `cone resistance`, `local
friction`, ...). A name is never looked for inside other words, and no
column is chosen by its values, so a friction ratio is not taken for a
sleeve friction nor an inclination for a pore pressure. The names are listed
as the combinations that have been seen together in a header
(`column_name_combinations`); a table whose names are known but not in a
listed combination is not taken, and the report gives its names so that a
combination that is right can be added to the list
(`take_unlisted_column_name_combinations = true` takes such tables and marks
them in the report). A table must name its
depth, cone resistance and sleeve friction; one without a pore pressure is
stored with the pore pressure empty. The pore pressure stored is the one
measured at the cone's shoulder (u2). Of rows of names that stand together,
the one with the longest table under it is read (of tables as long, the row
that names the most, then the upper); where another row of the group gives
a table as long and puts a quantity of that one over another column, the
sheet gives no trace, whichever row would have been read: which column holds
the quantity is not known.

`results/cpt_sheets.csv` has a row for every sheet read: the trace's rows
and depth range, the header rows, the column and the header taken for each
quantity, the unit stated and the factor applied, and notes; or why the sheet
gave no trace, with the cells of the row that came nearest to a header. A
sheet that should have given a trace and did not is found there, and a name
that is missing from the list can be added to the parameters. An AGS file
that was not read, because another file of the record gave a trace, has a
row that says so (`not used`). A sheet is named in the report and the
database with each hyphen of its name as an underscore; worksheets of a
workbook whose names are one when so written (`CPT-01` and `CPT_01`) give no
trace, and the report has one row for that name that says why. The report
is written when the stage ends, and the stage removes the one of an earlier
run when it starts, with the traces and what a run killed while the report
was open left of it (`cpt_sheets.csv.<16 hex>.part`): a stage that stops
part way leaves none, and `gex build-db` is refused for want of it. Every
stage does the same for the files it writes when it ends, those of
`results/velocity/` and `results/dilatometer/` and the four reports of
`results/spt/`: what a run killed while it wrote one left beside it
(`<name>.<16 hex>.part`) goes when the stage starts again. A folder of such
a name is no leftover, and is passed over. Each trace, a file of
`results/cpt_trace/` named after its record, takes that name only when it
is whole.

CPT traces are stored in metres and MPa, in order of depth. A unit that the
header states (m, cm, mm, ft; MPa, kPa, bar, kg/cm2 and others) is applied.
Then, stated or not, the values are checked against what holds for any
soil: the unit of the depths is judged from the step between them (a cone
records every centimetre or two); a cone resistance that is mostly above
100 is in kPa; a sleeve friction whose usual ratio to the cone resistance is
above a quarter, or that is beyond what a sleeve can measure, is in kPa; a
pore pressure that is above the water column
and the cone resistance in more than a quarter of its readings is in kPa,
and so is one whose header states no unit beside a sleeve friction in kPa,
by its header or by its values (not in an AGS file, whose row of units
alone gives its units). A logger's rows of pairs (`D, 0.01, QC, 1.5, ...`
or `D=0.01,QC=1.5,...`) are read in the units that logger writes, kPa for
the sleeve friction and the pore pressure. A header of the file's own above
them, wherever it stands, that names another quantity over a pair's values
than the pair's name makes the sheet give no trace (two rows of names that
give a quantity different columns); one that names the pairs' quantities
and gives the sleeve friction another unit lets the friction ratio of the
values decide between the header's units and the logger's, on at least 10
rows whose cone resistance is above 0.2 MPa, and the sheet gives no trace
where it bears out neither or both, or where fewer rows give a ratio. A
single wild value decides nothing. Each trace says what was converted
(`explicit_unit_conversions`, `inferred_unit_conversions`), and the report
says where a header's unit was overruled or a pore pressure's unit is in
doubt. A value that a file uses to mean "no measurement"
(`known_missing_value_placeholders`, such as -9999) is stored as an empty
value where it is written as it is, whatever unit the column's header
states, and where a pressure equals one once that unit is applied (-9999 MPa
written as -9999000 in a column of kPa). Five values of the packaged list,
-9.999, -8.888, -7.7777, -7.777 and -7.752, are placeholders only as numbers
of MPa: written in a column whose header states another unit (kPa, bar,
psi, ...) they are readings, so -7.752 kPa is a pore pressure, also where a
user lists one of them again. Any other value added to the list is a
placeholder as written in every column. Each is matched also in its
single-precision form, as a workbook that keeps its numbers in 32 bits
writes it (-9.999 as -9.99899959564209). On a row whose cone resistance is
a placeholder, a sleeve friction or a pore pressure of the size of a
placeholder or of its thousandth, either sign, is one too (a logger's
-9999 beside 9.999 MPa). A row is stored if it has a cone resistance or a
sleeve friction; a row that repeats another, rows of zeros under a table and
rows at negative depths among positive ones are left out. Where a table
holds a few soundings at the same depths, one under the other, the longest
is the trace; a table of many soundings in no order, and one whose depths
have been rounded until many rows share each, give no trace.

### The values beside a CPT trace

Step by step: a label that was not read, in
[Add a column name or a layout](docs/tasks/add-a-column-name-or-layout.md);
where a value came from, in [Trace a value](docs/tasks/trace-a-value.md).

Beside its trace, a CPT file states the groundwater level, the depth that
was predrilled, the area ratio of the cone and why the sounding ended. These
values are read from every sheet of the workbooks and text files of a CPT
record (not from its AGS files), by label and layout. A value is taken only
where it stands with a label that is listed for its quantity (`water
level`, `SWL`, `predrill depth`, `cone area ratio`, `termination reason`,
...) and is the whole of its cell, apart from its case and a closing colon,
and in the place that goes with a label: the next filled cell to its right,
the cell under it, or after it in its own cell (`Predrill: 1.2 m`). Free
text is read under a label of remarks (`comments`, `remarks`, `notes`,
...), in the place of a level's value (`SWL | collapsed at 1.7 m`), and in
a cell under no label that is, as a whole, one sentence that gives an
estimated or assumed level (`Groundwater level estimated to be at 1.8 m`).
In a remark a number is a groundwater level only where it follows a word
for the water directly, or with a joining word between (`SWL 1.3 m`, `GWL
dipped at 2.1 m`, `water level @ 0.9 m`), in the same sentence, and the
sentence does not say that no level was got ("not measured", "unable to
dip"); a collapse depth, a predrill depth and the reason the sounding ended
are read from listed wordings in the same way (`hole collapsed at 1.8 m`,
`predrilled to 0.5 m`, `effective refusal, tip`). The labels and the
wordings are the tables of `geotech_extract/cpt/supplemental_labels.py`. A
cell that holds a word of these values and is not understood (a label that
is not listed, a value that makes no sense under its label) is not guessed
at: it is reported, so that what the tables lack can be added to them. A
sheet named for another test (a DPSH, a Scala penetrometer) is not read,
and in a sheet named for an analysis or its parameters the groundwater
level is not read: it is what the analysis was given.

Every value found says what kind of figure it is. A groundwater level is
one of:

- `measured`: the sheet says the level was dipped or measured in the hole
  (a label such as `dipped GWL`, a cell of origin that says `measured`, the
  words of a remark);
- `derived`: the level stands under a label that says it was derived
  (`derived GWL`), as from the pore pressures;
- `stated`: the level stands under a plain label (`water level`, `GWL`),
  with no word on where it is from;
- `estimated` or `assumed`: the investigator's own figure, under a label or
  an origin that says so (`assumed GWL`, an origin of `Estimated below`),
  and the level a logging program was given for the line of hydrostatic
  pressure it draws (`hydrostatic line`).

A cell of origin is read by the words in it, and belongs to the level that
stands in the same place from its own label: beside the levels of two
pushes stand two origins. An origin of `unknown` gives no level
(`not given`): the program that writes it puts the depth of the hole in
the level's field. An origin such as `n/a` leaves the level `stated`; a
level whose origin is not understood is refused.

Where a sheet gives no level, the finding says why: `not given` (the field
is empty, or says `not measured`, or holds what a logging program left in
it), `not encountered` (the hole was dry to the depth dipped, or had
collapsed) or `refused` (a value that cannot be what its label says). A
value is refused, and so not stored, where:

- it is deeper than 100 m (a level, a predrill or a collapse depth);
- the next cell of its row holds another number that differs (the values
  of two soundings or two pushes side by side), or the rows under its label
  hold the differing values of several soundings;
- it is a level under `Waterlevel:` of a logger's text file that is not
  less than 95% of the end of a trace of the same file (at the end, just
  above it, or deeper than the sounding): that field often holds the depth
  of the test (about one level in seven there lies at the end of its
  sounding or within 5% above it, against fewer than one in a hundred
  under the other common labels);
- it is a predrill depth of more than 5 m that is not less than 95% of the
  end of the deepest trace of the same file: a sounding starts at its
  predrill. A predrill of 5 m or less is read whatever the trace, since a
  sounding may refuse at the base of the hole that was predrilled; where
  it reaches 95% of that end its finding says so in its note;
- it is a negative number under a label whose sheets do not write depths
  as heights, or an area ratio outside 0.3 to 1.

A logging program's field holds 0, or 30, 60 or 100 m, until something is
entered: under such a label a 0 and a level or a predrill of exactly 30,
60 or 100 m are `not given`; any other number that was typed is read. A
level of 0 is kept only where the cell of origin says it was measured or
words say that the water stands at the surface; a 0 under a label that
says "dipped" or "measured", and a 0 in a remark, are `not given`. Under
the labels whose sheets write a depth as a height (`water level`, `assumed
GWL`, `predrill`), a negative number is a depth below the ground. In a
remark a dash before a number is not a sign. The depth at which a hole had
collapsed is not a groundwater level; it is kept as a value of its own.

A predrill depth is read in metres, or in centimetres where its label or
the header of the sheet's depths says so; `nil` or `none` is a predrill of
0. An area ratio is read if it lies between 0.3 and 1. The reason a
sounding ended is kept as it is written, and classed: `target depth`, `tip
resistance`, `total load or thrust`, `sleeve friction`, `inclination`,
`anchor or reaction`, `rods`, `refusal` (a refusal whose limit is not
named), `other`, and `target depth not reached` (a `No` beside `Target
Depth`, or words that say the target was not reached and not why). The
cause is taken from the sentence that says the sounding ended, where one
does. Where a log tells of several pushes, the entry of the last push is
the reason; a remark that tells of a pause, or of a sounding taken up
again down the same hole, gives none.

One value of each is chosen for a sheet from its findings, and for a record
from the findings of all its files, by the same rule. The groundwater level
is chosen only among measured, derived and stated levels, in that order; an
estimated or assumed level is never taken for it, and is chosen apart as
the assumed groundwater level (estimated before assumed), so that a record
can hold both. A reason under a label of its own is taken before one in a
remark, and either before `target depth not reached`; an area ratio that a
sheet states by name before the factor of a logging program; a predrill
depth that is not 0 before a 0, and no 0 at all where another number of
the record was refused (a 0 beside a refused `-6.0m` is not the whole
story). Among findings that rank alike, those of the files the trace was
read from are taken, then the value that most files agree on, then the
first.

`gex extract` (the stage `cpt`, in the pass that extracts the traces)
writes four files in `results/supplemental_values/`:

- `cpt_supplemental_values.csv`: for each file and sheet that gives a
  value, the values chosen among its findings. The database is built from
  this file.
- `supplemental_findings.csv`: every finding, with its file, sheet, row and
  column, its kind, the label it stands with, the cell as written, and a
  note where a rule was applied ("was converted from cm to m", "0 is what
  the field holds before anything is entered").
- `supplemental_values.csv`: one row for each CPT record with the value
  chosen for it of each quantity, its kind, the file it is from, the cell
  as written and how many distinct values its files hold. The choice is the
  reader's, for the record as a whole among all its files and sheets, made
  before curation: no predrill depth is judged by a sounding's trace, and
  no sheet of values goes to the sounding its name ties it to. So it can
  give a predrill depth that the database holds for no sounding of the
  record, and one value where the database gives each sounding of the
  record its own; nothing reads it afterwards, and the values to use are
  those of the database, by sounding.
- `supplemental_unread.csv`: the cells that hold a word of these values and
  were not read, with numbers written as `#`, counted by records and with
  examples. It counts over all the records of a run, so `gex compare`
  leaves it out beside a folder of chosen records: there, read the
  folder's own copy, which counts the chosen records only.

In the database a sounding (`cpt`) holds the values of its own file and
sheet: `measured_gwl_m` with its kind in `measured_gwl_kind` (`measured`,
`derived` or `stated`; never an assumed or estimated level); `assumed_gwl_m`
with its kind in `assumed_gwl_kind` (`estimated` or `assumed`);
`collapse_depth_m`; `predrill_depth_m`; `cone_area_ratio`; and the class of
the reason in `termination_class` with its words in
`termination_as_written`. Every finding is a row of `finding`, and
`value_source` says which finding each stored value is.

### Boreholes from AGS files

A borehole's groundwater depth (`borehole.measured_gwl_m`) comes from the water
readings in its AGS file: water strikes, the water depths noted with the
drilling progress, the water depths noted against SPTs and the water depths
read in an installed standpipe. A reading is not
used if it is zero, negative, not a number, deeper than the borehole or
outside the bounds `min_allowed_gwl` and `max_allowed_gwl`. Of the others,
the earliest dated reading is adopted, and the shallowest when none is dated;
a standpipe reading is adopted only when drilling left no usable reading.
`results/spt/ags_groundwater_readings.csv` lists every reading of each
borehole that was mined, with whether it was adopted or why it was not; its
`usable_readings` and `usable_spread_m` columns show which boreholes have
several readings and how far apart they are. One AGS file is mined for a
record, the one named for it; the result of the record says which, and
a warning counts the AGS files of the record that were left out (it names
no file, since a file's name can hold a person's name).
An SPT that an AGS file gives only as the blows of each increment
(`ISPT_INC1` to `ISPT_INC6`) is given the blows of its main drive
(`ISPT_MAIN`): the seating drive is the first 150 mm of penetration and the
main drive the next 300 mm. It is given an N value (`ISPT_NVAL`) only if the
main drive went its whole 300 mm; the blows of a main drive that was stopped
short are a count over less than that, and a test stopped in the seating
drive gets no number. `results/spt/ags_spt_increments.csv` lists each such
test with its increments and what it was given.
Blows given by 150 mm in the first, third and fifth of those columns, with
the others empty, are read too. Some files write the lengths of the
increments in the columns of the blows and the blows in those of the
lengths (`ISPT_PEN1` to `ISPT_PEN6`). A test is read so where 75 or 150 mm
stand in every increment where the blows should (the last may be shorter),
or lengths that make a whole test of 450 mm, and the other columns hold
figures that blows can be; and, in a borehole whose other tests are mostly
written so, where the file's totals (`ISPT_SEAT`, `ISPT_MAIN`) are the
blows of the columns of the lengths and none of its totals those of the
others, which make no more than a whole test, and the columns of the
lengths do not hold 75 or 150 in every increment (lengths, which totals
written as lengths add up to). In such files, two forms of
a test read as a main
drive stopped short are read as the file gives them: blows in four
increments under 75 mm in all six columns (a template; the third and fourth
are the main drive in two figures of 150 mm), and a first increment of 0
blows given 0 mm before five of 75 mm (the main drive is the last four,
300 mm). Where the file gives that test a main drive of 300 mm
(`ISPT_NPEN`), its seating blows as those of the first two increments
(`ISPT_SEAT`), two totals that agree, are the blows of that main drive and
are fewer than 50, and reports that count or nothing (`ISPT_REP`), the main
drive was complete, and its blows are the N value.
Some AGS files give totals that are not blows, as their own increments
show, and `ISPT_MAIN` is then taken from the increments instead:

- Totals that count increments. Where every `ISPT_MAIN` of a borehole is no
  more than 6 and every `ISPT_SEAT` no more than 2, and in at least half of
  the tests whose increments give the blows of the main drive (and in at
  least two) `ISPT_MAIN` is not those blows but the number of increments
  given (2 of seating and 4 of the main drive, whatever the blows), each
  `ISPT_MAIN` of the borehole is replaced by the blows of its increments.
- Totals that are lengths. Where the `ISPT_SEAT` of every test of a
  borehole is 150, the totals are the lengths of the drives in millimetres,
  and each `ISPT_MAIN` is replaced likewise.
- Half of the main drive. Where a test gives its blows by 150 mm and
  `ISPT_MAIN` is the blows of the first half of the main drive alone, it is
  replaced by the blows of both halves.

An `ISPT_MAIN` of 0 is not stored for a test that was refused. Many files
give 0 there, though no main drive was driven: the ground stopped the
sampler in the seating drive, which is the opposite of the 0 of a sampler
that sank. A refusal is told by the other cells of the test: the file gives
an `ISPT_NVAL` of 50 or more; or it gives none, and either its reported
result (`ISPT_REP`) is 50 or more (`N=50+`) or its increments show at least
ten blows and no main drive. Such a test is stored without an `ISPT_MAIN`
and, in the database, as refused: no `n_value`, and `refusal` where its
increments show it, else `reported` (an `ISPT_NVAL` of 50 or more beside the
0 is the count at which the test was stopped). What its file reports is kept
in `reported_as_written`. A 0 is kept where the increments show a main
drive that took no blows, where the file gives a lower `ISPT_NVAL`, and
where nothing in the row tells.

A replaced total is left empty where the increments cannot be read. An
`ISPT_NVAL` that the file gives is kept as it is; one it does not give is
filled as above. The report lists these tests too, with why each was read
from its increments (`reason`), the totals of the file (`ISPT_MAIN_in_file`,
`ISPT_NVAL_in_file`) and what the increments give. Totals that differ from
their increments in any other way are stored as the file gives them: there
are files whose increments are wrong and whose totals are right.

An SPT row of an AGS file is a test where it gives a total (`ISPT_MAIN` or
`ISPT_NVAL`), the blows of its increments or a reported result
(`ISPT_REP`); a row that gives none of these is not stored.
Some files write one test as two rows at one depth: a whole row (the
blows by increment, the totals, the result reported with its N value) and
a remnant (`ISPT_NPEN` 0, the same N value, the reported result cut
short), the depth often `6.00` in one and `6` in the other. The tests of
one hole at one depth (read as numbers) are one test where one of them
states every value that any of them states and no two of them state a
value differently; the values are those the database stores of a test,
its cells as written aside: the N value and the refusal (as below), the
blows and the length of the main drive its increments give, and its
energy ratio (`ISPT_ERAT`). That one is stored, of several such the first
in the file: the whole row beside its remnant, a refused test beside a
row that states nothing (a reported `N =`). No cell of another row goes
into it, and the reported texts are not compared. In every other case
each test at that depth is stored: tests that state a value differently,
as a test driven again after a failed drive would, and tests none of
which states all that the others state (a remnant's energy ratio beside a
whole row without one, a main drive stopped short with no N value beside
a remnant's N value). The column `repeated_spt_rows_left_out` of
`results/spt/ags_warnings/all_spt_ags_extraction_status.csv` counts the
rows each file had left out so.

In the database an SPT test (`spt_test`) has the count to use in `n_value`:
the blows of a complete main drive of 300 mm where the file gives its blows
by increment, else the total the file gives. Where the miner holds no
total for an AGS test (the file gives none, or one the miner does not
take, as above), it is the blows of the main drive of a reported result
that is wholly the blows of the test's increments, in a form the files
use: six figures parted by slashes and commas with two slashes after the
second (`2/3//4/5/6/7,`), five with two slashes after the first (a seating
drive in one figure: `1//2/3/4/5 N=14`), or six without two slashes that
state the N value of the last four (`2,3,4,5,6,7,N=22`); perhaps with the N
value they come to, which must be theirs, and a note of the rods' weight;
the last four are the main drive. A reported result written otherwise
gives no number, nor does one that shows a test the ground stopped at 50
blows, in its seating drive or before its last increment with nothing
driven after (`25/25//0/0/0/0`, `2/3//25/25/0/0`). `n_value` is empty where
the file says or shows that the test was refused, and `refusal` then says
where (`in the seating drive`, `in the main drive`, or `reported` where the
file's words say so, or its totals, a 0 for the main drive beside an N
value of 50 or more, or a PDF log's lines that show the main drive stopped
short or never begun, and not where). A main drive of six increments
under no lengths of the file's own (none, or one figure in all six),
read as complete, stopped short where the reported result gives a length
short of an increment (above 0 and below 75 mm: the last increment went
that far), short of a whole test (above 300 and below 450 mm), or a length
written also in the last cell of the blows (that cell is the length of the
increment before it, or of the test where the length is short of a whole
test). Where the length stands in that cell and is short of an increment
or of a whole test too, the last figures the reported result lists before
the length tell which: the cell is blows where they are the main drive's
cells to the last (the count given for the length may repeat it), a
length where they are its cells to the one before, and where they are
neither (a count after the cells, or too few figures) the main drive's
blows and length are not stored. A main drive read as complete
was refused (`reported`) where its blows are exactly 50 and the reported
result puts the count above 50 with a `>`
(`N > 50`). Where the blows of such a drive are fewer than 50 and the
reported result says 50 or more (`N > 50`, `N=50+`) or names a bouncing,
the file does not let the count be known: no `n_value` and no `refusal`.
A total of 50 or more that comes with
no word of refusal is kept as it is written. What the file wrote
is beside them (`main_as_written`, `nval_as_written`, `reported_as_written`),
with the blows and the penetration of the main drive where the increments
give them.

### Boreholes from PDF logs

Boreholes that have only PDF files get no groundwater depth. Every PDF file
of a record is mined: the form of a file's name tells nothing of what it
holds (NZGD names some files as the old site gave them,
`Borehole_<ID>_Rep01.pdf`, and others as they were uploaded, and the parts
of one log can stand under names of both forms). Each file gives at most
one log (see below), and of the reports of a record's files the one with
the most SPT readings, then the most soil layers, then the first by name
with the numbers in the names read as numbers, supplies the record's
report. A file whose depths lie above or below those already taken is a
further part of the same log and is added to the report, unless it starts
below the depth at which the index says the borehole ends (`FinalDepth`);
the report's `source_file` then names every file it is made of, separated
by `; `. A copy of the log, another version of it or another log over the
same depths is left out, and a warning counts the files of a record that
are left out although they hold readings or soil layers the report does
not (it names no file, since a file's name can hold a person's name).

A PDF log is a drawing: the depth of a test or of a layer is where it stands
on its page. Each page is read against its own depth scale: the numbers
that lie on one straight line down the page, column by column, with a
number that is off the line of its column left out. A scale of five labels
or more, or of three or more at even steps, stands by itself. Fewer labels
can be a chance, so they count only if the page before or after is drawn at
the same scale, or if the page has a `Depth` heading, no number of the
column is off the line and no row then falls below the end of the borehole.
A page without a scale gives nothing. An SPT result or a soil description
that stands further beyond the labels of its page than the labels are apart
(a heading, a key, a footer) is left out, and so is one that stands under
the line that tells the end of the borehole (`EOH @ 15.70 m`). A soil
description is placed where its text begins. A description that begins with
the depths of its layer (`0.65m - 0.90m Sandy GRAVEL`) is placed by them,
and the bottom of its layer is stored too.

An SPT result is a blow count: `N = 14`, `N>50`, `N>=50`, `N*=8`, `n = 6`,
and the same with `Nc`, `S` or `Sc`. The blows of six increments after
`N =` with no total (`N = 1,3/4,5,5,5`) give the blows of the main drive,
the last four, as the increments of an AGS file without their
penetrations do (19); six figures that cannot be one test's (a seating
drive of 50 blows or more, a main drive of more than 50) give no count. A
result that the log says was refused is stored with no `n_value`, with
`refusal` `reported`, and with
its count as the log writes it in `main_as_written` (`>50`, `50+`,
`50/75mm`). The line of the count says so with the words that tell a
refusal in an AGS file: a `>` or `≥` before a figure that is no
percentage (a `>` before no figure is none), a plus after a figure (not
between two, which adds increments up), blows for a length in millimetres
that is not the 300 mm of a main drive nor the 450 mm of a whole test
(`50/75mm`, `50 for 75 mm`), a word of refusal ("refusal", "ref", "N =
R") or of bouncing; but "refus...", "ref" and a word of bouncing are not
taken where "no", "not" or "non" stands directly before them, with spaces,
a hyphen or nothing between ("no refusal", "not bouncing", "non-refusal";
"no N = R" is still a refusal); and so does a count of 50 or more
followed by a slash and a figure below 300 without a unit (`N=50/75`). The
test's other lines are
read only where they hold its blows, its depth or words of a test and
stand directly above a count given last or directly under a count given
first, up to the line of another test (`N = Refusal`), and only for two of
those words. Blows for a length, on a line that is not the seating drive's
(`7 for 150mm//`): the blows the lines give by increment are read as an AGS
file's are, each figure an increment of 75 mm or of the length written
after it, on its line or the next (a length is never blows), a single
figure before `//` the whole seating drive of 150 mm,
two or six figures before `//` sharing those 150 mm (75 or 25 mm each) and
the main drive's figures taking the same step (another number before `//`
cannot be read), and three figures in all, without `//`, 150 mm each. The count is kept where they make a
whole main drive whose blows are the count, where the count and the blows
are 0, and where they cannot be read as one drive and the count is below
50. A drive they show stopped short, or stopped before its main drive, is
no complete N value, whatever its blows: the test is stored refused,
`reported`, even below 50 blows where no word says the ground stopped it,
since a PDF result can say no more (an AGS file's short drive below 50
blows has no N value and no refusal). A refusal named: if the count
reaches 50, or its own line gives a short length (`N=25/15`). And lines
that give the total of the main drive short of 300 mm (`50 blows for
160mm`, where the main drive of the test's increments has 50 blows) say
by themselves that the test was refused, whatever its count. A count of 50 or more with none of these is
kept as it is written. Its depth is the top of the test,
found in this order:

1. the depth the log prints with the result (`N = 13 (S) 1.40m`,
   `Depth: 1.00m`, `SPT at 3.0m`), if it is within a metre of where the
   test stands;
2. for a test without one, in a log that prints the depth of at least half
   its tests: where the text of the test begins, less the distance that
   the printed depths lie from their tests;
3. where the text of the test begins, moved by one distance for all the
   tests of the log so that they stand on whole half metres, if three or
   more of them and at least 80% then do (a template sets the text a fixed
   distance from the test, and three boreholes in four are tested at 1.5,
   3.0, 4.5 m and so on);
4. where the text of the test begins, as read off the page, to 0.05 m.

The text of a test begins with its blows where they stand above its count,
also where they are set up the page beside the drive.

Pages are put into logs by their labels: a page goes on with the log of the
page before it if its labels begin in the lower half of that page's or
deeper, and begins another log if they start again. The next page of the
file whose labels are those of the page before goes on with its log as
another sheet of the same depths, if the log came down to that page from a
page above it, the page's tests stand below that page's and its
descriptions begin no more than 0.3 m above that page's last, no test of
the page is one of that page's (its count within half a metre) and the two
do not name the same soils in the same order; otherwise it begins another
log (another borehole over the depths at which a log begins, a copy, or
the second sheet of another log after that log's first page). A file that holds
several logs gives one of them: the only log with the name of the record's
borehole (`InvestigationId`, also without the number of a job before it) on
one of its pages, or else the only log that fits the depth of the borehole
(`FinalDepth`), or else the largest of several logs that carry the name
where other logs do not, or else the largest if the others are copies of it
or of a part of it. Counts against depth without a soil description (a plot,
a table of results) do not stand against a log that has descriptions. If the
logs are different and neither the name nor the depth tells which is the
record's, the file gives nothing, since the largest log may be another
borehole's.

`results/spt/pdf_pages.csv` has a row for each page with a depth scale of
each PDF file that was mined: the labels of the scale, the log the page
belongs to, whether it was read (`taken`), how many results and
descriptions it gave, how many stand outside its scale or under the end of
the borehole (`left_out`), how many stand more than a metre below the
`FinalDepth` of the record (`below_the_end`; these are kept, since that
depth can be wrong), and in `note` which log was taken and how the depths
of the tests were found. A file that gives nothing, or that cannot be
read, has one row that says why.

A hammer efficiency is stored only where the text says the
figure is the hammer's (an "energy ratio", a "hammer efficiency") and it
lies within `hammer_efficiency_bounds_percent`.

### Velocity profiles

Measured velocity profiles (shear wave velocity against depth, and pressure
wave velocity where a file gives it) are read from the spreadsheets of every
record: the results of seismic CPTs are found in CPT records, and crosshole
and downhole tests are filed as boreholes. A velocity column is found by its
header in any sheet. A column with a value on nearly every row of a CPT trace is an
estimate from a correlation and is not taken as a measured profile; nor is
the cone's push speed. The profiles
are in the tables `velocity_profile` and `velocity_reading`, with depths
as the source gives them: the top and bottom of an interval, or one depth.
Depths that a sheet writes as negative numbers (metres below ground level)
are stored as positive depths, and the report's `depths_negated` column says
so.
`results/velocity/velocity_columns.csv` lists every velocity column that
holds a value, with the decision made about it. A sheet named for a different
sounding than the record's (`SCPT7006` in the workbook of `SCPT7007`) is not
taken. The whole of a label is compared: every number joined by `_` or `-`
and a one-letter suffix, so `SDMT18_103` is not `SDMT18_101A`, nor `SDMT-211`
the sounding `sDMT211A`. A sheet named with a number alone of three or more
digits (`1047`) is compared with the numbers of the investigation's labels
(`[sDMT1047]`). Each profile says how sure its ownership is: `matched` when its
sheet's name agrees with the record's investigation name, `only` when the
name says nothing and no other sheet of the file has a profile, and
`unmatched` when the name says nothing and other sheets have profiles too.
Each profile also carries, word for word, the comment its workbook gives
about its test (`velocity_profile.test_comment`). For a crosshole test it says what the paths
between the boreholes cross: many of these tests were ground improvement
trials, and a velocity measured across or between improvements is not a
velocity of natural ground.
The record of a seismic dilatometer (type `DMT`) whose spreadsheets give no
shear wave profile has the velocities of its AGS file read instead (the
heading `DMTT_SWV`, which must state `m/s`): one profile for each test of
the file that has at least two velocities, judged by the same bounds. Such
a row of the report has `source_kind` `AGS file` (a column of a sheet has
`file of the investigation`), the group `DMTT` as its sheet, the `location`
and the `test` of the file, and no column number; the location's name is
compared with the investigation's as a sheet's is. The AGS files of other
records are not opened by this stage. In the databases such a profile has
`velocity_profile.source_kind` `AGS file` (a profile of a sheet has `file
of the investigation`), the group as `source_sheet`, the heading as
`source_column`, and the location and test of the file in
`source_location` (`SDMT-211, test 2`).
Velocities given only in PDF reports are not read.

### Dilatometer tests

Flat dilatometer tests are read from the workbooks of the records the source
files as dilatometer tests (type `DMT`; `gex extract --only dilatometer`),
from its workbooks, and from its AGS file where no workbook gives a test.
The table of a test is found by its row of names, which must be one of the
rows the three layouts in use have, with their units: the two-block layout
of the instrument's older software, the newer template with `Test Name` and
`Push` on every row, and the output of the instrument's newer program. A
table whose names are not a listed row (a row that names the indices of the
test, or both corrected pressures p0 and p1) is refused and reported, not
read by the place of its columns. The files are in `results/dilatometer/`:

- `dilatometer_tests.csv` has a row for each test, and
  `dilatometer_readings.csv` its readings: the depth, the readings A, B and
  C and the corrected pressures p0, p1 and p2, as the file gives them. Where
  a reading was not taken the older software and the template write 0 for
  it and for its corrected pressure; these are left empty, as is a p1 of 0
  (a B reading the software did not correct), and the test's `notes` count
  them.
- `dilatometer_findings.csv` has the values that stand beside a test, each
  with the cell it was read from: the predrill depth, and the water level
  with what the file says of it (assumed, measured; beside a hole that
  collapsed the depth is that of the collapse, and a 0 there is no depth).
  Only these cells of a sheet of details are read, and the line of comments
  of the older layout, which says whether the ground was improved; the
  fields that name people are not.
- `dilatometer_as_reported.csv` has what the tables report beside each
  reading and rests on assumptions (unit weight, stresses, the indices Id,
  Kd, Ed and Ud, and the interpreted K0, OCR, modulus, strength and friction
  angle), each cell as written (`<0.8` stays text). No database is built
  from this file.
- `dilatometer_sheets.csv` lists every sheet that was looked at, and every
  record of the type that has no table, with the reason.

A test on a sheet named for another sounding is not taken, by the rule for
velocity profiles; where the sheet's name says nothing (`Sheet1`), the name
the sheet gives its test is compared. The membrane calibrations are stored
only where the readings bear them out (p1 = B − ΔB in every reading, within
1 kPa), in kPa, whatever unit the file states or none: some workbooks head
them kPa and hold bar. A test with a depth that is less than the one before
is refused; two readings at one depth are both kept, in the order of the
file, and the test's `notes` count them.

Some workbooks have the readings under the headings of the corrected
pressures and the other way round. The values show it: p1 is the B reading
less the stiffness of the membrane, so a p1 above its B reading cannot be.
Where it is so in every reading of a test (at least three), the values are
tried the other way round (A with p0, B with p1, C with p2). They are stored
under what they are if they then keep the equations of the membrane with
one pair of calibrations through the test (B − p1, and (p0 + 0.05 p1) / 1.05
− A, each within 1 kPa of its median; C and p2 with them if p2 − C is that
same ΔA, else left empty), and the test's `notes` say so; a test whose
values keep them neither way is refused. A p1 above B in some readings, or
in fewer than three, is counted in the `notes` and nothing is changed.

The AGS files of a record are read only if none of its workbooks gives a
test (the rule for CPT traces), and a test read from one has `source_kind`
`AGS file` and the layout `AGS`; beside a workbook's tests the AGS file is
listed as `not read`. The groups `DMTG` and `DMTT` are read by their
headings, in either set in use (`LOCA_ID`, `DMTG_TESN`, `DMTT_DPTH`, or
`PointID`, `ItemKey`, `Depth`); a group that lacks a heading of the readings
or the corrected pressures is refused. A test is told by its location
(`test_name`) and what the file calls it there (`push`), and its sheet is
`DMTT`. The units decide what is stored:

- The corrected pressures must be headed kPa and the depths m (the heading
  `Depth` states no unit and is in metres), or the test is refused.
- Readings headed kPa are stored (the unit of a heading of the readings
  whose column holds no value is not counted). Some files head the
  readings bar and hold kPa: readings headed bar are stored, as they are or
  converted, only where
  p1 = B − ΔB holds in every reading under exactly one of the two units.
  Otherwise A, B and C are left empty and the corrected pressures stand
  alone; the test's `notes` say which.
- Readings and corrected pressures under each other's headings are looked
  for before that, in the values as the file holds them, and stored under
  what they are where the values bear it out, as in a workbook; where the
  headings of the readings, under which the corrected pressures then
  stand, are not of kPa, the test is refused. A test whose p1 stands above
  B in every reading that holds both (one is enough) once the unit of its
  readings is judged (B, where that unit is not borne out, in the unit of
  its heading) is refused, its headings contradicted by its values: p1 is
  B less the corrections of the membrane.
- The water level (`DMTG_WAT`) is `stated` where the file gives no origin,
  and what `DMTG_WATA` says where it has that heading; the predrill depth is
  `DMTG_PDRL`. These findings have the group `DMTG` as their sheet and no
  row or column.
- What the file reports beside a reading (`DMTT_EGAM`, `DMTT_ISPP`,
  `DMTT_EEFS`, and the group `DMTP` of the source's export) goes to
  `dilatometer_as_reported.csv` where its heading states the unit of its
  column. The heading of the total vertical stress (`DMTP_ETVS`) is not
  taken: where it is filled it holds what the other values of its row make
  the effective stress.

A test of shear wave velocities alone (`1 VS` beside `2 DMT`) is no
dilatometer test; its velocities are the velocity stage's. The fields of an
AGS file that name the crew or hold remarks are not read.

`gex build-db` puts the tests into `as_extracted.db`: a row of
`dilatometer` for each test and a row of `dilatometer_reading` for each
reading. What the stage remarked of a test or did to its values (the
`notes` of `dilatometer_tests.csv`: placeholders left empty, a unit that
the readings showed to be another than headed, values stored under other
headings than the file's) is the test's `reader_marks`. The values found
beside a test fill its columns (`measured_gwl_m`
or `assumed_gwl_m` with how the file gives the level, `collapse_depth_m`,
`predrill_depth_m`) and are findings like those of a sounding
(`finding.test_kind` is `dilatometer`, and `value_source` names the finding
that gave each value; of several findings for one column a measured level
holds before a derived and a stated one, an estimated before an assumed
one, and among equals the first). What the tables report beside a reading is in no
database. `gex curate` keeps each test once under the record that stands
(see "What curation decides").

### The statements of each step

Each stage of `gex extract` states, when it ends, what its results were
made from, in `results/statements/<stage>.json` (`cpt.json`, `spt.json`,
`velocity.json`, `dilatometer.json`):
when it began and ended (UTC); the SHA-256 of the record index it read;
`source`, the state of the files where they are the mirror of a sync (the
sync's folder and its last run that moved a file of the mirror: a run that
ended with a file archived, renamed or fetched in, or an adoption by an
earlier version; a run that planned nothing or marked files only, one
planned only, one stopped before its apply, and a verify move none; empty
for a plain folder);
`parameters`, the settings it was run with (its sections of
`[parameters]`: `cpt`, `borehole` or `velocity`; none for `dilatometer`);
and the version and commit of the package. A stage removes its statement
when it begins, so a stage that stops leaves none. A stage whose record index is another file when it ends than when it
began fails, and states nothing. `gex index` states beside the index, in
`results/statements/index.json`, what the index was made from: the catalog's
name and SHA-256, with `source` as above where it is a sync's catalog; each
boundary file with the files of its name beside it (a shapefile's `.dbf`,
`.shx`, `.prj`, ...), and each model's raster, by name and SHA-256; the
SHA-256 of the index it wrote; the times, and the version and commit of the
package. It removes the statement once nothing more is refused, before the
index is made, so an index whose making stopped, or was refused for its
catalog, has none. The index (and `location_assignments.csv.gz`) is gzipped
with no time and no name in its header: the same content is the same file,
so an index made again of the same inputs is the one the stages read, and
owes no extraction.

`gex build-db` reads the statements and refuses, before anything is begun
or written, results that were not made together, and names the command
that is owed: an index without its statement (made by an earlier version,
or a `gex index` that did not end: `gex index`, then `gex extract`); a
raster of `[context.models]` that is not the file, by its SHA-256, that
`gex index` sampled (one raster gives both Foster models; a file moved is
the same file: `gex index`, then `gex extract`); a stage without its
statement (it stopped, or an earlier version ran it: the stages named,
`gex extract --only ...`); a stage that read another record index than the
one there (`gex extract`); where the index was made from a sync's
catalog, a stage that read the mirror of another sync, or of that sync
moved since (by its folder), whether or not a run of it ended between, or
after another run of it that moved a file of the mirror (`gex index`, then
`gex extract`); stages that read
the files of different syncs (a sync moved between two `--only` runs, a
plain folder beside a mirror) or different states of the source
(`gex extract`); and a stage run with other settings than the
configuration's now, which are named by their keys, never their values
(extract those stages again, or set the settings back). Where several
of these are owed at once (stages without their statement, of another
record index, run with other settings), the words name each, and one
command that cures them all. A statement that is not the JSON of a statement, or whose values
are not of their kinds (one edited by hand), is no statement; one the
filesystem refuses (a folder at its name, no leave to read it) ends the
command with the filesystem's error. So `build_info.settings`
are the settings the results were made with, `build_info.catalog` names the
index they were made from, and the site context's `model.raster_file` and
`raster_sha256` the rasters the index sampled. Results made by another
commit than the build's (a stage extracted again after a fix) are built:
`build_info.git_commit` then says so.

A file that a step reads and that is damaged (of 0 bytes, cut short, or not
of its format) is refused in one line that names the file by its folder and
its name, says what is wrong, and says what to do: in `gex index` the
catalog, the location assignments and the record index; in `gex extract`
and `gex summary` the record index; in `gex build-db` the results of the
stages. Not every damage is seen: a CSV file of a stage cut short between
two rows can still build, with no word.

`gex extract` refuses, at its start and before anything is cleared, what
the build would refuse of the index hours later, in the same words: an
index without its statement, or with one of another index; a raster of
`[context.models]` that is not the file, by its SHA-256, that the index
sampled (or is not there); and an index made from the catalog of another
sync than the one whose mirror it reads, of that sync moved, or before a
run of it that moved a file (`gex index`, then `gex extract`). No run of the sync can end while it runs (it holds the
sync's lock), so what it finds at its start holds to its end. It does not
look at the statements of the other stages: with `--only`, they may be
extracted next.

### Trying a change on a few records

On the real data `gex extract` takes about 2 hours. To see in minutes
what a change of the code or of the settings does to a few records,
extract them alone into a folder of their own, then compare them with the
workspace's results:

```bash
gex extract my-workspace --record 9 --to my-record-9
gex compare my-workspace my-record-9
```

`--record` names a chosen record by its NZGD id, and may be given more
than once; `--to` names the folder, and the two go together. `--only` and
`--workers` work as for the whole extraction. The folder gets `results/`,
laid out as a workspace's: `record_index.csv.gz` (the rows of the chosen
records in the workspace's index), the results of each kind of extraction,
and `chosen_records.json`, which names the records, the kinds, the
workspace (its whole path), the SHA-256 of its index, the version and
commit of the package, and when the extraction began and ended
(`ended_at` is `null` until it ended). It never gets a statement, a
database or a `config.toml`, so `gex build-db` cannot take it, and
nothing of the workspace is written. It does not take the place of the
whole extraction: before `gex build-db`, run `gex extract my-workspace`
(with `--only` for one stage), whose results a build takes. A
record's results there are those that the whole extraction gives it: no
stage lets a record's results depend on the other records it reads
(`tests/test_results_of_each_record.py` holds this).

Everything in `FOLDER/results` is removed first: give a new folder, or
one that this command made. It is refused, in one line and before
anything is removed or written, where `--to` is the workspace or lies in
its `results/`, in the folder of the source files or under `root`; where
it holds the workspace, the folder of the source files, the folder `root`
names, or the registry of ids that `id_registry` names; where it holds
anything that this command did not write: a name beside `results/`, a
`results/` without `chosen_records.json` or that is a link, or a name in
`results/` that it never writes there (the words name what was found:
move it out); where there is no record index; where a chosen record is
not in the index, or has no folder of source files; and where
`gex extract` would refuse the index, in the same words. It holds the
workspace's lock, and the sync's lock shared while it reads the mirror,
as `gex extract` does.

### Comparing two extractions: `gex compare`

```bash
gex compare my-workspace-before my-workspace
gex compare my-workspace-before my-workspace --no-values
gex compare my-workspace-before/databases/curated.db my-workspace/databases/curated.db
gex compare "$LAST/databases/as_extracted.db" "$NEW/databases/as_extracted.db" --ids-only --no-values
```

`gex compare` compares two folders of results, A and B, or two
databases, and says what differs. A folder is a folder of results or a
folder that holds `results/`, such as a workspace, or a copy of its
`results/` kept before a change. A database is a file, such as the
`curated.db` of a copy of `databases/` kept before a change (see
[Two databases](#two-databases), below). Step 8 of
[Add a column name or a layout](docs/tasks/add-a-column-name-or-layout.md)
shows what it prints for both. It writes nothing, and holds no lock: run
it when no `gex extract` writes in either folder, and no command writes
either database. It needs no right to write in the folders of A and B: you
can compare your build with the last shared build, which another account
owns.

The files are paired by their names under `results/`. Two files are equal
when their bytes are equal. A `.gz` file, such as the record index, is
compared decompressed, because a gzip file records when it was written. A
statement is compared as JSON, without the keys `started_at`, `ended_at`,
`git_commit` and `package_version` at its top, which differ in every run:
a stage extracted again with the same code and settings gives an equal
statement. Nothing else is left out. A link to a file is followed: the file
it leads to is compared.

What it prints, line by line:

- `A (before):` and `B (after):`, the two folders of results.
- A line for each kind of result, with the files in both (equal, or
  different) and those on one side only. The kinds are `cpt`
  (`cpt_trace/`, `failed_cpt_trace/`, `supplemental_values/` and
  `cpt_sheets.csv`), `spt`, `velocity`, `dilatometer`, `statements`, and
  `index` (the record index); `other` holds any other name.
- Under it, the records whose results differ, the records with results on
  one side only, and the files on one side only. A file whose name before
  its first dot is a number is that record's (`cpt_trace/9.parquet`). A CSV
  file with a column `nzgd_id` is compared record by record: the rows of
  each record, in their order.
- Then a line for each file that differs. A Parquet or CSV file: its rows
  on each side (`6 rows in A, 6 in B`), the columns on one side only, and
  the first three cells that differ, such as `row 5, qc: 13.95 -> 14.95`,
  or `record 9, row 0, outcome: 'no trace' -> 'trace'` in a CSV file of
  records. A row is counted from 0, as pandas counts it, in the order of
  the file; in a CSV file of records, among the rows of that record only:
  `record 9, row 0` is the first row of record 9. A JSON file: the first
  three values that differ, by their path in the file, such as
  `/tests/0/nval: "12" -> "13"`; a value on one side only is followed by
  `(only in A)` or `(only in B)`. Any other file: its size in bytes on each
  side. At most 20 files of a kind are described, and a line names at most
  20 records or files; the others are counted (`and 5 more`, `and 22 more
  cells`).
- Last, `Equal.`, or `Different:` with the numbers of files that differ
  and that are on one side only.

The exit status is 0 if the two are equal, 1 if they differ, and 2 if they
cannot be compared, after one line `Error: ...` that names the place. What
it cannot read, or did not compare, is never `Equal.`: it ends with the
exit status 2. So it refuses a path that is not there, or is neither a
file nor a folder; a folder and a file; an empty text in place of a folder
(a shell variable that is not set); a
folder that holds no results; the same folder twice; two folders that hold
no file; a folder or a file under `results/` that cannot be read; a link to
a folder under `results/`, which `gex extract` never writes; a link that
leads to nothing; and a gzip file that is not whole. A Parquet file that
cannot be read as one differs by its bytes. So a script can tell "they
differ" from "they cannot be compared".

**`--no-values`** prints no value taken from a file: only counts, record
ids, the names of result files and of columns, and the paths in a JSON
file. Give it whenever what the command prints will leave the computer or
be read by an assistant: in a report, an issue or a message. A value of a
result file can be a file name or a sheet name, and such a name can hold a
person's name. A CSV file written without its header line is read with its
first row as the header, so with `--no-values` a column of a CSV file is
named only when its name is in both headers and is one that the package
writes (the list `CSV_COLUMNS` in `geotech_extract/result_files.py`), and
else by its place, counted from 0 (`row 2, column 4`). The columns on one
side only are counted, not named. No key of a JSON file of the results is
taken from a source file.

**A folder of chosen records.** A folder that holds `chosen_records.json`
holds the results of some records only, of the kinds of extraction it
names. Beside it, only these are compared: the files of those records, and
their rows of the CSV files of records, of those kinds. A row is a chosen
record's when its `nzgd_id`, as text, is a chosen id. Left out: the
statements, the record index, the other files that are not one record's,
or that count over all the records of a run, such as
`supplemental_unread.csv` (a line names them; read the folder's own copy
of such a file), and the files and rows of the other records and kinds.
When both folders hold the same chosen records, those other files of
those kinds are compared too. The rows of a CSV file are compared as they
are read, so there a change of the line ends or of the quotes alone is
not seen. A note says when the record index of the other folder is not
the one those records were extracted from. It cannot be compared, with
the exit status 2, if its extraction did not end, if it names no records
or no kinds, if the other folder holds other chosen records or other
kinds, or if the chosen records have no results of those kinds on either
side.

#### Two databases

```bash
gex compare my-workspace-before/databases/curated.db my-workspace/databases/curated.db
```

Give two files, A and B: the same database of two builds, such as the
`curated.db` of a copy kept before a change and the `curated.db` after it.
Step 8 of [Add a column name or a
layout](docs/tasks/add-a-column-name-or-layout.md) shows what it prints.
Each database is opened read-only, so that nothing is written beside it:
no `-wal`, `-shm` or `-journal` file. What it prints, line by line:

- `A (before):` and `B (after):`, the two databases.
- `schema: equal`, or `schema: differs` and a line under it for each
  difference, by its name: the tables, indexes, views and triggers on one
  side only; a table whose columns differ (the columns on one side only,
  of another type, or in another order); another that is defined
  otherwise; and the numbers `user_version` and `application_id`. The SQL
  itself is not printed.
- `tables:`, how many tables are in both, and which are on one side only.
- A line for each table of both that differs. The rows of a table are
  paired by its primary key, such as `cpt_id`, and counted: the keys only
  in A, the keys only in B, and the keys whose row changed, as in
  `rows paired by their key (cpt_id): 0 only in A, 1 only in B, 0 changed`.
  The first keys of each are listed, as in `keys only in B: 20000003`: 20
  of a key of one column, 5 of a key of several columns. The columns
  changed are counted, as in `columns changed: qc_mpa (in 2 rows), fs_mpa
  (in 1 row)`. The value of a cell is never printed: to see it, query the
  two databases by the key. A table is compared by the place of its rows
  instead, `rows paired in their stored order`, when it has no primary
  key, when its key is not the same in A and B, or when its key is left
  out (`build_info`); then the line names the first row that differs,
  counted from 1. `the same rows, in another order` means that each key
  has the same row on both sides, but SQLite keeps them in another order.
  Two numbers are equal as SQLite compares them: in a column that
  declares no type, the whole number 1 and the decimal 1.0 are equal, as
  are -0.0 and 0.0. Every column of the package's databases holds one type
  only, which its CHECK rule holds, so there this never hides a change.
  Text is compared letter for letter, whatever the column's collation.
- `columns not compared (they change in every build):` and the columns
  that were not compared. Each says when a row was made, by which code or
  in which build, so it differs between any two builds of the same data:
  `build_id`, `package_version`, `git_commit` and `built_at` of
  `build_info`; `started_at`, `finished_at`, `package_version` and
  `git_commit` of `curation_run`; `made_at`, `package_version`,
  `git_commit`, `curated_build_id`, `curation_started_at` and
  `site_context_build_id` of `vs30_run`; `first_build_id` and
  `last_build_id` of `id_registry`; and the `catalog` of `build_info`
  where it is exactly `curated.db build` and the `build_id` of its row (in
  the database of the Vs30 estimates): any other catalog is compared. The
  list is `geotech_extract/compare_outputs.py::BUILD_COLUMNS`. Nothing else
  is left out. A `finding_id` is a number within one build (see the
  [glossary](docs/glossary.md#finding)): where a finding is new or gone,
  the findings after it take other numbers, so they are counted as changed
  in `finding`, and their rows in `value_source` as only in A or only in B.
- When both hold the table `id_registry`, `ids of A that B does not keep:`
  and two numbers, such as `ids of A that B does not keep: 0 of 18`. An id
  of A is kept when B has an id of the same kind and number, for the same
  record of the same source (`source`, `source_record_id` and
  `source_created_at`), given by the same build (`first_build_id`). A file
  that NZGD renamed or changed keeps its id, so its `reading_key` and
  `fingerprint` are not compared. An id that B lists as retired counts as
  kept: its number still means the same test, and is given to no other,
  but the test itself has left the databases. The retired ids are in the
  table `retired_id`: the whole comparison shows a line for it when it
  differs. Any number but 0 makes the two different.
- Last, `Equal.`, or `Different:` with the number of tables that differ,
  then whether the schema differs and how many ids of A are not kept; or,
  where no table differs, `Different: the tables are equal, but` and what
  differs.

`Equal.` speaks of the schema and of every row of every table, as the two
databases hold them. It does not say that a file is sound: a damaged file
can still give `Equal.`, or wrong counts. In the package's databases each
table is read from its own rows, so a damaged index is not seen. SQLite's
own check of a file is `PRAGMA quick_check`, which takes about as long for
one database as a whole comparison of two. Check 5 of [How to check the
result](docs/tasks/run-a-sync-and-a-build.md#how-to-check-the-result) runs
it on the databases that you hand over.

First each table is read on both sides at once, in the order SQLite
stores its rows, 10,000 rows at a time. Only a table that differs is read
again, in the order of its key, to pair its rows. For the package's
databases, SQLite reads each key in order from an index, so the memory
used does not grow with the table, and nothing is sorted on the disk. A
table made by another program, whose key compares text in another way
(such as `COLLATE NOCASE`), is sorted in memory instead: a made-up table of
two million rows then took 445 MB, and one of ten million 1.7 GB, where
the package's databases take about 140 MB. Measured times: a made-up
table of two million rows takes about 5 seconds, and one of ten million
20 to 35 seconds. On the real databases of December 2026, two builds of
the same data were `Equal.` for each of their four databases: in seconds
for the two small ones, 187 s for `curated.db` (68 million rows) and
211 s for `as_extracted.db` (78 million rows). Two builds that differ in
19 tables took 252 s. The memory stayed between 137 and 152 MB.
`--ids-only` took 1.5 s.

Two databases cannot be compared, with the exit status 2, when a file is
not a SQLite database; a file is cut short (SQLite would read the bytes
that are missing as zeros, and say nothing): it is shorter than the pages
its header names, or, where SQLite does not trust that number, its length
is not a whole number of pages; the same database is given twice, also
through a link; one is a folder and the other a file; a log or a journal with
changes in it is beside a database (a command writes it now, or was cut
off: SQLite could read it only by writing beside it): the line names the
file, and says to wait for that command to end or, if none runs, to ask
the owner of the database to open it once; neither holds a table; the
keys of a table do not come in the order that the comparison needs, so
that its rows cannot be paired (a text stored in UTF-16, or a key that is
NULL or given twice, as a table with a rowid allows); or a table cannot
be read. Its line says why in fixed words, such
as `the file is damaged (SQLITE_CORRUPT)` or `a text in it is not written
in UTF-8`, and never in the words of SQLite, which can quote a value of a
row. This holds with or without `--no-values`.

**`--no-values`** prints no key that holds anything but whole numbers,
such as `('cpt', 20000003)`, a decimal, bytes or NULL, as a value of a
source file can be a key: the line says `the keys are not all whole
numbers, and are not shown`. Keys that are whole numbers, such as
`20000003`, are ids, and are printed. Give it when an assistant runs the
command, or when what it prints will leave the computer.

**`--ids-only`** compares only the table `id_registry` of each database,
and prints the one line `ids of A that B does not keep: <n> of <n>`, with
or without `--no-values`. The exit status is 0 when B keeps every id of A,
1 when not, and 2 when a database has no table `id_registry`, or for two
folders. Give it the
`as_extracted.db` of the last build and of the new one: the check of the
ids in [Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md#how-to-check-the-result)
and in [A workspace of your own on the shared
data](docs/tasks/a-workspace-of-your-own.md). It takes seconds, where the
whole comparison of the real databases takes minutes.

## Keeping a mirror of NZGD

Step by step: to run one, [Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md);
a run that stopped, or the codes that `types` takes,
[Recover a stopped sync](docs/tasks/recover-a-stopped-sync.md); NZGD changed
its answer, [Adapt to an API change](docs/tasks/adapt-to-an-api-change.md).

`gex sync run` lists every record of NZGD, with its files, through NZGD's
API, and compares the listing with what is held: the sync's own store of
the records and files it knows, and the folder of mirrored files. From the
difference it makes a plan, one line an action: a file to fetch, to
rename or to take to the archive, or a record to mark (new, changed,
missed by the listing, no longer listed). Then it carries the plan out:
it fetches each file to fetch from NZGD's file store into `staging/`,
moves it into the mirror, takes what left NZGD or changed there to the
archive, renames what NZGD renamed, records every move in its store, and
writes the catalog and a report. With `--plan-only` it stops at the plan
and changes nothing in the mirror, the archive or `staging/`. The sync
needs the API key. Give the line that asks for the key alone: type or paste the key at its question,
and press Enter. A line pasted together with it is taken as the key.

```bash
read -rsp "NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

Then give the next line alone. It makes a plan and ends there:

```bash
gex sync run my-workspace --plan-only   # a plan, for a person to read
```

Read the plan: its `plan.tsv` is in the run's folder (see
[Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date),
which says how to read it). The plan you read is not the plan that is
carried out: the run that made it has ended. The next line lists NZGD
again, makes a new plan and carries that one out, unless it trips a
safeguard. What NZGD changed between the two runs is in the new plan
only. If a safeguard stops the run, read the plan of that run before you
decide what to do.

```bash
gex sync run my-workspace               # a new plan, carried out
```

Last, give the line that removes the key:

```bash
unset NZGD_API_KEY
```

The last line removes the key from the terminal. An exported key goes to
every program that you start from that terminal, until you unset it or
close the terminal. A build needs no key. Run a build in a terminal that
does not hold the key.

The line that asks for the key does not show it. Never write the key
itself on a command line, as in `export NZGD_API_KEY=...`: a line that you
type stays in the history of your shell. In zsh, that line is
different: step 4 of [Run a sync and a
build](docs/tasks/run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date)
gives it.

The API key is read from the environment variable `NZGD_API_KEY` and from
nowhere else. It is sent in one request header and is not written to a
file, a log or the store. It is never read for a practice data folder, one
whose `<root>/nzgd/` holds the file practice-folder.txt (the guides make
one, of made-up records, with python -m tests.sync.practice): there
`gex sync run` and `gex sync verify` are refused, in one line, where they
would read it, so that nothing is asked of NZGD.

The workspace's `config.toml` says where the source's data live and which
of its records to mirror:

```toml
[source]
name = "nzgd"
root = "/srv/geotech_data"
types = ["SCP", "RC", "W", "RO", "SNC", "HVSR", "DMT"]

[source.sync]
max_archived_files = 100
max_records_gone = 20
max_fetched_files = 1000
```

- `root` is the folder that holds a folder for each source; a relative
  path is taken from the workspace. `gex sync` needs it, and has no
  default.
- `types` are the types of record whose files are mirrored. Every record
  is listed and compared, whatever its type, but only the files of records
  of these types are planned.
- `[source.sync]`, which may be left out, sets the limits of the
  safeguards on a plan (the values above are the defaults).

Under the root, the source's folder is laid out as follows; the folders
are made by the first run:

```text
<root>/nzgd/
    mirror/<record id>/<file>    the files, a folder for each record
    archive/<run>/               the files a run took from the mirror, a
                                 folder for each record, and manifest.tsv
    staging/                     files fetched, before they join the mirror
    state/sync.sqlite            the sync's store: records, files, runs, events
    state/investigation_catalog.csv.gz
                                 the catalog of the records the store knows
    state/lock                   the source's lock
    state/id_registry.db         the registry of ids of the source's builds
    state/id_registry.lock       its lock
    state/runs/<run>/            each run's plan.tsv, report.txt and run.log
```

The source's folder must belong to the account that runs the sync, and
be writable by it alone. Every `gex sync` command but `gex sync status` (which
only reads) first refuses, in one line
and before it takes the lock, a `<root>/nzgd/` (or its `state/`,
`state/runs/`, `mirror/`, `archive/` or `staging/`) that another account
owns or that its group or others can write; the line names the folder, its
owner and its mode, and the fix, `chmod -R g-w,o-w <folder>` by its owner.
An account that could write there could put a symbolic link where the sync
is about to write or delete, and have it write or delete files elsewhere:
the check keeps any such account out of these six folders, so the sync
does not also walk its folders by directory descriptors. The check does
not look above them. An account that can write `root` (the folder that
`<root>/nzgd/` is in), or a folder on the path to it, can rename the
source's folder and put another in its place. Whoever sets the sync up checks this
once: only the account that runs the sync, and the administrators of the
computer, may write `root` and the folders above it. A run's log, the
source's lock and a run's folder are never opened through a symbolic
link. The sync sets a umask of 027 itself, whatever the umask of your
shell, since the mirrored reports hold personal data: what a `gex sync`
command makes is writable by the caller alone and readable by its group
only (folders 750, files 640), and under a shell's 077 its files can
still be read by that group. This holds where no folder has a default
access control list. Under a folder that has one, Linux gives new files
their modes from that list and not from the umask, so more accounts may
read or write them. So check who is in the group that the sync's files
get, and any access control list on `root` and on the source's folder:
step 1 of [Part 1 of Run a sync and a
build](docs/tasks/run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date)
gives the commands.

Any `gex sync` command of this version but `gex sync status`, a refused one
and `--abandon` among them, first brings a store an earlier version wrote
(schema version 1) to the version this one reads (2), which an earlier
version of gex can no longer open: one way. (`--abandon` ends a run by hand;
it is right in few cases only, and is explained below.) Copy
`state/sync.sqlite` aside before the first command of a new version if you
may go back. A refusal says that no run was changed, not that nothing was:
the store may have been brought on.

A run carries its plan out in three phases after the plan:

1. **Fetch.** For each record with a file to fetch, one request to the
   API gives the signed links to its files in NZGD's file store; each file
   is then downloaded, one at a time, to `staging/<record>/<name>.part`
   (a download cut short goes on from where it stopped; its length, and
   its MD5 where the file store gives one, are checked), its SHA-256 noted
   in the store, and renamed within staging. A link lives a few minutes: one
   that has run out is asked for again. The same answer gives the links of
   the record's held files never checked against the file store: each is
   checked by its length and MD5, and one that differs is marked, for the
   next run to archive its copy and fetch it (this run's plan is final). A
   file that cannot be had (its blob gone, no link) is noted and passed by;
   it stays to fetch; so does a file whose blob is longer than the disk of
   `staging/` has free, less a reserve of 1 GiB (nothing of it is written),
   and one whose link names the API's own host (no request is made there
   that the client's limit does not count). A record whose links NZGD refuses (401, 403) while
   it still answers the count is not had, the same. A record whose
   requests fail for good (ten failures in a row, or no answer) stops a run
   once: the stop is noted at the record, and the next call passes the
   record by, its files left to fetch (the next run plans them again), and
   goes on. Nothing else is passed by so: a key refused for everything (the
   count too), a request to slow down that stops the client (below), a
   link to a host that is not of the file store's form (no request is
   sent to it), or a request that cannot be sent stops every call, at the same record, until
   it is fixed or NZGD answers again.
2. **Apply.** Every move of the apply is a link and an unlink within one
   filesystem: in its fetch, before the first file of each call is
   fetched and again before the apply begins, a run stops unless
   `mirror/`, `archive/` and `staging/`, and the run's folder in the
   archive if it is there, are on one filesystem and the caller can write
   in each. Nothing has moved then. The run waits at its fetch until the
   folders are fixed; ending it with `--abandon` does not help, because a
   new run stops in the same way. Then,
   nothing moving, each file noted as fetched must be in
   staging with the bytes noted, and the rows the store is to learn are put
   to its checks; a record whose rows it refuses, or whose moves the folder
   no longer allows (a file to archive taken away by hand), is held back
   whole, for the next run. Then, record by record, what is replaced or no
   longer listed goes to `archive/<run>/` (with a line in its
   `manifest.tsv`), the fetched files are moved in, and the renames are
   made; nothing is ever written over or deleted; and the store learns the
   record's rows in the one transaction that marks its actions done.
3. **Catalog.** `state/investigation_catalog.csv.gz` is written from the
   store, the listings of earlier runs are dropped from the store, and the
   report is written.

A record's folder holds the files NZGD lists for that record, and the
store knows each by its record and its file id: a file that NZGD lists
under two records is held twice, a copy in each record's folder. A file id
that NZGD lists more than once for one record is one file, held while any
of its entries is not flagged deleted; the first such entry gives its
name, time and size (where every entry is live, its first entry, in the
order NZGD gives them). A file is
stored under the name NZGD lists, keeping its letters, digits, spaces,
`-`, `_` and `.`; a second file of one name (letter case aside) gets the
first eight characters of its id before its extension. A name that leaves
nothing so, is longer than 239 bytes or ends in `.part` is stored under the
file's id instead, with the listed extension if it is 1 to 10 letters or
digits (`<file id>.pdf`).

A run is named by the time it began and its number
(`20261201T102030Z-3`). It prints one line: the files fetched, archived
and renamed, and its report (with `--plan-only`, its plan and its report).
Files not fetched and records held back do not fail the command: the line
and the report's head say how many, and the next run plans them again.
The report (`report.txt` in the run's folder) has, each part only as far
as the run got: how the run ended (done, or stopped, where and why) and
what the next run does; the counts of records NZGD gave (and of each
configured type); a summary of the plan, with how much of it was carried
out; the safeguards let through; **What left NZGD** (records no longer
listed, first missed, that answer but are not listed, refused but not
listed while the key is accepted, that left the configured types, listed
again; each file archived as no longer listed or
flagged deleted, with its place in the archive; the archive's manifest);
the files fetched, those not fetched and why, and what the checks against
the file store found; the catalog; and every event of the run (a file
found the same as its blob is counted, not listed). A plan-only run's
report has the counts, the plan, the safeguards it would trip, and the
records the listing lacked. A held file that NZGD changed (its time or its
size) is taken to the archive, and its new copy fetched, whether or not
its name changed too. Two times written with `Z` or an offset are one if
they name the same instant, to every digit either gives, however each is
written (`2011-06-01T12:00:00.1+12:00` and `2011-06-01T00:00:00.1000000Z`
are); any other text, a time without an offset among them, is a change if
it changes at all. The store keeps the time as NZGD last wrote it. A known
record that the
listing lacks is asked for directly: if NZGD does not give it, it is
first missed, and when a run before missed it too, it is no longer
listed. One that NZGD still gives is kept as known (its files as they
are), and the plan's safeguards name it, since the listing may then be
wrong. One that NZGD refuses (401, 403) when asked for directly while
it answers the count is refused itself, not the key: it is kept as known
too, its files as they are, and the reports name it under a heading of its
own, but it puts the listing in no doubt and trips no safeguard; it costs
two requests a run (the record and the count) for as long as NZGD refuses
it. A key refused for the count too stops the run. If more known
records are missing from the listing than `max_records_gone`, the run is
ended before it asks for any (the listing is in doubt): if that many
records have truly left NZGD, raise
`max_records_gone` for the next run, which lists again and asks for them
all. The
safeguards are: more files to archive than
`max_archived_files`, more records no longer listed than
`max_records_gone`, a record with files in the mirror that left the
configured types, a configured type of which the listing gives no record
(a typo in `types`, or a type NZGD no longer has), a held file that is to
leave the mirror but is already gone from it, more files to fetch than
`max_fetched_files`, less room
on the disk than twice the bytes to fetch, and known records missing from
the listing that NZGD still gives. A run stops at a plan that trips one,
before anything is fetched or moved, for a person to read `plan.tsv` and
the report; its one line says where they are and until when the flag below
is taken. `gex sync run --allow-large-plan`, within 24 hours of the run's
start, takes the run up and makes its plan again from the same listing
(asking nothing more of the API than the links of the files to fetch):
if that plan is the one written before, action for action, it carries it
out (the report names what it let through); if not (the folder or the
store changed between the two calls), it writes the new plan in its place
and stops again, for it to be read. The flag carries out only a plan an
earlier call wrote: given when no run waits at its plan (none is
unfinished, it is still listing, it began 24 hours ago or more, it was
begun under other `types` than those configured now, or `--plan-only` ended
it), it is refused, asking nothing and changing
no run. Taking up a run past its plan it changes nothing; with
`--plan-only` it changes nothing either. `gex sync run --abandon` drops a
run waiting at its plan. Apart from the safeguards, a plan the apply would
refuse (a folder of the mirror named as the archive's own names, say)
stops the run at its plan too. The flag does not get past it. Nor does
`--abandon`: a new run lists again, plans against the same folder and
stops in the same way. Fix the folder, and the next `gex sync run` goes
on. A plan-only run is not stopped by the safeguards; its report lists
those its plan trips.

The sync asks a file only of a host of the form of Azure Blob Storage's
standard address, `<account>.blob.core.windows.net`, with port 443 or none.
It checks the host of each link, a new link given after a 403 too, before
it sends a request. A link to another host, or to another port of such a
host, stops the run (a plain stop, as a refusal of the key does): the run
is left unfinished, no request goes to that host, the words name the host
only, and every next call stops at the same link until the cause is
mended. Two kinds of link do not stop the run: a link that cannot be asked
for at all (it is not `https`, or it names no plain host), and a link
that names the API's own host. Each is the failure of that file alone: it
is noted and passed by, no request is sent for it, and the run goes on
(see **Fetch** above). This is so because the
API gives the link, and a wrong or hostile answer could otherwise send
this computer to any host, also one inside the group's network. On 12
December 2026 the 159 links of the files of 109 records, of all 35 record
types, named one host, of this form. Any storage account of Azure fits
the form, so the check limits where this computer sends a request; it does
not prove that a file is NZGD's. If NZGD moves its file store, read
[Adapt to an API change](docs/tasks/adapt-to-an-api-change.md).

The client asks NZGD's API one request at a time, at most 250 in any
300 seconds and 2 more (a margin: NZGD counts a request when it arrives,
the client when it sends it), so a listing of all of NZGD (some 4,500 pages of 50
records) takes about 90 minutes; the run's log says how far it has come
every 100 pages. The times of recent requests are kept in the store, so
that the limit holds across a restart. A refused key (401, 403) stops the
run; a request to slow down (429) waits 300 seconds, or longer if NZGD
asks in seconds or by an HTTP date. One that asks for more than an hour
stops the run, in words that give the seconds it asked for; else the third
stops the run. That wait is kept in the store too, so a run begun right
after a stop waits it out (an hour at most) before it asks. Where NZGD
asked for more than an hour, wait that long before the next run, since the
store holds back for an hour only: `gex sync status` names the time the
wait ends, and [What status cannot see](#what-status-cannot-see) says
when its lines name it no longer. A server error or
no answer is asked again after 2, 4, 8, ... seconds, up to 300, and the
tenth in a row stops the run (a 429 between them neither counts in the row
nor ends it). An answer the
sync was not built for (a redirect, whatever it points to; a number of more
than 20 digits in a header) stops it too; and a listing with fewer records
than NZGD counted both before and after it ends it (below). A listed text
that holds half of a character (a lone surrogate, which the store cannot
hold: a text cut in the middle of an emoji, say) is kept with U+FFFD, the
character that stands for one that cannot be read, in its place, and the
run's log names the record and the field; a file id that holds one stops
the run. A NUL character (U+0000) in a listed text is kept as U+FFFD too, and
logged so, because the reader of the record index cuts a cell at a NUL.

A run that stops (a signal, a closed terminal, a full disk, a refusal) is
left unfinished, its report saying where and why; one cut off without a
word (a crash, a kill) leaves its report saying it is under way at its
phase: a run that is not plan-only writes that report at the start of
every call, so it is there while the run lists and plans too, and the
report of its plan says the same (only a plan-only run's report says
`plan only`). The next `gex sync run` takes it up where it stopped: a listing
goes on after the last record it stored, a file already in staging is not
fetched again, and no file is moved twice or left under two names. Two
stops end the run instead, because what is in doubt is its
listing, which taking it up would only use again: a listing with fewer
records than NZGD counted both before and after it, and more known records
missing from the listing than `max_records_gone`. The next `gex sync run` then
begins a new run that lists the source again, and its report says which
run was ended and why. An unfinished run that began 24 hours or more
before is ended as abandoned, and a new one is begun, as is one begun
under other `types`; but once its plan is final (from the fetch on), a
run is taken up whatever its age, with the types it began with (the
next run keeps the configured ones), and `--plan-only` is refused for it.
The API key is needed only until the apply: a run stopped in its apply or
its catalog is taken up without it, and asks nothing. At the start of
every call but a plan-only one, `staging/` is emptied of all but the
files the run has fetched and noted. `gex sync status` (below) says where a
run stopped and why, and what the next `gex sync run` will do with it.

A run whose listing may be wrong (stopped at its plan by known records
missing from the listing that NZGD still gives, say) can be given up
before its apply, so that the next run lists again:

```bash
gex sync run my-workspace --abandon
```

ends it as stopped (`abandoned by hand`), with no key and no request,
moving nothing; the next run lists again and empties `staging/`. A run
in its apply or its catalog is not abandoned: its plan is half carried
out, and the next `gex sync run` finishes it. A run holds the source's lock
alone for its whole length; `gex extract` holds it shared while it reads
a sync's mirror, so the two never run at once, and a second
`gex sync run` is refused with the name of the one that holds the lock.
The files of a workspace are a sync's mirror when they are the mirror
under its `source.root`, or when their folder is named `mirror` and has a
`state/lock` beside it, whatever `root`, the source's name and `files_dir`
say: a workspace that names the mirror in `files_dir` alone holds its lock
too. And `gex extract` is refused, in one line, while a `gex sync run` of
that mirror has not ended and is at its apply or its catalog (the mirror
half applied, its catalog old): finish it with `gex sync run` first. So
too while an adoption of a folder, begun by an earlier version of the
package, is left half applied: that version must finish it. To tell, it
only reads the sync's store, and makes or changes none. `gex index` reads a
sync's catalog under the same gate: it holds the lock of the sync shared
while it reads, and is refused while a run of it is at its apply or its
catalog. The catalog is a sync's when it is the one under `source.root`
(`investigation_catalog` not set), or when the file named is
`state/investigation_catalog.csv.gz` with a `state/lock` beside it; the
index needs no mirror. Each of the two, where it reads a sync, leaves in
the sync's `state/` the folder of the lock's holders (`lock.holders/`,
its own note removed). It reads the store as `gex sync status` does, and
writes nothing beside it (but where a command cut off left changes in a
log beside it, which SQLite then reads, as status does). It writes nothing
else there, but that `gex extract` makes `state/` and its `lock` where they
are not there.

Neither needs to write in the sync's folder. An account that may read it
and not write in it, such as a researcher's beside the account that owns
the folder and runs the sync, holds the lock shared all the same: the lock
file is opened to read only, and no note is written. A `gex sync run` is
refused while it holds it, as beside any reader; its refusal then names a
process that left no note. The bot of the sync (`gex bot`) holds
the sync's lock shared too, under the holder's name "gex bot copy", while it
copies files of the mirror and the archive to the storage: other readers can
work, and a `gex sync run` that you give by hand is refused until the copy
ends. Before it gives a run, the bot also tries the lock alone for an instant
(the function `in_use` of the package's lock module), because a reader that cannot write a note is not listed by
`gex sync status`; a command that asks for the lock in that very instant is
refused, and its refusal then names a process that left no note. Where the
lock file is not there and this
account cannot make it, the step is refused in one line: the account that
owns the folder makes it with any `gex index` or `gex sync run` there
(where the folder is on a file system mounted to be read only, the line
says that not even that account can make it there).
Where a command cut off left changes beside the store that this account
cannot take in without writing, the step is refused in one line: the next
`gex sync run` of the account that owns the folder takes them in. Such an
account builds in a workspace of its own, with a copy of the registry of
ids ([Ids](#ids)).

### How the sync stands: `gex sync status`

```bash
gex sync status my-workspace          # lines for a person
gex sync status my-workspace --json   # one JSON object, for a program
```

`gex sync status` says how the sync stands: the last run, its phase,
whether it ended, stopped or was interrupted and why, what the next
`gex sync run` will do with it, where its report, plan and log are, and the
configured `types` beside those of the last run that ended as done, with
the records listed of each. It never changes the store or its log, never
waits, asks NZGD nothing and needs no key. It opens the store read-only, and
is refused, in one line, by a store of another schema version, which it
does not bring on. It holds the source's lock shared for an instant,
without waiting, to learn whether a command holds it alone, and writes
nothing else, but in the one case below. So an account that may read the
source's folder but not write in it can give it, and it does not refuse a
folder another account owns, as the other `gex sync` commands do. A
`gex sync` command given in the instant that status holds the lock is
refused, in one line that says the lock is held by `a process that left
no note`: so a program that runs the sync asks status before it gives the
run, not at the same time. While a
`gex sync` command holds the source's lock alone, it says so at once,
naming the command, and does not read the store, which that command is
writing. The one case: a command cut off in the middle of a write (a kill,
a power cut) can leave changes in a log beside the store
(`sync.sqlite-wal`, in `state/`), which SQLite reads through the log's
index, `sync.sqlite-shm`, beside it. Where the index is there, status reads
the log through it, whether the caller may write in `state/` or not. Where
it is not, and the caller may write there, SQLite writes it, as any reader
of the store does, and leaves the store and the log as they are. Where the
caller may not, status is refused in one line, which names the folder's
owner if that is another account, and the next `gex sync run`, run as the
folder's owner, takes the log in.

For a run that stopped at its plan, it prints this (a made-up sync folder
of the tests, `tests/sync/states.py`, in the state `stopped-at-plan`,
its root shown as `/srv/geotech_data`):

```text
Data folder: /srv/geotech_data/nzgd
State: run 20261210T051719Z-2 stopped, and waits for a person: the next run cannot get past its stop without one.
Run: 20261210T051719Z-2, begun 2026-12-10T05:17:19Z, at phase plan.
Why: run 20261210T051719Z-2 stops at its plan, which trips 2 safeguards: records with files in the mirror that left the configured types: 4, more than the limit of 0; no record of type SPC is listed.
Types: configured now DMT, RC, SPC; the last run that ended as done, 20261209T051719Z-1, kept DMT, RC, SCP.
  Configured now but not kept by that run: SPC. Kept by that run but not configured now: SCP.
  Records listed of each type: by run 20261210T051719Z-2, DMT 1, RC 2, SPC 0; by run 20261209T051719Z-1, DMT 1, RC 2, SCP 4.
  A type with no record listed is almost always a typo in types, in config.toml.
Next: the next gex sync run takes run 20261210T051719Z-2 up at its phase plan, if it is given before 2026-12-11T05:17:19Z (24 hours after the run began) and the configured types stay as they are; else it ends the run and begins a new one; it stopped there before, and stops the same way until a person fixes the cause.
Do: read the report, fix what its stop names, then give gex sync run; the page under Read: says how, stop by stop.
Report: /srv/geotech_data/nzgd/state/runs/20261210T051719Z-2/report.txt
Plan: /srv/geotech_data/nzgd/state/runs/20261210T051719Z-2/plan.tsv
Log: /srv/geotech_data/nzgd/state/runs/20261210T051719Z-2/run.log
Read: docs/tasks/recover-a-stopped-sync.md
```

`Why:` says what stopped the run, and gives the first sentence of the
stop only: the report gives the rest, with the options that would carry the
plan out or end the run, and what each does. `Do:` says what a person
does now, and `Read:`, there only when a person must look, names the page
that says how, stop by stop. Where the run that has not ended carries out
a plan that `--allow-large-plan` let through (`run.safeguards_let_through`),
a line `Let through:` names the safeguards, `Read:` is there too, and `Do:`
says to read the plan first: the next run carries it out as it stands,
whatever `types` says now. Before the run's apply, `Do:` also names
`--abandon`, which ends the run with nothing in the mirror moved; from its
apply on, the run can only be finished. Where NZGD asked for a wait of more
than an hour at the run's last stop, `Do:` names the time before which no
run should be given, and `Read:` is there too: the next run can go on with
no person, but the store holds back for an hour only
([What status cannot see](#what-status-cannot-see)). `Do:` also says what
the run given after the wait does. A run stopped before its fetch can be
taken up only for 24 hours (`run.take_up_until`): where the wait ends
later, the run given then ends that run and begins a new one, and `State:`
and `Do:` say so. NZGD may ask a `gex sync verify` for such a wait too. No
run waits for a verify, so the wait holds for the next run as well: while
that verify has not ended and no run has begun since its stop, `State:`
says so, `Do:` says to give either command only after a time that it
names, and `Read:` is there. Where no person is needed but 3
runs or more in a row have not ended as done (`runs_since_last_done`),
`Do:` adds so: each stopped by itself, but if that goes on, a person
should read their reports. The state is one of:

- `no_run_yet`: the store is not there; the first run makes it.
- `working`: a `gex sync` command holds the source's lock alone now
  (`held_by` names it). A reader, such as `gex extract`, holds it shared
  and is not counted.
- `done`, `planned`: the last run ended as done, or as planned (it made its
  plan and changed nothing).
- `ended_stopped`: the last run was ended as stopped: abandoned by hand,
  or its listing in doubt. A run that the next run ended (it began 24 hours
  before, or kept other types) is not shown here: that call begins a new
  run at once, and status shows the new one.
- `waits_for_a_person`: a run has not ended, and its last stop is one the
  next run cannot get past by itself; or an adoption begun by an earlier
  version of the package has not ended, and no run can go on until it is.
- `next_run_takes_it_up`: a run has not ended, and the next run gets past
  its last stop by itself.
- `next_run_ends_it`: a run has not ended, and the next `gex sync run` ends
  it and begins a new run: it began 24 hours ago or more and is before its
  fetch, or it kept other types than those configured now. No person is
  needed: the old stop no longer matters, and the new run meets every
  safeguard again. The bot is the one exception: where its own run leaves
  this state, the bot asks for a person (`docs/the-bot.md`, "The run is more
  than a day old and did not end"), because its own run should not be old and
  unfinished, and a stop at a safeguard of the plan reads this way once the run
  is a day old.
- `half_applied`: a run has not ended and is at its apply or its catalog:
  its plan is half carried out, `gex index` and `gex extract` are refused
  until it is finished, and the next `gex sync run` finishes it, with no
  key.

A stop the next run gets past by itself is Ctrl-C, a signal (a terminal
closed, the machine shut down), no answer from the network, ten failures
in a row (the next call passes that record by), NZGD's request to slow
down (the next run waits out what NZGD asked, an hour at most), a file
where a record's folder goes in `staging/` (the sweep at the start of the
next call removes it), or a listing that is short (the next run lists
again); so is a run cut off with no word (a crash, a kill), and one a
person ended by hand. Every other stop waits for a person: a safeguard of
the plan, the key refused, an answer the sync was not built for, a listing
that lacks more known records than `max_records_gone`, a file in place of
`staging/` itself, a name that cannot be stored, a plan the apply refuses,
the store, or an error of any other kind. `needs_a_person` is false for `no_run_yet`, `working`,
`done`, `planned` and `next_run_ends_it`, and follows the last stop for the
other states.

What the next `gex sync run` will do (`next_action`) is one of:

- `begin_a_new_run`: nothing is unfinished; it begins a new run, which
  lists NZGD from the start.
- `take_it_up`: it goes on with the unfinished run where it stopped. A run
  before its fetch is taken up only within 24 hours of its start and under
  the types it began with (`run.take_up_until` says until when); from its
  fetch on, whatever its age and the types configured.
- `end_it_and_begin_a_new_run`: the unfinished run, before its fetch, began
  24 hours ago or more, or kept other types than those configured now: it
  is ended as stopped and a new run begun.
- `finish_it`: it finishes the half-applied run.
- `wait`: a command works now; ask again once it has ended.
- `none`: an adoption begun by an earlier version has not ended, and every
  `gex sync run` is refused until that version finishes it.

The keys of the JSON are all there in every state, `null` where one does
not apply; a key with a dot is a key of the object named before the dot.
`format` changes when a key is taken away or changes its meaning, not when
one is added.

| Key | Value |
|---|---|
| `format` | The version of these keys: 1. |
| `data_folder` | The source's folder, `<root>/nzgd`. |
| `practice` | `true` if it is a practice data folder: it holds the file practice-folder.txt, as the folders of made-up records that python -m tests.sync.practice makes do. `gex sync run` and `gex sync verify` never read the key for it, and the text says so in a line after `Data folder:`. |
| `state` | One of the states above. |
| `needs_a_person` | `true` if a person must look before the next run can get on. |
| `working_now` | `true` if a `gex sync` command holds the source's lock alone now. |
| `held_by` | The commands that hold it, a list (maybe empty) of objects: `command`, the command without its options or workspace (`gex sync run`); `pid`, its process; `since`, since when it holds the lock. `null` when none does. |
| `readers` | The commands that hold the source's lock shared now, by their notes: a `gex index` or a `gex extract` that reads the mirror or the catalog. A list (maybe empty) of objects as in `held_by`; `null` where the folder of the notes cannot be read. A reader whose note cannot be read, or is not yet written, is not listed: so an empty list does not promise that a `gex sync run` given now is not refused. Nor is a reader that could not write a note, such as one under an account that may read the folder and not write in it. They change neither `state` nor `working_now`, but a `gex sync run` given now is refused until they end: a program tries again later, as the rules for a program, below, say. The text says so in a line `Readers:`, and says there that they are not known where the value is `null`. |
| `next_action` | What the next `gex sync run` will do, one of those above. |
| `next` | The same, in words for a person. |
| `run` | The run of kind `run` that has not ended, else the last that ended; its keys are `null` if there is none, and while the state is `working` (the store is not read then). |
| `run.name` | Its name, `<start>-<number>`: its folder under `state/runs/`. |
| `run.kind` | `run`. |
| `run.phase` | The phase it has reached, or, once it ended, how it ended. |
| `run.started_at` | When it began, in UTC. |
| `run.ended_at` | When it ended, in UTC; `null` if it has not. |
| `run.ended_as` | `done`, `planned` or `stopped`; `null` if it has not ended. |
| `run.note` | Why it was ended as stopped: `abandoned` (the next run ended it, 24 hours after it began), `the configured types changed` (the next run ended it), `abandoned by hand`, or the listing in doubt (its words begin `the listing is short: ` or say that more known records were missing from it than `max_records_gone`); `null` if it was not. |
| `run.types` | The types of record it kept. |
| `run.stopped_by` | The class of its last stop (`SyncStop`, `KeyboardInterrupt`, `FailuresInARow`, ...); `null` if its last call noted no stop. |
| `run.stop_words` | The first sentence of that stop's words, without an option that carries out or ends a run; the report (`run.report`) gives them whole. |
| `run.stopped_at` | When it stopped, in UTC. |
| `run.take_up_until` | For a run not ended and before its fetch: until when the next run takes it up. |
| `run.report` | Its `report.txt`, if it is there. |
| `run.plan` | Its `plan.tsv`, if it is there. |
| `run.log` | Its `run.log`, if it is there. |
| `run.listed_of_type` | The records its listing gave of each of its types, once its listing reached its end. |
| `run.safeguards_let_through` | For a run not ended and at its fetch or later: the safeguards that its plan tripped and `--allow-large-plan` let through, a list of their words, each once. The next `gex sync run` carries that plan out as it stands, with the run's own types, whatever `types` says now. `null` if none was let through, the run has ended, or it is before its fetch. |
| `runs_since_last_done` | How many runs of kind `run` began after the last that ended as done (all of them, if none did); `null` while the state is `working`. A run given with `--plan-only` counts too, so a person who gives several plans in a row sees the sentence that `Do:` then adds, and may pass over it. |
| `configured_types` | The `types` of `config.toml`, sorted. |
| `last_done` | The last run that ended as done; its keys are `null` if there is none, and while the state is `working`. |
| `last_done.name` | Its name. |
| `last_done.ended_at` | When it ended, in UTC. |
| `last_done.types` | The types it kept. |
| `last_done.listed_of_type` | The records its listing gave of each of its types. |
| `configured_not_in_last_done` | The configured types that run did not keep; `null` if no run ended as done. |
| `in_last_done_not_configured` | The types that run kept and that are not configured now; `null` if no run ended as done. |
| `unfinished_verify` | A `gex sync verify` that has not ended, which no run waits for; its keys are `null` if there is none, and while the state is `working`. |
| `unfinished_verify.name` | Its name. |
| `unfinished_verify.started_at` | When it began, in UTC. |
| `unfinished_verify.types` | The types it checks. |
| `unfinished_verify.stopped_by` | The class of the stop that ended its last call, as `run.stopped_by`; `null` if that call noted no stop (a verify given `--records` waits between two calls with none). |
| `unfinished_verify.stop_words` | The first sentence of that stop's words, as `run.stop_words`; the verify's report gives them whole. |
| `unfinished_verify.stopped_at` | When it stopped, in UTC. |
| `nzgd_wait_until` | The latest end, in UTC, of a wait of more than an hour that NZGD asked for: each wait counted from its stop (`the API asks this client to wait <n> s`), over every stop of a run or a verify since the last run that ended as done (`last_done.ended_at`), ended or not; over every stop, if no run ended as done. A time is stored to the second, so a stop in the same second as the end of that run is read too (its order against the end cannot be told). Earlier stops are left out. No `gex sync run` and no `gex sync verify` should be given before it. Status reads no clock: the key gives the end also once it has passed, and a program compares it with its own clock. `null` if no stop asked for such a wait, or no clock can show the end of any; and while the state is `working`, or `no_run_yet` with no store yet (the store is not read then). |
| `nzgd_wait_unknown` | `true` if no clock can show the end of one of those waits, of the stops since the last run that ended as done: NZGD asked for more seconds than a clock can count. Else false, also while the state is `working`, or `no_run_yet` with no store yet. |
| `mirror` | What a build would read now; its keys are `null` while the state is `working`, or `no_run_yet` with no store yet (the store is not read then). |
| `mirror.last_run_that_moved` | The last run of the sync that archived, renamed or fetched a file of the mirror, as `gex index` would state it now: an object of its `run_id`, `kind`, `started_at` and `ended_at`; `null` if none. |
| `mirror.catalog_sha256` | The SHA-256 of the catalog the sync keeps, `state/investigation_catalog.csv.gz`; `null` if there is none. |

A program tells that a build is due from `mirror`: it compares
`last_run_that_moved` with the `last_run` of the first entry of `source`,
and `catalog_sha256` with the `sha256` of `catalog`, in
`results/statements/index.json` of its last build. If either differs, a
build from `gex index` on is due.

| Exit status | When |
|---|---|
| 0 | The state was read, whatever it is: a run stopped, or one that waits for a person, among them. |
| 1 | It cannot be read: the configuration, a store of another schema version or not a sync's, a store that cannot be read without writing, or an error of the disk. One line on standard error says why; with `--json`, one JSON object on standard output, below. |

With `--json`, a failure prints one JSON object on standard output, and
nothing on standard error; its `format` is that of the keys above, and its
`error` holds two keys: `kind`, why, for a program, and `words`, the line
that `gex sync status` prints without `--json`, after `Error:`. `kind` is
one of:

- `older_schema`: the store is of an earlier schema version; the next
  `gex sync run` brings it on.
- `newer_schema`: the store is of a later schema version, which this
  version of gex does not know: use the version that wrote it.
- `not_a_sync_store`: the file is a database, but not a sync store.
- `left_by_a_command_cut_off`: a command cut off left changes beside the
  store, which this account cannot read without writing in `state/`; the
  next `gex sync run`, run by the folder's owner, takes them in.
- `other`: anything else: the configuration, a store that is not a
  database, an error of the disk.

A later version of gex may add a value of `state`, of `next_action` or of
the `kind` of `error`, without a change of `format`. A program treats a
value it does not know as one that needs a person.

#### What status cannot see

Status reads what the runs noted in the store, and `config.toml`. So:

- A `gex sync run` refused before it begins writes nothing in the store,
  and status cannot see it: a sync's folder that others may write in, or no
  key set, say. Its one line on standard error says why, and its exit
  status is 1. So a program must also read the exit status of the run:
  the rules below say how.
- After a person has fixed the cause of a stop, `needs_a_person` stays
  `true` until a `gex sync run` is given: a folder fixed or a key set again
  is not in the store until a run notes it. The configured `types` are the
  exception: status reads `config.toml` each time, so a typo fixed there
  shows at once (most often as `next_run_ends_it`).
- A wait of more than an hour that NZGD asked for does not make
  `needs_a_person` true: the next run can go on with no person. That does
  not say that the wait has passed. The store holds back for an hour
  only, so a run given after that hour asks NZGD too early. (The key can
  be true for another reason: more known records were missing from the
  last run's listing than `max_records_gone`, say, and NZGD then asked a
  verify to wait.) The seconds
  that NZGD asked for are in `run.stop_words`
  (`the API asks this client to wait <n> s`), and they count from
  `run.stopped_at`. For a verify that has not ended they are in
  `unfinished_verify.stop_words`, and count from
  `unfinished_verify.stopped_at`: that wait holds for a run too, since no
  run waits for a verify. `nzgd_wait_until` gives the time the wait ends,
  and the lines for a person name it.
  `state` and `next_action` say what a run given now would do, not one
  given after the wait: where the wait ends at `run.take_up_until` or
  later, the run given then ends the unfinished run and begins a new one.
- The lines for a person tell such a wait from one stop alone: the stop
  that ended the last call of the run, or of the verify, that has not
  ended. So:
  - The lines for a person keep the time after it has passed, since they
    read no clock: the command may then be given. They keep a verify's
    until a run begins or a call takes the verify up.
  - The lines leave a verify's wait out once a run has begun after the
    verify stopped (`run.started_at` is later than
    `unfinished_verify.stopped_at`), whether that run asked NZGD or
    stopped before its first request. `nzgd_wait_until` still gives the
    verify's wait until a run ends as done. So a program that keeps to the
    rule below waits a little longer than it must where the run did ask
    NZGD but did not end as done.
  - A command given before the wait has passed, and cut off (Ctrl-C, a
    closed terminal, a kill) while it holds back, has asked NZGD nothing.
    But it is then the last call of its run or verify, and it left no
    stop that holds a wait: the lines name the wait no longer.
  - A run or a verify ended by hand (`--abandon`) keeps no stop. The lines
    then name no wait.

  Where the lines leave a wait out for one of these three reasons (a run
  begun after a verify stopped, a command cut off, an end by hand), the
  wait that NZGD asked for holds until its time has passed, whatever
  they say. `nzgd_wait_until` keeps the wait in each until a run ends as
  done: it is read from every stop since the last run that ended as done,
  not from the last stop alone. The report of the run or the verify keeps
  every stop in its list `Events`, with the time of the stop and the
  seconds that NZGD asked for.
- Status cannot tell a stop that passes from one that lasts. A listing that
  is short, NZGD's request to slow down and no answer from the network are
  stops that the next run gets past by itself, so `needs_a_person` is
  false after each. But if NZGD's listing stays short for good (its API
  changed, say), or NZGD or the network is down for days, each run stops
  the same way, and the mirror is not brought up to date. A run that stops
  at its fetch each night is taken up as the same run, so
  `runs_since_last_done` does not grow: for it, only the age of
  `last_done.ended_at` tells.

A program that runs the sync with no one at the screen follows these rules,
which [Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md) gives
in the same words:

- It wakes a person when `gex sync status` exits with 1: its JSON then
  holds `error`, and none of the keys that the rules below read. For
  `older_schema` it may first give one `gex sync run`, which brings the
  store to this version of gex.
- It wakes a person when `needs_a_person` is `true`, and when a value of
  `state`, of `next_action` or of the `kind` of `error` is one it does not
  know.
- It gives no `gex sync run` and no `gex sync verify` before a wait of
  more than an hour that NZGD asked for has passed. It reads
  `nzgd_wait_until`, the latest end of such a wait, read from every stop
  since the last run that ended as done, and compares it with its own
  clock: status reads no clock. Such a wait alone does not make
  `needs_a_person` true. It remembers the latest end of a wait that it
  has read, and gives no command before that time, even if a later status
  shows the wait no longer: a store that was replaced, or a status that
  cannot be read, must not hide a wait. It wakes a person when
  `nzgd_wait_unknown` is `true`: no clock can show the end of a wait that
  NZGD asked for. The person finds out from NZGD what is wrong, then
  gives a `gex sync run`; once a run has ended as done, the key is false
  again.
- It wakes a person when `runs_since_last_done` reaches 3, or when
  `last_done.ended_at` is older than the longest time that the mirror may
  be out of date: each of those runs may have stopped by itself, but a
  stop that lasts needs a person. Those who run the program must choose
  that time, such as three times the time between two runs: a run that
  stops at its fetch each night is taken up as the same run, so
  `runs_since_last_done` does not grow, and only the age of
  `last_done.ended_at` tells. A run given with `--plan-only` counts among
  the 3 too: where a person gave several plans in a row, the person woken
  may pass over it.
- When a `gex sync run` exits with a status other than 0 and leaves
  `run.name`, `run.phase` and `run.stopped_at` as they were, it reads
  status once more. If status shows a holder (`working_now` is `true`, or
  `readers` is not empty or is `null`, which counts as a reader that may be
  there), it tries again later; if no holder shows, or the same happens
  three times in a row, it wakes a person.
- It waits and tries again later while `readers` is not empty, and it
  tells that a build is due by `mirror`.
- `gex sync run` exits with 0 also when some files were not fetched: the
  next run fetches them. A step of a build exits with 1 for a refusal and
  for a crash alike.

### Checking held files against NZGD's file store

Step by step: a verify that was refused, in
[Recover a stopped sync](docs/tasks/recover-a-stopped-sync.md#gex-sync-verify-was-refused).

A file adopted from a folder held before the sync (by an earlier version
of the package) was never checked against the copy NZGD's file store
serves (a file a run fetches is checked as it comes).
`gex sync verify` checks them:

```bash
gex sync verify my-workspace                  # the whole pass
gex sync verify my-workspace --records 2000   # at most 2,000 records in this call
```

It makes one pass, in order of id, over the listed records of the
configured `types` that hold a file never checked: one request to the API
for each record's links, and a `HEAD` for each such file, which gives the
blob's length and, for most data files but not for PDFs, its MD5. A file
of the blob's length and MD5 is the same: the store notes when it was
checked, and the blob's ETag. A PDF of the size NZGD lists whose blob is
of another length is the report as it was uploaded (NZGD wrote its PDFs
anew in November 2024): it is passed by, and noted. Any other file
differs, and is only marked: its copy stays where it is, and the next
`gex sync run` takes it to the archive and fetches the file anew.
`--replace-uploads` marks the uploads as they were too, asking again for
the records of those passed by before, so that the next run replaces them
with NZGD's own; it holds from where the pass stands, so a verify taken up
with it reaches the uploads passed by earlier in that pass only in the next
pass. A record whose links NZGD does not give, or a file whose
blob it does not give or whose copy is missing, is noted and passed by: it
stays unchecked, for the next pass; so is a record whose links NZGD
refuses while it answers the count. A record whose requests fail for good
(ten failures in a row, or no answer) stops a verify once: the next call
passes it by, and its files stay unchecked, for the next pass. A key
refused for everything, a request to slow down that stops the client, or a
request that cannot be sent stops every call until it is fixed or NZGD
answers again. Where NZGD asks a verify to wait more than an hour, the
verify stops in words that give the seconds, as a run does, and the wait
holds for both commands: give neither `gex sync verify` nor `gex sync run`
before it has passed, since the store holds back for an hour only.
`gex sync status` names the time the wait ends, and
[What status cannot see](#what-status-cannot-see) says when its lines
name it no longer. A verify changes nothing in the mirror, the archive or
`staging/`.

All of NZGD is some 100,000 records: about 33 hours of requests at the
API's limit (the file store's HEADs are not counted). A verify can be
stopped anywhere: the next `gex sync verify` takes it up, whatever its
age, and goes on after the last record checked (a record stopped in the
middle is asked for again, but not its files already checked);
`--records N` ends a call after N records. Once no record is left the
verify ends as done, and the next one begins a new pass. A verify is taken
up only under the types it began with: given from a workspace of other
`types`, `gex sync verify` is refused, asking nothing, in one line that
names the verify's types, how far it is (the records checked, the last
one) and the two ways on: the command given from a workspace of its types,
or

```bash
gex sync verify my-workspace --abandon
```

which ends the verify as stopped (`abandoned by hand`), with no key and no
request, at any point (a verify moves nothing): what it marked to fetch
stays marked, and the next `gex sync verify` begins a new pass, of the
configured types. `--abandon` is given alone. A verify prints one
line: the records and files checked, what was found, what is left
unchecked (the files not had, and those of the records whose links were
not had), the types of its records, and its report,
`state/runs/<verify>/report.txt`: how the verify
stands and what the next does; the records checked and those whose links
were not had; the files gone through, the same, the uploads passed by,
those marked to fetch and those not had, each counted once however often a
stop had it asked again, a file for what was last found of it (one not had,
then checked by a later call, is checked); and every event (the records checked, the files
found the same and the uploads passed by are counted, not listed). Its log
is `run.log` beside it.

A verify holds the source's lock alone, as a run does. It is refused while
a `gex sync run`, or an adoption begun by an earlier version of the
package, has not ended, at whatever phase; a run is not held back by a
verify that has not ended, and the verify goes on after it.

### The bot: `gex bot`

```bash
gex bot run "<bot folder>/bot.toml"      # one firing, as the timer gives it
gex bot status "<bot folder>/bot.toml"   # lines for a person
gex bot status "<bot folder>/bot.toml" --json   # one JSON object, for a program
gex bot resume "<bot folder>/bot.toml"   # after a person has looked
gex bot tell "<bot folder>/bot.toml"     # one message in Slack, after a firing
gex bot tell "<bot folder>/bot.toml" --test   # a test message
```

The bot is a program that a timer starts once a week, with no person at the
screen. One start is a *firing*: the bot runs the sync by the rules of
[How the sync stands](#how-the-sync-stands-gex-sync-status), and after a run
that ended as done it builds a new version of the databases, if one is due,
checks it, and puts it up on the team's storage. When it cannot go on safely
it writes a note, ends with status 1, and starts nothing again until a person
gives `gex bot resume`; it never mends anything, removes nothing on the storage
(on the machine only its own temporary files: the list of a copy, a staged
folder that failed, and a file that ends in `.part`), and never gives
`--first-build`, `--allow-mass-retirement`, `--allow-large-plan` or
`--abandon`.

The four commands each take the settings file `bot.toml`, which lies in the
bot's own folder. They take no other option, but `--json` of `gex bot status`
and `--test` of `gex bot tell`.

- `gex bot run` does one firing. Before it reads the settings, it takes the
  API key out of the environment variable `NZGD_API_KEY`, and gives the key
  to the sync run only: every other child has an environment without it. This
  guards against a leak by chance (a step that logs its environment, a crash
  report); it is not a wall against code that a harmful source file might make
  a step run, because such code runs as the bot's account, which can read the
  key file. It holds the bot's `lock` alone, without waiting. It writes its log to
  `log/<its start>.log` in the bot's folder. Exit status 0: the firing
  ended well or quietly (for example a build was not due, NZGD asked for a
  wait, another firing holds the lock, or a first upload failed and the next
  firing takes it up). Exit status 1: a person is needed (the note is there, or the
  firing wrote it), or `bot.toml` or the memory cannot be read, with one line
  `Error: ...` in the last two cases. Exit status 1 is also what an error that
  the bot does not know gives: the bot writes the note first (with the name of
  the error's class only, never its words, which can name a path), and then
  raises the same error again, so that the journal keeps the traceback. The
  next firing only counts. The traceback of a step (a child that the bot started) is in the log
  of the firing, in `log/`; the traceback of the bot itself is in the journal of
  its service (`journalctl -u gex-bot.service`). Exit status 143: the bot was told to
  stop (SIGTERM, SIGINT or SIGHUP); the firing ended after the child that
  runs, and wrote no note.
- `gex bot status` says how the bot stands: whether it waits for a person,
  and why (the note's reason, the state of the sync, the words that the
  package said, and the page to read); the last firing; the last version that
  is up; a version that is not yet up, or a `latest` that is behind, with the
  tries that failed; a wait that NZGD asked for and its end; how many firings
  in a row another command held the lock; who gave the last `gex bot resume`
  and when; whether the next run is let past the stops by count and by age;
  and whether the key file and the file of the Slack address are `set`,
  `not set`, or `not for you to read`. It writes nothing, starts no child and
  needs no key. It never opens either file: it asks the file system for its
  size only, and never shows a value of the key or the address. Exit status 0
  whatever the bot stands in; 1, with one line `Error: ...`, if `bot.toml` or
  the memory cannot be read.
- `gex bot resume` takes away the note `NEEDS_A_PERSON`, after a person has
  read it and mended its cause. It notes who gave it (the account named in
  `SUDO_USER`, else the account's own name) and when, sets the counts of
  waiting and held firings to 0, and lets the next run that the bot gives go past
  the stops by count and by age (the limits `runs_not_done` and
  `days_without_a_done_run`), once: the firing takes the mark away right before
  it gives that run. Every other stop holds as before, a wait that NZGD asked
  for above all. It says that the next firing goes on. It gives no run and
  starts no child. It holds the bot's `lock`: while a firing
  works it is refused, with exit status 1 and one line `Error: ...`. Where
  no note is there, it says so and writes nothing; exit status 0.
- `gex bot tell` posts one message in Slack about how the last firing ended.
  The service starts it after each firing (the line `ExecStopPost` of
  `gex-bot.service`), also when the firing crashed. Its first act is to take
  the API key out of the environment, as `gex bot run` does. It reads the
  memory and the note, and the variable `SERVICE_RESULT` that systemd gives
  it, and chooses one message: all is well, a new version is up, the bot needs
  a person, the bot was told to stop, the bot left something for its next
  start, or the bot ended with an error it did not expect. It posts nothing
  where no firing ended just now. The message holds no file name, no
  path and no word of the package's own output (the note's `words`), and has
  at most 1,500 characters. The address of the channel, an incoming webhook of
  Slack, is the one line of `secret/slack_webhook`; it is never shown, logged
  or put in a message. It starts no child, takes no lock and writes no file.
  A request has a limit of 10 seconds and follows no redirect; it is tried
  three times at most (after 5 and 30 seconds) for a network error, HTTP 429
  and HTTP 5xx. Without `--test`, exit status 0 always: one line says what
  went wrong (for example that there is no address), so that the result of
  the service stays what the firing gave. With `--test` it posts `A test
  message from the bot of geotech_extract: the messages work.`; exit status 0
  if Slack took it, 1, with one line `Error: ...`, if not or if there is no
  address. [Messages in Slack](docs/the-bot.md#messages-in-slack) says what
  each message means. If the file `slack_mention` is in the bot's folder (one
  Slack member id on each line, `#` for a comment, ten at most), the messages
  that need a person (a person is needed or is still needed, an unexpected
  error, the settings or the memory cannot be read) begin with a mention of
  each of those people. No other message names anyone, and a text of the memory
  never can. A file of a wrong form never stops a message: it says that it
  names no one. With `--test`, the test message names the people too, and a
  wrong file gives status 1 and posts nothing.

The bot's folder holds these files:

| File | Who writes it |
| --- | --- |
| `bot.toml` | A person. The bot reads it and never writes it. |
| `state.json` | The bot: what it remembers. It is written during a firing too (for example after each status read, after a copy to the storage, and before the first step of a build), not only at the end. `gex bot resume` writes it too. |
| `copy-list-<time>-<letters>.txt` | The bot: the list of the files that one copy to the storage takes. It holds file names, and only the bot can read it. It is there only while a copy runs; the next copy removes one that a kill left. |
| `NEEDS_A_PERSON` | The bot, when a person is needed. `gex bot resume` takes it away. |
| `lock`, `lock.holders/` | `gex bot run` and `gex bot resume`, while they work: the lock, and beside it a note of who holds it. |
| `log/` | `gex bot run`: the log of each firing, `<its start>.log`. |
| `slack_mention` | A person, if the group wants people named in Slack: one Slack member id on each line. It is not a secret. `gex bot tell` reads it. |
| `secret/nzgd.env` | A person: the line `NZGD_API_KEY=...`. The bot's service reads it into the environment. `gex bot status` never opens it. |
| `secret/slack_webhook` | A person, if the group wants messages in Slack: the address of an incoming webhook, alone on one line. `gex bot tell` reads it. `gex bot status` never opens it. |

The keys of `gex bot status --json`. The object always holds every key; what is
not there is `null`:

- `format`: 1.
- `waits_for_a_person`: `true` if the note is there.
- `note`: the note, or `null`. It holds `at`, `reason`, `state`, `words` and `read`.
- `last_firing`: the last firing, or `null`. It holds `began`, `ended`, `did` and `exit_status`.
- `last_version`: the last version that is up, or `null`. It holds `name`, `workspace` and `uploaded_at`.
- `not_yet_up`: a version that is built and not yet up, or `null`. It holds `workspace`, `name`, `tries` and `began` (true if the bot made sure that the folder was not on the storage, and so may have written into it).
- `latest_behind`: a version that is up while `latest` is not yet equal to it, or `null`. It holds `workspace`, `name`, `tries` and `began`, as `not_yet_up` does.
- `wait_until`: the end of a wait that NZGD asked for, in UTC, or `null`.
- `firings_held`: firings in a row that another command held the lock.
- `firings_waiting`: firings since the note was written.
- `resumed`: who gave the last `gex bot resume`, or `null`. It holds `by` and `at`.
- `one_run_allowed`: `true` after `gex bot resume`, until the bot gives its next run: that run is let past the stops by count and by age.
- `storage_copy`: the storage copy of the mirror, or `null` where `bot.toml` sets no `mirror_copy`. It holds `through` (the name of the last run whose moves are copied) and `tries` (failed tries in a row).
- `key_file`: `set`, `not set` or `not for you to read`.
- `slack_address`: the same words, for `secret/slack_webhook`.

The page for the person who looks after the bot is [The bot](docs/the-bot.md):
what it did, what to do when it stopped, new code, and the set-up.

## The databases

Step by step: which files to hand over, and which never leave the group, in
[Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md#what-to-hand-over-and-what-never-leaves-the-group).

`gex build-db` and `gex curate` write three SQLite files into `databases/`.
They are of one build: `build_info.build_id` is the same in each. In
practice two builds never share a build id (it holds the time of the
build to the microsecond, a random number and the commit: see
[build](docs/glossary.md#build)), so compare the whole id. Each is
written under a temporary name (`<name>.<16 hex>.part`) and takes its own
name only when it is whole. A command killed outright cleans nothing up,
and leaves that file and its journal: `gex build-db` removes what is left
so of `as_extracted.db` and `site_context.db`, once the refusals that need
no work have passed, and `gex curate` what is left so of its own files.
Neither removes another file, nor a folder of such a name.

- `curated.db` has one row for each physical test: a sounding (`cpt`, with
  its readings in `cpt_reading`), a borehole (`borehole`, with `spt_test`,
  `soil_layer`, `soil_layer_type` and `density_layer`), a measured
  velocity profile (`velocity_profile`, `velocity_reading`) and a flat
  dilatometer test (`dilatometer`, `dilatometer_reading`), each under its
  record (`record`). But some tests stand twice: a velocity
  profile or a dilatometer test that two records hold
  (`reports/curation/not_merged.csv` lists each), and the few copies of a
  sounding or a borehole that the page on curation names, in [What it
  cannot do](docs/methods/curation.md#what-it-cannot-do). This is the
  database to use. Hand over `curated.db` with `site_context.db`, or the
  one file `combined.db` (below) that holds both, once SQLite's own check
  has found each file sound (check 5 of
  [How to check the
  result](docs/tasks/run-a-sync-and-a-build.md#how-to-check-the-result)).
- `as_extracted.db` holds every reading of every file, before anything was
  merged or left out, under the same ids. It is there to check a decision.
- `site_context.db` holds the names of each record's place
  (`record_place_name`) and the value of each model at it (`model`,
  `record_model_value`, and the view `record_model_values` with a column for
  each model). It joins to the others by `record_id`.

`gex combine` makes one file of the curated database and the site context
(`databases/combined.db`, or the file given with `--output`). It holds the
tables of both, with the site context's rows of the records that
`curated.db` holds: it is the curated database to use, in one file with its
site context, for whoever wants one file. It never writes over a file.

Each file describes itself. `data_dictionary` has the unit and a sentence
for every column, `vocabulary` lists every word that a column of words can
hold with its meaning, and `build_info` says which build the file is of and
with which settings it was made:

```sql
SELECT column_name, unit, description
FROM data_dictionary
WHERE table_name = 'spt_test';
```

`build_info.git_commit` is the commit of the package that built the file.
Where the checkout it was built from had changes not committed (to a file
that git tracks, staged or not), `(uncommitted changes)` follows it: the
code that ran is not that commit's. `curation_run.git_commit` and the
`vs30_run.git_commit` of the Vs30 estimates are marked so too. Where the
record index or a result of the extraction that the build took was made by
another commit, or from a checkout with changes, as their statements say,
`(results not made by this commit)` follows the commit of the build; both
marks together are `(uncommitted changes; results not made by this
commit)`. The statements in the workspace's `results/statements/` say which
step was made by which. The package writes the first mark since its
commit of 2026-12-04T21:31Z, the second since its commit of
2026-12-04T21:50Z: a bare commit older than these, as in any database
built before then (its `built_at`; one curated or combined since among
them), says nothing of its checkout. `package_version` does not tell which:
it is fixed when the environment is installed. The `build_info`
of `vs30_estimates.db` is the Vs30 run's own stamp, as `vs30_run` is: it
can carry `(uncommitted changes)`, never the build's second mark.

Which code made a database is told in one of two ways. Where `gex` ran from
a checkout (or from a copy made by git archive), `git_commit` is the
exact commit, and `package_version` is fixed when the environment is
installed, so it can be out of date. A checkout is never given a release,
whatever its version says. Where `gex` ran as an installed release (a
version with no `.dev`, no `+` and not `0.0.0`, in a folder with no
`pyproject.toml`), `package_version` is exact, and `git_commit` holds `v`
and that version, such as v1.0.0: the name of the release's tag in the
repository, and a tag names a commit. An installed copy that is no release
(a development version, say) gives `unknown`. The last part of
`build_info.build_id` is then the whole of v1.0.0, not its first seven
characters.

The two also tell which libraries built a database. A clone installs the
version of each library that the lock file of its commit names. An
installed copy has the versions that were newest when it was installed,
and the release does not fix them. So only a build from a clone, at the
same commit, can be made again with the same libraries.

A missing value is an empty cell; no number or word stands for it. Depths
are metres below the ground. A record is known by its `source` and its
number there (`source_record_id`, as text).

### Ids

Step by step, in Run a sync and a build: a registry of ids that is
[missing](docs/tasks/run-a-sync-and-a-build.md#the-registry-of-ids-is-missing), or that
[disagrees](docs/tasks/run-a-sync-and-a-build.md#the-registry-of-ids-at-path-disagrees-with-the-database-at-path)
with a database.

Every record, sounding, borehole reading, velocity profile and dilatometer
test has an id that it keeps from one build to the next, in both databases:
records from 10,000,001, soundings from 20,000,001, boreholes from
30,000,001, velocity profiles from 40,000,001 and dilatometer tests from
50,000,001. The ids are kept in a registry, which each build reads and
extends: the workspace's own `state/id_registry.db`, or, in a workspace
whose `[source]` sets `root`, the source's `<root>/<name>/state/id_registry.db`
(`id_registry` names another). Every build of a source shares the root's
registry. So a build of only a part of the source (some types, some
records) must name a registry of its own in `id_registry`: once the shared
registry holds the ids of the rest of the source, such a build is refused
for retiring them (more than one in twenty of the ids of a kind), and, were
that let through, it would mark the rest of the source's ids as retired.

Every registry, wherever it is and however it is named, is held by one
command at a time: while `gex build-db` or `gex restore-registry` holds its
lock (the file beside it of its name with `.lock`: `state/id_registry.lock`
beside `state/id_registry.db`), another is refused with the name of the one
that holds it, and writes nothing; one that is refused for what needs no
lock (below) is refused before it, in words of its own, whoever holds it.
So two workspaces that reach one
registry (through a root, by naming it, or one keeping it in its own
`state/`) refuse each other. A place of the registry that holds a folder,
or a file that is not a registry, is refused in one line that names the
setting and the path. A build refused for what needs no lock (no registry
without `--first-build`, one with it, such a place, or the workspace's own
registry passed by) makes nothing, not the lock nor its folder.
A registry that this account cannot write is refused too, at once, before
any work, in one line that names it and the way out: the registry, its
folder, its lock or the folder of its lock's notes, of those that are
there. A build writes the registry at its end, and it would otherwise fail
there. `gex restore-registry` is refused in the same way. The way out
depends on the registry. The shared one (under `root`, or one that
`id_registry` names outside the workspace) is written only by the account
that runs the shared builds, which must own it: see the entry
[`Permission denied` under `<root>/nzgd/state`](docs/tasks/run-a-sync-and-a-build.md#permission-denied-under-rootnzgdstate).
An account that may read the data folder of another, and not write in it,
numbers with a copy of the registry in a workspace of its own, which
`id_registry` names:
[A workspace of your own on the shared data](docs/tasks/a-workspace-of-your-own.md)
shows how, and the words of `gex build-db` say so. A workspace's own
registry is written by the account that owns it.

- The first build, which begins the registry, is told that it is the first:
  `gex build-db my-workspace --first-build`. Give the option only where no
  registry was ever made for these data: the practice workspace, a new set
  of data, or the first build of part of NZGD with a new registry of its
  own, set under `id_registry` before it (never a copy of the shared
  registry). Every later build needs the
  registry of the build before it and is refused without it, because it
  would give every reading another id. Never give the option only because
  a build said that no registry is there: the registry may be lost, or the
  configuration may name the wrong place. Every build, a first one or not, is
  refused while the workspace's own `state/id_registry.db` is there and
  another registry is in use (under the root, or named): move the
  workspace's registry to the place in use if none is there and its ids are
  to go on, or out of its `state/` if the one there is the one to number
  with.
- A copy of the registry is in `as_extracted.db` and in `curated.db`
  (`id_registry`), and so in `combined.db` and `combined_with_vs30.db`,
  which are made from `curated.db`. A registry that was lost is made again from the first
  with `gex restore-registry`, which names the registry it made by its full
  path. Where no `as_extracted.db` is left, a copy of `curated.db` under that
  name serves: [The registry of ids is missing](docs/tasks/run-a-sync-and-a-build.md#the-registry-of-ids-is-missing)
  says how. It is run in the workspace of the last build made with the
  registry: the database of an older one lacks the ids given since, which a
  build would then give a second time. It is refused, as every `gex
  build-db` is, while the workspace's
  own `state/id_registry.db` is there and another registry is in use.
- A build beside a database first compares the registry with the copy in
  the database. A registry ahead of the database (a later build, in this
  workspace or in another that shares the registry, gave ids since or
  renamed a reading) is the one to number with, and the build goes on. A
  registry behind it (it lacks ids that the database holds: an earlier file
  of it was put back) is refused, with the advice to make it again from the
  as-extracted database of the last build made with it. A registry that
  disagrees with the database (it gives an id of the database to another
  reading, also an id that another build gave to another file of the same
  record: a renamed reading keeps the build that gave its id), or is behind
  it and ahead of it at once, is refused, and no command is named, as none is
  safe in every case. The words name the ids (kind and id). Where each of
  them is a reading that a later build made with the registry renamed, its
  old name given to a new reading since (the registry knows the name under
  another id, and the id under another name as given by the same build),
  and the registry lacks no id of the database, this workspace's results are
  older than that build's source files: the words say so and, only if the
  registry is the one every build of this data has used, never lost, put
  back, copied or made again from a database since this database was built
  (which the code cannot check), to extract again from the source files as
  they are now and set the older database aside before building; whoever
  cannot say so takes no step and looks at the ids by hand. Otherwise they
  say that the registry and the databases built with it have to be looked at
  by hand, and name no step: set aside, the database would let a build give
  its ids to other readings.
- An id whose reading a build no longer has is retired (`retired_id`, with
  the reason) and never given to another reading: the same reading takes it
  again if a later build has it again, under its old key or renamed with
  the same readings. A build that would retire more than one in twenty of
  the ids of a kind is refused, since so many readings gone at once mean
  extraction results that are not whole;
  `--allow-mass-retirement` lets it through. That is right only when those
  readings have truly left the source: the readings the build does not find
  leave its databases, and their ids are listed as retired. What a build
  would retire is counted of the ids that the last build held, also where
  that build let go of more ids than it held. The last build is the one
  known to have come after the others, whatever the clocks said: a build
  that last held an id another gave came after it. Of builds that never held
  each other's ids, it is the latest by its id, which begins with the time
  of the build.
  Where the registry holds two builds each before the other (only a
  registry edited by hand, or two made one, can), its order is not used:
  the latest build id of all is the last build.

### What curation decides

Step by step: why curation decided something about a test, in
[Trace a value](docs/tasks/trace-a-value.md#9-a-decision-of-curation).

`gex curate` makes `curated.db` of `as_extracted.db` and records every
decision in a table, so each can be looked up by the id it concerns. Run it
again after every `gex build-db`: the commands refuse to put together
databases of two builds. A run writes `curated.db` and its reports under
temporary names and puts them in place together once all are written; the
name `curated.db` holds a whole database at every moment. The database a run
replaces is kept aside under a second name while the new one takes its
place: a second link to the same file, or, on a file system that makes no
hard links, a copy, for which the run needs room for one more copy of the
database at that moment. A run that fails
with an error (a full disk) leaves the database and the reports that were
there. A run that is killed while it puts them in place can leave the new
database beside reports of the run before; what a killed run leaves under
its temporary names goes with the next run, which removes it at its start.

- A sounding whose depth, cone resistance or sleeve friction is one constant
  value is left out as a broken extraction (`rejected_test`, and
  `rejected_record` for a record that then has nothing). A pore pressure
  that is one constant value was not measured: it is emptied and the
  sounding kept (`emptied_channel`).
- The sheets and files of one record that hold the same sounding are one
  sounding (`merged_test`, rule `same sounding in one record`): a copy is
  folded into the sounding that stands only where its own readings match
  that sounding's and its depths lie within that sounding's; a copy that
  matches only another copy stands, since the copy that joins the two may
  hold only the part where they agree. The values
  read beside the trace are chosen among them, and among the sheets of
  values weighed with the sounding (below), as they are chosen among the
  findings of a record: by kind (a level measured, then derived, then
  stated), a predrill
  depth that the sounding's trace does not contradict, then a 0, then a
  depth that the trace contradicts (below), an area ratio
  stated by name before the factor of a logging program, a reason under a
  label of its own before one in a remark and either before a target depth
  that was not reached (each value ranked by the labels of the findings
  that hold it); then the sheet that holds the trace, then the value most
  sheets hold, then the first sheet. A sounding into which the copy of a
  merged record is folded (below) keeps what it states, a predrill depth
  of 0 too, and takes from the copy only a value it states none of. After
  that a sounding that states none of a value takes it only from copies of
  itself, where they do not disagree: from a copy that stands beside it
  (one of the two reaches deeper than the other), and, in a record that
  holds one sounding, from the record's sheets of values that are left (of
  a file without a sounding that stands, or tied to a sounding that does
  not stand). It never takes a value of another sounding of its record,
  nor of a sheet of values left where the record holds
  several soundings: a predrill depth, a reason, a collapse depth, a level
  and an area ratio belong to one push. The pass within a record weighs a
  sheet of values of a file that holds soundings with one sounding of that
  file: the one its name ties it to, where it ties to exactly one, else the
  first sounding of the file that stands. The name is cut into tokens at
  every character that is not an ASCII letter or digit. A token of up to
  6 letters, then 1 to 4 digits, then at most one letter (`02`, `3A`,
  `CPTU001B`,
  `HN22`) is a label: it counts as its letters in lower case (none where
  they are a generic word), its number without leading zeros and its last
  letter in lower case (`CPTU001B` gives `1b`); one led by `sheet`
  (`Sheet2`, Excel's own name of a sheet) is dropped. Any other token is a
  word, in lower case, dropped where it is generic; a single letter is kept
  ("402 B Header" gives "402" and "b"). The generic words
  (`GENERIC_WORDS` of `geotech_extract/curate/ties.py`) are `page cover
  presentation cone zero zeroes zeros log bore general header headers cpt
  cptu scpt scptu details detail description point data raw dileneated
  delineated test tests with averages info information summary sheet the
  of and for`. A sheet whose name leaves nothing ties to nothing;
  otherwise it ties to the soundings of its file (of its record, those the
  quality filter rejects too) whose names leave the same, or, where none
  does, those whose names leave that and more, and it is tied where that
  gives exactly one: `General (CPT02a)`
  to `Test (CPT02a)`, `402 Header` to `402 Data` and not to `402 B Data`,
  but `Bore Log` and `Header` to none, and `HN22_0012 Header` to none
  beside three soundings `HN22_0012 (B3_01)`, `(B3_03)` and `(B3_06)`. A
  tied sheet goes with its sounding where that is folded into a copy. A
  sheet tied to a sounding that the quality filter rejects goes to no
  sounding that stands: it is left, as the sheets of values of a file
  whose only sounding is rejected are; its predrill depth is judged by the
  rejected sounding's trace, and only in a record left with one sounding
  does that sounding take from it a value it states none of. The rule
  reads names, not cells: a sheet of values that holds the values of
  several soundings side by side or row by row is still read as one
  statement and goes to one sounding, and a lower push of a hole (such as
  `CPTU001B` beside `CPTU001`) does not take the hole's water level from
  the sheet of the top push. A sheet that names no push goes to the first
  sounding of its file that stands in the order of the source, whichever
  push that is: beside `402 B Data` and `402 Data`, which sorts after it,
  a `Header` goes to `402 B Data`.
  A sounding's trace contradicts a stated predrill depth where at least
  half of its readings more than 0.1 m above the depth (of those with a
  cone resistance) read more than 1 MPa, firm ground where a hole should
  be, or where its deepest reading does not reach 0.1 m below the depth. A
  trace with no reading above the depth, with weak or little resistance
  above it (an open hole, loose fill), or with no cone resistance there,
  does not contradict it. A sheet that itself states a 0 and a depth is
  judged by its own trace, and a sheet of values by the sounding of its
  file it is weighed with (the one its name ties it to, whether it stands
  or not, else the first of the file that stands, or the first of the file
  where none stands), else by its record's only sounding; with no trace to
  judge by, a depth is taken before a 0. The rule drops no depth: a
  contradicted depth is kept where no 0 and no depth the trace does not
  contradict is stated beside it. The reader of the values still takes a
  depth before a 0, as it has no trace when it chooses: `as_extracted.db`
  holds its choice, and curation chooses again with the trace.
  `reports/curation/value_conflicts.csv`
  lists each value that copies of a sounding, or the sheets of a sounding
  and its record, state differently: the record, the column, the values,
  the sounding (`cpt_id`; empty where no sounding is given the value),
  each value with the file and the sheet that state it (`sheets`), the
  value kept (`kept`; empty where none is given) and why (`why`). A row's
  sounding is one that stands, under the record that holds it, and `kept`
  is the value it holds: where the copies of a record chose a value and a
  merge then folded their sounding into another record's, their row is of
  the sounding that stands, with the value it keeps (and, where that is
  not the one their copies chose, the reason that a sounding keeps what it
  states); the merge's own row gives the copy's value beside it. A sheet
  that states a 0 and a depth itself and whose own value curation chooses
  again by the trace has a row of its own: of a sheet of values, it names
  the sounding the sheet gives the value to. Where the trace decided, `why`
  says how it contradicts the depth set aside: it reads firm ground above
  it, or it ends above it.
- The AGS file and the PDF log of a borehole record are two readings of one
  borehole (`merged_test`, rule `AGS and PDF of one borehole`). The borehole
  takes its tests, its soil layers and each of its other parts from the
  first reading that has them, the AGS file before the PDF;
  `spt_source_file` and `soil_source_file` say which. Its terms of density
  (`density_layer`) can so come from another reading than its soil layers,
  and may then pair with none of them by depth.
  `reports/curation/borehole_readings_apart.csv` lists the boreholes whose
  two readings give tests more than 0.5 m apart.
- Two records that hold the same test are one investigation: one of them
  stands and the other keeps its row and points at it
  (`record.merged_into_record_id`, and `merged_record` with the rule and the
  distance between the two). CPT records with the same trace are merged
  wherever they are, also where one of them folded that trace, as a copy,
  into another of its soundings (the evidence then names the copy,
  `folded_copies`). Two borehole records are merged when their SPT readings
  are the same, they are no more than 1 km apart, they share at least two
  readings, and their names are not those of different boreholes (`BH04` and
  `BH05`). A refused test is a reading at its depth, compared by the cells
  the file writes of it (`50+` and `50+`), so never the same as a count
  written as one (`50+` and 50); what the cells do not show is not compared
  (an AGS test refused in 175 mm whose cells equal those of a test with no
  penetration given is the same test to this pass). A result in words that
  is no refusal is no reading. (Where
  near-identical readings are compared, below, a refused test takes part
  by its figure.) Pairs with the same readings that
  are not merged are listed, with the reason, in
  `reports/curation/not_merged.csv`. Records close together
  whose traces are nearly the same are merged too (rule `near-identical
  readings`), unless their investigations ended more than 90 days apart.
  Borehole records named as different boreholes are not merged so, nor is
  a group of records joined by such likeness in which any two are (a record
  that could be either of two boreholes is neither, as with identical
  readings).
  Two traces are nearly the same, here and within a record, where the root
  mean square differences of their channels, each weighed against the
  channel's mean size, add up to less than `trace_score_max`. A sleeve
  friction or a pore pressure in which every difference between the two
  is at most half the coarser of their resolutions (the smallest step
  between two of a trace's values, where it holds at least ten distinct
  values and every one is a whole number of that step: one export rounds
  what the other writes finer) counts nothing; the cone resistance always
  counts. Two logs of SPT tests are compared test against test: paired by
  depth, one to one and
  the nearest first, within 0.25 m, and never interpolated between tests;
  every test that holds a number within the depths both logs reach must
  have its partner, and at least two tests must pair; a refused test takes
  part by the figure its file writes (the 50 of `50+`), as a number within
  the tolerance. The pairs are then scored against `trace_score_max` as two
  traces are. Logs whose pairs hold one and the same value in every column
  compared (refusals at 50 at two depths, counts of 0) are not matched: any
  two holes side by side could give that.
- A velocity profile follows its record through a merge, and a copy of a
  profile is folded like a copy of a sounding. Of a profile that a workbook
  and an AGS file both give, the workbook's stands.
- A dilatometer test follows its record through a merge too. The same test
  in two files of a record, or in a record and one merged into it, is one
  test (`merged_test`, rule `same dilatometer test in one record` or `same
  test in a merged record`): two tests are the same if every reading of
  them is (depth, A, B, C, p0, p1, p2), and the one read from a file of the
  investigation stands before one read from an AGS file. No dilatometer
  test is left out for its data, and no two records are merged because
  their dilatometer tests are alike. A record that holds nothing but a
  dilatometer test or a velocity profile is a record with data.
- Where two records hold the same velocity profile or the same dilatometer
  test, both stand, since no record is merged for these kinds of test: a
  count of the profiles or tests of the database takes such a one twice.
  Each pair is listed in `reports/curation/not_merged.csv` (kind
  `velocity_profile` or `dilatometer`, reason `records are not merged for
  this kind of test`).

The thresholds are under `[parameters.curation]` and are recorded with each
run in `curation_run`.

### Reading the databases

The read module returns pandas tables under the names of the database, and
follows a merged record or a folded copy to the row that holds the data:

```python
from geotech_extract import read

con = read.open_database("databases/curated.db", "databases/site_context.db")
read.soundings(con)  # every sounding with its record
read.cpt_readings(con, source_record_id=1)  # the readings of a record's soundings
read.spt_tests(con, source_record_id=3)
read.findings(
    con, cpt_id=20000001
)  # the CPT findings of its record, and which were chosen
read.velocity_profiles(con)  # every velocity profile with its record
read.velocity_readings(con, source_record_id=6)
read.dilatometer_tests(con)  # every dilatometer test with its record
read.dilatometer_readings(con, source_record_id=7)  # depth, A, B, C, p0, p1, p2
read.findings(con, dilatometer_id=50000001)  # the dilatometer findings of its record
read.resolve(con, "cpt", 20000002)  # what became of an id
read.place_names(con)
read.model_values(con)
```

An id is asked as of its kind: one in the range of the ids of another kind
(a sounding's id asked as a borehole's) is refused with the kind whose range
it is in, and `read.resolve` says `unknown` only of an id of the kind asked
that was never given. The number of a record may be given as text or as a
number of any kind (`2`, `2.0`, `"2"`, `"2.0"`). A database without
`build_info`, such as the one file of the old layout of the releases up to
v0.9.0, is refused with words that say so: the old one is read with SQL, and
[docs/migrating-from-the-old-shape.md](docs/migrating-from-the-old-shape.md)
says where each of its tables went.

In SQL a merged record is followed through
`COALESCE(merged_into_record_id, record_id)`:

```sql
SELECT c.cpt_id, m.depth_m, m.qc_mpa, m.fs_mpa, m.u2_mpa
FROM record r
JOIN cpt c ON c.record_id = COALESCE(r.merged_into_record_id, r.record_id)
JOIN cpt_reading m ON m.cpt_id = c.cpt_id
WHERE r.source_record_id = '1'
ORDER BY c.cpt_id, m.reading_number;
```

### Vs30 estimates (optional)

`gex vs30` estimates Vs30, the time-averaged shear-wave velocity of the top
30 m, for every sounding of `curated.db` and every borehole with SPT tests:
by seven published correlations of CPT to Vs and two of SPT to Vs, each with
three published ways of making Vs30 of a profile of Vs. Each of the nine
correlations and the three ways was checked against its paper, or, for
McGann et al. (2015), against its authors' own report. The unit weight of a
CPT reading, from which the stresses that four of the CPT correlations take
are made, follows Robertson and Cabal (2010) and was checked against
secondary sources only, as was the soil behaviour type index of Robertson
and Wride (1998) that Andrus et al. (2007) take: neither paper was seen.
The estimates are not part of the published database. They go to a file of
their own, `databases/vs30_estimates.db`, of the build of `curated.db`;
`gex combine --with-vs30` puts them in one file with the tests,
`databases/combined_with_vs30.db` (never under the name `combined.db`),
which `read.open_database` opens as it opens a combined file. The estimates
are of the curated database as it was when they were made: after
`gex curate` is run again, `gex combine --with-vs30` refuses them until
`gex vs30` is run again.

```bash
gex vs30 my-workspace                  # databases/vs30_estimates.db
gex combine my-workspace --with-vs30   # databases/combined_with_vs30.db
```

The estimates of one sounding or borehole are not interchangeable, and they
are not blended into one. Two of the seven CPT correlations were fitted to
the soils of one place each: McGann et al. (2018) to the Banks Peninsula
loess of the Port Hills south of Christchurch, and the Tertiary equation of
Andrus et al. (2007) to the Cooper Marl of Charleston, South Carolina. They
are computed for every sounding all the same. In a trial run on the curated
database of a build of the NZGD (December 2026), the largest of a sounding's
seven estimates by Boore (2004) was, at the median, 2.9 times its smallest,
and 1.5 times without those two. No one estimate is recommended: choosing
among them is the user's.

The file tells three things of every estimate:

- which correlation and which way of making Vs30 gave it: `vs30_method`
  has each, with its citation, what it was checked against, the data it was
  fitted to, and what the package does with it;
- what was assumed: `vs30_input` has, for each sounding and borehole, the
  depth of the groundwater, the net area ratio of the cone or the energy
  ratio of the hammer and the diameter of the borehole that were taken, each
  with where it came from, and the readings or tests used and left out;
- why there is none where there is none: `vs30_estimate` has a row for
  every correlation and way of making Vs30 of each sounding and borehole,
  with its `outcome`, and the estimate and the standard deviation of its
  logarithm, or the `reason` there is none; and where its profile of Vs
  starts and its largest gap, since the first reading's velocity is held
  from the surface and each reading's to the midpoints with its neighbours.

An estimate whose profile starts below 3 m (`max_profile_start_m`), or has a
gap of more than 5 m between two readings or tests within the depth it
averages to (`max_profile_gap_m`; 30 m for a direct Vs30, the whole metres of
the profile's depth for Boore's), is `not eligible`: the first reading's
velocity is held from the surface down to it, and each reading's halfway to
its neighbours, so it would rest on an assumption over several metres. A
value at a limit is within it. Every run over many boreholes withholds some;
the run says how many after its list of reasons. To compute them all the
same, raise the two settings under `[parameters.vs30]` in `config.toml`
(`inf` for no limit). They will be less reliable; each carries
`profile_top_m` and `largest_gap_m` so that it can be told apart, and a run
whose limits are above the defaults says how many of its estimates lie
outside them.

```toml
[parameters.vs30]
max_profile_start_m = inf   # every profile, wherever it starts
max_profile_gap_m = 10.0
```

A sounding's readings above its predrill depth (`predrill_depth_m` of
`cpt`, where it is above 0: the depth to which the ground was drilled out
before the sounding) are left out; a reading at the predrill depth is kept.
Depths are compared to the nearest millimetre, so that a reading stored a
hair above the predrill depth (1.599999 m for 1.6 m) counts as at it and is
kept, with the depth stored. The predrill depth is taken as the curated
database states it, and is not judged against the trace, even where the
trace reads firm ground above it. A profile can then begin no higher than
the first reading at or below the predrill depth (a correlation that has no
velocity at that reading begins below it), and so falls under the limit on
a profile's start as any profile does: where that reading lies below the
limit (3 m by default; `max_profile_start_m`), the sounding's estimates are
withheld. Where the predrill depth lies below the whole trace, no reading
is left and the sounding has no estimate.
`vs30_input.readings_above_predrill` counts the readings left out so, which
`readings_left_out` counts too, and the run says in how many soundings it
left some out.

An SPT test with an N of 0, whose sampler sank under its own weight with no
blow, takes the model of Kwak et al. (2015) for that case where the soil
that stands for the test (the layer it lies in, as for every other rule of
the step) is sand, silt, clay, ash, peat or topsoil, or where the borehole
has no log (its tests are taken as clay); Brandenberg et al. (2010) have no
value for it. Through gravel, cobbles, boulders, sandstone, siltstone,
basalt, asphalt or concrete no sampler sinks under its own weight: there
the zero is taken as no count, and the test is left out of both
correlations and of the tests used. `vs30_input` counts such tests in
`tests_with_n_zero_not_used`, and every test with an N of 0 in
`tests_with_n_zero`.

The settings are under `[parameters.vs30]`; `vs30_run` records those of the
run, and the two limits it used in columns of their own (empty for no
limit).

### The summary and the reports

`gex summary` writes `reports/record_summary.csv`: one row for each record
of the source's catalog, with or without data. `availability` says whether
the database holds data of the record (`has data`), holds it under another
record (`merged`, with that record's number), left out every test of it
(`rejected`) or has none (`no data`); `source_status` says whether the
source lists the record still (empty for a record without data that the
catalog gives a state the package does not know: the build reads no such
record, and the summary is made all the same). The row also has what the
record holds (`sounding_count`, `borehole_count`, `vs_profile_count`, `vp_profile_count`,
`dilatometer_test_count`), the values chosen for its soundings, the files
its tests and those values were read from (`source_files`, each once; for a
borehole also the files its SPT tests and its soil layers were taken from,
which may be another file of the record or one of a record merged into it),
its place names and model values, and the columns of the catalog. A record
that holds nothing but a dilatometer test `has data`, and so does one whose
only borehole holds nothing but a figure its file states, such as a hammer
efficiency read from a PDF log that gave no test and no layer
(`borehole_count` 1, `hammer_efficiency_percent`), as does one whose CPT
sheets state values beside no trace; the water level and the predrill
depth of a dilatometer test are on its row of `dilatometer`, not in the
summary. The reports of curation are in `reports/curation/`;
`value_conflicts.csv` has, besides the record, the column and the values,
the sounding (`cpt_id`), each value with its file and sheet (`sheets`), the
value kept (`kept`) and why (`why`). The summary is
of the record index the databases were built from: an index made again
since, whatever records it lists, is refused, as `build_info.catalog` names
the index of the build by its SHA-256.

### Earlier versions

Running a step again replaces what its earlier run left in the workspace.
What an earlier version wrote is refused with a message that says what to
run: `gex build-db` stops on a workspace indexed or extracted by a version
that left no statements of what its results were made from (run
`gex index`, then `gex extract`). It stops too on a result file that
lacks a column it reads: a CSV file of a stage, such as
`cpt_supplemental_values.csv`, or a file of CPT traces
(`results/cpt_trace/<record>.parquet`). A borehole result
(`results/spt/records/<kind>/<record>.json`) must also hold each field of
the result as a whole, and each column in every row of its tests, its
soil layers and its density layers: the stage writes them all, an empty
value as null. The line names the file and what it `lacks the columns`
(of a borehole result, also what it `lacks the fields`), says that it was
written by an earlier version of gex, and ends with what to run:
`gex extract --only <stage>` again, with the stage that wrote the file.
The CSV files, the first borehole result of each kind and the first file
of traces are looked at before a database is begun; a later borehole
result or file of traces is refused when the build comes to it. `gex curate`,
`gex combine` and `gex summary` stop on a database of another version of
the shape. A `config.toml` that still has a parameters.dedup
table is refused with what to put under `parameters.curation` instead;
parameters.supplemental and parameters.cpt.search_patterns are no
longer parameters and are refused: delete them.

## Development

```bash
uv sync --all-extras --dev   # make the environment: the package, pytest and the checks
uvx lefthook install         # once for each clone: the checks of a commit and a push
```

Always make the environment with `uv sync --all-extras --dev`. A plain
uv sync takes pytest and the libraries of the site context out of `.venv`, and
uv run pytest then runs another pytest of your computer, with other
libraries, or fails.

What the hooks do:

- **At git commit:** ruff fixes and formats the Python files you staged,
  and ty checks the types. They print what they could not fix, and do not
  stop a commit, unless a staged Python file does not parse.
- **At git push:** ruff check, ruff format --check, ty check, npdlint,
  deptry and every test, and yamllint for a YAML file. One that fails
  stops the push. Each runs only when the push changes a file of its kind:
  a push that changes only guides runs no test, so run
  `uv run pytest tests/test_docs.py` yourself.
- No hook reads a commit message. A link to an assistant's session in a
  message is found by
  `tests/test_repo_hygiene.py::test_commit_messages_have_no_session_links`,
  with the other tests, and again on GitHub.

Run the checks yourself before each commit. [Changing the
code](docs/changing-the-code.md) lists them, says what each complaint
means, and shows how to make a change safely. To try a change on made-up
records, make and build the practice workspace as [Getting
started](docs/getting-started.md) shows.

## Licence

MIT. See [LICENSE](LICENSE).

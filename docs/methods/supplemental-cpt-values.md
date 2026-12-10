# Reading the values beside a CPT trace: why it is the way it is

- **What this page is for:** why the stage `cpt` reads the supplemental values of a sounding as it
  does, what each rule rests on, what was tried and given up, and who decided.
- **When you need it:** before you change how these values are read or chosen, or when you write
  about the method.
- **Before you start:** the paragraphs on the supplemental values in the README's section
  [Usage](../../README.md#usage), and the [glossary](../glossary.md#supplemental-value).

Beside its trace, a CPT file may state the groundwater level, an assumed level, the depth at which
the hole collapsed, the predrill depth, the cone area ratio and why the sounding ended. The stage
`cpt` reads them from every sheet of a record's workbooks and text files, by
[label](../glossary.md#label) and layout. Each value found is a finding, with its
[kind](../glossary.md#kind-of-a-value); one value of each is then chosen. To add a label, follow
[the recipe](../tasks/add-a-column-name-or-layout.md#a-new-label-of-a-supplemental-value); to
find where a value came from, [Trace a value](../tasks/trace-a-value.md#1-a-supplemental-value).

## The rules, and why

Unless a line says otherwise, the coding assistant made the counts on this page, and tried the
rules that were given up.

1. **A value is read only beside a listed label, in the place that goes with the label.** The
   whole cell must be the label, apart from its case, its spaces and a closing colon. The value
   is the next filled cell to the right (at most three columns on; four for one label), the cell
   under it, or the rest of the label's own cell. Free text is read only by listed wordings: under
   a label of remarks, in the place of a level's value, or as a cell that is one sentence giving
   an estimated or assumed level.
   - **Why:** the older code searched each sheet for words such as "water" and took a number near
     them. Its numbers agreed with a plain reading by label in 95% to 99.7% of files; its faults
     were of meaning, because a match of a word does not know what the cell is.
   - **Evidence:** an audit of the older search on 25 November 2026 counted: a field's default
     stored as water at the surface (0 in 7,879 rows) or at 30, 60 or 100 m (497); the depth of
     a collapse stored as a level (2,089); the sleeve's area ratio taken for the cone's (135
     files); a stated reason missed in 3,565 of 4,450 files; the number in a rig's name stored as
     a level (all 125 levels of the kind estimated). A review of the new reader found 2 wrong of
     1,567 levels read from words.
   - **Where:** `geotech_extract/cpt/supplemental.py::read_sheet`; the labels are
     `geotech_extract/cpt/supplemental_labels.py::LABELS`.
2. **Labels are exact, and listed in the code, not in the settings.** A cell that holds a word
   of these values and is not understood is not guessed at: it is written in
   `supplemental_unread.csv`, so that the list can grow from what the files hold.
   - **Why:** what is stored must be what the sheet says. A label not yet seen may mean something
     else; it is listed after a person has looked at it. The settings of the older code were
     limits that guarded a search that guessed; an exact label needs no such guard.
   - **Evidence:** the labels of the newer records were listed from that report: over the cells
     of 60,398 CPT records, 281 of 154,092 findings changed, each of a kind named in the
     CHANGELOG, and the value chosen for 124 records (commit b79f3ff, 26 November 2026).
   - **Where:** `geotech_extract/cpt/supplemental_labels.py::as_listed`.
3. **Each value says what kind of figure it is, and an estimated or assumed level is never the
   groundwater level.** A level is `measured`, `derived` or `stated`; the investigator's own
   figure is `estimated` or `assumed` and is kept apart, as the assumed groundwater level.
   - **Why:** an assumed level is not a reading. Of about 7,500 such levels counted on 25 November
     2026, a third are exactly 2.0 m.
   - **Evidence:** 9,604 sheets hold an assumed or estimated level. The search had stored 8,367
     such levels as groundwater levels; 7,529 of them are the same now, and 838 are gone (677 of
     them a 0, which is not read) (CHANGELOG, counted in sheets of the 55,894 CPT records).
   - **Where:** `geotech_extract/cpt/supplemental_choice.py::choose`.
4. **What a field holds before anything is entered is not a value.** A level of 0 is kept only
   where the sheet shows it was measured. Under a field of a logging program, exactly 30, 60 or
   100 m is `not given`. A level beside an origin of `unknown` is not stored either.
   - **Why:** logging programs fill their fields with 0, 30, 60 or 100 m until a person types a
     value; the program that writes an origin of `unknown` puts the depth of the hole in the level.
   - **Evidence:** 7,175 sheets no longer hold a 0 as their level, and 29 no longer hold a number
     where the sheet gives no level (CHANGELOG). Beside an origin of `unknown`, all 9 levels equal
     the depth of the hole (commit b79f3ff).
   - **Where:** `geotech_extract/cpt/supplemental.py::_DEFAULTS_M`;
     `geotech_extract/cpt/supplemental_labels.py::ORIGIN_UNKNOWN`.
5. **The depth at which a hole collapsed is a value of its own, not a groundwater level.**
   - **Why:** the author's decision: the depth of a collapse is not a level.
   - **Evidence:** 2,016 sheets that held a collapse depth as their level no longer do; 3,083 hold
     a collapse depth (CHANGELOG).
   - **Where:** `geotech_extract/cpt/supplemental_labels.py::COLLAPSE`.
6. **The reason a sounding ended is kept as written, and in one of ten classes.**
   - **Why:** the older code missed most reasons and kept two classes, refusal and target depth.
   - **Evidence:** 20,360 sheets hold a reason, 12,934 before; 7,542 gain one; 159 with a `No`
     beside the target depth were stored as refusals and are now `target depth not reached`
     (CHANGELOG).
   - **Where:** `geotech_extract/cpt/supplemental.py::reason_of`;
     `geotech_extract/cpt/supplemental_labels.py::REASONS`.
7. **A value that cannot be what its label says is refused, and reported:** deeper than 100 m;
   one of two differing values side by side or in rows; under `Waterlevel:` of a logger's text
   file, a level not less than 95% of the end of a trace of its file; a predrill of more than 5 m
   not less than 95% of the end of the deepest trace; an area ratio outside 0.3 to 1; a level
   whose cell of origin is not understood.
   - **Why:** the logger's level field often holds the depth of the test; a sounding starts at its
     predrill; the values of several soundings cannot be told apart.
   - **Evidence:** in a run of 25 November 2026, of the 1,153 levels of 1 m or more under
     `Waterlevel:` in a file with a trace, 141 lay within 0.1 m of the end of a trace, 35 of the
     other 1,012 between that and 5% above it, and 10 deeper than the trace: 186 in all. Under every
     other label fewer than 1 in 100 did. Of the 33 predrills at or beyond the end of their trace,
     22 are of 0.8 to 3.0 m, the others 6 m or more, none between. The CHANGELOG counts 23 predrills
     refused.
   - **Where:** `geotech_extract/cpt/supplemental_labels.py::MAY_HOLD_THE_DEPTH_OF_THE_TEST`;
     `geotech_extract/cpt/supplemental.py::_NEAR_THE_END` and `_SHALLOW_PREDRILL_M` there.
8. **One value of each is chosen by a stated rule.** A level is measured before derived before
   stated; an estimated level before an assumed one; a reason under its label before one in a
   remark; a named area ratio before a program's factor; a predrill that is not 0 before a 0;
   among equals, the files of the trace, then the value most files agree on, then the first.
   Curation chooses again by sounding and judges a predrill by the trace
   ([What curation decides](../../README.md#what-curation-decides)).
   - **Why:** 2,988 records held more than one level across their files, and nothing chose.
   - **Evidence:** 82 sheets that give a dipped and a derived level now hold the dipped one
     (CHANGELOG). Of 281 choices of a predrill depth over a 0 in the build of 3 December 2026, 32
     took 5 m or more where the trace shows ground from the surface down; the rule of curation
     changes 137 soundings (5 December 2026; the author read these counts before deciding).
   - **Where:** `geotech_extract/cpt/supplemental_choice.py::choose`.

## Tried and not kept

- **Mending the word search, or keeping it as a fallback where no label is found** (weighed before
  the reader was written, and not chosen): each fault was a word matched without knowing what the
  cell is, and a value of a fallback cannot be told from a wrong one, such as the number in a rig's
  name.
- **Every level of 20 m or more under a program's field taken for a default:** it dropped 25 levels
  that people had typed. Only the exact defaults are dropped now.
- **Every predrill at or beyond the end of its trace refused:** 22 of those 33 are of 0.8 to 3.0 m,
  where the sounding may have refused at the base of the predrilled hole, and the trace cannot
  tell such a predrill from a slip. Only those of more than 5 m are refused.
- **The level a logging program is given for its line of hydrostatic pressure, read as
  `stated`:** it is what the program was given, not a reading, so it is `assumed` (48 levels,
  CHANGELOG).
- **The limits and words as settings**, as the older code had them (parameters.supplemental,
  parameters.cpt.search_patterns): deleted with the search; a workspace that sets them is refused.

## What it cannot do

- AGS and GEF files are not read for these values. 23 of 24,220 AGS files that NZGD digitised fill
  their water level (25 November 2026; [Reading a CPT trace](cpt-traces.md) gives 24,224, counted
  the day before); 589 AGS files state a predrill depth in records with no predrill finding (5
  December 2026); GEF files state values in 18 records.
- A label or a wording that is not listed is missed until it is listed.
- 124 soundings of two pushes with different predrills give none; a remark split over two cells
  is not read (3 sheets) (25 November 2026).
- A predrill depth that no other file of the sounding disputes is kept, also where the trace shows
  firm ground above it: 897 stored depths (5 December 2026).
- A true level near the end of its sounding is refused under `Waterlevel:`. By the rate of the
  other labels, about 5 of the 141 refused within 0.1 m of the end, and about 3 of the 35 within
  5% above it, are true levels (25 November 2026).

## Decisions

**Decided by the author:**
- 25 November 2026: a 0 only where measured; a collapse depth a value of its own; assumed levels
  read and kept apart; the reason as written, with a class.
- 5 December 2026: where sheets disagree on a predrill, curation takes a depth over a 0 only where
  the sounding's trace does not contradict it.

**Decided during the work by the coding assistant, and accepted by the author:**
- 25 November 2026: a reader by label and layout, with no search beside it; labels and limits in
  the code; an estimated level before an assumed one; a positive number under a label of levels
  written as heights is a depth (488 findings); words of a dry hole give `not encountered`; a
  reason only from listed words of a cause; inputs to an analysis left unread; values over 100 m,
  side by side, or in rows of several soundings refused; ties broken by file order.
- Up to 5 December 2026: each limit that a comment says was set by hand (no study of its value),
  among them the area ratio of 0.3 to 1.

**Decided by the coding assistant and weighed by nobody:**
- 25 November 2026: an assumed level of 0 is not stored (96 sheets cannot be told from a blank);
  `target depth not reached` is a class of its own; a named area ratio before a program's factor;
  in the reader, before curation, a predrill that is not 0 before a 0 (the author's decision of
  5 December is about curation only); only the exact defaults dropped; the 95% rule of
  `Waterlevel:`; the 5 m limit of a predrill; the last push of a log gives the reason; the
  hydrostatic line is `assumed`.
- 26 November 2026: a level beside an origin of `unknown` is not stored; a collapse depth of 0
  in a sentence gives nothing; a level marked as water met is `stated`; words of a collapsed,
  dry hole say that no water was met; the label of other testing gives no reason; a level that
  one cell calls estimated and another measured is kept both ways (9 records).

**Carried over from the earlier code** (the author wrote that code before this package; nobody
weighed the rule again when this package was made; the author asked on 24 November 2026 that the
earlier code be overhauled wherever it was found wanting, so a maintainer may change these with less
fear):
- The defaults 30, 60 and 100 m of a program's field (commit 901eba4 took them, written negative,
  as no water; it records no reason). This package's comment says a field holds them until
  something is entered.

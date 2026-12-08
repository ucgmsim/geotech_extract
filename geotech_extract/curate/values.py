"""Choose the values beside a sounding among the sheets of its record.

Each sheet holds what it states itself. Where sheets are brought together
(those of one sounding, those of one record), the value that stands for
them is chosen as the reader of the values chooses among the findings of a
record (:func:`geotech_extract.cpt.supplemental_choice.choose`): the better kind
first (a measured level before a stated one), then the sheet that has the
trace, then the value most sheets hold. An assumed or estimated level has
columns of its own and is never chosen as the groundwater level. A predrill
depth is ranked by the trace of the sounding where there is one
(:mod:`geotech_extract.curate.predrill`).
"""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from geotech_extract.cpt import supplemental, supplemental_choice
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.curate import predrill, ties
from geotech_extract.curate.picture import Sheet, SheetKey, sheet_order
from geotech_extract.curate.state import CPT, State


@dataclass(frozen=True)
class _Group:
    """The columns of a sheet that hold one value.

    Attributes
    ----------
    chosen_as : str
        The value of ``supplemental.VALUES`` that the columns are chosen as.
    quantity : str
        The quantity of its findings.
    value : str
        The column of the value; of a reason, of its class.
    kind : str or None
        The column of the kind of the value, if it has one.
    written : str or None
        The column of the value as written, if it has one.
    kinds : tuple[str, ...]
        The kinds the value may be of; the last is taken for a value
        without a kind.
    never : tuple[str, ...]
        The kinds a value of these columns is never of: one that is named
        so is not a value of these columns.
    """

    chosen_as: str
    quantity: str
    value: str
    kind: str | None = None
    written: str | None = None
    kinds: tuple[str, ...] = (labels.STATED,)
    never: tuple[str, ...] = ()

    @property
    def columns(self) -> tuple[str, ...]:
        """The columns of the group.

        Returns
        -------
        tuple[str, ...]
            The column of the value, and those of its kind and its words.
        """
        return tuple(c for c in (self.value, self.kind, self.written) if c)


_GROUPS = (
    _Group(
        supplemental.GROUNDWATER_LEVEL,
        supplemental.GROUNDWATER_LEVEL,
        "measured_gwl_m",
        "measured_gwl_kind",
        kinds=labels.LEVEL_KINDS,
        never=labels.ASSUMED_KINDS,
    ),
    _Group(
        supplemental.ASSUMED_GROUNDWATER_LEVEL,
        supplemental.GROUNDWATER_LEVEL,
        "assumed_gwl_m",
        "assumed_gwl_kind",
        kinds=labels.ASSUMED_KINDS,
    ),
    _Group(
        supplemental.COLLAPSE_DEPTH, supplemental.COLLAPSE_DEPTH, "collapse_depth_m"
    ),
    _Group(
        supplemental.CONE_AREA_RATIO, supplemental.CONE_AREA_RATIO, "cone_area_ratio"
    ),
    _Group(
        supplemental.PREDRILL_DEPTH, supplemental.PREDRILL_DEPTH, "predrill_depth_m"
    ),
    _Group(
        supplemental.TERMINATION_REASON,
        supplemental.TERMINATION_REASON,
        "termination_class",
        written="termination_as_written",
    ),
)
"""The values beside a sounding, each with the columns that go with it."""

_BY_RANK = {
    "measured_gwl_m": "a measured level before a derived one, and either before a "
    "stated one",
    "assumed_gwl_m": "an estimated level before an assumed one",
    "predrill_depth_m": "a predrill depth that is not 0 before a 0",
    "cone_area_ratio": "an area ratio stated by name before the factor of a logging "
    "program",
    "termination_class": "a reason under a label of its own before one in a remark, "
    "and either before a target depth that was not reached",
}
"""Why a value was kept where its finding ranks before the others, by its column."""

BY_THE_TRACE = (
    "a 0, or a predrill depth that the trace does not contradict, before a depth "
    "that it contradicts"
)
"""Why a predrill depth was kept where it ranks before a depth that the
sounding's trace contradicts (:func:`geotech_extract.curate.predrill.contradiction`);
:func:`by_the_trace` adds how the trace contradicts it."""

OF_THE_TRACE = "the sheet of the trace"
OF_MOST_SHEETS = "the value most sheets state"
THE_FIRST = "the first sheet in the order of the source"
KEPT_BY_THE_SOUNDING = (
    "a sounding keeps what it states; a copy of another record gives it only what "
    "it states none of"
)
NOT_GIVEN = "the sheets of the sounding differ: none of them is given the value"
"""Why a value was kept, or none given, where sheets state different values."""


@dataclass(frozen=True)
class Chosen:
    """The value chosen among several sheets.

    Attributes
    ----------
    values : dict[str, object]
        The value with its kind or its words, by their columns, as the
        sheet that was chosen holds them.
    source : SheetKey
        The sheet that was chosen.
    distinct : int
        How many distinct values the sheets that could have been chosen
        hold.
    candidates : list[tuple[object, SheetKey]]
        Every value that a sheet holds, with its sheet, in the order of
        the sheets.
    why : str
        Where the sheets hold more than one value: what the value chosen
        was taken by (its rank, the sheet of the trace, the most sheets,
        the order of the sheets); else empty.
    """

    values: dict[str, object]
    source: SheetKey
    distinct: int
    candidates: list[tuple[object, SheetKey]]
    why: str = ""


def _finding(
    group: _Group, held: Mapping[str, object], label: str = ""
) -> supplemental.Finding:
    """Make the finding that a sheet's value of a group is.

    Parameters
    ----------
    group : _Group
        The group of columns.
    held : Mapping[str, object]
        What the sheet holds.
    label : str, optional
        The label, as written, of a finding of the sheet that holds the
        value: what the reader ranks an area ratio and a reason by.

    Returns
    -------
    supplemental.Finding
        The value as a finding of the reader, of the kind the sheet names
        (the last of the group's kinds if it names none of them), under the
        label.
    """
    value = held[group.value]
    if group.quantity == supplemental.TERMINATION_REASON:
        written = held.get(group.written or "") or value
        return supplemental.Finding(
            group.quantity, None, str(value), label, str(written), 0, 0
        )
    kind = held.get(group.kind or "")
    if kind not in group.kinds:
        kind = group.kinds[-1]
    number = float(value)  # ty: ignore[invalid-argument-type]
    return supplemental.Finding(
        group.quantity, number, str(kind), label, str(value), 0, 0
    )


def among(
    sheets: Sequence[Sheet],
    held: Callable[[Sheet], Mapping[str, object]],
    labels: Callable[[Sheet], Mapping[str, Sequence[str]]] | None = None,
    trace: np.ndarray | None = None,
) -> dict[str, Chosen]:
    """Choose each value beside a sounding among sheets.

    Parameters
    ----------
    sheets : Sequence[Sheet]
        The sheets, in the order of the source: of two that rank alike the
        first is taken.
    held : Callable[[Sheet], Mapping[str, object]]
        What gives the values a sheet holds now.
    labels : Callable[[Sheet], Mapping[str, Sequence[str]]] or None, optional
        What gives the labels of the findings that hold those values
        (``State.labels_of``); None where the sheets have none.
    trace : np.ndarray or None, optional
        The readings of the sounding the values are chosen for: a predrill
        depth is then ranked by them
        (:func:`geotech_extract.curate.predrill.rank_by`): a depth they do
        not contradict, then a 0, then a depth they contradict. None for
        the reader's rank, a depth before a 0.

    Returns
    -------
    dict[str, Chosen]
        For the column of each value that a sheet holds: what
        :func:`geotech_extract.cpt.supplemental_choice.choose` chooses among the
        sheets, each sheet standing as a file of a record and each of its
        values as a finding under each label of the findings that hold it,
        so that the value ranks as the reader ranks the best of them (an
        area ratio stated by name before a program's factor, a reason under
        a label of its own before one in a remark), and a predrill depth by
        the trace. A level of an assumed kind among the measured ones is no
        value and is not counted.
    """
    rank = None if trace is None else predrill.rank_by(trace)
    holds = {str(place): held(sheet) for place, sheet in enumerate(sheets)}
    key_of = {str(place): sheet.key for place, sheet in enumerate(sheets)}
    findings: dict[str, list[supplemental.Finding]] = {place: [] for place in holds}
    # The findings of each group, by the place of their sheet.
    of_group: dict[str, dict[str, list[supplemental.Finding]]] = {}
    candidates: dict[str, list[tuple[object, SheetKey]]] = {}
    for (place, values), sheet in zip(holds.items(), sheets, strict=True):
        named = {} if labels is None else labels(sheet)
        for group in _GROUPS:
            if values.get(group.value) is None:
                continue
            if values.get(group.kind or "") in group.never:
                continue
            of_the_value = [
                _finding(group, values, label)
                for label in named.get(group.value) or ("",)
            ]
            findings[place].extend(of_the_value)
            of_group.setdefault(group.value, {})[place] = of_the_value
            candidates.setdefault(group.value, []).append(
                (values[group.value], key_of[place])
            )
    with_a_trace = [
        str(place) for place, sheet in enumerate(sheets) if sheet.cpt_id is not None
    ]
    choices = supplemental_choice.choose(findings, with_a_trace, rank)
    chosen = {}
    for group in _GROUPS:
        choice = choices[group.chosen_as]
        if choice is None or group.value not in candidates:
            continue
        source = holds[choice.file]
        held_by = {place: holds[place][group.value] for place in of_group[group.value]}
        chosen[group.value] = Chosen(
            {column: source.get(column) for column in group.columns},
            key_of[choice.file],
            choice.distinct,
            candidates[group.value],
            _why(
                group, of_group[group.value], held_by, choice.file, with_a_trace, trace
            )
            if len(set(held_by.values())) > 1
            else "",
        )
    return chosen


def _before(
    group: _Group,
    findings: Sequence[supplemental.Finding],
    others: Sequence[supplemental.Finding],
    rank: Callable[[supplemental.Finding], int | None] | None = None,
) -> bool:
    """Say whether the findings of one sheet rank before those of another.

    Parameters
    ----------
    group : _Group
        The group of columns the findings are of.
    findings : Sequence[supplemental.Finding]
        The findings of one sheet.
    others : Sequence[supplemental.Finding]
        Those of another sheet, of another value.
    rank : Callable[[supplemental.Finding], int or None] or None, optional
        What ranks a predrill depth (:func:`among`); None for the reader's
        rank.

    Returns
    -------
    bool
        Whether :func:`geotech_extract.cpt.supplemental_choice.choose`
        takes the first sheet's whichever of the two comes first: then its
        rank is the better, as nothing else tells two sheets apart that
        hold one value each and neither of which is of the trace.
    """
    for in_order in (
        {"one": findings, "other": others},
        {"other": others, "one": findings},
    ):
        choice = supplemental_choice.choose(in_order, (), rank)[group.chosen_as]
        if choice is None or choice.file != "one":
            return False
    return True


def _why(
    group: _Group,
    findings: Mapping[str, Sequence[supplemental.Finding]],
    held_by: Mapping[str, object],
    kept: str,
    with_a_trace: Sequence[str],
    trace: np.ndarray | None = None,
) -> str:
    """Say what the value of a sheet was chosen by among sheets that differ.

    Parameters
    ----------
    group : _Group
        The group of columns.
    findings : Mapping[str, Sequence[supplemental.Finding]]
        The findings of the group, by the place of their sheet.
    held_by : Mapping[str, object]
        The value each of those sheets holds, by its place.
    kept : str
        The place of the sheet whose value was chosen.
    with_a_trace : Sequence[str]
        The places of the sheets with a trace.
    trace : np.ndarray or None, optional
        The readings a predrill depth is ranked by (:func:`among`).

    Returns
    -------
    str
        The first step of the rule of the choice that sets the value apart
        from every other value: its rank (in the words of its column; of a
        predrill depth where the trace contradicts one of the depths,
        :func:`by_the_trace`), the sheet of the trace, the most sheets, else
        the order of the sheets.
    """
    value = held_by[kept]
    rank = None if trace is None else predrill.rank_by(trace)
    alike = [
        place
        for place in findings
        if place != kept
        and not _before(group, findings[kept], findings[place], rank)
        and not _before(group, findings[place], findings[kept], rank)
    ]
    if all(held_by[place] == value for place in alike):
        if group.value == "predrill_depth_m" and any(
            predrill.contradiction(float(depth), trace)  # ty: ignore[invalid-argument-type]
            for depth in held_by.values()
        ):
            return by_the_trace(held_by.values(), trace)
        return _BY_RANK[group.value]
    if kept in with_a_trace:
        alike = [place for place in alike if place in with_a_trace]
        if all(held_by[place] == value for place in alike):
            return OF_THE_TRACE
    sheets_of = Counter(held_by[place] for place in [kept, *alike])
    if all(
        sheets_of[other] < sheets_of[value] for other in sheets_of if other != value
    ):
        return OF_MOST_SHEETS
    return THE_FIRST


def by_the_trace(depths: Iterable[object], trace: np.ndarray | None) -> str:
    """Say why the rank of the trace chose among predrill depths.

    Parameters
    ----------
    depths : Iterable[object]
        The values stated, in metres.
    trace : np.ndarray or None
        The readings they were judged by.

    Returns
    -------
    str
        ``BY_THE_TRACE``, then how the trace contradicts the depths it
        contradicts: ``predrill.FIRM_GROUND_ABOVE``, ``predrill.ENDS_ABOVE``,
        or both, in that order.
    """
    found = {
        predrill.contradiction(float(depth), trace)  # ty: ignore[invalid-argument-type]
        for depth in depths
    }
    how = [
        reason
        for reason in (predrill.FIRM_GROUND_ABOVE, predrill.ENDS_ABOVE)
        if reason in found
    ]
    return f"{BY_THE_TRACE}: {', or '.join(how)}"


def _in_source_order(state: State, sheets: Sequence[Sheet]) -> list[Sheet]:
    """Put sheets in the order of the source.

    Parameters
    ----------
    state : State
        The state, for the records of the sheets.
    sheets : Sequence[Sheet]
        The sheets.

    Returns
    -------
    list[Sheet]
        The sheets by record, file and sheet in natural order.
    """
    return sorted(sheets, key=lambda sheet: sheet_order(state.picture.records, sheet))


class Conflict(dict):
    """A row of the report of values that sheets state differently.

    A dict of the row's columns (``CONFLICT_COLUMNS`` of
    :mod:`geotech_extract.curate.run`), which also keeps each value with the
    sheet that states it (``stated``), so that the row can be made again for
    the sounding that stands for its own (:func:`standing_rows`).
    """

    stated: tuple[tuple[object, SheetKey], ...] = ()
    of_sheet: SheetKey | None = None
    """The sheet of values whose own values the row is of, where curation chose
    among them again: the row then names the sounding the sheet gives the
    value to."""


def _stated_by(state: State, key: SheetKey, column: str) -> SheetKey:
    """Give the sheet that states the value a sheet holds now.

    Parameters
    ----------
    state : State
        What each sheet was given.
    key : SheetKey
        The sheet that holds the value.
    column : str
        The column of the value.

    Returns
    -------
    SheetKey
        The sheet's own key, or that of the sheet it was given the value by.
    """
    given = state.given.get(key, {})
    return given[column][1] if column in given else key


def _named(state: State, stated_by: SheetKey, record_id: int) -> str:
    """Name a sheet for a row of a record.

    Parameters
    ----------
    state : State
        What each record holds.
    stated_by : SheetKey
        The sheet.
    record_id : int
        The record of the row that names it.

    Returns
    -------
    str
        The file and the sheet (``file / sheet``; the file alone for a file
        without sheets), with the source's number of its record where that
        is another record.
    """
    of_record, file, sheet = stated_by
    named = f"{file} / {sheet}" if sheet else file
    if of_record != record_id:
        named += f" of record {state.picture.records[of_record].number}"
    return named


def _row(
    state: State,
    record_id: int,
    cpt_id: int | None,
    column: str,
    stated: Sequence[tuple[object, SheetKey]],
    kept: object,
    why: str,
) -> Conflict:
    """Make a row from each value and the sheet that states it.

    Parameters
    ----------
    state : State
        What each record holds.
    record_id : int
        The record of the row.
    cpt_id : int or None
        The sounding of the row.
    column : str
        The column of ``cpt``.
    stated : Sequence[tuple[object, SheetKey]]
        Each value with the sheet that states it.
    kept : object
        The value kept.
    why : str
        Why.

    Returns
    -------
    Conflict
        The row.
    """
    row = Conflict(
        {
            "record_id": record_id,
            "source_record_id": state.picture.records[record_id].number,
            "column": column,
            "values": "; ".join(
                str(value) for value in sorted({value for value, _ in stated}, key=str)
            ),
            "cpt_id": cpt_id,
            "sheets": "; ".join(
                f"{value} in {_named(state, key, record_id)}" for value, key in stated
            ),
            "kept": kept,
            "why": why,
        }
    )
    row.stated = tuple(stated)
    return row


def conflict(
    state: State,
    record_id: int,
    cpt_id: int | None,
    column: str,
    candidates: Sequence[tuple[object, SheetKey]],
    kept: object,
    why: str,
) -> Conflict:
    """Make a row of the report of values that sheets state differently.

    Parameters
    ----------
    state : State
        What each record and sheet holds.
    record_id : int
        The record that holds the sounding, or the sheets.
    cpt_id : int or None
        The sounding whose copies state the values; None for a row of the
        sheets of a record.
    column : str
        The column of ``cpt`` the values are of.
    candidates : Sequence[tuple[object, SheetKey]]
        Each value with the sheet that holds it, in the order of the sheets.
    kept : object
        The value the sounding keeps; None where none is given.
    why : str
        Why that value is kept, or none given.

    Returns
    -------
    Conflict
        The row, by ``CONFLICT_COLUMNS`` of :mod:`geotech_extract.curate.run`:
        the record, the column, the distinct values, the sounding, each
        value with the sheet that states it (the sheet's own, or the one it
        was given the value by), the value kept and why.
    """
    return _row(
        state,
        record_id,
        cpt_id,
        column,
        [(value, _stated_by(state, key, column)) for value, key in candidates],
        kept,
        why,
    )


def standing_rows(state: State, rows: Sequence[dict]) -> list[dict]:
    """Give each row of the report the sounding that stands for its own.

    Parameters
    ----------
    state : State
        What stands, once every pass has ended.
    rows : Sequence[dict]
        The rows (:func:`conflict`), in the order they were made.

    Returns
    -------
    list[dict]
        The rows. A row whose sounding was folded since (a copy within its
        record that a merge then folded into the sounding of another
        record) is made again for the sounding that stands for it, under
        its record, with the value that sounding holds as the one kept: the
        row's own reason where that is the value its row chose, else that
        the sounding that stands keeps what it states. A row whose sounding
        stands is made again where its record or its value kept is no
        longer the row's. A row of a sheet of values chosen again
        (``Conflict.of_sheet``) is made again for the sounding the sheet
        gave the value to, one of its record's if there is one; it names
        none where no sounding holds the value from that sheet.
    """
    given_by: dict[tuple[SheetKey, str], int] | None = None
    made = []
    for row in rows:
        cpt_id = row["cpt_id"]
        of_sheet = getattr(row, "of_sheet", None)
        if cpt_id is None and of_sheet is not None:
            if given_by is None:
                given_by = _given_by(state)
            cpt_id = given_by.get((of_sheet, row["column"]))
        if cpt_id is None:
            made.append(row)
            continue
        stands = (
            cpt_id if state.standing((CPT, cpt_id)) else state.folded[CPT, cpt_id].into
        )
        record_id = state.holder((CPT, stands))
        kept = state.values_of(state.sounding(stands))[row["column"]]
        if (stands, record_id, kept) == (
            row["cpt_id"],
            row["record_id"],
            row["kept"],
        ):
            made.append(row)
            continue
        made.append(
            _row(
                state,
                record_id,
                stands,
                row["column"],
                getattr(row, "stated", ()),
                kept,
                row["why"] if kept == row["kept"] else KEPT_BY_THE_SOUNDING,
            )
        )
    return made


def _given_by(state: State) -> dict[tuple[SheetKey, str], int]:
    """Find the sounding that holds a value from each sheet that gave it.

    Parameters
    ----------
    state : State
        What stands, once every pass has ended.

    Returns
    -------
    dict[tuple[SheetKey, str], int]
        For each sheet and column, a standing sounding whose value of that
        column the sheet states: one of the sheet's own record where there
        is one, else the first in the order of the source.
    """
    found: dict[tuple[SheetKey, str], tuple[bool, int]] = {}
    for sheet in state.picture.sheets:
        if sheet.cpt_id is None or not state.standing((CPT, sheet.cpt_id)):
            continue
        of_its_record = state.holder((CPT, sheet.cpt_id)) == sheet.record_id
        for column, (_, source) in state.given.get(sheet.key, {}).items():
            own = of_its_record and source[0] == sheet.record_id
            if (source, column) not in found or own > found[source, column][0]:
                found[source, column] = (own, sheet.cpt_id)
    return {key: cpt_id for key, (_, cpt_id) in found.items()}


def of_the_cluster(
    state: State,
    stands: Sheet,
    cluster: Sequence[Sheet],
    trace: np.ndarray | None = None,
) -> None:
    """Give the sheet that stands for a cluster the values chosen among it.

    Parameters
    ----------
    state : State
        What each sheet holds; what the sheet is given, and each value the
        sheets of the cluster state differently, is recorded in it.
    stands : Sheet
        The sheet that stands.
    cluster : Sequence[Sheet]
        It and the sheets that are folded into it.
    trace : np.ndarray or None, optional
        The readings of the sounding that stands, which a predrill depth is
        ranked by (:func:`among`); None for none.

    Notes
    -----
    The choice of the cluster stands for the sounding also where its own
    sheet states another value: a measured level of the header sheet takes
    the place of a stated one of the data sheet, and a predrill depth that
    the trace does not contradict the place of a 0, a 0 the place of a
    depth that it contradicts (:mod:`geotech_extract.curate.predrill`).
    Where the sheets state different values, the choice is recorded with
    why it was made (``state.conflicts``).
    """
    own = state.values_of(stands)
    for column, chosen in among(
        _in_source_order(state, cluster), state.values_of, state.labels_of, trace
    ).items():
        if chosen.why:
            state.conflicts.append(
                conflict(
                    state,
                    stands.record_id
                    if stands.cpt_id is None
                    else state.holder((CPT, stands.cpt_id)),
                    stands.cpt_id,
                    column,
                    chosen.candidates,
                    chosen.values[column],
                    chosen.why,
                )
            )
        if chosen.source == stands.key:
            continue
        if any(own[column] != value for column, value in chosen.values.items()):
            # The value with its kind or its words, also where only one of
            # them differs: the whole of it is the other sheet's from now on.
            state.give(stands, chosen.values, chosen.source)


def predrill_by_the_trace(
    state: State,
    found: Mapping[SheetKey, Sequence[supplemental.Finding]],
    trace_of: Callable[[int], np.ndarray],
) -> None:
    """Choose again, by a trace, the predrill depth of a sheet among its findings.

    Parameters
    ----------
    state : State
        What each sheet holds; what a sheet is given, and each choice that
        differs from what the sheet holds as extracted, is recorded in it.
    found : Mapping[SheetKey, Sequence[supplemental.Finding]]
        The findings of the predrill depth of each sheet
        (:func:`geotech_extract.curate.picture.findings_of_sheets`).
    trace_of : Callable[[int], np.ndarray]
        What gives the readings of a sounding.

    Notes
    -----
    The reader chose a sheet's value among its own findings with no trace:
    a depth before a 0. Where a sheet states more than one value, curation
    ranks them by a trace (:func:`geotech_extract.curate.predrill.rank_by`):
    the sheet's own; for a sheet of values, that of the sounding of its file
    it is weighed with (:func:`geotech_extract.curate.ties.weighed_with`: the
    one its name ties it to, whether it stands or not, else the first of its
    file that stands, else the first of its file), else that of its
    record's only sounding. A sheet with no trace to judge by keeps the
    reader's choice. Where the choice differs, the sheet holds it from now
    on, as stated by itself, and the change is recorded with the values the
    sheet states (``state.conflicts``).
    """
    weighed_with = ties.weighed_with(state)
    traced: dict[int, list[int]] = {}
    for sheet in state.picture.sheets:
        if sheet.cpt_id is not None:
            traced.setdefault(sheet.record_id, []).append(sheet.cpt_id)
    for sheet in state.picture.sheets:
        findings = found.get(sheet.key, ())
        stated = list(dict.fromkeys(f.value for f in findings if f.value is not None))
        if len(stated) < 2:
            continue
        judged_by = sheet.cpt_id
        if judged_by is None and sheet.key in weighed_with:
            judged_by = weighed_with[sheet.key].cpt_id
        if judged_by is None and len(traced.get(sheet.record_id, ())) == 1:
            judged_by = traced[sheet.record_id][0]
        if judged_by is None:
            continue
        trace = trace_of(judged_by)
        choice = supplemental_choice.choose(
            {sheet.source_file: findings}, (), predrill.rank_by(trace)
        )[supplemental.PREDRILL_DEPTH]
        value = None if choice is None else choice.value
        if value == state.values_of(sheet)["predrill_depth_m"]:
            continue
        state.give(sheet, {"predrill_depth_m": value}, sheet.key)
        row = conflict(
            state,
            sheet.record_id,
            sheet.cpt_id,
            "predrill_depth_m",
            [(depth, sheet.key) for depth in stated],
            value,
            by_the_trace(stated, trace),
        )
        if sheet.cpt_id is None:
            row.of_sheet = sheet.key
        state.conflicts.append(row)


def fill_from(state: State, stands: Sheet, copy: Sheet) -> None:
    """Give a sounding what a copy of it states and it does not.

    Parameters
    ----------
    state : State
        What each sheet holds; what the sounding is given, and each value
        the two state differently, is recorded in it.
    stands : Sheet
        The sounding that stands.
    copy : Sheet
        A copy of it under another record, which is folded into it.

    Notes
    -----
    Two uploads of one sounding can state different values. Which of
    them is right is not for a merge to decide: the sounding that stands
    keeps what it holds, a predrill depth of 0 too, and only takes a value
    of a kind it holds none of, with its kind or its words. Where the two
    state different values, that is recorded (``state.conflicts``).
    """
    own = state.values_of(stands)
    for column, chosen in among([copy], state.values_of, state.labels_of).items():
        if own[column] is None:
            state.give(stands, chosen.values, chosen.source)
        elif own[column] != chosen.values[column]:
            state.conflicts.append(
                conflict(
                    state,
                    state.holder((CPT, stands.cpt_id)),  # ty: ignore[invalid-argument-type]
                    stands.cpt_id,
                    column,
                    [(own[column], stands.key), (chosen.values[column], copy.key)],
                    own[column],
                    KEPT_BY_THE_SOUNDING,
                )
            )


def record_wide(
    state: State,
    conflicts: list[dict],
    copies: Callable[[Sequence[Sheet]], list[list[Sheet]]],
) -> None:
    """Give a sounding that lacks a value the one that copies of it agree on.

    Parameters
    ----------
    state : State
        What each record and sheet holds; what a sheet is given is
        recorded in it.
    conflicts : list[dict]
        Gains a row (:func:`conflict`) for each value that such sheets
        state differently, so that nothing is filled: the record, the
        column, the values and the sheets that state them.
    copies : Callable[[Sequence[Sheet]], list[list[Sheet]]]
        What puts the soundings of a record into clusters of copies of one
        sounding (:func:`geotech_extract.curate.soundings.clusters`).

    Notes
    -----
    After the passes a record can hold a sounding beside a copy of it that
    reaches deeper (neither is folded into the other), and sheets of values
    that were left: those of a file without a sounding, its own or of a
    record merged into it; those of a file whose soundings were all
    rejected; and those tied to a sounding that does not stand
    (:func:`geotech_extract.curate.ties.weighed_with`). A value that one of
    them states never reached the others. Here a sounding takes a value it
    holds none of, with its kind or its words as :func:`among` chooses
    them, where the sheets that hold one agree on it: in a record with one
    sounding, from the record's sheets of values; in a record with several,
    from the copies of it that stand beside it, never from another sounding
    of the record, nor from a sheet of values, which could be of any of
    them. What a sheet states is never replaced.
    """
    for record_id in state.picture.records:
        sheets = state.sheets_of(record_id)
        if len(sheets) < 2:
            continue
        traced = [sheet for sheet in sheets if sheet.cpt_id is not None]
        groups = (
            [sheets]
            if len(traced) < 2
            else [cluster for cluster in copies(traced) if len(cluster) > 1]
        )
        for group in groups:
            for column, chosen in among(
                group, state.values_of, state.labels_of
            ).items():
                if len({value for value, _ in chosen.candidates}) > 1:
                    conflicts.append(
                        conflict(
                            state,
                            record_id,
                            None,
                            column,
                            chosen.candidates,
                            None,
                            NOT_GIVEN,
                        )
                    )
                    continue
                for sheet in group:
                    if state.values_of(sheet)[column] is None:
                        state.give(sheet, chosen.values, chosen.source)

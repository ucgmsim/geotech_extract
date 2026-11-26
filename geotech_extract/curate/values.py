"""Choose the values beside a sounding among the sheets of its record.

Each sheet holds what it states itself. Where sheets are brought together
(those of one sounding, those of one record), the value that stands for
them is chosen as the reader of the values chooses among the findings of a
record (:func:`geotech_extract.cpt.supplemental.choose`): the better kind
first (a measured level before a stated one), then the sheet that has the
trace, then the value most sheets hold. An assumed or estimated level has
columns of its own and is never chosen as the groundwater level.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from geotech_extract.cpt import supplemental
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.curate.picture import Sheet, SheetKey, source_order
from geotech_extract.curate.state import State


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
    """

    values: dict[str, object]
    source: SheetKey
    distinct: int
    candidates: list[tuple[object, SheetKey]]


def _finding(group: _Group, held: Mapping[str, object]) -> supplemental.Finding:
    """Make the finding that a sheet's value of a group is.

    Parameters
    ----------
    group : _Group
        The group of columns.
    held : Mapping[str, object]
        What the sheet holds.

    Returns
    -------
    supplemental.Finding
        The value as a finding of the reader, of the kind the sheet names
        (the last of the group's kinds if it names none of them).
    """
    value = held[group.value]
    if group.quantity == supplemental.TERMINATION_REASON:
        written = held.get(group.written or "") or value
        return supplemental.Finding(
            group.quantity, None, str(value), "", str(written), 0, 0
        )
    kind = held.get(group.kind or "")
    if kind not in group.kinds:
        kind = group.kinds[-1]
    number = float(value)  # ty: ignore[invalid-argument-type]
    return supplemental.Finding(group.quantity, number, str(kind), "", str(value), 0, 0)


def among(
    sheets: Sequence[Sheet], held: Callable[[Sheet], Mapping[str, object]]
) -> dict[str, Chosen]:
    """Choose each value beside a sounding among sheets.

    Parameters
    ----------
    sheets : Sequence[Sheet]
        The sheets, in the order of the source: of two that rank alike the
        first is taken.
    held : Callable[[Sheet], Mapping[str, object]]
        What gives the values a sheet holds now.

    Returns
    -------
    dict[str, Chosen]
        For the column of each value that a sheet holds: what
        :func:`geotech_extract.cpt.supplemental.choose` chooses among the
        sheets, each sheet standing as a file of a record and each of its
        values as a finding. A level of an assumed kind among the measured
        ones is no value and is not counted.
    """
    holds = {str(place): held(sheet) for place, sheet in enumerate(sheets)}
    key_of = {str(place): sheet.key for place, sheet in enumerate(sheets)}
    findings: dict[str, list[supplemental.Finding]] = {place: [] for place in holds}
    candidates: dict[str, list[tuple[object, SheetKey]]] = {}
    for place, values in holds.items():
        for group in _GROUPS:
            if values.get(group.value) is None:
                continue
            if values.get(group.kind or "") in group.never:
                continue
            findings[place].append(_finding(group, values))
            candidates.setdefault(group.value, []).append(
                (values[group.value], key_of[place])
            )
    with_a_trace = [
        str(place) for place, sheet in enumerate(sheets) if sheet.cpt_id is not None
    ]
    choices = supplemental.choose(findings, with_a_trace)
    chosen = {}
    for group in _GROUPS:
        choice = choices[group.chosen_as]
        if choice is None or group.value not in candidates:
            continue
        source = holds[choice.file]
        chosen[group.value] = Chosen(
            {column: source.get(column) for column in group.columns},
            key_of[choice.file],
            choice.distinct,
            candidates[group.value],
        )
    return chosen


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
    records = state.picture.records
    return sorted(
        sheets,
        key=lambda sheet: source_order(
            records[sheet.record_id], sheet.source_file, sheet.source_sheet
        ),
    )


def of_the_cluster(state: State, stands: Sheet, cluster: Sequence[Sheet]) -> None:
    """Give the sheet that stands for a cluster the values chosen among it.

    Parameters
    ----------
    state : State
        What each sheet holds; what the sheet is given is recorded in it.
    stands : Sheet
        The sheet that stands.
    cluster : Sequence[Sheet]
        It and the sheets that are folded into it.

    Notes
    -----
    The choice of the cluster stands for the sounding also where its own
    sheet states another value: a measured level of the header sheet takes
    the place of a stated one of the data sheet.
    """
    own = state.values_of(stands)
    for chosen in among(_in_source_order(state, cluster), state.values_of).values():
        if chosen.source == stands.key:
            continue
        if any(own[column] != value for column, value in chosen.values.items()):
            # The value with its kind or its words, also where only one of
            # them differs: the whole of it is the other sheet's from now on.
            state.give(stands, chosen.values, chosen.source)


def fill_from(state: State, stands: Sheet, copy: Sheet) -> None:
    """Give a sounding what a copy of it states and it does not.

    Parameters
    ----------
    state : State
        What each sheet holds; what the sounding is given is recorded in
        it.
    stands : Sheet
        The sounding that stands.
    copy : Sheet
        A copy of it under another record, which is folded into it.

    Notes
    -----
    Two uploads of one sounding can state different values. Which of
    them is right is not for a merge to decide: the sounding that stands
    keeps what it holds, and only takes a value of a kind it holds none
    of, with its kind or its words.
    """
    own = state.values_of(stands)
    for column, chosen in among([copy], state.values_of).items():
        if own[column] is None:
            state.give(stands, chosen.values, chosen.source)


def record_wide(state: State, conflicts: list[dict]) -> None:
    """Give each sheet that lacks a value the value its record agrees on.

    Parameters
    ----------
    state : State
        What each record and sheet holds; what a sheet is given is
        recorded in it.
    conflicts : list[dict]
        Gains a row for each value that the sheets of a record state
        differently, so that nothing is filled: the record, the column
        and the values.

    Notes
    -----
    After the passes a record can hold several soundings (those of
    different depths, those that came by a merge) and sheets of values
    that were left. A value that one of them states never reached the
    others. Here each sheet that holds no value of a kind takes the one
    that the sheets holding one agree on, with its kind or its words as
    :func:`among` chooses them. What a sheet states is never replaced.
    """
    for record_id, record in state.picture.records.items():
        sheets = state.sheets_of(record_id)
        if len(sheets) < 2:
            continue
        for column, chosen in among(sheets, state.values_of).items():
            stated = sorted({value for value, _ in chosen.candidates}, key=str)
            if len(stated) > 1:
                conflicts.append(
                    {
                        "record_id": record_id,
                        "source_record_id": record.number,
                        "column": column,
                        "values": "; ".join(str(value) for value in stated),
                    }
                )
                continue
            for sheet in sheets:
                if state.values_of(sheet)[column] is None:
                    state.give(sheet, chosen.values, chosen.source)

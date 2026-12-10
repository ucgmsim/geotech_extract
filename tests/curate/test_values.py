"""The values beside a sounding are chosen among the sheets of its record."""

from collections.abc import Sequence
from dataclasses import replace

from geotech_extract.curate import values
from geotech_extract.curate.picture import Sheet
from geotech_extract.curate.state import State
from tests.curate.making import a_picture, a_record, a_sheet, rows_as_decided

A, B = 10_000_001, 10_000_002


def _among(*sheets):
    state = State(a_picture([a_record(A)], list(sheets)))
    return values.among(list(sheets), state.values_of)


def test_a_measured_level_is_taken_before_a_stated_one() -> None:
    stated = a_sheet(
        A, "a.xls", "Data", 1, measured_gwl_m=2.0, measured_gwl_kind="stated"
    )
    measured = a_sheet(
        A, "a.xls", "Header", measured_gwl_m=1.7, measured_gwl_kind="measured"
    )

    chosen = _among(stated, measured)["measured_gwl_m"]

    assert chosen.values == {"measured_gwl_m": 1.7, "measured_gwl_kind": "measured"}
    assert chosen.source == measured.key
    # The reader's own count: the distinct levels that were measured, derived or stated.
    assert chosen.distinct == 2
    assert chosen.candidates == [(2.0, stated.key), (1.7, measured.key)]


def test_an_assumed_level_is_never_the_measured_level() -> None:
    assumed = a_sheet(
        A, "a.xls", "Header", assumed_gwl_m=2.5, assumed_gwl_kind="assumed"
    )
    # A level that stands among the measured ones under an assumed kind is not one.
    wrong = a_sheet(
        A, "a.xls", "Notes", measured_gwl_m=3.0, measured_gwl_kind="estimated"
    )

    chosen = _among(assumed, wrong)

    assert "measured_gwl_m" not in chosen
    assert chosen["assumed_gwl_m"].values == {
        "assumed_gwl_m": 2.5,
        "assumed_gwl_kind": "assumed",
    }


def test_of_two_alike_the_sheet_with_the_trace_gives_the_value() -> None:
    header = a_sheet(A, "a.xls", "A header", predrill_depth_m=1.0)
    sounding = a_sheet(A, "a.xls", "Data", 1, predrill_depth_m=1.5)

    chosen = _among(header, sounding)["predrill_depth_m"]

    assert chosen.values == {"predrill_depth_m": 1.5}
    assert chosen.source == sounding.key
    assert chosen.distinct == 2


def test_of_sheets_without_a_trace_the_value_most_state_is_taken() -> None:
    sheets = [
        a_sheet(A, "a.xls", "S1", cone_area_ratio=0.8),
        a_sheet(A, "a.xls", "S2", cone_area_ratio=0.75),
        a_sheet(A, "a.xls", "S3", cone_area_ratio=0.75),
    ]

    chosen = _among(*sheets)["cone_area_ratio"]

    assert chosen.values == {"cone_area_ratio": 0.75}
    assert chosen.source == sheets[1].key


def test_the_reason_comes_with_its_words() -> None:
    sheet = a_sheet(
        A, "a.xls", "Header", termination_class="tip resistance",
        termination_as_written="Tip refusal",
    )  # fmt: skip

    chosen = _among(sheet, a_sheet(A, "a.xls", "Data", 1))["termination_class"]

    assert chosen.values == {
        "termination_class": "tip resistance",
        "termination_as_written": "Tip refusal",
    }
    assert chosen.candidates == [("tip resistance", sheet.key)]


def test_a_value_that_no_sheet_gives_is_not_chosen() -> None:
    assert _among(a_sheet(A, "a.xls", "Data", 1), a_sheet(A, "a.xls", "H")) == {}


def test_the_sounding_that_stands_takes_what_its_cluster_chooses() -> None:
    stands = a_sheet(A, "a.xls", "Data", 1, predrill_depth_m=1.2, cone_area_ratio=0.8)
    copy = a_sheet(
        A, "a.csv", None, 2, measured_gwl_m=1.7, measured_gwl_kind="measured"
    )
    header = a_sheet(A, "a.xls", "Header", cone_area_ratio=0.8, collapse_depth_m=3.5)
    state = State(a_picture([a_record(A)], [stands, copy, header]))

    values.of_the_cluster(state, stands, [stands, copy, header])

    assert state.values_of(stands) == {
        **stands.values,
        "measured_gwl_m": 1.7,
        "measured_gwl_kind": "measured",
        "collapse_depth_m": 3.5,
    }
    # What it is given says where it came from; what it stated itself does not.
    assert state.given[stands.key] == {
        "measured_gwl_m": (1.7, copy.key),
        "measured_gwl_kind": ("measured", copy.key),
        "collapse_depth_m": (3.5, header.key),
    }


def test_a_better_kind_in_its_cluster_replaces_what_the_sounding_states() -> None:
    """As today: the cluster's choice stands for the sounding, its own or not."""
    stands = a_sheet(
        A, "a.xls", "Data", 1, measured_gwl_m=2.0, measured_gwl_kind="stated"
    )
    header = a_sheet(
        A, "a.xls", "Header", measured_gwl_m=1.7, measured_gwl_kind="measured"
    )
    state = State(a_picture([a_record(A)], [stands, header]))

    values.of_the_cluster(state, stands, [stands, header])

    assert state.values_of(stands)["measured_gwl_m"] == 1.7
    assert state.values_of(stands)["measured_gwl_kind"] == "measured"


def test_a_predrill_of_0_yields_to_a_copys_depth_and_the_choice_is_listed() -> None:
    """A tabulated export writes 0.0 by default; a raw file that names a predrill means it.

    The 0 yields by the reader's rule (a depth that is not 0 before a 0),
    not as a 0 taken for no value; the choice is listed with each value,
    its sheet, the value kept and why.
    """
    stands = a_sheet(A, "CPT_1_AGS01.xls", "TabulatedData", 1, predrill_depth_m=0.0)
    copy = a_sheet(A, "CPT_1_RAW01.txt", "0", 2, predrill_depth_m=0.35)
    state = State(a_picture([a_record(A)], [stands, copy]))

    values.of_the_cluster(state, stands, [stands, copy])

    assert state.values_of(stands)["predrill_depth_m"] == 0.35
    assert state.given[stands.key] == {"predrill_depth_m": (0.35, copy.key)}
    assert rows_as_decided(state) == [
        {
            "record_id": A,
            "source_record_id": "1",
            "column": "predrill_depth_m",
            "values": "0.0; 0.35",
            "cpt_id": 1,
            "sheets": "0.0 in CPT_1_AGS01.xls / TabulatedData;"
            " 0.35 in CPT_1_RAW01.txt / 0",
            "kept": 0.35,
            "why": "a predrill depth that is not 0 before a 0",
        }
    ]


def test_a_predrill_of_0_that_no_copy_contradicts_is_kept() -> None:
    """A stated 0 is a value: it stands where no copy states another."""
    stands = a_sheet(A, "CPT_1_AGS01.xls", "TabulatedData", 1, predrill_depth_m=0.0)
    copy = a_sheet(A, "CPT_1_RAW01.txt", "0", 2, cone_area_ratio=0.8)
    state = State(a_picture([a_record(A)], [stands, copy]))

    values.of_the_cluster(state, stands, [stands, copy])

    assert state.values_of(stands)["predrill_depth_m"] == 0.0
    assert state.given[stands.key] == {"cone_area_ratio": (0.8, copy.key)}
    assert state.conflicts == []


def test_each_value_the_copies_state_differently_is_listed_with_why_it_was_kept() -> (
    None
):
    stands = a_sheet(
        A, "a.xls", "Data", 1, measured_gwl_m=2.0, measured_gwl_kind="stated",
        cone_area_ratio=0.8, assumed_gwl_m=1.5, assumed_gwl_kind="assumed",
    )  # fmt: skip
    header = a_sheet(
        A, "a.xls", "Header", measured_gwl_m=1.7, measured_gwl_kind="measured",
        cone_area_ratio=0.75, collapse_depth_m=3.0,
    )  # fmt: skip
    copy = a_sheet(
        A, "a.csv", None, 2, assumed_gwl_m=1.2, assumed_gwl_kind="assumed",
        collapse_depth_m=3.5,
    )  # fmt: skip
    state = State(a_picture([a_record(A)], [stands, header, copy]))

    values.of_the_cluster(state, stands, [stands, copy, header])

    assert [
        (row["column"], row["values"], row["kept"], row["why"])
        for row in rows_as_decided(state)
    ] == [
        ("measured_gwl_m", "1.7; 2.0", 1.7,
         "a measured level before a derived one, and either before a stated one"),
        ("assumed_gwl_m", "1.2; 1.5", 1.2, "the first sheet in the order of the source"),
        ("collapse_depth_m", "3.0; 3.5", 3.5, "the sheet of the trace"),
        ("cone_area_ratio", "0.75; 0.8", 0.8, "the sheet of the trace"),
    ]  # fmt: skip
    assert rows_as_decided(state)[0]["sheets"] == (
        "2.0 in a.xls / Data; 1.7 in a.xls / Header"
    )


def test_of_sheets_that_rank_alike_the_value_most_state_is_kept_and_said_so() -> None:
    stands = a_sheet(A, "a.xls", "Data", 1)
    sheets = [
        a_sheet(A, "a.xls", "S1", cone_area_ratio=0.8),
        a_sheet(A, "a.xls", "S2", cone_area_ratio=0.75),
        a_sheet(A, "a.xls", "S3", cone_area_ratio=0.75),
    ]
    state = State(a_picture([a_record(A)], [stands, *sheets]))

    values.of_the_cluster(state, stands, [stands, *sheets])

    assert [(row["kept"], row["why"]) for row in rows_as_decided(state)] == [
        (0.75, "the value most sheets state")
    ]


def test_a_sheet_that_states_its_value_under_two_labels_counts_once() -> None:
    """Two findings of one sheet are one sheet: 0.75 is still the value most state."""
    stands = a_sheet(A, "a.xls", "Data", 1)
    twice = a_sheet(A, "a.xls", "S1", cone_area_ratio=0.8)
    twice = replace(
        twice, labels={"cone_area_ratio": ("cone area ratio", "net area ratio")}
    )
    sheets = [
        twice,
        a_sheet(A, "a.xls", "S2", cone_area_ratio=0.75),
        a_sheet(A, "a.xls", "S3", cone_area_ratio=0.75),
    ]
    state = State(a_picture([a_record(A)], [stands, *sheets]))

    values.of_the_cluster(state, stands, [stands, *sheets])

    assert [(row["kept"], row["why"]) for row in rows_as_decided(state)] == [
        (0.75, "the value most sheets state")
    ]


def test_a_reason_under_a_label_of_its_own_is_taken_before_one_in_a_remark() -> None:
    """The label of the finding that gives a sheet its value ranks it, as the reader does."""
    stands = a_sheet(A, "a.xls", "Data", 1)
    remark = a_sheet(
        A, "a.xls", "Notes", termination_class="rods",
        termination_as_written="rods bent",
    )  # fmt: skip
    remark = replace(remark, labels={"termination_class": ("Remarks",)})
    labelled = a_sheet(
        A, "a.xls", "Notes 2", termination_class="target depth",
        termination_as_written="target",
    )  # fmt: skip
    labelled = replace(labelled, labels={"termination_class": ("Termination",)})
    state = State(a_picture([a_record(A)], [stands, remark, labelled]))

    values.of_the_cluster(state, stands, [stands, remark, labelled])

    assert state.values_of(stands)["termination_class"] == "target depth"
    assert [row["why"] for row in rows_as_decided(state)] == [
        (
            "a reason under a label of its own before one in a remark, and either"
            " before a target depth that was not reached"
        )
    ]


def _apart(sheets: Sequence[Sheet]) -> list[list[Sheet]]:
    """Soundings that are no copies of each other."""
    return [[sheet] for sheet in sheets]


def _copies(sheets: Sequence[Sheet]) -> list[list[Sheet]]:
    """Soundings that are copies of one sounding, one reaching deeper."""
    return [list(sheets)]


def test_a_sounding_takes_no_value_of_another_sounding_of_its_record() -> None:
    """Decided by the owner: a predrill, a reason, a collapse depth, a level and an
    area ratio belong to one push; another sounding's are not this one's."""
    with_them = a_sheet(
        A, "a.xls", "CPT1", 1, predrill_depth_m=1.2, measured_gwl_m=2.0,
        measured_gwl_kind="stated", collapse_depth_m=0.0, cone_area_ratio=0.8,
        termination_class="tip resistance", termination_as_written="qc limit",
    )  # fmt: skip
    without = a_sheet(A, "a.xls", "CPT2", 2)
    state = State(a_picture([a_record(A)], [with_them, without]))

    values.record_wide(state, _apart)

    assert state.values_of(without) == without.values
    assert state.given == {}
    assert state.conflicts == []


def test_a_sounding_without_a_predrill_takes_the_one_its_copies_agree_on() -> None:
    with_one = a_sheet(A, "a.xls", "CPT1", 1, predrill_depth_m=1.2)
    without = a_sheet(A, "a.csv", None, 2)
    other_record = a_sheet(B, "b.xls", "CPT1", 3)
    state = State(
        a_picture([a_record(A), a_record(B)], [with_one, without, other_record])
    )

    values.record_wide(state, _copies)

    assert state.values_of(without)["predrill_depth_m"] == 1.2
    assert state.given == {without.key: {"predrill_depth_m": (1.2, with_one.key)}}
    assert state.values_of(other_record)["predrill_depth_m"] is None
    assert state.conflicts == []


def test_a_sheet_of_values_gives_nothing_where_its_record_holds_two_soundings() -> None:
    """It could be of either: no value is given."""
    one, other = a_sheet(A, "a.xls", "CPT1", 1), a_sheet(A, "a.xls", "CPT2", 2)
    header = a_sheet(A, "b.xls", "Header", predrill_depth_m=1.2)
    state = State(a_picture([a_record(A)], [one, other, header]))

    values.record_wide(state, _apart)

    assert state.given == {}


def test_where_the_sheets_differ_nothing_is_filled_and_they_are_listed() -> None:
    one = a_sheet(A, "a.xls", "CPT1", 1, predrill_depth_m=1.2)
    other = a_sheet(A, "a.xls", "CPT2", 2, predrill_depth_m=1.5)
    without = a_sheet(A, "a.xls", "CPT3", 3)
    state = State(a_picture([a_record(A)], [one, other, without]))

    values.record_wide(state, _copies)

    assert state.given == {}
    assert rows_as_decided(state) == [
        {
            "record_id": A,
            "source_record_id": "1",
            "column": "predrill_depth_m",
            "values": "1.2; 1.5",
            "cpt_id": None,
            "sheets": "1.2 in a.xls / CPT1; 1.5 in a.xls / CPT2",
            "kept": None,
            "why": "the sheets of the sounding differ: none of them is given the value",
        }
    ]


def test_what_a_sheet_states_is_never_replaced_record_wide() -> None:
    stated = a_sheet(
        A, "a.xls", "CPT1", 1, measured_gwl_m=2.0, measured_gwl_kind="stated"
    )
    stated_too = a_sheet(
        A, "a.xls", "CPT2", 2, measured_gwl_m=2.0, measured_gwl_kind="measured"
    )
    without = a_sheet(A, "a.xls", "CPT3", 3)
    state = State(a_picture([a_record(A)], [stated, stated_too, without]))

    values.record_wide(state, _copies)

    # The sheets agree on 2.0 m; the one without takes it with the better kind.
    assert state.values_of(stated)["measured_gwl_kind"] == "stated"
    assert state.values_of(without)["measured_gwl_m"] == 2.0
    assert state.values_of(without)["measured_gwl_kind"] == "measured"


def test_a_sheet_of_values_that_is_left_gives_its_value_to_the_one_sounding() -> None:
    sounding = a_sheet(A, "a.xls", "Data", 1)
    header = a_sheet(A, "b.xls", "Header", collapse_depth_m=3.5)
    state = State(a_picture([a_record(A)], [sounding, header]))

    values.record_wide(state, _apart)

    assert state.given[sounding.key] == {"collapse_depth_m": (3.5, header.key)}


def test_a_value_taken_from_a_folded_sounding_names_its_sheet() -> None:
    stands = a_sheet(A, "a.xls", "Data", 1)
    copy = a_sheet(A, "a.csv", None, 2, predrill_depth_m=1.2)
    state = State(a_picture([a_record(A)], [stands, copy]))

    values.of_the_cluster(state, stands, [stands, copy])
    state.fold(("cpt", 2), 1, "same sounding in one record", {})

    assert state.given[stands.key]["predrill_depth_m"] == (1.2, copy.key)
    assert state.values_of(stands)["predrill_depth_m"] == 1.2


def test_a_better_kind_of_the_same_value_names_the_sheet_that_gives_it() -> None:
    """The whole value goes with its kind: the link must lead to the giving sheet."""
    stands = a_sheet(
        A, "a.xls", "Data", 1, measured_gwl_m=1.7, measured_gwl_kind="stated"
    )
    header = a_sheet(
        A, "a.xls", "Header", measured_gwl_m=1.7, measured_gwl_kind="measured"
    )
    state = State(a_picture([a_record(A)], [stands, header]))

    values.of_the_cluster(state, stands, [stands, header])

    assert state.given[stands.key] == {
        "measured_gwl_m": (1.7, header.key),
        "measured_gwl_kind": ("measured", header.key),
    }


def test_a_value_filled_record_wide_names_the_sheet_that_states_it() -> None:
    """Found by the review on the whole mirror: 250 values had no finding.

    A sounding that was given its level by a header sheet passes it on
    to a copy of it that stands beside it: the header states it, not the
    sounding.
    """
    first = a_sheet(A, "a.xls", "CPT1", 1)
    header = a_sheet(
        A, "a.xls", "Header", measured_gwl_m=1.7, measured_gwl_kind="measured"
    )
    second = a_sheet(A, "b.xls", "CPT1 deeper", 2)
    state = State(a_picture([a_record(A)], [first, header, second]))
    values.of_the_cluster(state, first, [first, header])
    state.drop_sheet(header.key)

    values.record_wide(state, _copies)

    assert state.given[second.key] == {
        "measured_gwl_m": (1.7, header.key),
        "measured_gwl_kind": ("measured", header.key),
    }


def test_a_sounding_is_filled_from_a_copy_only_where_it_states_nothing() -> None:
    stands = a_sheet(
        A, "a.xls", "Data", 1, measured_gwl_m=2.0, measured_gwl_kind="stated"
    )
    copy = a_sheet(
        B, "b.xls", "Data", 2, measured_gwl_m=1.7, measured_gwl_kind="measured",
        termination_class="tip resistance", termination_as_written="Tip refusal",
    )  # fmt: skip
    state = State(a_picture([a_record(A), a_record(B)], [stands, copy]))

    values.fill_from(state, stands, copy)

    held = state.values_of(stands)
    assert (held["measured_gwl_m"], held["measured_gwl_kind"]) == (2.0, "stated")
    assert (held["termination_class"], held["termination_as_written"]) == (
        "tip resistance",
        "Tip refusal",
    )
    assert state.given[stands.key] == {
        "termination_class": ("tip resistance", copy.key),
        "termination_as_written": ("Tip refusal", copy.key),
    }


def test_the_groups_and_the_findings_they_make_are_these_field_by_field() -> None:
    """Each group of columns, and the finding it makes of a sheet, every field.

    The choice ranks a value by the finding it is made into, so a field
    given to another field (the kind of a reason in place of its words) must
    show here. The ``repr`` names every field with its value and its type.

    If you change ``_GROUPS`` on purpose, write the new reprs here, and give
    the sheet below a value for each new column. The change needs a
    CHANGELOG entry and the proof of AGENTS.md rule 8.
    """
    assert [repr(group) for group in values._GROUPS] == [
        (
            "_Group(chosen_as='groundwater_level', quantity='groundwater_level',"
            " value='measured_gwl_m', kind='measured_gwl_kind', written=None,"
            " kinds=('measured', 'derived', 'stated'), never=('estimated', 'assumed'))"
        ),
        (
            "_Group(chosen_as='assumed_groundwater_level',"
            " quantity='groundwater_level', value='assumed_gwl_m',"
            " kind='assumed_gwl_kind', written=None, kinds=('estimated', 'assumed'),"
            " never=())"
        ),
        (
            "_Group(chosen_as='collapse_depth', quantity='collapse_depth',"
            " value='collapse_depth_m', kind=None, written=None, kinds=('stated',),"
            " never=())"
        ),
        (
            "_Group(chosen_as='cone_area_ratio', quantity='cone_area_ratio',"
            " value='cone_area_ratio', kind=None, written=None, kinds=('stated',),"
            " never=())"
        ),
        (
            "_Group(chosen_as='predrill_depth', quantity='predrill_depth',"
            " value='predrill_depth_m', kind=None, written=None, kinds=('stated',),"
            " never=())"
        ),
        (
            "_Group(chosen_as='termination_reason', quantity='termination_reason',"
            " value='termination_class', kind=None, written='termination_as_written',"
            " kinds=('stated',), never=())"
        ),
    ]
    # An assumed level whose sheet names no kind takes the last kind of its
    # group.
    sheet = {
        "measured_gwl_m": 1.5,
        "measured_gwl_kind": "derived",
        "assumed_gwl_m": 2.0,
        "assumed_gwl_kind": None,
        "collapse_depth_m": 3.5,
        "cone_area_ratio": 0.8,
        "predrill_depth_m": 0.6,
        "termination_class": "refused",
        "termination_as_written": "Refusal on gravel",
    }
    assert [
        repr(values._finding(group, sheet, "a label")) for group in values._GROUPS
    ] == [
        (
            "Finding(quantity='groundwater_level', value=1.5, kind='derived',"
            " label='a label', written='1.5', row=0, column=0, note='')"
        ),
        (
            "Finding(quantity='groundwater_level', value=2.0, kind='assumed',"
            " label='a label', written='2.0', row=0, column=0, note='')"
        ),
        (
            "Finding(quantity='collapse_depth', value=3.5, kind='stated',"
            " label='a label', written='3.5', row=0, column=0, note='')"
        ),
        (
            "Finding(quantity='cone_area_ratio', value=0.8, kind='stated',"
            " label='a label', written='0.8', row=0, column=0, note='')"
        ),
        (
            "Finding(quantity='predrill_depth', value=0.6, kind='stated',"
            " label='a label', written='0.6', row=0, column=0, note='')"
        ),
        (
            "Finding(quantity='termination_reason', value=None, kind='refused',"
            " label='a label', written='Refusal on gravel', row=0, column=0, note='')"
        ),
    ]
    # A reason stated without its words is written as its class.
    assert repr(
        values._finding(
            values._GROUPS[-1],
            {"termination_class": "refused", "termination_as_written": None},
        )
    ) == (
        "Finding(quantity='termination_reason', value=None, kind='refused',"
        " label='', written='refused', row=0, column=0, note='')"
    )

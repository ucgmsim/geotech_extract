"""Reading the databases without writing SQL.

The databases are made once (the fixture ``built`` of ``conftest.py``), by
the commands and the pipeline, from the synthetic source files of the
end-to-end tests, so a change of the shape that breaks a function of the
read module fails here. Each function is
compared with the SQL it stands for.
"""

import itertools
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from geotech_extract import read
from geotech_extract.config import load_defaults
from geotech_extract.curate import combine, run
from geotech_extract.db import shape
from geotech_extract.parameters import curation_parameters, vs30_parameters
from geotech_extract.vs30 import run as vs30_run
from geotech_extract.vs30 import store
from tests.curate.making import DEPTHS, Extracted, trace
from tests.synthetic_workspace import (
    AGS_BOREHOLE,
    CPT,
    CPT_COPY,
    NO_FILES,
    PDF_BOREHOLE,
    SEISMIC_ONLY,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

OF_THE_RECORD = [
    "source",
    "source_record_id",
    "source_type",
    "investigation_name",
    "latitude",
    "longitude",
    "investigation_date",
]


def _columns(table: str) -> list[str]:
    return [column.name for column in shape.table(table).columns]


def _sql(database: Path, query: str, *arguments: object) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(query, arguments).fetchall()
    finally:
        connection.close()


def _rows(frame: pd.DataFrame) -> list[tuple]:
    """Give the rows of a table as SQLite gives them: None for nothing."""
    return [
        tuple(None if pd.isna(value) else value for value in row)
        for row in frame.itertuples(index=False, name=None)
    ]


@pytest.fixture
def con(built: SimpleNamespace) -> Iterator[sqlite3.Connection]:
    """Open the curated database with its site context."""
    connection = read.open_database(built.curated, built.site_context)
    yield connection
    connection.close()


# ---------------------------------------------------------------- the tests


def test_the_fixture_holds_a_merged_record_and_a_folded_test(
    built: SimpleNamespace,
) -> None:
    assert _sql(
        built.curated,
        "select m.source_record_id, i.source_record_id from merged_record d"
        " join record m on m.record_id = d.merged_record_id"
        " join record i on i.record_id = d.into_record_id",
    ) == [(str(CPT_COPY), str(CPT))]
    assert sorted(
        kind for (kind,) in _sql(built.curated, "select test_kind from merged_test")
    ) == ["cpt", "velocity_profile"]


def test_records_gives_every_record_and_its_survivor(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    frame = read.records(con)

    assert list(frame.columns) == [
        *_columns("record"),
        "merged_into_source_record_id",
    ]
    assert _rows(frame) == _sql(
        built.curated,
        f"select {', '.join('r.' + name for name in _columns('record'))},"
        " i.source_record_id from record r"
        " left join record i on i.record_id = r.merged_into_record_id"
        " order by r.record_id",
    )
    assert frame["source_record_id"].tolist() == [
        str(number)
        for number in (CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE, SEISMIC_ONLY)
    ]
    assert frame["merged_into_source_record_id"].tolist() == [
        None,
        str(CPT),
        None,
        None,
        None,
    ]


def test_soundings_gives_each_sounding_with_its_record(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    frame = read.soundings(con)

    assert list(frame.columns) == [*_columns("cpt"), *OF_THE_RECORD]
    assert _rows(frame) == _sql(
        built.curated,
        f"select {', '.join('c.' + name for name in _columns('cpt'))},"
        f" {', '.join('r.' + name for name in OF_THE_RECORD)}"
        " from cpt c join record r using (record_id) order by c.cpt_id",
    )
    # The sounding of the two records stands once, under the survivor.
    assert frame["source_record_id"].tolist() == [str(CPT)]
    assert frame["measured_gwl_m"].tolist() == [1.5]


def test_boreholes_counts_the_tests_and_the_layers(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    frame = read.boreholes(con)

    assert list(frame.columns) == [
        *_columns("borehole"),
        *OF_THE_RECORD,
        "spt_test_count",
        "soil_layer_count",
    ]
    assert _rows(frame) == _sql(
        built.curated,
        f"select {', '.join('b.' + name for name in _columns('borehole'))},"
        f" {', '.join('r.' + name for name in OF_THE_RECORD)},"
        " (select count(*) from spt_test t where t.borehole_id = b.borehole_id),"
        " (select count(*) from soil_layer l where l.borehole_id = b.borehole_id)"
        " from borehole b join record r using (record_id) order by b.borehole_id",
    )
    assert frame["source_record_id"].tolist() == [str(AGS_BOREHOLE), str(PDF_BOREHOLE)]
    assert frame["spt_test_count"].sum() == 4
    assert frame["soil_layer_count"].sum() == 4


def test_velocity_profiles_gives_each_profile_with_its_record(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    frame = read.velocity_profiles(con)

    assert list(frame.columns) == [
        *_columns("velocity_profile"),
        *OF_THE_RECORD,
        "reading_count",
    ]
    assert _rows(frame) == _sql(
        built.curated,
        f"select {', '.join('p.' + name for name in _columns('velocity_profile'))},"
        f" {', '.join('r.' + name for name in OF_THE_RECORD)},"
        " (select count(*) from velocity_reading v"
        "  where v.velocity_profile_id = p.velocity_profile_id)"
        " from velocity_profile p join record r using (record_id)"
        " order by p.velocity_profile_id",
    )
    assert frame["source_record_id"].tolist() == [str(CPT), str(SEISMIC_ONLY)]
    assert frame["reading_count"].tolist() == [3, 3]


def test_cpt_readings_of_a_sounding_and_of_a_record(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    ((cpt_id,),) = _sql(built.curated, "select cpt_id from cpt")
    expected = _sql(
        built.curated,
        f"select {', '.join(_columns('cpt_reading'))} from cpt_reading"
        " where cpt_id = ? order by reading_number",
        cpt_id,
    )

    by_id = read.cpt_readings(con, cpt_id=cpt_id)
    by_record = read.cpt_readings(con, source_record_id=str(CPT))

    assert list(by_id.columns) == _columns("cpt_reading")
    assert _rows(by_id) == expected
    assert len(expected) == 40
    assert _rows(by_record) == expected
    # The number of a record may be given as a number.
    assert _rows(read.cpt_readings(con, source_record_id=CPT)) == expected


def test_spt_tests_of_a_borehole_and_of_a_record(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    ((borehole_id,),) = _sql(
        built.curated,
        "select borehole_id from borehole join record using (record_id)"
        " where source_record_id = ?",
        str(AGS_BOREHOLE),
    )
    expected = _sql(
        built.curated,
        f"select {', '.join(_columns('spt_test'))} from spt_test"
        " where borehole_id = ? order by test_number",
        borehole_id,
    )

    assert expected
    assert list(read.spt_tests(con, borehole_id=borehole_id).columns) == _columns(
        "spt_test"
    )
    assert _rows(read.spt_tests(con, borehole_id=borehole_id)) == expected
    assert _rows(read.spt_tests(con, source_record_id=AGS_BOREHOLE)) == expected


def test_soil_layers_joins_the_soil_types(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    frame = read.soil_layers(con, source_record_id=PDF_BOREHOLE)

    assert list(frame.columns) == [*_columns("soil_layer"), "soil_types"]
    layers = _sql(
        built.curated,
        "select l.borehole_id, l.layer_number, l.top_depth_m, l.bottom_depth_m"
        " from soil_layer l join borehole b using (borehole_id)"
        " join record r using (record_id) where r.source_record_id = ?"
        " order by l.borehole_id, l.layer_number",
        str(PDF_BOREHOLE),
    )
    assert layers
    expected = []
    for layer in layers:
        types = _sql(
            built.curated,
            "select soil_type from soil_layer_type where borehole_id = ?"
            " and layer_number = ? order by soil_type",
            *layer[:2],
        )
        expected.append((*layer, ", ".join(name for (name,) in types) or None))
    assert _rows(frame) == expected
    assert frame["soil_types"].notna().all()
    ((borehole_id, *_),) = {layer[:1] for layer in layers}
    assert _rows(read.soil_layers(con, borehole_id=borehole_id)) == expected


def test_density_layers_of_a_record(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    expected = _sql(
        built.curated,
        f"select {', '.join(_columns('density_layer'))} from density_layer"
        " order by borehole_id, layer_number",
    )
    frames = [
        read.density_layers(con, source_record_id=number)
        for number in (AGS_BOREHOLE, PDF_BOREHOLE)
    ]

    assert list(frames[0].columns) == _columns("density_layer")
    assert len(expected) == 2
    assert sorted(_rows(frames[0]) + _rows(frames[1])) == expected


def test_velocity_readings_of_a_profile_and_of_a_record(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    ((profile_id,),) = _sql(
        built.curated,
        "select velocity_profile_id from velocity_profile join record"
        " using (record_id) where source_record_id = ?",
        str(SEISMIC_ONLY),
    )
    expected = _sql(
        built.curated,
        f"select {', '.join(_columns('velocity_reading'))} from velocity_reading"
        " where velocity_profile_id = ? order by reading_number",
        profile_id,
    )

    by_id = read.velocity_readings(con, velocity_profile_id=profile_id)

    assert list(by_id.columns) == _columns("velocity_reading")
    assert _rows(by_id) == expected
    assert by_id["velocity_m_per_s"].tolist() == [150, 180, 210]
    assert _rows(read.velocity_readings(con, source_record_id=SEISMIC_ONLY)) == expected


def test_a_merged_record_gives_the_tests_of_its_survivor(
    con: sqlite3.Connection,
) -> None:
    of_the_survivor = read.cpt_readings(con, source_record_id=CPT)

    assert len(of_the_survivor) == 40
    assert _rows(read.cpt_readings(con, source_record_id=CPT_COPY)) == _rows(
        of_the_survivor
    )
    assert _rows(read.velocity_readings(con, source_record_id=CPT_COPY)) == _rows(
        read.velocity_readings(con, source_record_id=CPT)
    )
    assert _rows(read.findings(con, source_record_id=CPT_COPY)) == _rows(
        read.findings(con, source_record_id=CPT)
    )


def test_a_folded_sounding_resolves_to_the_one_that_stands(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    ((folded, stands, rule),) = _sql(
        built.curated,
        "select merged_test_id, into_test_id, rule from merged_test"
        " where test_kind = 'cpt'",
    )
    ((record_id,),) = _sql(
        built.curated, "select record_id from cpt where cpt_id = ?", stands
    )

    assert read.resolve(con, "cpt", folded) == {
        "status": "merged",
        "kind": "cpt",
        "id": folded,
        "record_id": record_id,
        "into_id": stands,
        "rule": rule,
        "reason": None,
    }
    assert rule == "same test in a merged record"
    assert read.resolve(con, "cpt", stands) == {
        "status": "row",
        "kind": "cpt",
        "id": stands,
        "record_id": record_id,
        "into_id": None,
        "rule": None,
        "reason": None,
    }
    # Its readings are those of the sounding that stands.
    assert _rows(read.cpt_readings(con, cpt_id=folded)) == _rows(
        read.cpt_readings(con, cpt_id=stands)
    )
    assert read.cpt_readings(con, cpt_id=folded)["cpt_id"].unique().tolist() == [stands]


def _with_merges(built: SimpleNamespace, folder: Path, merges: list[tuple]) -> Path:
    """A copy of the curated database with more rows of merged soundings."""
    copy = folder / "curated.db"
    shutil.copyfile(built.curated, copy)
    writing = sqlite3.connect(copy)
    writing.executemany(
        "insert into merged_test (test_kind, merged_test_id, into_test_id, rule)"
        " values ('cpt', ?, ?, ?)",
        merges,
    )
    writing.commit()
    writing.close()
    return copy


def test_a_chain_of_merges_is_followed_to_the_test_that_stands_with_the_first_rule(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    ((stands, record_id),) = _sql(
        built.curated, "select cpt_id, record_id from cpt order by cpt_id limit 1"
    )
    copy = _with_merges(
        built,
        tmp_path,
        [
            (20_000_990, 20_000_991, "same sounding in one record"),
            (20_000_991, stands, "same test in a merged record"),
        ],
    )

    connection = read.open_database(copy, built.site_context)
    try:
        assert read.resolve(connection, "cpt", 20_000_990) == {
            "status": "merged",
            "kind": "cpt",
            "id": 20_000_990,
            "record_id": record_id,
            "into_id": stands,
            "rule": "same sounding in one record",
            "reason": None,
        }
    finally:
        connection.close()


@pytest.mark.parametrize(
    "merges",
    [
        # Into a test that has no row and is merged into nothing.
        [(20_000_980, 20_000_981, "same sounding in one record")],
        # Round in a circle.
        [
            (20_000_980, 20_000_981, "same sounding in one record"),
            (20_000_981, 20_000_980, "same sounding in one record"),
        ],
    ],
)
def test_merges_that_end_at_no_test_are_refused(
    built: SimpleNamespace, tmp_path: Path, merges: list[tuple]
) -> None:
    copy = _with_merges(built, tmp_path, merges)

    connection = read.open_database(copy, built.site_context)
    try:
        with pytest.raises(
            read.ReadError,
            match="^the cpt 20000980 was merged into a test that the database does "
            "not hold: the database does not resolve its own ids$",
        ):
            read.resolve(connection, "cpt", 20_000_980)
    finally:
        connection.close()


def test_a_merge_is_read_with_its_rule_and_only_for_its_kind(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    copy = _with_merges(
        built, tmp_path, [(20_000_990, 20_000_991, "same sounding in one record")]
    )
    connection = read.open_database(copy, built.site_context)
    try:
        assert read._merged_into(connection, "cpt", 20_000_990) == (
            20_000_991,
            "same sounding in one record",
        )
        assert read._merged_into(connection, "cpt", 20_000_991) is None
        assert read._merged_into(connection, "borehole", 20_000_990) is None
    finally:
        connection.close()


def test_an_answer_is_the_unknown_one_with_what_was_found_in_its_place() -> None:
    unknown: dict[str, object] = {"status": "unknown", "kind": "cpt", "id": 7, "record_id": None,
               "into_id": None, "rule": None, "reason": None}  # fmt: skip

    answer = read._status(unknown, "merged", record_id=3, into_id=9, rule="r")

    assert list(answer.items()) == [
        ("status", "merged"),
        ("kind", "cpt"),
        ("id", 7),
        ("record_id", 3),
        ("into_id", 9),
        ("rule", "r"),
        ("reason", None),
    ]
    # The answer of the unknown id is not changed.
    assert unknown["status"] == "unknown" and unknown["record_id"] is None


def test_a_record_resolves_to_itself_or_to_its_survivor(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    ids = dict(_sql(built.curated, "select source_record_id, record_id from record"))

    assert read.resolve_record(con, str(CPT)) == {
        "status": "row",
        "source": "local",
        "source_record_id": str(CPT),
        "record_id": ids[str(CPT)],
        "into_record_id": None,
        "into_source_record_id": None,
        "rule": None,
        "reason": None,
    }
    assert read.resolve_record(con, CPT_COPY, source="local") == {
        "status": "merged",
        "source": "local",
        "source_record_id": str(CPT_COPY),
        "record_id": ids[str(CPT_COPY)],
        "into_record_id": ids[str(CPT)],
        "into_source_record_id": str(CPT),
        "rule": "identical readings",
        "reason": None,
    }


def test_a_number_that_two_sources_use_is_refused_unless_the_source_is_named(
    tmp_path: Path,
) -> None:
    """Record 3 of the source nzgd, and a record 3 of another source.

    A number asked without its source must name one record: two sources
    that both have it are refused, before the record is read.
    """
    made = Extracted(tmp_path)
    of_nzgd = made.record(3)
    # The same record, under the source other and the next record_id.
    others = ", ".join(
        name for name in _columns("record") if name not in ("record_id", "source")
    )
    made.connection.execute(
        f"insert into record (record_id, source, {others})"
        f" select ?, 'other', {others} from record where record_id = ?",
        (of_nzgd + 1, of_nzgd),
    )
    made.connection.commit()
    made.connection.close()
    con = read.open_database(made.path)
    try:
        with pytest.raises(read.ReadError) as refused:
            read.resolve_record(con, "3")
        assert str(refused.value) == (
            "the sources nzgd, other each have a record 3: name the source"
        )
        assert read.resolve_record(con, "3", source="nzgd")["record_id"] == of_nzgd
        assert read.resolve_record(con, "3", source="other")["record_id"] == (
            of_nzgd + 1
        )
    finally:
        con.close()


def test_an_id_that_was_never_given_is_unknown(con: sqlite3.Connection) -> None:
    assert read.resolve(con, "cpt", 29_999_999)["status"] == "unknown"
    # A record of the catalog that no file gave data of was never numbered.
    assert read.resolve_record(con, NO_FILES)["status"] == "unknown"
    assert read.resolve_record(con, CPT, source="elsewhere")["status"] == "unknown"
    assert read.cpt_readings(con, cpt_id=29_999_999).empty
    assert list(read.cpt_readings(con, source_record_id=NO_FILES).columns) == _columns(
        "cpt_reading"
    )
    with pytest.raises(ValueError, match="kind"):
        read.resolve(con, "sounding", 20_000_001)


def test_the_findings_say_which_was_chosen(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    ((cpt_id, record_id),) = _sql(built.curated, "select cpt_id, record_id from cpt")

    frame = read.findings(con, cpt_id=cpt_id)

    assert list(frame.columns) == [*_columns("finding"), "is_chosen"]
    # The findings of the record and of the record merged into it.
    assert _rows(frame) == _sql(
        built.curated,
        f"select {', '.join('f.' + name for name in _columns('finding'))},"
        " exists (select 1 from value_source v where v.test_kind = 'cpt'"
        "  and v.test_id = ? and v.finding_id = f.finding_id)"
        " from finding f join record r using (record_id)"
        " where f.test_kind = 'cpt' and ? in (r.record_id, r.merged_into_record_id)"
        " order by f.finding_id",
        cpt_id,
        record_id,
    )
    assert set(frame["is_chosen"]) == {0, 1}
    chosen = frame[frame["is_chosen"] == 1]
    assert sorted(chosen["quantity"]) == [
        "groundwater level",
        "groundwater level",
        "termination reason",
    ]
    of_the_borehole = read.findings(con, source_record_id=AGS_BOREHOLE)
    assert set(of_the_borehole["test_kind"]) == {"borehole"}
    assert of_the_borehole["is_chosen"].sum() == 2


_SELECTED = ", ".join(f"f.{name}" for name in _columns("finding"))
_FINDINGS_OF_A_RECORD = (
    f"SELECT {_SELECTED}, EXISTS (SELECT 1 FROM value_source v"
    " WHERE v.finding_id = f.finding_id) AS is_chosen"
    " FROM finding f JOIN record r USING (record_id)"
    " WHERE (r.record_id = ? OR r.merged_into_record_id = ?)"
    " ORDER BY f.finding_id"
)
_FINDINGS_OF_A_TEST = (
    f"SELECT {_SELECTED}, EXISTS (SELECT 1 FROM value_source v"
    " WHERE v.finding_id = f.finding_id AND v.test_kind = ? AND v.test_id = ?)"
    " AS is_chosen"
    " FROM finding f JOIN record r USING (record_id)"
    " WHERE (r.record_id = ? OR r.merged_into_record_id = ?) AND f.test_kind = ?"
    " ORDER BY f.finding_id"
)
_WHAT_BECAME_OF: dict[str, dict[str, object]] = {
    "row": {"status": "row", "id": 7, "record_id": 3, "into_id": None},
    "merged": {"status": "merged", "id": 7, "record_id": 3, "into_id": 9},
    "rejected": {"status": "rejected", "id": 7, "record_id": 3, "into_id": None},
    "retired": {"status": "retired", "id": 7, "record_id": 3, "into_id": None},
    "unknown": {"status": "unknown", "id": 7, "record_id": None, "into_id": None},
}
"""What :func:`read.resolve` may say of the test 7, by its status."""


@pytest.mark.parametrize(
    ("asked", "kind"),
    [("cpt_id", "cpt"), ("borehole_id", "borehole"), ("dilatometer_id", "dilatometer")],
)
@pytest.mark.parametrize("status", list(_WHAT_BECAME_OF))
@pytest.mark.parametrize("test_id", [7, 0])
def test_the_query_of_the_findings_of_a_test_is_this(
    monkeypatch: pytest.MonkeyPatch, asked: str, kind: str, status: str, test_id: int
) -> None:
    """The SQL of read.findings and its arguments, for each kind and what became of the id.

    The id 0 is given as any other id: it is asked of read.resolve.
    """
    asked_of_resolve = []
    queried = []

    def resolve(con: object, kind: str, test_id: int) -> dict[str, object]:
        asked_of_resolve.append((con, kind, test_id))
        return _WHAT_BECAME_OF[status]

    def frame(con: object, sql: str, arguments: tuple = ()) -> str:
        queried.append((con, sql, arguments))
        return "the table"

    monkeypatch.setattr(read, "resolve", resolve)
    monkeypatch.setattr(read, "_frame", frame)
    con = object()

    assert read.findings(con, **{asked: test_id}) == "the table"  # ty: ignore[invalid-argument-type]

    stands = {"merged": 9}.get(status, 7)
    record_id = 3 if status in ("row", "merged") else None
    assert asked_of_resolve == [(con, kind, test_id)]
    assert queried == [
        (con, _FINDINGS_OF_A_TEST, (kind, stands, record_id, record_id, kind))
    ]


@pytest.mark.parametrize("holding", [3, None])
@pytest.mark.parametrize("number", ["12", 12, 12.0, 0, ""])
def test_the_query_of_the_findings_of_a_record_is_this(
    monkeypatch: pytest.MonkeyPatch, holding: int | None, number: object
) -> None:
    """The SQL of read.findings and its arguments, for a record that has data or none.

    The number 0 and an empty number are given as any other: they are asked
    of the record that holds the data.
    """
    asked_of_holding = []
    queried = []

    def record_holding(con: object, source_record_id: object) -> int | None:
        asked_of_holding.append((con, source_record_id))
        return holding

    def frame(con: object, sql: str, arguments: tuple = ()) -> str:
        queried.append((con, sql, arguments))
        return "the table"

    monkeypatch.setattr(read, "_record_holding", record_holding)
    monkeypatch.setattr(read, "_frame", frame)
    con = object()

    assert read.findings(con, source_record_id=number) == "the table"  # ty: ignore[invalid-argument-type]

    assert asked_of_holding == [(con, number)]
    assert queried == [(con, _FINDINGS_OF_A_RECORD, (holding, holding))]


@pytest.mark.parametrize(
    "given",
    [
        given
        for size in (0, 2, 3, 4)
        for given in itertools.combinations(
            ("cpt_id", "borehole_id", "dilatometer_id", "source_record_id"), size
        )
    ],
)
def test_the_findings_are_asked_by_one_of_the_four_or_refused(
    monkeypatch: pytest.MonkeyPatch, given: tuple[str, ...]
) -> None:
    """Every other number of the four arguments is refused, in these words, before any query."""
    monkeypatch.setattr(read, "_frame", lambda *arguments: pytest.fail("a query ran"))

    with pytest.raises(ValueError) as refused:
        read.findings(object(), **dict.fromkeys(given, 7))  # ty: ignore[invalid-argument-type]

    assert str(refused.value) == (
        "give cpt_id, borehole_id, dilatometer_id or source_record_id, one of the four"
    )


def test_place_names_and_model_values_of_the_records(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    names = read.place_names(con)
    values = read.model_values(con)

    assert list(names.columns) == [
        "record_id",
        "source",
        "source_record_id",
        "region",
        "district",
        "city",
        "suburb",
    ]
    ids = dict(_sql(built.curated, "select record_id, source_record_id from record"))
    assert _rows(names) == [
        (row[0], "local", ids[row[0]], *row[1:])
        for row in _sql(
            built.site_context,
            "select record_id, region, district, city, suburb from record_place_name"
            " order by record_id",
        )
    ]
    assert list(values.columns) == [
        "record_id",
        "source",
        "source_record_id",
        *(model.name for model in shape.MODELS),
    ]
    assert _rows(values) == [
        (row[0], "local", ids[row[0]], *row[1:])
        for row in _sql(
            built.site_context,
            "select * from record_model_values order by record_id",
        )
    ]
    assert values["foster_2019_vs30"].tolist() == [400.0] * 5


def test_the_place_names_need_the_site_context(built: SimpleNamespace) -> None:
    alone = read.open_database(built.curated)
    try:
        with pytest.raises(read.ReadError, match="site_context"):
            read.place_names(alone)
        with pytest.raises(read.ReadError, match="site_context"):
            read.model_values(alone)
        # Everything else is read without it.
        assert len(read.soundings(alone)) == 1
    finally:
        alone.close()


def test_a_combined_file_reads_its_own_site_context(
    built: SimpleNamespace, con: sqlite3.Connection
) -> None:
    combined = read.open_database(built.combined)
    try:
        assert _rows(read.place_names(combined)) == _rows(read.place_names(con))
        assert _rows(read.model_values(combined)) == _rows(read.model_values(con))
        assert _rows(read.soundings(combined)) == _rows(read.soundings(con))
    finally:
        combined.close()
    with pytest.raises(read.ReadError, match="combined"):
        read.open_database(built.combined, built.site_context)


@pytest.fixture(scope="module")
def with_vs30(
    built: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> SimpleNamespace:
    """The Vs30 estimates of the build, and the combined file with them."""
    folder = tmp_path_factory.mktemp("with_vs30")
    estimates = folder / "vs30_estimates.db"
    vs30_run.run(
        built.curated,
        built.site_context,
        estimates,
        vs30_parameters(load_defaults()["parameters"]),
        run_info=store.RunInfo(
            made_at="2026-12-03T01:02:03Z",
            package_version="0.9.0",
            git_commit="abc1234",
            settings="{}",
        ),
        workers=1,
    )
    combined = folder / "combined_with_vs30.db"
    combine.combine(
        built.curated, [built.site_context], combined, vs30_estimates=estimates
    )
    return SimpleNamespace(estimates=estimates, combined=combined)


def test_a_combined_file_with_the_vs30_estimates_reads_as_a_combined_one(
    built: SimpleNamespace, con: sqlite3.Connection, with_vs30: SimpleNamespace
) -> None:
    combined = read.open_database(with_vs30.combined)
    try:
        assert len(read.soundings(con)) and len(read.boreholes(con))
        for function in (
            read.soundings,
            read.boreholes,
            read.records,
            read.place_names,
            read.model_values,
        ):
            assert _rows(function(combined)) == _rows(function(con)), function
        assert _rows(read.spt_tests(combined, source_record_id=AGS_BOREHOLE)) == _rows(
            read.spt_tests(con, source_record_id=AGS_BOREHOLE)
        )
    finally:
        combined.close()
    with pytest.raises(read.ReadError, match="combined"):
        read.open_database(with_vs30.combined, built.site_context)


def test_the_file_of_vs30_estimates_is_no_database_of_the_tests(
    built: SimpleNamespace, with_vs30: SimpleNamespace
) -> None:
    with pytest.raises(
        read.ReadError,
        match="Vs30 estimates.*not a database of.*gex combine --with-vs30",
    ):
        read.open_database(with_vs30.estimates)
    with pytest.raises(read.ReadError, match="Vs30 estimates.*not a database of"):
        read.open_database(built.curated, with_vs30.estimates)


def test_the_as_extracted_database_is_read_the_same_way(
    built: SimpleNamespace,
) -> None:
    every_reading = read.open_database(built.as_extracted, built.site_context)
    try:
        assert read.soundings(every_reading)["source_record_id"].tolist() == [
            str(CPT),
            str(CPT_COPY),
        ]
        own = read.cpt_readings(every_reading, source_record_id=CPT_COPY)
        assert len(own) == 40
        assert read.resolve_record(every_reading, CPT_COPY)["status"] == "row"
        assert len(read.place_names(every_reading)) == 4
    finally:
        every_reading.close()


def test_a_file_that_is_no_database_of_ours_is_refused(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    text = tmp_path / "notes.db"
    text.write_text("not a database")
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()

    for path in (text, empty, tmp_path / "nowhere.db"):
        with pytest.raises(read.ReadError, match=path.name):
            read.open_database(path)
        with pytest.raises(read.ReadError, match=path.name):
            read.open_database(built.curated, path)
    assert not (tmp_path / "nowhere.db").exists()


def test_a_database_without_build_info_is_said_to_be_such_as_the_old_layout(
    tmp_path: Path,
) -> None:
    """The one file of the releases up to v0.9.0 has tables, and no build_info.

    The tables are made up: nothing of the package names one of the old
    layout's (tests/test_repo_hygiene.py).
    """
    old = tmp_path / "nzgd.db"
    connection = sqlite3.connect(old)
    connection.execute("CREATE TABLE a_table (an_id INTEGER PRIMARY KEY)")
    connection.close()

    with pytest.raises(read.ReadError) as raised:
        read.open_database(old)

    assert str(raised.value) == (
        f"{old} is a database without build_info, which every database of the "
        "layout this version reads holds: this version does not read it. A "
        "database of the old layout, the one file of the releases up to v0.9.0, "
        "is such a database: it is read with SQL, as any SQLite database, and "
        "docs/migrating-from-the-old-shape.md says where each of its tables went "
        "in the databases of this version"
    )
    assert "not a database made by gex" not in str(raised.value)


def test_a_database_in_the_wrong_place_is_refused(built: SimpleNamespace) -> None:
    with pytest.raises(read.ReadError, match="site_context"):
        read.open_database(built.site_context)
    with pytest.raises(read.ReadError, match="site context"):
        read.open_database(built.curated, built.as_extracted)


def test_a_database_of_another_schema_version_is_refused(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    older = tmp_path / "older.db"
    shutil.copy(built.curated, older)
    connection = sqlite3.connect(older)
    connection.execute("update build_info set schema_version = schema_version - 1")
    connection.commit()
    connection.close()

    # The refusal says what to do with such a database.
    with pytest.raises(read.ReadError, match="schema version.*build_info.*SQL"):
        read.open_database(older)


def test_a_site_context_of_another_build_is_refused(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    other = tmp_path / "site_context.db"
    shutil.copy(built.site_context, other)
    connection = sqlite3.connect(other)
    connection.execute("update build_info set build_id = 'another build'")
    connection.commit()
    connection.close()

    with pytest.raises(read.ReadError, match="another build"):
        read.open_database(built.curated, other)


def test_the_database_is_opened_read_only(con: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        con.execute("delete from cpt")
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        con.execute("delete from context.model")


def test_an_id_taken_from_a_table_reads_like_a_plain_number(
    con: sqlite3.Connection,
) -> None:
    """pandas gives a number of its own kind, which SQLite would not know."""
    cpt_id = read.soundings(con)["cpt_id"].iloc[0]
    borehole_id = read.boreholes(con)["borehole_id"].to_numpy()[0]
    profile_id = read.velocity_profiles(con)["velocity_profile_id"].max()
    assert not isinstance(cpt_id, int)

    assert len(read.cpt_readings(con, cpt_id=cpt_id)) == 40
    assert read.resolve(con, "cpt", cpt_id)["status"] == "row"
    assert read.resolve(con, "cpt", cpt_id)["id"] == int(cpt_id)
    assert isinstance(read.resolve(con, "cpt", cpt_id)["id"], int)
    assert read.findings(con, cpt_id=cpt_id)["is_chosen"].sum() == 3
    assert len(read.spt_tests(con, borehole_id=borehole_id)) == 2
    assert len(read.soil_layers(con, borehole_id=borehole_id)) == 2
    assert len(read.velocity_readings(con, velocity_profile_id=profile_id)) == 3
    assert len(read.findings(con, borehole_id=borehole_id)) > 0


def test_the_number_of_a_record_may_be_a_number_of_any_kind(
    con: sqlite3.Connection,
) -> None:
    """A column of a CSV with gaps gives 2.0 for the record 2."""
    merged = read.resolve_record(con, CPT_COPY)
    numbers = pd.Series([float(CPT_COPY), None])

    assert merged["status"] == "merged"
    assert read.resolve_record(con, numbers.iloc[0]) == merged
    assert read.resolve_record(con, pd.Series([CPT_COPY]).iloc[0]) == merged
    assert read.resolve_record(con, f" {CPT_COPY} ") == merged
    assert len(read.cpt_readings(con, source_record_id=numbers.iloc[0])) == 40
    with pytest.raises(ValueError, match="not the number of a record"):
        read.resolve_record(con, 2.5)
    with pytest.raises(ValueError, match="not the number of a record"):
        read.resolve_record(con, numbers.iloc[1])


def test_an_id_of_another_kind_is_refused_with_the_kind_it_is_of(
    con: sqlite3.Connection,
) -> None:
    """Each kind has its range of ids: a sounding's id is never a borehole's."""
    (cpt_id,) = read.soundings(con)["cpt_id"].iloc[:1]

    with pytest.raises(ValueError) as raised:
        read.resolve(con, "borehole", cpt_id)

    assert str(raised.value) == (
        f"{cpt_id} is not an id of kind borehole, whose ids run from 30000001 to "
        "40000000: it is in the range of the ids of kind cpt"
    )
    with pytest.raises(ValueError, match="in the range of the ids of kind cpt"):
        read.spt_tests(con, borehole_id=cpt_id)
    with pytest.raises(ValueError, match="in the range of the ids of kind record"):
        read.resolve(con, "dilatometer", 10_000_001)


def test_the_number_of_a_record_written_with_a_fraction_of_zeros_is_the_number(
    con: sqlite3.Connection,
) -> None:
    """A column with gaps read as text gives "2.0" for the record 2."""
    merged = read.resolve_record(con, CPT_COPY)

    assert read.resolve_record(con, f"{CPT_COPY}.0") == merged
    assert read.resolve_record(con, f" {CPT_COPY}.00 ") == merged
    assert len(read.cpt_readings(con, source_record_id=f"{CPT}.0")) == 40


def test_what_is_no_whole_number_is_no_id(con: sqlite3.Connection) -> None:
    for wrong in ("20000001", 20000001.0, None):
        with pytest.raises(TypeError, match="id"):
            read.resolve(con, "cpt", wrong)  # ty: ignore[invalid-argument-type]
    with pytest.raises(TypeError, match="id"):
        read.cpt_readings(con, cpt_id="20000001")  # ty: ignore[invalid-argument-type]


def test_asking_by_both_or_by_neither_is_refused(con: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="cpt_id or source_record_id"):
        read.cpt_readings(con)
    with pytest.raises(ValueError, match="cpt_id or source_record_id"):
        read.cpt_readings(con, cpt_id=20_000_001, source_record_id=CPT)
    with pytest.raises(ValueError, match="borehole_id or source_record_id"):
        read.spt_tests(con)
    with pytest.raises(
        ValueError, match="cpt_id, borehole_id, dilatometer_id or source_record_id"
    ):
        read.findings(con)
    with pytest.raises(ValueError, match="dilatometer_id or source_record_id"):
        read.dilatometer_readings(con)
    with pytest.raises(ValueError, match="one of the four"):
        read.findings(con, cpt_id=20_000_001, dilatometer_id=50_000_001)


def test_a_rejected_test_and_a_retired_id_say_so(tmp_path: Path) -> None:
    """Record 7 holds a sounding; 11 only a flat trace, so it is rejected whole."""
    made = Extracted(tmp_path)
    seven = made.record(7)
    made.sounding(seven, "CPT_7.csv", None, trace(DEPTHS))
    eleven = made.record(11, latitude=-38.0)
    flat = made.sounding(
        eleven,
        "CPT_11.csv",
        None,
        [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS],
    )
    # A database made by a build knows every id it gave: the number of a
    # record that has no row is found there.
    made.connection.executemany(
        "insert into id_registry (kind, id, source, source_record_id, reading_key,"
        " first_build_id, last_build_id) values ('record', ?, 'nzgd', ?, '[]',"
        " 'b1', 'b1')",
        [(seven, "7"), (eleven, "11")],
    )
    made.connection.commit()
    made.connection.close()
    curated = tmp_path / "curated.db"
    settings = curation_parameters(load_defaults()["parameters"])
    run.curate(made.path, curated, tmp_path / "reports", settings, "0.9.0", "abc1234")
    writing = sqlite3.connect(curated)
    writing.execute(
        "insert into retired_id (kind, id, record_id, was, last_build_id, reason)"
        " values ('cpt', 20000009, ?, 'CPT_7_old.csv', 'b0',"
        " 'reading not in this build')",
        (seven,),
    )
    writing.commit()
    writing.close()

    connection = read.open_database(curated)
    try:
        assert read.resolve(connection, "cpt", flat) == {
            "status": "rejected",
            "kind": "cpt",
            "id": flat,
            "record_id": eleven,
            "into_id": None,
            "rule": None,
            "reason": "constant column",
        }
        assert read.resolve(connection, "cpt", 20_000_009) == {
            "status": "retired",
            "kind": "cpt",
            "id": 20_000_009,
            "record_id": seven,
            "into_id": None,
            "rule": None,
            "reason": "reading not in this build",
        }
        rejected = read.resolve_record(connection, "11")
        assert rejected["status"] == "rejected"
        assert rejected["record_id"] == eleven
        assert rejected["reason"] == "every test rejected"
        assert rejected["source"] == "nzgd"
        assert read.resolve_record(connection, 7)["status"] == "row"
        assert read.cpt_readings(connection, source_record_id=11).empty
        assert read.cpt_readings(connection, cpt_id=flat).empty
    finally:
        connection.close()


# ----------------------------------------------------- the dilatometer tests

DILATOMETER_READINGS = [
    (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
    (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
]


@pytest.fixture
def dilatometers(tmp_path: Path) -> Iterator[SimpleNamespace]:
    """A curated database with dilatometer tests, made by hand.

    Record 7 holds one test in two of its files, with the level and the
    predrill its first file states; records 8 and 9 hold the same sounding,
    and 8 a dilatometer test of an AGS file beside it.
    """
    made = Extracted(tmp_path)
    seven = made.record(7, "SDMT-01", source_type="DMT")
    stands = made.dilatometer(
        seven,
        "SDMT_7_Raw01.xlsx",
        DILATOMETER_READINGS,
        "DMT Data",
        "SDMT-01",
        "1",
        assumed_gwl_m=3.0,
        assumed_gwl_kind="assumed",
        predrill_depth_m=1.5,
        reader_marks="p1 of 0 in 1 reading: left empty",
    )
    copy = made.dilatometer(seven, "SDMT_7_Raw02.xlsx", DILATOMETER_READINGS)
    level = made.finding(
        seven, "SDMT_7_Raw01.xlsx", "DMT Setup", "groundwater level", 3.0, "assumed",
        test_kind="dilatometer",
    )  # fmt: skip
    predrill = made.finding(
        seven, "SDMT_7_Raw01.xlsx", "DMT Setup", "predrill depth", 1.5, "stated",
        test_kind="dilatometer",
    )  # fmt: skip
    unlinked = made.finding(
        seven, "SDMT_7_Raw02.xlsx", "Notes", "groundwater level", 0.2, "assumed",
        test_kind="dilatometer",
    )  # fmt: skip
    made.link("dilatometer", stands, level)
    made.link("dilatometer", stands, predrill)
    eight = made.record(8, latitude=-41.0)
    nine = made.record(9, latitude=-41.0)
    made.sounding(eight, "CPT_8.csv", None, trace(DEPTHS, 2.0))
    made.sounding(nine, "CPT_9.csv", None, trace(DEPTHS, 2.0))
    made.sounding(nine, "CPT_9_b.csv", None, trace(DEPTHS, 5.0))
    moved = made.dilatometer(
        eight, "SDMT_8_AGS01.ags", DILATOMETER_READINGS[:1], "DMTT", "SDMT-08", "2",
        "AGS file",
    )  # fmt: skip
    made.connection.executemany(
        "insert into id_registry (kind, id, source, source_record_id, reading_key,"
        " first_build_id, last_build_id) values ('record', ?, 'nzgd', ?, '[]',"
        " 'b1', 'b1')",
        [(seven, "7"), (eight, "8"), (nine, "9")],
    )
    made.connection.commit()
    made.connection.close()
    curated = tmp_path / "curated.db"
    settings = curation_parameters(load_defaults()["parameters"])
    run.curate(made.path, curated, tmp_path / "reports", settings, "0.9.0", "abc1234")
    connection = read.open_database(curated)
    yield SimpleNamespace(
        con=connection,
        curated=curated,
        seven=seven,
        nine=nine,
        stands=stands,
        copy=copy,
        moved=moved,
        level=level,
        predrill=predrill,
        unlinked=unlinked,
    )
    connection.close()


def test_dilatometer_tests_gives_each_test_with_its_record(
    dilatometers: SimpleNamespace,
) -> None:
    frame = read.dilatometer_tests(dilatometers.con)

    assert list(frame.columns) == [
        *_columns("dilatometer"),
        *OF_THE_RECORD,
        "reading_count",
    ]
    assert _rows(frame) == _sql(
        dilatometers.curated,
        f"select {', '.join('d.' + name for name in _columns('dilatometer'))},"
        f" {', '.join('r.' + name for name in OF_THE_RECORD)},"
        " (select count(*) from dilatometer_reading g"
        "  where g.dilatometer_id = d.dilatometer_id)"
        " from dilatometer d join record r using (record_id)"
        " order by d.dilatometer_id",
    )
    # The copy has no row, and the test of the merged record is its survivor's.
    assert frame["dilatometer_id"].tolist() == [dilatometers.stands, dilatometers.moved]
    assert frame["source_record_id"].tolist() == ["7", "9"]
    assert frame["reading_count"].tolist() == [2, 1]
    assert frame["source_kind"].tolist() == ["file of the investigation", "AGS file"]


def test_dilatometer_readings_of_a_test_and_of_a_record(
    dilatometers: SimpleNamespace,
) -> None:
    con = dilatometers.con
    expected = _sql(
        dilatometers.curated,
        f"select {', '.join(_columns('dilatometer_reading'))} from dilatometer_reading"
        " where dilatometer_id = ? order by reading_number",
        dilatometers.stands,
    )

    by_id = read.dilatometer_readings(con, dilatometer_id=dilatometers.stands)

    assert list(by_id.columns) == _columns("dilatometer_reading")
    assert _rows(by_id) == expected
    assert by_id["p0_kpa"].tolist() == [125.0, 152.0]
    assert pd.isna(by_id["c_kpa"].iloc[0])
    assert _rows(read.dilatometer_readings(con, source_record_id=7)) == expected
    # A merged record gives the tests of its survivor.
    of_the_survivor = read.dilatometer_readings(con, source_record_id=9)
    assert of_the_survivor["dilatometer_id"].tolist() == [dilatometers.moved]
    assert _rows(read.dilatometer_readings(con, source_record_id=8)) == _rows(
        of_the_survivor
    )


def test_a_folded_dilatometer_test_resolves_to_the_one_that_stands(
    dilatometers: SimpleNamespace,
) -> None:
    con = dilatometers.con

    assert read.resolve(con, "dilatometer", dilatometers.copy) == {
        "status": "merged",
        "kind": "dilatometer",
        "id": dilatometers.copy,
        "record_id": dilatometers.seven,
        "into_id": dilatometers.stands,
        "rule": "same dilatometer test in one record",
        "reason": None,
    }
    assert read.resolve(con, "dilatometer", dilatometers.moved) == {
        "status": "row",
        "kind": "dilatometer",
        "id": dilatometers.moved,
        "record_id": dilatometers.nine,
        "into_id": None,
        "rule": None,
        "reason": None,
    }
    assert read.resolve(con, "dilatometer", 50_000_099)["status"] == "unknown"
    # Its readings are those of the test that stands.
    assert _rows(read.dilatometer_readings(con, dilatometer_id=dilatometers.copy)) == (
        _rows(read.dilatometer_readings(con, dilatometer_id=dilatometers.stands))
    )


def test_the_findings_of_a_dilatometer_test_say_which_was_chosen(
    dilatometers: SimpleNamespace,
) -> None:
    con = dilatometers.con

    frame = read.findings(con, dilatometer_id=dilatometers.stands)

    assert list(frame.columns) == [*_columns("finding"), "is_chosen"]
    assert frame[["finding_id", "test_kind", "is_chosen"]].to_numpy().tolist() == [
        [dilatometers.level, "dilatometer", 1],
        [dilatometers.predrill, "dilatometer", 1],
        [dilatometers.unlinked, "dilatometer", 0],
    ]
    # The copy gives the findings weighed for the test that stands for it.
    assert _rows(read.findings(con, dilatometer_id=dilatometers.copy)) == _rows(frame)
    assert _rows(read.findings(con, source_record_id=7)) == _rows(frame)

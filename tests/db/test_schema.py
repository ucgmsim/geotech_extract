"""A database of the new shape is made from the declared tables and describes itself."""

import sqlite3
from dataclasses import replace
from importlib import resources
from pathlib import Path

import pytest

from geotech_extract.db import dilatometers, schema, shape

BUILD = schema.BuildInfo(
    build_id="2026-11-26T01:02:03Z-abc1234",
    package_version="0.9.0",
    git_commit="abc1234",
    built_at="2026-11-26T01:02:03Z",
    catalog="catalog.csv.gz sha256:0f0f",
    settings='{"parameters": {"cpt": {}}}',
)


def _new(tmp_path: Path, role: str = shape.AS_EXTRACTED) -> sqlite3.Connection:
    path = tmp_path / "a.db"
    schema.create(path, role, BUILD)
    connection = sqlite3.connect(path)
    connection.execute("pragma foreign_keys = on")
    return connection


def _a_record(connection: sqlite3.Connection, record_id: int = 10_000_001) -> None:
    connection.execute(
        "insert into record (record_id, source, source_record_id, source_type,"
        " source_status) values (?, 'nzgd', '7', 'CPT', 'listed')",
        (record_id,),
    )


def _a_sounding(connection: sqlite3.Connection, cpt_id: int = 20_000_001) -> None:
    _a_record(connection)
    connection.execute(
        "insert into cpt (cpt_id, record_id, source_file, trace_origin, reading_count)"
        " values (?, 10000001, 'a.csv', 'file of the investigation', 1)",
        (cpt_id,),
    )


def test_the_sql_in_the_package_is_the_sql_of_the_shape() -> None:
    packaged = (
        resources.files("geotech_extract.resources")
        .joinpath("schema.sql")
        .read_text(encoding="utf-8")
    )
    assert packaged == "\n\n".join(schema.statements()) + "\n"


def _as_kept(statement: str) -> str:
    """Give a statement as SQLite keeps it: without the comment above it or its ``;``."""
    lines = [line for line in statement.splitlines() if not line.startswith("-- ")]
    return "\n".join(lines).removesuffix(";")


@pytest.mark.parametrize("role", schema.ROLES)
def test_create_makes_what_it_made_before(tmp_path: Path, role: str) -> None:
    """A database of a released role is made of the statements of its role, and no other.

    ``create`` became one call of ``create_shaped``; the SQL of every table,
    index and view it makes, read back from the database, is still
    ``statements(role)``, in its order.
    """
    path = tmp_path / "a.db"
    schema.create(path, role, BUILD)
    connection = sqlite3.connect(path)

    kept = [
        sql
        for (sql,) in connection.execute(
            "select sql from sqlite_master where sql is not null order by rowid"
        )
    ]

    assert kept == [_as_kept(statement) for statement in schema.statements(role)]


# A shape of its own, as the file of an optional step has: one table of its
# own and the three by which a database describes itself, with a role column
# that holds the shape's own roles.
_NOTE = shape.Table(
    "note",
    "A note.",
    (
        shape.Column("note_id", "INTEGER", "The number of the note.", nullable=False),
        shape.Column(
            "colour", "TEXT", "The colour of the note.", words=("red", "blue")
        ),
        shape.Column("length_m", "REAL", "How long the note is.", "m"),
    ),
    key=("note_id",),
)
_NOTES_BUILD_INFO = replace(
    shape.table("build_info"),
    columns=tuple(
        replace(column, words=("notes",)) if column.name == "role" else column
        for column in shape.table("build_info").columns
    ),
)
_NOTES_TABLES = (
    _NOTE,
    _NOTES_BUILD_INFO,
    shape.table("data_dictionary"),
    shape.table("vocabulary"),
)
_NOTES_WORDS = {
    ("note", "colour", "red"): "A red note.",
    ("note", "colour", "blue"): "A blue note.",
    ("build_info", "role", "notes"): "A file of notes.",
    ("cpt", "trace_origin", "AGS file"): "A word of a table the file does not have.",
}


def _notes(path: Path, role: str = "notes", build: schema.BuildInfo = BUILD) -> None:
    schema.create_shaped(
        path,
        role,
        build,
        tables=_NOTES_TABLES,
        words=_NOTES_WORDS,
        version=7,
        roles=("notes",),
    )


def test_a_database_of_a_shape_of_its_own_describes_itself(tmp_path: Path) -> None:
    _notes(tmp_path / "notes.db")
    connection = sqlite3.connect(tmp_path / "notes.db")

    assert _names(connection, "table") == [
        "build_info",
        "data_dictionary",
        "note",
        "vocabulary",
    ]
    assert connection.execute(
        "select role, schema_version, build_id from build_info"
    ).fetchall() == [("notes", 7, BUILD.build_id)]
    assert set(
        connection.execute("select table_name, column_name from data_dictionary")
    ) == {
        (table.name, column.name) for table in _NOTES_TABLES for column in table.columns
    }
    # The words of the tables it has, and only those.
    assert set(
        connection.execute("select table_name, column_name, word from vocabulary")
    ) == {
        ("note", "colour", "red"),
        ("note", "colour", "blue"),
        ("build_info", "role", "notes"),
    }
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("insert into note (note_id, colour) values (1, 'green')")
    connection.execute("insert into note (note_id, colour) values (1, 'red')")


def test_a_shape_of_its_own_holds_its_own_roles_and_no_other(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="role"):
        _notes(tmp_path / "a.db", role=shape.CURATED)
    with pytest.raises(ValueError, match="UTC"):
        _notes(tmp_path / "a.db", build=replace(BUILD, built_at="yesterday"))
    with pytest.raises(ValueError, match="absolute path"):
        _notes(tmp_path / "a.db", build=replace(BUILD, settings='{"a": "/srv/a"}'))
    assert not (tmp_path / "a.db").exists()
    _notes(tmp_path / "a.db")
    with pytest.raises(FileExistsError):
        _notes(tmp_path / "a.db")


def test_the_type_check_takes_the_tables_it_is_given(tmp_path: Path) -> None:
    connection = sqlite3.connect(tmp_path / "by_hand.db")
    connection.execute("create table note (note_id, colour, length_m)")
    connection.execute("insert into note values (1, 'red', 'long')")
    connection.execute("insert into note values (2, null, 2.5)")

    # A table that the released shape does not have is not checked by default.
    assert schema.type_faults(connection) == []
    assert schema.type_faults(connection, _NOTES_TABLES) == [
        ("note", "length_m", "text", 1)
    ]


def test_the_shape_with_the_dilatometer_tests_has_a_version_of_its_own() -> None:
    """A database of the shape before has no table of them, and says so by its version.

    Version 2 had no dilatometer test and did not say what kind of file gave
    a velocity profile: a step of this version that read such a database
    would look for columns that it does not have.
    """
    assert schema.SCHEMA_VERSION == 3


def test_no_statement_uses_a_feature_newer_than_without_rowid() -> None:
    text = "\n".join(schema.statements()).upper()
    assert " STRICT" not in text
    assert "GENERATED ALWAYS" not in text
    assert "RETURNING" not in text


def test_every_declared_table_is_made_with_its_columns_in_order(
    tmp_path: Path,
) -> None:
    connection = _new(tmp_path)
    made = {
        name
        for (name,) in connection.execute(
            "select name from sqlite_master where type = 'table'"
        )
    }
    assert made == {table.name for table in shape.tables_of(shape.AS_EXTRACTED)}
    for table in shape.tables_of(shape.AS_EXTRACTED):
        columns = [
            row[1] for row in connection.execute(f"pragma table_info({table.name})")
        ]
        assert columns == [column.name for column in table.columns], table.name


def test_a_new_database_describes_itself(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    assert connection.execute(
        "select role, schema_version, build_id, package_version, git_commit,"
        " built_at, catalog, settings from build_info"
    ).fetchall() == [
        (
            "as extracted",
            schema.SCHEMA_VERSION,
            BUILD.build_id,
            "0.9.0",
            "abc1234",
            "2026-11-26T01:02:03Z",
            "catalog.csv.gz sha256:0f0f",
            '{"parameters": {"cpt": {}}}',
        )
    ]
    documented = set(
        connection.execute("select table_name, column_name from data_dictionary")
    )
    assert documented == {
        (table.name, column.name)
        for table in shape.tables_of(shape.AS_EXTRACTED)
        for column in table.columns
    }
    assert connection.execute(
        "select declared_type, unit, description from data_dictionary"
        " where table_name = 'cpt_reading' and column_name = 'qc_mpa'"
    ).fetchall() == [("REAL", "MPa", "The cone resistance.")]
    assert connection.execute(
        "select unit from data_dictionary"
        " where table_name = 'cpt' and column_name = 'source_file'"
    ).fetchall() == [(None,)]
    words = set(
        connection.execute("select table_name, column_name, word from vocabulary")
    )
    made = {table.name for table in shape.tables_of(shape.AS_EXTRACTED)}
    assert words == {key for key in shape.WORDS if key[0] in made}
    assert ("cpt", "termination_class", "target depth") in words


def test_a_database_of_each_role_can_be_made(tmp_path: Path) -> None:
    for number, role in enumerate(schema.ROLES):
        path = tmp_path / f"{number}.db"
        schema.create(path, role, BUILD)
        assert sqlite3.connect(path).execute(
            "select role from build_info"
        ).fetchall() == [(role,)]


def test_a_role_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="role"):
        schema.create(tmp_path / "a.db", "main", BUILD)


def test_a_database_is_not_made_over_a_file_that_is_there(tmp_path: Path) -> None:
    schema.create(tmp_path / "a.db", shape.CURATED, BUILD)
    with pytest.raises(FileExistsError):
        schema.create(tmp_path / "a.db", shape.CURATED, BUILD)


def test_a_number_column_refuses_text(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into cpt_reading (cpt_id, reading_number, depth_m, qc_mpa)"
            " values (20000001, 1, 0.5, '1.0x')"
        )


def test_a_whole_number_column_refuses_a_number_with_a_fraction(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("update cpt set reading_count = 1.5")


def test_a_real_column_takes_a_whole_number_as_a_real(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    connection.execute(
        "insert into cpt_reading (cpt_id, reading_number, depth_m) values (20000001, 1, 2)"
    )
    assert connection.execute("select typeof(depth_m) from cpt_reading").fetchall() == [
        ("real",)
    ]


def test_a_text_column_refuses_a_number(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_record(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into borehole (borehole_id, record_id, source_file,"
            " source_file_kind) values (30000001, 10000001, x'00', 'AGS')"
        )


def test_a_column_that_may_not_be_empty_refuses_nothing(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into cpt_reading (cpt_id, reading_number, depth_m)"
            " values (20000001, 1, null)"
        )


def test_a_word_outside_its_closed_set_is_refused(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("update cpt set termination_class = 'ran out of rods'")
    connection.execute("update cpt set termination_class = 'target depth'")


def test_an_empty_text_is_refused_where_empty_means_not_given(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("update cpt set source_sheet = ''")
    connection.execute("update cpt set source_sheet = null")


def test_a_row_of_a_record_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into cpt (cpt_id, record_id, source_file, trace_origin,"
            " reading_count) values (20000001, 10000009, 'a.csv', 'AGS file', 1)"
        )


def test_the_readings_of_a_sounding_are_told_apart_by_their_number(
    tmp_path: Path,
) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    connection.execute(
        "insert into cpt_reading (cpt_id, reading_number, depth_m) values (20000001, 1, 0.1)"
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into cpt_reading (cpt_id, reading_number, depth_m)"
            " values (20000001, 1, 0.2)"
        )


def test_settings_with_an_absolute_path_are_refused(tmp_path: Path) -> None:
    for settings in ('{"files": "/srv/files"}', '{"files": "C:\\\\data"}'):
        with pytest.raises(ValueError, match="absolute path"):
            schema.create(
                tmp_path / "a.db", shape.CURATED, replace(BUILD, settings=settings)
            )
    assert not (tmp_path / "a.db").exists()


def test_a_time_of_building_that_is_not_in_utc_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="UTC"):
        schema.create(
            tmp_path / "a.db",
            shape.CURATED,
            replace(BUILD, built_at="2026-11-26T14:02:03+13:00"),
        )


def test_a_sound_database_has_no_fault_of_type(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_sounding(connection)
    assert schema.type_faults(connection) == []


def test_the_type_check_names_a_column_that_holds_another_type(tmp_path: Path) -> None:
    # A table of the right name made by hand, without the checks of the
    # schema: as a database changed by another tool would be.
    connection = sqlite3.connect(tmp_path / "by_hand.db")
    connection.execute(
        "create table spt_test (borehole_id, test_number, depth_m, n_value)"
    )
    connection.execute("insert into spt_test values (30000001, 1, 1.5, 'N=50+')")
    connection.execute("insert into spt_test values (30000001, 2, '', 12)")
    assert schema.type_faults(connection) == [
        ("spt_test", "depth_m", "text", 1),
        ("spt_test", "n_value", "text", 1),
    ]


def test_an_id_outside_the_range_of_its_kind_is_refused(tmp_path: Path) -> None:
    """An id says what kind of thing it is: a sounding is never number 7."""
    connection = _new(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        _a_record(connection, 7)
    _a_record(connection)
    for statement in (
        (
            "insert into cpt (cpt_id, record_id, source_file, trace_origin, reading_count)"
            " values (30000001, 10000001, 'a.csv', 'file of the investigation', 1)"
        ),
        (
            "insert into borehole (borehole_id, record_id, source_file, source_file_kind)"
            " values (20000001, 10000001, 'a.ags', 'AGS')"
        ),
        (
            "insert into velocity_profile (velocity_profile_id, record_id, wave_type,"
            " depth_kind, sounding_match, source_file) values (50000001, 10000001, 'S',"
            " 'point', 'only', 'a.xlsx')"
        ),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("source_created_at", "yesterday"),
        ("source_created_at", "2019-03-01T10:00:00+12:00"),
        ("source_created_at", "2019-03-01 10:00:00Z"),
        ("source_modified_at", "2019-03-01"),
        ("investigation_date", "2019-03-01T10:00:00Z"),
        ("investigation_date", "1 March 2019"),
    ],
)
def test_a_time_or_a_day_in_another_form_is_refused(
    tmp_path: Path, column: str, value: str
) -> None:
    connection = _new(tmp_path)
    _a_record(connection)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(f"update record set {column} = ?", (value,))


def test_a_time_and_a_day_in_their_form_are_taken(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_record(connection)

    connection.execute(
        "update record set source_created_at = '2019-03-01T10:00:00Z',"
        " investigation_date = '2019-03-01'"
    )


def test_a_source_lists_a_number_once(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_record(connection)
    with pytest.raises(sqlite3.IntegrityError):
        _a_record(connection, 10_000_002)


def test_a_soil_type_of_a_layer_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_record(connection)
    connection.execute(
        "insert into borehole (borehole_id, record_id, source_file, source_file_kind)"
        " values (30000001, 10000001, 'a.ags', 'AGS')"
    )
    connection.execute(
        "insert into soil_layer (borehole_id, layer_number, top_depth_m)"
        " values (30000001, 1, 0.0)"
    )
    connection.execute(
        "insert into soil_layer_type (borehole_id, layer_number, soil_type)"
        " values (30000001, 1, 'sand')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into soil_layer_type (borehole_id, layer_number, soil_type)"
            " values (30000001, 2, 'sand')"
        )


def test_a_test_does_not_have_an_n_value_and_a_refusal(tmp_path: Path) -> None:
    connection = _new(tmp_path)
    _a_record(connection)
    connection.execute(
        "insert into borehole (borehole_id, record_id, source_file, source_file_kind)"
        " values (30000001, 10000001, 'a.ags', 'AGS')"
    )
    connection.execute(
        "insert into spt_test (borehole_id, test_number, depth_m, n_value)"
        " values (30000001, 1, 1.5, 50)"
    )
    connection.execute(
        "insert into spt_test (borehole_id, test_number, depth_m, refusal)"
        " values (30000001, 2, 3.0, 'in the main drive')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into spt_test (borehole_id, test_number, depth_m, n_value, refusal)"
            " values (30000001, 3, 4.5, 50, 'in the main drive')"
        )


def _names(connection: sqlite3.Connection, kind: str) -> list[str]:
    return [
        name
        for (name,) in connection.execute(
            "select name from sqlite_master where type = ? order by name", (kind,)
        )
    ]


def test_a_site_context_database_has_only_its_tables_and_its_view(
    tmp_path: Path,
) -> None:
    connection = _new(tmp_path, shape.SITE_CONTEXT)

    assert _names(connection, "table") == [
        "build_info",
        "data_dictionary",
        "model",
        "record_model_value",
        "record_place_name",
        "vocabulary",
    ]
    assert _names(connection, "view") == ["record_model_values"]


def test_a_database_of_the_tests_has_no_model_and_no_view(tmp_path: Path) -> None:
    connection = _new(tmp_path, shape.CURATED)

    assert "model" not in _names(connection, "table")
    assert "cpt" in _names(connection, "table")
    assert _names(connection, "view") == []


def test_a_combined_database_has_the_tests_and_the_site_context(tmp_path: Path) -> None:
    connection = _new(tmp_path, shape.COMBINED)

    assert {"cpt", "record_place_name", "model"} <= set(_names(connection, "table"))
    assert _names(connection, "view") == ["record_model_values"]
    assert connection.execute("select role from build_info").fetchall() == [
        ("combined",)
    ]


@pytest.mark.parametrize("role", [shape.SITE_CONTEXT, shape.CURATED])
def test_the_dictionary_of_a_file_describes_the_tables_it_has(
    tmp_path: Path, role: str
) -> None:
    connection = _new(tmp_path, role)
    made = set(_names(connection, "table"))

    described = {
        name
        for (name,) in connection.execute(
            "select distinct table_name from data_dictionary"
        )
    }
    worded = {
        name
        for (name,) in connection.execute("select distinct table_name from vocabulary")
    }

    assert described == made
    assert worded <= made


def test_the_view_gives_a_column_for_each_model(tmp_path: Path) -> None:
    connection = _new(tmp_path, shape.SITE_CONTEXT)
    connection.executemany(
        "insert into model (model, quantity, unit, raster_file, raster_sha256)"
        " values (?, ?, 'm', 'r.tif', 'ab')",
        [("westerhoff_2018_gwl", "groundwater depth"), ("foster_2019_vs30", "Vs30")],
    )
    connection.executemany(
        "insert into record_model_value (record_id, model, value) values (?, ?, ?)",
        [
            (10_000_001, "westerhoff_2018_gwl", 1.5),
            (10_000_001, "foster_2019_vs30", 250.0),
            (10_000_002, "foster_2019_vs30", 300.0),
        ],
    )

    columns = [
        row[1] for row in connection.execute("pragma table_info(record_model_values)")
    ]
    assert columns == ["record_id", *(model.name for model in shape.MODELS)]
    assert connection.execute(
        "select record_id, westerhoff_2018_gwl, foster_2019_vs30, nlm_2025_gwl"
        " from record_model_values order by 1"
    ).fetchall() == [(10_000_001, 1.5, 250.0, None), (10_000_002, None, 300.0, None)]


def test_a_model_value_names_a_model_that_exists(tmp_path: Path) -> None:
    connection = _new(tmp_path, shape.SITE_CONTEXT)

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "insert into record_model_value (record_id, model, value)"
            " values (10000001, 'no such model', 1.0)"
        )


def test_a_database_says_what_it_is(tmp_path: Path) -> None:
    _new(tmp_path, shape.SITE_CONTEXT).close()

    assert schema.identity(tmp_path / "a.db") == schema.Identity(
        role="site context",
        schema_version=schema.SCHEMA_VERSION,
        build_id=BUILD.build_id,
    )


def test_a_file_that_is_no_database_of_ours_has_no_identity(tmp_path: Path) -> None:
    text = tmp_path / "notes.db"
    text.write_text("not a database")
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    other = tmp_path / "other.db"
    connection = sqlite3.connect(other)
    connection.execute("create table build_info (something)")
    connection.commit()
    connection.close()

    for path in (text, empty, other, tmp_path / "nowhere.db"):
        with pytest.raises(schema.IdentityError, match=path.name):
            schema.identity(path)
    # Asking does not make the file.
    assert not (tmp_path / "nowhere.db").exists()


class _RefusedError(RuntimeError):
    """A caller's refusal, which ``require`` raises."""


def test_a_database_of_the_role_and_version_is_required(tmp_path: Path) -> None:
    _new(tmp_path, shape.CURATED).close()

    found = schema.require(
        tmp_path / "a.db", shape.CURATED, needed_for="unused", error=_RefusedError
    )

    assert found == schema.identity(tmp_path / "a.db")


def test_a_database_of_another_role_is_refused_in_the_callers_words(
    tmp_path: Path,
) -> None:
    _new(tmp_path, shape.AS_EXTRACTED).close()
    path = tmp_path / "a.db"

    with pytest.raises(_RefusedError) as refused:
        schema.require(
            path,
            shape.CURATED,
            needed_for="the summary is of the curated database",
            error=_RefusedError,
        )

    assert str(refused.value) == (
        f"{path} is the as extracted database of a build; the summary is of the "
        "curated database"
    )
    assert refused.value.__cause__ is None


def test_a_database_of_another_version_is_refused(tmp_path: Path) -> None:
    connection = _new(tmp_path, shape.CURATED)
    connection.execute("update build_info set schema_version = 2")
    connection.commit()
    connection.close()
    path = tmp_path / "a.db"

    with pytest.raises(_RefusedError) as refused:
        schema.require(path, shape.CURATED, needed_for="unused", error=_RefusedError)

    assert str(refused.value) == schema.of_another_version(path, 2)
    assert refused.value.__cause__ is None


def test_a_file_that_is_no_database_of_ours_is_refused_with_its_cause(
    tmp_path: Path,
) -> None:
    path = tmp_path / "nowhere.db"

    with pytest.raises(_RefusedError, match=f"there is no file {path}") as refused:
        schema.require(path, shape.CURATED, needed_for="unused", error=_RefusedError)

    assert isinstance(refused.value.__cause__, schema.IdentityError)


def test_the_build_of_a_database_is_read_back(tmp_path: Path) -> None:
    _new(tmp_path, shape.CURATED).close()

    assert schema.read_build_info(tmp_path / "a.db") == BUILD


def test_a_database_that_says_twice_how_it_was_built_is_refused(
    tmp_path: Path,
) -> None:
    connection = _new(tmp_path, shape.CURATED)
    connection.execute("drop table build_info")
    connection.execute(
        "create table build_info (build_id, package_version, git_commit,"
        " built_at, catalog, settings)"
    )
    connection.executemany(
        "insert into build_info values (?, ?, ?, ?, ?, ?)",
        [tuple(vars(BUILD).values())] * 2,
    )
    connection.commit()
    connection.close()

    with pytest.raises(ValueError, match="too many values to unpack"):
        schema.read_build_info(tmp_path / "a.db")


@pytest.mark.parametrize("foreign_keys", [True, False])
def test_a_new_database_is_written_without_a_journal(
    tmp_path: Path, foreign_keys: bool
) -> None:
    path = tmp_path / "a.db"
    schema.create(path, shape.AS_EXTRACTED, BUILD)

    connection = schema.open_new(path, foreign_keys=foreign_keys)
    try:
        assert connection.execute("pragma journal_mode").fetchone() == ("off",)
        assert connection.execute("pragma synchronous").fetchone() == (0,)
        assert connection.execute("pragma foreign_keys").fetchone() == (
            int(foreign_keys),
        )
        # Opened by its URI: a database is attached read-only by its own.
        other = tmp_path / "other.db"
        sqlite3.connect(other).close()
        connection.execute(
            "attach database ? as other", (f"{other.resolve().as_uri()}?mode=ro",)
        )
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("create table other.t (x)")
    finally:
        connection.close()


def test_a_new_database_that_holds_to_its_shape_has_no_faults(tmp_path: Path) -> None:
    path = tmp_path / "a.db"
    schema.create(path, shape.AS_EXTRACTED, BUILD)
    connection = schema.open_new(path)
    _a_sounding(connection)

    assert schema.shape_faults(connection) == ([], [])


def test_the_faults_of_a_written_database_are_its_types_and_its_orphans(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.db"
    schema.create(path, shape.AS_EXTRACTED, BUILD)
    connection = schema.open_new(path, foreign_keys=False)
    connection.execute(
        "insert into cpt (cpt_id, record_id, source_file, trace_origin, reading_count)"
        " values (20000001, 10000001, 'a.csv', 'file of the investigation', 1)"
    )

    faults, orphans = schema.shape_faults(connection)

    assert faults == []
    assert orphans == [("cpt", 20000001, "record", 0)]
    assert schema.shape_faults(connection, [shape.table("record")]) == ([], orphans)


def test_an_insert_names_the_columns_given_or_all_of_the_table_in_order() -> None:
    assert schema.insert_sql("value_source") == (
        "INSERT INTO value_source (test_kind, test_id, finding_id, quantity)"
        " VALUES (?, ?, ?, ?)"
    )
    assert schema.insert_sql("record", ("record_id", "source")) == (
        "INSERT INTO record (record_id, source) VALUES (?, ?)"
    )
    every = [column.name for column in shape.table("borehole").columns]
    assert schema.insert_sql("borehole") == (
        f"INSERT INTO borehole ({', '.join(every)}) VALUES ({', '.join('?' * len(every))})"
    )
    with pytest.raises(KeyError):
        schema.insert_sql("no_such_table")


def test_a_row_given_fewer_columns_than_its_table_leaves_the_others_empty(
    tmp_path: Path,
) -> None:
    stated = (
        "measured_gwl_m", "measured_gwl_kind", "assumed_gwl_m", "assumed_gwl_kind",
        "collapse_depth_m", "predrill_depth_m",
    )  # fmt: skip
    given = [
        column.name
        for column in shape.table("dilatometer").columns
        if column.name not in stated
    ]
    database = tmp_path / "new.db"
    schema.create(database, shape.AS_EXTRACTED, BUILD)
    connection = sqlite3.connect(database)
    connection.execute(
        "insert into record (record_id, source, source_record_id, source_type,"
        " source_status) values (10000001, 'nzgd', '7', 'DMT', 'listed')"
    )

    # The loader of dilatometer tests gives the columns of its file, in the
    # order of the table; its findings fill the values beside a test later.
    assert dilatometers._INSERT_TEST == schema.insert_sql("dilatometer", given)
    connection.execute(
        schema.insert_sql("dilatometer", given),
        (50_000_001, 10_000_001, "only", "d.xlsx", "DMT Data", "SDMT-01", "1",
         "file of the investigation", 15.0, 40.0, None, None),
    )  # fmt: skip

    assert connection.execute(
        f"select dilatometer_id, membrane_calibration_b_kpa, {', '.join(stated)}"
        " from dilatometer"
    ).fetchall() == [(50_000_001, 40.0, None, None, None, None, None, None)]
    connection.close()

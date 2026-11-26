"""The tables of the database, declared once as data."""

import re

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.db import shape

_NAME = re.compile(r"[a-z][a-z0-9_]*")
_SUFFIX_OF_A_UNIT = {
    "m": "_m",
    "mm": "_mm",
    "MPa": "_mpa",
    "m/s": "_m_per_s",
    "%": "_percent",
}


def _columns(table: str) -> list[str]:
    return [column.name for column in shape.table(table).columns]


def test_every_name_follows_the_conventions() -> None:
    for table in shape.TABLES:
        assert _NAME.fullmatch(table.name), table.name
        for column in table.columns:
            assert _NAME.fullmatch(column.name), (table.name, column.name)


def test_no_table_is_declared_twice_and_no_column_twice_in_a_table() -> None:
    names = [table.name for table in shape.TABLES]
    assert len(names) == len(set(names))
    for table in shape.TABLES:
        columns = [column.name for column in table.columns]
        assert len(columns) == len(set(columns)), table.name


def test_a_column_with_a_unit_ends_with_it() -> None:
    for table in shape.TABLES:
        for column in table.columns:
            if column.unit in _SUFFIX_OF_A_UNIT:
                assert column.name.endswith(_SUFFIX_OF_A_UNIT[column.unit]), (
                    table.name,
                    column.name,
                )


def test_a_column_named_for_a_unit_declares_it() -> None:
    unit_of = {suffix: unit for unit, suffix in _SUFFIX_OF_A_UNIT.items()}
    for table in shape.TABLES:
        for column in table.columns:
            for suffix in sorted(unit_of, key=len, reverse=True):
                if column.name.endswith(suffix):
                    assert column.unit == unit_of[suffix], (table.name, column.name)
                    break


def test_every_table_and_column_says_what_it_holds() -> None:
    for table in shape.TABLES:
        assert table.description.strip(), table.name
        for column in table.columns:
            assert column.description.strip(), (table.name, column.name)
            assert column.type in ("INTEGER", "REAL", "TEXT"), (table.name, column.name)


def test_every_word_of_a_closed_set_has_a_meaning() -> None:
    for table in shape.TABLES:
        for column in table.columns:
            for word in column.words:
                assert shape.WORDS[(table.name, column.name, word)].strip()


def test_no_meaning_is_given_for_a_word_that_no_column_holds() -> None:
    held = {
        (table.name, column.name, word)
        for table in shape.TABLES
        for column in table.columns
        for word in column.words
    }
    assert set(shape.WORDS) == held


def test_only_a_text_column_has_a_closed_set_of_words() -> None:
    for table in shape.TABLES:
        for column in table.columns:
            if column.words:
                assert column.type == "TEXT", (table.name, column.name)


def test_the_ranges_of_the_ids() -> None:
    assert shape.ID_RANGES == {
        "record": 10_000_001,
        "cpt": 20_000_001,
        "borehole": 30_000_001,
        "velocity_profile": 40_000_001,
    }
    assert shape.ID_SPAN == 10_000_000


def test_the_tables_of_the_design_are_all_declared() -> None:
    assert {table.name for table in shape.TABLES} == {
        "record",
        "cpt",
        "cpt_reading",
        "cpt_trace_source",
        "borehole",
        "spt_test",
        "soil_layer",
        "soil_layer_type",
        "density_layer",
        "velocity_profile",
        "velocity_reading",
        "finding",
        "value_source",
        "curation_run",
        "merged_record",
        "merged_test",
        "rejected_test",
        "rejected_record",
        "retired_id",
        "id_registry",
        "build_info",
        "data_dictionary",
        "vocabulary",
    }


def test_the_sounding_keeps_the_measured_level_apart_from_the_assumed() -> None:
    names = _columns("cpt")
    for name in (
        "measured_gwl_m",
        "measured_gwl_kind",
        "assumed_gwl_m",
        "assumed_gwl_kind",
        "collapse_depth_m",
        "predrill_depth_m",
        "cone_area_ratio",
        "termination_class",
        "termination_as_written",
    ):
        assert name in names
    assert "has_cpt_data" not in names


def test_the_kinds_of_level_and_the_classes_of_reason_are_the_readers() -> None:
    cpt = {column.name: column for column in shape.table("cpt").columns}
    assert cpt["measured_gwl_kind"].words == labels.LEVEL_KINDS
    assert set(cpt["assumed_gwl_kind"].words) == set(labels.ASSUMED_KINDS)
    assert cpt["termination_class"].words == labels.REASONS


def test_a_reading_of_a_sounding_has_its_units_in_lower_case() -> None:
    assert _columns("cpt_reading") == [
        "cpt_id",
        "reading_number",
        "depth_m",
        "qc_mpa",
        "fs_mpa",
        "u2_mpa",
    ]
    assert shape.table("cpt_reading").key == ("cpt_id", "reading_number")
    assert shape.table("cpt_reading").without_rowid


def test_an_spt_test_holds_one_count_and_the_files_own_words() -> None:
    columns = {column.name: column for column in shape.table("spt_test").columns}
    assert columns["n_value"].type == "INTEGER"
    for name in ("main_as_written", "nval_as_written", "reported_as_written"):
        assert columns[name].type == "TEXT"
    assert columns["refusal"].words == (
        "in the seating drive",
        "in the main drive",
        "reported",
    )


def test_a_record_has_no_place_names_and_no_model_values() -> None:
    names = _columns("record")
    assert not [name for name in names if name.startswith("model_")]
    for name in ("region", "district", "city", "suburb"):
        assert name not in names
        assert f"{name}_id" not in names


def test_no_table_or_column_names_the_source() -> None:
    for table in shape.TABLES:
        assert "nzgd" not in table.name
        assert not [column.name for column in table.columns if "nzgd" in column.name]


def test_every_key_column_exists_and_is_never_empty() -> None:
    for table in shape.TABLES:
        columns = {column.name: column for column in table.columns}
        assert table.key, table.name
        for name in table.key:
            assert not columns[name].nullable, (table.name, name)


def test_every_reference_points_at_a_column_that_exists() -> None:
    for table in shape.TABLES:
        own = {column.name for column in table.columns}
        for column, other, other_column in table.references:
            assert column in own, (table.name, column)
            assert other_column in _columns(other), (table.name, other, other_column)


def test_every_index_is_of_columns_that_exist() -> None:
    for table in shape.TABLES:
        own = {column.name for column in table.columns}
        for index in table.indexes:
            assert set(index) <= own, (table.name, index)


def test_a_yes_or_no_column_is_a_whole_number() -> None:
    for table in shape.TABLES:
        for column in table.columns:
            if column.name.startswith(("is_", "has_")):
                assert column.type == "INTEGER", (table.name, column.name)


def test_the_dictionary_says_what_an_n_value_without_a_refusal_can_be() -> None:
    """A bare total of 50 or more is kept as written and is not marked refused."""
    columns = {column.name: column for column in shape.table("spt_test").columns}

    assert "50 or more" in columns["n_value"].description
    assert "ISPT_MAIN" in columns["n_value"].description
    assert "does not say that the main drive was completed" in (
        columns["refusal"].description
    )

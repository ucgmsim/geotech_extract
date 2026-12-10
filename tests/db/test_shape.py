"""The tables of the database, declared once as data."""

import hashlib
import re

import pytest

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.db import shape

_NAME = re.compile(r"[a-z][a-z0-9_]*")
_SUFFIX_OF_A_UNIT = {
    "m": "_m",
    "mm": "_mm",
    "MPa": "_mpa",
    "kPa": "_kpa",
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
        "dilatometer": 50_000_001,
    }
    assert shape.ID_SPAN == 10_000_000


def test_each_kind_of_test_names_its_table_and_the_column_of_its_id() -> None:
    assert [test.kind for test in shape.TESTS] == [
        shape.CPT,
        shape.BOREHOLE,
        shape.VELOCITY_PROFILE,
        shape.DILATOMETER,
    ]
    assert list(shape.ID_RANGES.items()) == [
        (shape.RECORD, 10_000_001),
        *((test.kind, test.id_start) for test in shape.TESTS),
    ]
    for test in shape.TESTS:
        declared = shape.table(test.table)
        assert declared.key == (test.id_column,)
        [column] = [c for c in declared.columns if c.name == test.id_column]
        assert column.id_of == test.kind
        assert shape.WORDS["merged_test", "test_kind", test.kind] == test.meaning
        assert shape.WORDS["id_registry", "kind", test.kind] == test.meaning_of_id
        assert (("finding", "test_kind", test.kind) in shape.WORDS) == test.has_findings


def test_a_kind_of_test_is_found_by_its_word() -> None:
    for test in shape.TESTS:
        assert shape.kind_of_test(test.kind) is test
    assert shape.kind_of_test("velocity_profile").id_column == "velocity_profile_id"
    with pytest.raises(KeyError):
        shape.kind_of_test("record")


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
        "dilatometer",
        "dilatometer_reading",
        "finding",
        "value_source",
        "curation_run",
        "merged_record",
        "merged_test",
        "rejected_test",
        "rejected_record",
        "emptied_channel",
        "record_place_name",
        "model",
        "record_model_value",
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


def test_a_dilatometer_test_has_the_columns_of_the_design() -> None:
    assert _columns("dilatometer") == [
        "dilatometer_id",
        "record_id",
        "sounding_match",
        "source_file",
        "source_sheet",
        "test_name",
        "push",
        "source_kind",
        "membrane_calibration_a_kpa",
        "membrane_calibration_b_kpa",
        "test_comment",
        "reader_marks",
        "measured_gwl_m",
        "measured_gwl_kind",
        "assumed_gwl_m",
        "assumed_gwl_kind",
        "collapse_depth_m",
        "predrill_depth_m",
    ]
    table = shape.table("dilatometer")
    columns = {column.name: column for column in table.columns}
    assert table.key == ("dilatometer_id",)
    assert columns["dilatometer_id"].id_of == "dilatometer"
    assert ("record_id", "record", "record_id") in table.references
    assert ("record_id",) in table.indexes
    assert columns["sounding_match"].words == ("matched", "only", "unmatched")
    assert columns["measured_gwl_kind"].words == labels.LEVEL_KINDS
    assert set(columns["assumed_gwl_kind"].words) == set(labels.ASSUMED_KINDS)
    # The push is the file's own word for it, a number or not (`2 DMT`).
    assert columns["push"].type == "TEXT"
    for name in ("dilatometer_id", "record_id", "sounding_match", "source_file"):
        assert not columns[name].nullable, name


def test_a_reading_of_a_dilatometer_holds_what_was_measured_and_nothing_derived() -> (
    None
):
    table = shape.table("dilatometer_reading")
    columns = {column.name: column for column in table.columns}

    assert list(columns) == [
        "dilatometer_id",
        "reading_number",
        "depth_m",
        "a_kpa",
        "b_kpa",
        "c_kpa",
        "p0_kpa",
        "p1_kpa",
        "p2_kpa",
    ]
    assert table.key == ("dilatometer_id", "reading_number")
    assert table.without_rowid
    assert ("dilatometer_id", "dilatometer", "dilatometer_id") in table.references
    assert not columns["depth_m"].nullable
    for name in ("a_kpa", "b_kpa", "c_kpa", "p0_kpa", "p1_kpa", "p2_kpa"):
        assert columns[name].nullable, name
        assert columns[name].unit == "kPa", name
        assert columns[name].type == "REAL", name


@pytest.mark.parametrize("table", ["dilatometer", "velocity_profile"])
def test_a_test_says_whether_a_file_of_the_investigation_or_an_ags_file_gave_it(
    table: str,
) -> None:
    columns = {column.name: column for column in shape.table(table).columns}

    assert columns["source_kind"].words == (
        shape.FILE_OF_THE_INVESTIGATION,
        shape.AGS_FILE,
    )
    assert not columns["source_kind"].nullable


def test_a_velocity_profile_of_an_ags_file_says_where_in_the_file_it_is() -> None:
    assert _columns("velocity_profile") == [
        "velocity_profile_id",
        "record_id",
        "wave_type",
        "depth_kind",
        "sounding_match",
        "source_file",
        "source_sheet",
        "source_column",
        "source_location",
        "source_kind",
        "test_comment",
    ]
    columns = {
        column.name: column for column in shape.table("velocity_profile").columns
    }
    assert columns["source_location"].nullable
    assert not columns["source_location"].words


def test_a_dilatometer_is_a_kind_of_test_that_has_findings() -> None:
    assert shape.KINDS_OF_TEST == ("cpt", "borehole", "velocity_profile", "dilatometer")
    assert shape.KINDS_OF_TEST_WITH_FINDINGS == ("cpt", "borehole", "dilatometer")
    assert shape.KINDS_OF_ID == (
        "record",
        "cpt",
        "borehole",
        "velocity_profile",
        "dilatometer",
    )
    for table in ("finding", "value_source"):
        kinds = next(c for c in shape.table(table).columns if c.name == "test_kind")
        assert "dilatometer" in kinds.words, table
    test_id = next(
        c for c in shape.table("value_source").columns if c.name == "test_id"
    )
    assert "dilatometer_id" in test_id.description


def test_the_tables_of_a_dilatometer_come_after_the_record_and_before_the_findings() -> (
    None
):
    names = [table.name for table in shape.tables_of(shape.AS_EXTRACTED)]

    assert (
        names.index("record")
        < names.index("dilatometer")
        < names.index("dilatometer_reading")
        < names.index("finding")
    )
    assert "dilatometer" in [table.name for table in shape.tables_of(shape.CURATED)]
    assert "dilatometer" not in [
        table.name for table in shape.tables_of(shape.SITE_CONTEXT)
    ]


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
        for columns, other, other_columns in table.references:
            # Two columns that together name a row are listed with a comma.
            named, named_there = columns.split(", "), other_columns.split(", ")
            assert len(named) == len(named_there), (table.name, columns)
            assert set(named) <= own, (table.name, columns)
            assert set(named_there) <= set(_columns(other)), (table.name, other)
            # What is named is the key of the other table, or it could not be.
            assert tuple(named_there) == shape.table(other).key, (table.name, other)


def test_every_index_is_of_columns_that_exist() -> None:
    for table in shape.TABLES:
        own = {column.name for column in table.columns}
        for index in (*table.indexes, *table.unique):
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


def test_curation_has_a_table_for_a_channel_it_empties() -> None:
    table = shape.table("emptied_channel")

    assert table.key == ("cpt_id", "channel")
    assert _columns("emptied_channel") == [
        "cpt_id", "channel", "constant_value_mpa", "reading_count",
    ]  # fmt: skip
    columns = {column.name: column for column in table.columns}
    assert columns["channel"].words == (shape.PORE_PRESSURE,)
    assert not columns["constant_value_mpa"].nullable
    assert ("cpt_id", "cpt", "cpt_id") in table.references


def test_the_reasons_and_rules_of_curation_are_closed_sets() -> None:
    def words(table: str, column: str) -> tuple[str, ...]:
        return next(c.words for c in shape.table(table).columns if c.name == column)

    assert words("rejected_test", "reason") == (shape.CONSTANT_COLUMN,)
    assert words("rejected_record", "reason") == (shape.EVERY_TEST_REJECTED,)
    assert words("merged_test", "rule") == (
        shape.SAME_SOUNDING_IN_ONE_RECORD,
        shape.AGS_AND_PDF_OF_ONE_BOREHOLE,
        shape.SAME_TEST_IN_A_MERGED_RECORD,
        shape.SAME_PROFILE_IN_ONE_RECORD,
        shape.SAME_DILATOMETER_TEST_IN_ONE_RECORD,
    )
    assert words("merged_record", "rule") == (
        shape.IDENTICAL_READINGS,
        shape.NEAR_IDENTICAL_READINGS,
    )
    for key in (
        ("rejected_test", "reason", shape.CONSTANT_COLUMN),
        ("rejected_record", "reason", shape.EVERY_TEST_REJECTED),
        ("merged_test", "rule", shape.SAME_PROFILE_IN_ONE_RECORD),
        ("merged_test", "rule", shape.SAME_DILATOMETER_TEST_IN_ONE_RECORD),
        ("emptied_channel", "channel", shape.PORE_PRESSURE),
    ):
        assert shape.WORDS[key].strip(), key


SELF_DESCRIPTION = ["build_info", "data_dictionary", "vocabulary"]
SITE_CONTEXT = ["record_place_name", "model", "record_model_value"]


def test_a_site_context_database_has_its_own_tables_and_no_test() -> None:
    names = [table.name for table in shape.tables_of(shape.SITE_CONTEXT)]

    assert names == [*SITE_CONTEXT, *SELF_DESCRIPTION]


@pytest.mark.parametrize("role", [shape.AS_EXTRACTED, shape.CURATED])
def test_a_database_of_the_tests_has_no_table_of_the_site_context(role: str) -> None:
    names = [table.name for table in shape.tables_of(role)]

    assert not set(names) & set(SITE_CONTEXT)
    assert {
        "record",
        "cpt",
        "cpt_reading",
        "finding",
        "merged_test",
        "id_registry",
    } <= set(names)
    assert names[-3:] == SELF_DESCRIPTION


def test_a_combined_database_has_every_table() -> None:
    assert shape.tables_of(shape.COMBINED) == shape.TABLES


def test_a_role_that_does_not_exist_has_no_tables() -> None:
    with pytest.raises(ValueError, match="unknown role"):
        shape.tables_of("everything")


def test_the_models_are_the_five_values_of_the_record_index() -> None:
    assert [model.index_column for model in shape.MODELS] == [
        "model_gwl_westerhoff_2018_m",
        "model_gwl_nlm_2025_m",
        "model_gwl_nlm_2025_stddev_m",
        "model_vs30_foster_2019_m_per_s",
        "model_vs30_stddev_foster_2019_ln",
    ]
    assert [model.name for model in shape.MODELS] == [
        "westerhoff_2018_gwl",
        "nlm_2025_gwl",
        "nlm_2025_gwl_stddev",
        "foster_2019_vs30",
        "foster_2019_vs30_stddev",
    ]
    quantities = next(
        column.words
        for column in shape.table("model").columns
        if column.name == "quantity"
    )
    assert {model.quantity for model in shape.MODELS} == set(quantities)
    # The rasters as the configuration names them; one raster gives two values.
    assert [model.raster for model in shape.MODELS] == [
        "westerhoff_2018_gwl", "nlm_2025_gwd", "nlm_2025_gw_std",
        "foster_2019_vs30", "foster_2019_vs30",
    ]  # fmt: skip


def test_a_hyphen_in_the_name_of_a_sheet_is_said_to_be_an_underscore() -> None:
    for table in ("cpt", "finding"):
        description = next(
            column.description
            for column in shape.table(table).columns
            if column.name == "source_sheet"
        )
        assert "hyphen" in description, table
    # Only a sounding's sheet is so written: the dilatometer stage keeps a
    # name as its file has it, and the dictionary must not say otherwise.
    of_a_finding = next(
        column.description
        for column in shape.table("finding").columns
        if column.name == "source_sheet"
    )
    assert "sounding" in of_a_finding
    of_a_test = next(
        column.description
        for column in shape.table("dilatometer").columns
        if column.name == "source_sheet"
    )
    assert "hyphen" not in of_a_test


def test_the_place_names_say_what_each_of_them_is() -> None:
    """The four names are not what their columns' names alone would say."""
    table = shape.table("record_place_name")
    described = {column.name: column.description for column in table.columns}

    assert "as the boundary files" in table.description
    assert "underscore" not in table.description
    assert "land district" in described["region"]
    assert "territorial authority" in described["district"]
    assert "comma" in described["district"]
    assert "major locality" in described["city"]
    assert "locality" in described["suburb"]
    assert "macron" in described["district"]
    assert "macron" in described["city"]
    assert "macron" in described["suburb"]


def test_the_words_that_serve_dilatometer_tests_too_say_so() -> None:
    # The predrill of a finding is that of a sounding or of a dilatometer test.
    for table in ("finding", "value_source"):
        assert "dilatometer test" in shape.WORDS[table, "quantity", "predrill depth"]
    # An AGS file has locations where a workbook has sheets and tests: a
    # file with one location and two tests of it gives both as ``only``.
    for table in ("dilatometer", "velocity_profile"):
        for word in ("only", "unmatched"):
            assert "location" in shape.WORDS[table, "sounding_match", word]
    assert "location" in shape.WORDS["velocity_profile", "sounding_match", "matched"]


def _described(table: str, column: str) -> str:
    return next(
        each.description for each in shape.table(table).columns if each.name == column
    )


def test_the_sheet_of_a_file_read_as_text_is_said_to_be_0() -> None:
    """A text file and an AGS file are read as one sheet, named "0" (grids.ONLY_SHEET)."""
    from geotech_extract.cpt.grids import ONLY_SHEET

    for table in ("cpt", "finding"):
        described = _described(table, "source_sheet")
        assert f'"{ONLY_SHEET}" for a file' in described, table
        assert "empty for a file without sheets" not in described, table
    assert "AGS file" in _described("cpt", "source_sheet")
    # A finding of a borehole has no sheet, nor a label's row or column; the
    # group of an AGS file is a dilatometer test's.
    finding = _described("finding", "source_sheet")
    assert "empty for a finding of a borehole" in finding
    assert "the group of an AGS file of a dilatometer test" in finding
    for column in ("label_row", "label_column"):
        described = _described("finding", column)
        assert "empty for a file without sheets" not in described, column
        assert "read as text" in described, column
        assert "empty for a finding of a borehole" in described, column


def test_the_kinds_of_test_and_the_models_are_these_field_by_field() -> None:
    """Each kind of test and each model, every field of it, as the code makes it.

    Their words are stored (the vocabulary, the table ``model``) and the
    first ids are fixed, so a change of the form in which they are written
    must make the same objects. The ``repr`` of an object names every field
    with its value and its type (``True`` is not ``1``).
    """
    assert [repr(test) for test in shape.TESTS] == [
        (
            "KindOfTest(kind='cpt', id_start=20000001, meaning='A sounding.',"
            " meaning_of_id='A reading of a sounding.', has_findings=True)"
        ),
        (
            "KindOfTest(kind='borehole', id_start=30000001, meaning='A borehole.',"
            " meaning_of_id='A reading of a borehole.', has_findings=True)"
        ),
        (
            "KindOfTest(kind='velocity_profile', id_start=40000001,"
            " meaning='A velocity profile.', meaning_of_id='A velocity profile.',"
            " has_findings=False)"
        ),
        (
            "KindOfTest(kind='dilatometer', id_start=50000001,"
            " meaning='A dilatometer test.', meaning_of_id='A dilatometer test.',"
            " has_findings=True)"
        ),
    ]
    assert [repr(model) for model in shape.MODELS] == [
        (
            "Model(name='westerhoff_2018_gwl', quantity='groundwater depth', unit='m',"
            " citation='Westerhoff et al. (2018)',"
            " index_column='model_gwl_westerhoff_2018_m', raster='westerhoff_2018_gwl')"
        ),
        (
            "Model(name='nlm_2025_gwl', quantity='groundwater depth', unit='m',"
            " citation='National Liquefaction Model (2025)',"
            " index_column='model_gwl_nlm_2025_m', raster='nlm_2025_gwd')"
        ),
        (
            "Model(name='nlm_2025_gwl_stddev',"
            " quantity='standard deviation of the groundwater depth', unit='m',"
            " citation='National Liquefaction Model (2025)',"
            " index_column='model_gwl_nlm_2025_stddev_m', raster='nlm_2025_gw_std')"
        ),
        (
            "Model(name='foster_2019_vs30', quantity='Vs30', unit='m/s',"
            " citation='Foster et al. (2019)',"
            " index_column='model_vs30_foster_2019_m_per_s', raster='foster_2019_vs30')"
        ),
        (
            "Model(name='foster_2019_vs30_stddev',"
            " quantity='standard deviation of ln Vs30', unit='',"
            " citation='Foster et al. (2019)',"
            " index_column='model_vs30_stddev_foster_2019_ln', raster='foster_2019_vs30')"
        ),
    ]
    assert hashlib.sha256(repr(shape.TESTS).encode()).hexdigest() == (
        "31e735c6b79a212c50ed6d5b37fe96cae4b9d6cb84a052d24f2bcd10f7e0e84a"
    )
    assert hashlib.sha256(repr(shape.MODELS).encode()).hexdigest() == (
        "6c131e0ea338e2652cb0b52ad4e6430cbefc44163766adb1824401af2bdbbce1"
    )

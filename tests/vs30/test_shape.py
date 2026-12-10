"""The shape of the file of Vs30 estimates, apart from the shape of the released databases."""

import dataclasses
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

from geotech_extract.db import schema
from geotech_extract.db import shape as released
from geotech_extract.vs30 import estimate, inputs, methods
from geotech_extract.vs30 import shape as vs30_shape
from geotech_extract.vs30.cone_correlations import CONE_CORRELATIONS
from geotech_extract.vs30.estimate import Estimate, InputRow
from geotech_extract.vs30.profile import VS30_METHODS
from geotech_extract.vs30.spt_correlations import SPT_CORRELATIONS

_NAME = re.compile(r"[a-z][a-z0-9_]*")
_SUFFIX_OF_A_UNIT = {
    "m": "_m",
    "mm": "_mm",
    "m/s": "_m_per_s",
    "%": "_percent",
}
_REPOSITORY = Path(__file__).resolve().parents[2]

# What the released shape is, by a digest of its tables and its words: taken
# in a new interpreter before and after the shape of the estimates is
# imported, and here, where it has been.
_DIGEST_OF_THE_RELEASED_SHAPE = """
import hashlib

from geotech_extract.db import schema, shape


def digest():
    held = (shape.TABLES, sorted(shape.WORDS.items()), schema.ROLES, schema.SCHEMA_VERSION)
    return hashlib.sha256(repr(held).encode()).hexdigest()


before = digest()
import geotech_extract.vs30.shape
import geotech_extract.vs30.store

print(before, digest())
"""


def _digest() -> str:
    held = (
        released.TABLES,
        sorted(released.WORDS.items()),
        schema.ROLES,
        schema.SCHEMA_VERSION,
    )
    return hashlib.sha256(repr(held).encode()).hexdigest()


def _table(role: str, name: str) -> released.Table:
    (found,) = [table for table in vs30_shape.tables_of(role) if table.name == name]
    return found


def _columns(name: str) -> list[str]:
    return [column.name for column in _table(vs30_shape.VS30_ESTIMATES, name).columns]


def _words(table: str, column: str) -> set[str]:
    (found,) = [
        declared
        for declared in _table(vs30_shape.VS30_ESTIMATES, table).columns
        if declared.name == column
    ]
    return set(found.words)


def test_the_released_shape_is_not_changed_by_the_shape_of_the_estimates() -> None:
    probe = subprocess.run(
        [sys.executable, "-c", _DIGEST_OF_THE_RELEASED_SHAPE],
        cwd=_REPOSITORY,
        capture_output=True,
        text=True,
        check=True,
    )
    before, after = probe.stdout.split()

    assert after == before
    assert _digest() == before
    assert schema.SCHEMA_VERSION == 3
    assert schema.ROLES == ("as extracted", "curated", "site context", "combined")


def test_the_file_has_a_version_and_two_roles_of_its_own() -> None:
    """Version 2 is version 1 and vs30_input.readings_above_predrill."""
    assert vs30_shape.VERSION == 2
    assert vs30_shape.ROLES == ("vs30 estimates", "combined with vs30 estimates")
    assert not set(vs30_shape.ROLES) & set(schema.ROLES)


def test_the_four_tables_of_the_estimates() -> None:
    assert [table.name for table in vs30_shape.OWN_TABLES] == [
        "vs30_run",
        "vs30_method",
        "vs30_input",
        "vs30_estimate",
    ]
    assert not {table.name for table in vs30_shape.OWN_TABLES} & {
        table.name for table in released.TABLES
    }


def test_the_file_of_estimates_has_the_four_and_describes_itself() -> None:
    tables = vs30_shape.tables_of(vs30_shape.VS30_ESTIMATES)

    assert [table.name for table in tables] == [
        "vs30_run",
        "vs30_method",
        "vs30_input",
        "vs30_estimate",
        "build_info",
        "data_dictionary",
        "vocabulary",
    ]
    for name in ("data_dictionary", "vocabulary"):
        assert _table(vs30_shape.VS30_ESTIMATES, name) == released.table(name)


def test_its_build_info_is_the_released_one_with_its_own_roles() -> None:
    own = _table(vs30_shape.VS30_ESTIMATES, "build_info")
    other = released.table("build_info")

    assert [column.name for column in own.columns] == [
        column.name for column in other.columns
    ]
    for mine, theirs in zip(own.columns, other.columns, strict=True):
        if mine.name == "role":
            assert mine.words == vs30_shape.ROLES
            assert dataclasses.replace(mine, words=theirs.words) == theirs
        elif mine.name == "git_commit":
            # The Vs30 run stamps the file: its words are not a build's.
            assert mine.description != theirs.description
            assert dataclasses.replace(mine, description=theirs.description) == theirs
        else:
            assert mine == theirs
    assert dataclasses.replace(own, columns=other.columns) == other


def test_a_combined_file_with_estimates_has_every_released_table_and_the_four() -> None:
    tables = vs30_shape.tables_of(vs30_shape.COMBINED_WITH_VS30)
    combined = released.tables_of(released.COMBINED)

    assert [table.name for table in tables] == [
        *(table.name for table in combined),
        *(table.name for table in vs30_shape.OWN_TABLES),
    ]
    for table, theirs in zip(tables, combined, strict=False):
        if table.name == "build_info":
            # As the file of estimates', but stamped by the build, as every
            # database of a build is.
            estimates = _table(vs30_shape.VS30_ESTIMATES, "build_info")
            assert table == dataclasses.replace(
                estimates,
                columns=tuple(
                    next(c for c in theirs.columns if c.name == "git_commit")
                    if column.name == "git_commit"
                    else column
                    for column in estimates.columns
                ),
            )
        else:
            assert table == theirs


def test_a_role_that_is_not_of_the_estimates_has_no_tables() -> None:
    for role in (*schema.ROLES, "notes"):
        with pytest.raises(ValueError, match="role"):
            vs30_shape.tables_of(role)
        with pytest.raises(ValueError, match="role"):
            vs30_shape.words_of(role)


def test_the_inputs_are_the_fields_of_an_input_row_in_order() -> None:
    assert _columns("vs30_input") == [
        field.name for field in dataclasses.fields(InputRow)
    ]
    assert _table(vs30_shape.VS30_ESTIMATES, "vs30_input").key == (
        "test_kind",
        "test_id",
    )


def test_an_estimate_is_its_test_and_the_fields_of_an_estimate() -> None:
    assert _columns("vs30_estimate") == [
        "test_kind",
        "test_id",
        *(field.name for field in dataclasses.fields(Estimate)),
    ]
    table = _table(vs30_shape.VS30_ESTIMATES, "vs30_estimate")
    assert table.key == ("test_kind", "test_id", "vs_method", "vs30_method")
    assert table.without_rowid
    assert set(table.references) == {
        ("test_kind, test_id", "vs30_input", "test_kind, test_id"),
        ("vs_method", "vs30_method", "method"),
        ("vs30_method", "vs30_method", "method"),
    }


def test_the_run_and_the_methods_have_the_columns_of_the_plan() -> None:
    assert _columns("vs30_run") == [
        "run_id",
        "made_at",
        "package_version",
        "git_commit",
        "shape_version",
        "curated_build_id",
        "curation_started_at",
        "site_context_build_id",
        "settings",
        "max_profile_start_m",
        "max_profile_gap_m",
    ]
    assert _columns("vs30_method") == [
        field.name for field in dataclasses.fields(methods.Method)
    ]
    assert _columns("vs30_method") == [
        "method",
        "kind",
        "citation",
        "checked_against",
        "valid_range",
        "note",
    ]
    run = _table(vs30_shape.VS30_ESTIMATES, "vs30_run")
    made_at = run.columns[1]
    assert made_at.form == "time"
    # The curation the estimates were made from: a curated database made
    # again of one build keeps its build id, and not this.
    (started,) = (c for c in run.columns if c.name == "curation_started_at")
    assert (started.type, started.form, started.nullable) == ("TEXT", "time", False)
    assert "curation_run" in started.description
    assert "started_at" in started.description


def test_the_words_are_the_constants_of_the_code() -> None:
    assert _words("vs30_input", "test_kind") == {estimate.CPT, estimate.BOREHOLE}
    assert _words("vs30_estimate", "test_kind") == {estimate.CPT, estimate.BOREHOLE}
    assert _words("vs30_input", "water_depth_origin") == {
        inputs.MEASURED,
        inputs.ASSUMED,
        inputs.NOT_ENCOUNTERED,
        inputs.MODEL,
        inputs.DEFAULT,
    }
    assert _words("vs30_input", "net_area_ratio_origin") == {
        inputs.FROM_THE_FILE,
        inputs.DEFAULT,
    }
    assert _words("vs30_input", "hammer_energy_ratio_origin") == {
        inputs.FROM_THE_FILE,
        inputs.FROM_THE_TESTS,
        inputs.DEFAULT,
    }
    assert _words("vs30_input", "borehole_diameter_origin") == {
        inputs.FROM_THE_FILE,
        inputs.DEFAULT,
    }
    assert _words("vs30_estimate", "outcome") == {
        estimate.ESTIMATED,
        estimate.NOT_ELIGIBLE,
        estimate.FAILED,
    }
    assert _words("vs30_method", "kind") == {
        "cpt to vs",
        "spt to vs",
        "vs to vs30",
    }
    assert _words("vs30_method", "checked_against") == {
        "the paper",
        "the authors' report",
        "secondary sources",
        "not checked",
    }


@pytest.mark.parametrize("role", vs30_shape.ROLES)
def test_every_word_of_a_closed_set_has_a_meaning(role: str) -> None:
    words = vs30_shape.words_of(role)
    held = {
        (table.name, column.name, word)
        for table in vs30_shape.tables_of(role)
        for column in table.columns
        for word in column.words
    }

    assert set(words) == held
    for key in held:
        assert words[key].strip(), key


def test_the_words_of_the_estimates_are_the_words_of_the_file_of_estimates() -> None:
    assert vs30_shape.words_of(vs30_shape.VS30_ESTIMATES) == vs30_shape.WORDS
    assert {key[0] for key in vs30_shape.WORDS} == {
        "vs30_method",
        "vs30_input",
        "vs30_estimate",
        "build_info",
    }
    assert {
        word for (table, _, word) in vs30_shape.WORDS if table == "build_info"
    } == set(vs30_shape.ROLES)


def test_the_four_tables_follow_the_conventions_of_the_released_ones() -> None:
    for table in vs30_shape.OWN_TABLES:
        assert _NAME.fullmatch(table.name), table.name
        assert table.description.strip(), table.name
        names = [column.name for column in table.columns]
        assert len(names) == len(set(names)), table.name
        columns = {column.name: column for column in table.columns}
        for name in table.key:
            assert not columns[name].nullable, (table.name, name)
        for column in table.columns:
            assert _NAME.fullmatch(column.name), (table.name, column.name)
            assert column.description.strip(), (table.name, column.name)
            assert column.type in ("INTEGER", "REAL", "TEXT"), (table.name, column.name)
            if column.words:
                assert column.type == "TEXT", (table.name, column.name)
            if column.unit in _SUFFIX_OF_A_UNIT:
                assert column.name.endswith(_SUFFIX_OF_A_UNIT[column.unit]), (
                    table.name,
                    column.name,
                )
            if column.name.startswith(("is_", "has_")):
                assert column.type == "INTEGER", (table.name, column.name)
        for named, other, named_there in table.references:
            there = _table(vs30_shape.VS30_ESTIMATES, other)
            assert set(named.split(", ")) <= set(columns), (table.name, named)
            assert tuple(named_there.split(", ")) == there.key, (table.name, other)
        for index in table.indexes:
            assert set(index) <= set(columns), (table.name, index)


def test_a_file_of_the_shape_is_made_as_a_released_database_is(tmp_path: Path) -> None:
    """The file is made from the declared tables, and says what it is."""
    build = schema.BuildInfo(
        "b1", "0.9.0", "abc1234", "2026-12-03T01:02:03Z", "curated.db build b1", "{}"
    )
    path = tmp_path / "vs30_estimates.db"

    schema.create_shaped(
        path,
        vs30_shape.VS30_ESTIMATES,
        build,
        tables=vs30_shape.tables_of(vs30_shape.VS30_ESTIMATES),
        words=vs30_shape.WORDS,
        version=vs30_shape.VERSION,
        roles=vs30_shape.ROLES,
    )

    assert schema.identity(path) == schema.Identity(
        "vs30 estimates", vs30_shape.VERSION, "b1"
    )


def test_the_origin_model_is_said_truly_of_a_sounding_and_a_borehole() -> None:
    """A borehole's rungs are measured, model, default: no "not encountered"."""
    meaning = vs30_shape.WORDS[("vs30_input", "water_depth_origin", inputs.MODEL)]

    assert "for a sounding" in meaning
    assert "borehole" not in meaning or "for a borehole" in meaning


def test_the_readings_without_pore_pressure_say_what_each_correlation_does_there() -> (
    None
):
    (column,) = [
        column
        for column in _table(vs30_shape.VS30_ESTIMATES, "vs30_input").columns
        if column.name == "readings_without_pore_pressure"
    ]

    for named in (
        "McGann (2015)",
        "Hegazy and Mayne (2006)",
        "McGann (2018)",
        "Andrus et al. (2007)",
        "Robertson (2009)",
    ):
        assert named in column.description, named
    assert "every correlation but" not in column.description


def _described(table: str) -> dict[str, str]:
    return {
        column.name: column.description
        for column in _table(vs30_shape.VS30_ESTIMATES, table).columns
    }


def test_where_a_profile_starts_and_its_largest_gap_follow_its_depth() -> None:
    """The staircase holds the first reading from the surface, a gap's sides to its midpoint."""
    columns = _columns("vs30_estimate")
    at = columns.index("profile_depth_m")
    described = _described("vs30_estimate")

    assert columns[at : at + 3] == ["profile_depth_m", "profile_top_m", "largest_gap_m"]
    for name in ("profile_top_m", "largest_gap_m"):
        assert "from the surface" in described[name], name
        assert "midpoints" in described[name], name
        assert "assumption" in described[name], name


def test_the_largest_gap_is_that_within_the_depth_the_method_averages_to() -> None:
    """No gap that the average does not use: decided on 4 December 2026.

    docs/methods/vs30.md (Decisions, and Tried and not kept) records it.
    """
    gap = _described("vs30_estimate")["largest_gap_m"]
    limit = {
        column.name: column.description
        for column in _table(vs30_shape.VS30_ESTIMATES, "vs30_run").columns
    }["max_profile_gap_m"]

    assert "within the depth the Vs30 method averages to" in gap
    assert "30 m for direct" in gap
    assert "whole metres of the deepest" in gap
    assert "down to that depth where the lower one lies below it" in gap
    assert "empty where none lies within it" in gap
    assert "within the depth the estimate averages to" in limit


def test_the_file_says_what_the_limits_on_a_profile_are_for_wherever_they_act() -> None:
    """The outcome, the reason, where a profile starts and its largest gap."""
    described = _described("vs30_estimate")
    not_eligible = vs30_shape.WORDS[("vs30_estimate", "outcome", estimate.NOT_ELIGIBLE)]

    for text in (not_eligible, described["reason"]):
        assert "max_profile_start_m" in text, text
        assert "max_profile_gap_m" in text, text
        assert "vs30_run" in text, text
        assert "from the surface" in text, text
        assert "less reliable" in text, text
    assert '"the profile starts below <limit> m"' in described["reason"]
    assert '"the profile has a gap of more than <limit> m"' in described["reason"]
    assert "the limit's value as the run set it" in described["reason"]
    for name, limit in (
        ("profile_top_m", "max_profile_start_m"),
        ("largest_gap_m", "max_profile_gap_m"),
    ):
        assert limit in described[name], name
        assert "not eligible" in described[name], name
        assert "less reliable" in described[name], name


def test_the_counts_of_the_log_stand_together() -> None:
    columns = _columns("vs30_input")
    at = columns.index("tests_in_gravel")

    assert columns[at:] == [
        "tests_in_gravel",
        "tests_in_other_soil",
        "tests_in_layer_of_several_soils",
        "tests_in_a_gap_of_the_log",
        "tests_outside_the_log",
        "has_soil_log",
    ]


def test_the_counts_of_the_log_say_which_soil_was_taken_and_what_is_not_known() -> None:
    described = _described("vs30_input")

    # Brandenberg et al. (2010) give clay coefficients to gravel and to the
    # other soils; Kwak et al. (2015) have a gravel group of their own.
    for name in ("tests_in_gravel", "tests_in_other_soil"):
        assert "clay coefficients" in described[name], name
    assert "Kwak" in described["tests_in_gravel"]
    # A log without bottoms has no known gaps and no known end.
    for name in ("tests_in_a_gap_of_the_log", "tests_outside_the_log"):
        assert "layer above" in described[name], name
        assert "no bottoms" in described[name], name
        assert "nothing is counted" in described[name], name


def test_the_counts_say_what_a_reading_without_fs_and_a_test_of_n_0_are_given() -> None:
    described = _described("vs30_input")

    # A reading kept may lack fs: only the Cooper Marl equation takes none.
    assert "an fs" in described["readings_used"]
    assert "Cooper Marl" in described["readings_used"]
    assert "readings_with_default_unit_weight" in described["readings_used"]
    # A test with an N of 0 is used where a sampler can sink: Kwak's Table
    # 4; none by Brandenberg. Elsewhere it is no count, and left out.
    assert described["readings_left_out"].endswith(
        "(tests_unusable and tests_with_n_zero_not_used)."
    )
    assert "tests_with_n_zero_not_used" in described["readings_used"]
    assert "tests whose N is 0" in described["tests_with_n_zero"]
    assert "Table 4" in described["tests_with_n_zero"]
    assert "Brandenberg" in described["tests_with_n_zero"]
    assert "tests_with_n_zero_not_used among them" in described["tests_with_n_zero"]


def test_a_zero_where_no_sampler_sinks_is_counted_beside_every_zero() -> None:
    """The user's decision of 4 December 2026: the rule, and the materials named."""
    columns = _columns("vs30_input")
    described = _described("vs30_input")["tests_with_n_zero_not_used"]
    (column,) = [
        c
        for c in _table(vs30_shape.VS30_ESTIMATES, "vs30_input").columns
        if c.name == "tests_with_n_zero_not_used"
    ]

    assert columns.index("tests_with_n_zero_not_used") == (
        columns.index("tests_with_n_zero") + 1
    )
    assert (column.type, column.nullable) == ("INTEGER", True)
    assert (
        "gravel, cobbles, boulders, sandstone, siltstone, basalt, asphalt or "
        "concrete" in described
    )
    assert "sand, silt, clay, ash, peat or topsoil" in described
    assert "sink under its own weight" in described
    # Where it lies in the log, as for every other rule of the step.
    assert (
        "as for every other rule of the step (the layer above for a test in a "
        "gap of the log, the nearest layer for a test outside it)" in described
    )
    assert "no count" in described
    assert "Table 4" in described
    assert "readings_left_out" in described
    assert "no log" in described
    # Of a borehole only, as the other counts of its tests.
    for condition in _table(vs30_shape.VS30_ESTIMATES, "vs30_input").conditions:
        if condition.startswith("test_kind != 'cpt'"):
            assert "tests_with_n_zero_not_used IS NULL" in condition
        if condition.startswith("test_kind != 'borehole'"):
            assert "tests_with_n_zero_not_used IS NOT NULL" in condition


def test_the_readings_above_the_predrill_depth_are_counted_beside_those_left_out() -> (
    None
):
    """The decision of 9 December 2026: the rule, and that they are left out."""
    columns = _columns("vs30_input")
    described = _described("vs30_input")
    (column,) = [
        c
        for c in _table(vs30_shape.VS30_ESTIMATES, "vs30_input").columns
        if c.name == "readings_above_predrill"
    ]
    above = described["readings_above_predrill"]

    assert columns.index("readings_above_predrill") == (
        columns.index("readings_left_out") + 1
    )
    assert (column.type, column.unit, column.nullable, column.words) == (
        "INTEGER",
        "",
        True,
        (),
    )
    assert above.startswith("Of a sounding: ")
    assert "cpt.predrill_depth_m" in above
    assert "a depth less than it" in above
    assert "a reading at the predrill depth is kept" in above
    assert "to the nearest millimetre" in above
    assert "a hair above the predrill depth" in above
    assert "not judged against the trace" in above
    assert "readings_left_out" in above
    assert "max_profile_start_m" in above
    assert "below the whole trace" in above
    assert "readings_above_predrill among them" in described["readings_left_out"]
    assert "readings_above_predrill" in described["readings_used"]
    # Of a sounding only, as the other counts of its readings.
    for condition in _table(vs30_shape.VS30_ESTIMATES, "vs30_input").conditions:
        if condition.startswith("test_kind != 'cpt'"):
            assert "readings_above_predrill IS NOT NULL" in condition
        if condition.startswith("test_kind != 'borehole'"):
            assert "readings_above_predrill IS NULL" in condition


def test_an_estimate_names_a_correlation_of_its_kind_of_test_and_a_vs30_method() -> (
    None
):
    """The kinds are conditions of the table, written from the code's names."""
    conditions = " ".join(_table(vs30_shape.VS30_ESTIMATES, "vs30_estimate").conditions)

    for name in (*CONE_CORRELATIONS, *SPT_CORRELATIONS, *VS30_METHODS):
        assert f"'{name}'" in conditions, name


def test_the_unit_weight_of_a_reading_is_said_with_its_source_default_and_floor() -> (
    None
):
    """Robertson and Cabal (2010), seen in secondary sources only."""
    described = _described("vs30_input")["readings_with_default_unit_weight"]

    assert "Robertson and Cabal (2010)" in described
    assert "secondary sources" in described
    assert "not seen" in described
    assert "1.9 x 9.81 kN/m3" in described
    assert "14 kN/m3" in described
    assert "not counted" in described
    assert "from the surface" in described


def test_the_origin_model_names_the_groundwater_model_taken() -> None:
    """The site context holds two groundwater models; the step takes the NLM 2025's."""
    meaning = vs30_shape.WORDS[("vs30_input", "water_depth_origin", inputs.MODEL)]
    models = {model.name for model in released.MODELS if model.name.endswith("_gwl")}

    assert models == {"nlm_2025_gwl", "westerhoff_2018_gwl"}
    assert "NLM 2025" in meaning
    assert "nlm_2025_gwl" in meaning
    assert "not by the other" in meaning


def test_the_rules_that_choose_a_soil_and_a_refusal_are_said() -> None:
    described = _described("vs30_input")

    several = described["tests_in_layer_of_several_soils"]
    assert "the finest of clay, silt, sand and gravel" in several.lower()
    assert "alphabetical order" in several
    assert "share a top are one layer" in several
    refused = described["tests_refused"]
    assert "refused_test_n_value" in refused
    assert "less than 300 mm" in refused
    assert "no word of refusal" in refused


def test_the_run_records_its_limits_on_a_profile_and_none_as_none() -> None:
    """The limits the run used, each empty where the run set none (inf)."""
    run = _table(vs30_shape.VS30_ESTIMATES, "vs30_run")
    columns = {column.name: column for column in run.columns}

    for name, what in (
        ("max_profile_start_m", "start"),
        ("max_profile_gap_m", "gap"),
    ):
        column = columns[name]
        assert (column.type, column.unit, column.nullable) == ("REAL", "m", True)
        assert f"[parameters.vs30] {name}" in column.description, name
        assert what in column.description, name
        assert "not eligible" in column.description, name
        assert "Empty where the run set no limit (inf)" in column.description, name
        assert f"{name} IS NULL OR {name} > 0" in run.conditions, name


def test_the_run_says_whether_it_had_a_site_context() -> None:
    columns = _columns("vs30_run")
    (column,) = [
        c
        for c in _table(vs30_shape.VS30_ESTIMATES, "vs30_run").columns
        if c.name == "site_context_build_id"
    ]

    assert columns.index("site_context_build_id") == columns.index("settings") - 1
    assert (column.type, column.nullable) == ("TEXT", True)
    assert "nlm_2025_gwl" in column.description
    assert "no estimate could take" in column.description

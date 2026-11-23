"""The CPT trace extraction, run on synthetic records in worker processes."""

import dataclasses
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.cpt import run, workflow
from geotech_extract.parameters import CptParameters
from tests.cpt import synthetic

STANDARD_COLUMNS = [
    "Depth",
    "qc",
    "fs",
    "u",
    "file_name",
    "sheet_name",
    "explicit_unit_conversions",
    "inferred_unit_conversions",
    "investigation_number",
]
KPA_RECORD, MPA_RECORD, BOREHOLE_RECORD = 1, 2, 3
KPA_SPIKE_ROW, MPA_SPIKE_ROW = 7, 11


@dataclasses.dataclass(frozen=True)
class Inputs:
    """Where the synthetic record index and source files are."""

    index_path: Path
    source_dir: Path


@pytest.fixture
def inputs(tmp_path: Path) -> Inputs:
    """Write two CPT records, a borehole record and their index.

    The first record gives its cone resistance in kPa and says so in the
    column header. The second gives it in MPa. Each holds the spike value
    once.
    """
    source_dir = tmp_path / "source"
    synthetic.write_record(
        source_dir,
        KPA_RECORD,
        synthetic.trace_csv(
            "qc (kPa)", synthetic.cone_resistances(1000.0, KPA_SPIKE_ROW)
        ),
    )
    synthetic.write_record(
        source_dir,
        MPA_RECORD,
        synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0, MPA_SPIKE_ROW)),
    )
    synthetic.write_record(
        source_dir,
        BOREHOLE_RECORD,
        synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0)),
    )
    index_path = tmp_path / "index.csv"
    synthetic.write_index(
        index_path, {KPA_RECORD: "SCP", MPA_RECORD: "SCP", BOREHOLE_RECORD: "BH"}
    )
    return Inputs(index_path, source_dir)


def extract(
    inputs: Inputs, out: Path, parameters: CptParameters
) -> dict[int, pd.DataFrame]:
    """Extract the traces with two workers and read them back by record."""
    run.extract_traces(
        index_path=inputs.index_path,
        source_dir=inputs.source_dir,
        trace_dir=out / "trace",
        failed_dir=out / "failed",
        parameters=parameters,
        workers=2,
    )
    return {
        int(path.stem): pd.read_parquet(path)
        for path in sorted((out / "trace").iterdir())
    }


def test_extract_traces_writes_one_file_per_cpt_record(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    traces = extract(inputs, tmp_path / "out", defaults)

    assert sorted(traces) == [KPA_RECORD, MPA_RECORD]
    assert list((tmp_path / "out" / "failed").iterdir()) == []
    for record_id, trace in traces.items():
        assert list(trace.columns) == STANDARD_COLUMNS
        assert trace["Depth"].tolist() == synthetic.depths()
        assert set(trace["file_name"]) == {f"CPT_{record_id}_Raw01.csv"}
    assert set(traces[KPA_RECORD]["explicit_unit_conversions"]) == {
        "qc (kPa) was converted from kPa to MPa"
    }


def test_worker_processes_use_the_placeholders_they_are_given(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    with_spike = dataclasses.replace(
        defaults,
        known_missing_value_placeholders=(
            *defaults.known_missing_value_placeholders,
            synthetic.SPIKE,
        ),
    )

    usual = extract(inputs, tmp_path / "usual", defaults)
    changed = extract(inputs, tmp_path / "changed", with_spike)

    # A placeholder is not a measurement, so it is stored as an empty value,
    # not as the number that stood for "no measurement". Nothing else changes.
    assert usual[KPA_RECORD].loc[KPA_SPIKE_ROW, "qc"] == pytest.approx(
        synthetic.SPIKE / 1000
    )
    assert pd.isna(changed[KPA_RECORD].loc[KPA_SPIKE_ROW, "qc"])
    pd.testing.assert_frame_equal(
        changed[KPA_RECORD].drop(index=KPA_SPIKE_ROW),
        usual[KPA_RECORD].drop(index=KPA_SPIKE_ROW),
    )

    # A placeholder is also left out when judging whether a column is in kPa.
    # Counted as a measurement, the spike is too large to be in MPa, so the
    # whole column is divided by 1000; as a placeholder it changes nothing.
    written = synthetic.cone_resistances(1.0, MPA_SPIKE_ROW)
    assert set(usual[MPA_RECORD]["inferred_unit_conversions"]) == {
        "qc was converted from kPa to MPa"
    }
    assert usual[MPA_RECORD]["qc"].tolist() == pytest.approx(
        [value / 1000 for value in written]
    )
    assert set(changed[MPA_RECORD]["inferred_unit_conversions"]) == {""}
    stored = changed[MPA_RECORD]["qc"]
    assert pd.isna(stored[MPA_SPIKE_ROW])
    assert stored.drop(index=MPA_SPIKE_ROW).tolist() == [
        value for row, value in enumerate(written) if row != MPA_SPIKE_ROW
    ]
    unaffected = ["Depth", "fs", "u", "file_name", "explicit_unit_conversions"]
    pd.testing.assert_frame_equal(
        changed[MPA_RECORD][unaffected], usual[MPA_RECORD][unaffected]
    )


def test_process_one_record_reports_a_failure_in_the_failed_folder(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    unusable = dataclasses.replace(
        defaults,
        known_special_cases={f"CPT_{KPA_RECORD}": "unusable - a synthetic reason"},
    )

    workflow.process_one_record(
        record_dir=inputs.source_dir / str(KPA_RECORD),
        parameters=unusable,
        trace_dir=tmp_path / "trace",
        failed_dir=tmp_path / "failed",
    )

    assert list((tmp_path / "trace").iterdir()) == []
    failure = pd.read_parquet(tmp_path / "failed" / f"{KPA_RECORD}.parquet")
    assert failure["file_name"].tolist() == [f"CPT_{KPA_RECORD}_Raw01.csv"]
    assert failure["category"].tolist() == ["unusable"]
    assert failure["details"].tolist() == ["a synthetic reason"]


def test_a_text_file_with_only_the_four_columns_of_a_trace_is_extracted(
    defaults: CptParameters, tmp_path: Path
) -> None:
    source_dir = tmp_path / "source"
    synthetic.write_record(
        source_dir,
        MPA_RECORD,
        synthetic.trace_csv(
            "qc (MPa)", synthetic.cone_resistances(1.0), time_column=False
        ),
    )
    index_path = tmp_path / "index.csv"
    synthetic.write_index(index_path, {MPA_RECORD: "SCP"})

    traces = extract(Inputs(index_path, source_dir), tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    assert sorted(traces) == [MPA_RECORD]
    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()
    assert traces[MPA_RECORD]["qc"].tolist() == synthetic.cone_resistances(1.0)


def test_a_text_file_with_another_table_after_its_trace_is_extracted(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # A table of soil layers follows the trace, as some sounding software
    # writes it. Its words make every column of the file read as text.
    source_dir = tmp_path / "source"
    synthetic.write_record(
        source_dir,
        MPA_RECORD,
        synthetic.trace_csv(
            "qc (MPa)",
            synthetic.cone_resistances(1.0),
            footer=(
                "[LAYER DATA],,,,",
                "From,To,Code,Soil,",
                "0.00,0.35,0110,Gravelly sand to sand,",
                "0.35,0.80,0050,Clay,",
            ),
        ),
    )
    index_path = tmp_path / "index.csv"
    synthetic.write_index(index_path, {MPA_RECORD: "SCP"})

    traces = extract(Inputs(index_path, source_dir), tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()
    assert traces[MPA_RECORD]["qc"].tolist() == synthetic.cone_resistances(1.0)


def one_record(tmp_path: Path, text: str, suffix: str = ".csv") -> Inputs:
    """Write one CPT record that holds one text file, and its index."""
    source_dir = tmp_path / "source"
    synthetic.write_record(source_dir, MPA_RECORD, text, suffix)
    index_path = tmp_path / "index.csv"
    synthetic.write_index(index_path, {MPA_RECORD: "SCP"})
    return Inputs(index_path, source_dir)


def test_a_text_file_with_a_row_of_units_under_its_names_is_extracted(
    defaults: CptParameters, tmp_path: Path
) -> None:
    inputs = one_record(tmp_path, synthetic.trace_with_a_row_of_units())

    traces = extract(inputs, tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()
    assert traces[MPA_RECORD]["qc"].tolist() == synthetic.cone_resistances(1.0)
    assert traces[MPA_RECORD]["u"].tolist() == [
        row[3] for row in synthetic.trace_rows()
    ]


@pytest.mark.parametrize(
    ("written", "note"),
    [
        # Centimetres and millimetres, with nothing in the header to say so.
        ([100 * depth for depth in synthetic.depths()], "cm"),
        ([1000 * depth for depth in synthetic.depths()], "mm"),
    ],
)
def test_depths_in_another_unit_are_known_by_their_step(
    defaults: CptParameters, tmp_path: Path, written: list[float], note: str
) -> None:
    text = synthetic.trace_csv(
        "qc (MPa)",
        synthetic.cone_resistances(1.0),
        depth_header="Depth",
        depth_values=[round(depth, 1) for depth in written],
    )

    traces = extract(one_record(tmp_path, text), tmp_path / "out", defaults)

    assert traces[MPA_RECORD]["Depth"].tolist() == pytest.approx(synthetic.depths())
    assert set(traces[MPA_RECORD]["inferred_unit_conversions"]) == {
        f"Depth was converted from {note} to m"
    }


def test_rows_out_of_order_do_not_change_the_unit_of_the_depths(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # The deepest row first, as some sheets are written.
    text = synthetic.trace_csv(
        "qc (MPa)",
        synthetic.cone_resistances(1.0),
        depth_values=synthetic.depths()[::-1],
    )

    traces = extract(one_record(tmp_path, text), tmp_path / "out", defaults)

    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()[::-1]
    assert set(traces[MPA_RECORD]["inferred_unit_conversions"]) == {""}


def test_depths_divided_by_100_on_the_word_of_their_header_are_put_back(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # The header says centimetres; the depths are in metres.
    text = synthetic.trace_csv(
        "qc (MPa)", synthetic.cone_resistances(1.0), depth_header="Depth (cm)"
    )

    traces = extract(one_record(tmp_path, text), tmp_path / "out", defaults)

    assert traces[MPA_RECORD]["Depth"].tolist() == pytest.approx(synthetic.depths())


def _assert_is_the_synthetic_trace(trace: pd.DataFrame) -> None:
    rows = synthetic.trace_rows()
    assert trace["Depth"].tolist() == pytest.approx([row[0] for row in rows])
    assert trace["qc"].tolist() == pytest.approx([row[1] for row in rows])
    assert trace["fs"].tolist() == pytest.approx([row[2] for row in rows])
    assert trace["u"].tolist() == pytest.approx([row[3] for row in rows])


def _one_sheet(tmp_path: Path, rows: Sequence[Sequence[object]]) -> Inputs:
    """Write one CPT record that holds one spreadsheet of the given rows."""
    source_dir = tmp_path / "source"
    synthetic.write_rows_as_xlsx(source_dir, MPA_RECORD, rows)
    index_path = tmp_path / "index.csv"
    synthetic.write_index(index_path, {MPA_RECORD: "SCP"})
    return Inputs(index_path, source_dir)


def test_a_sounding_without_a_pore_pressure_column_is_stored_without_one(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # A cone without a pore pressure sensor. The inclination is the column
    # with the most negative values, which is how a pore pressure column
    # used to be picked when no name was one.
    header = [
        "Test length[1] m",
        "Cone resistance[2] MPa",
        "Local friction[3] MPa",
        "Speed[131] cm/s",
        "Inclination X[9] Degrees",
    ]
    rows = [
        [depth, qc, fs, 2.0, inclination]
        for (depth, qc, fs, _u, _time), inclination in zip(
            synthetic.trace_rows(), synthetic.inclinations(), strict=True
        )
    ]

    traces = extract(_one_sheet(tmp_path, [header, *rows]), tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    trace = traces[MPA_RECORD]
    assert trace["Depth"].tolist() == pytest.approx(synthetic.depths())
    assert trace["qc"].tolist() == pytest.approx(synthetic.cone_resistances(1.0))
    assert trace["fs"].tolist() == pytest.approx(
        [row[2] for row in synthetic.trace_rows()]
    )
    assert trace["u"].isna().all()


def test_a_text_file_without_a_pore_pressure_column_is_stored_without_one(
    defaults: CptParameters, tmp_path: Path
) -> None:
    lines = ["Depth (m),qc (MPa),fs (MPa),Time (s)"]
    lines += [
        f"{depth},{qc},{fs},{time}"
        for depth, qc, fs, _u, time in synthetic.trace_rows()
    ]

    traces = extract(
        one_record(tmp_path, "\n".join(lines) + "\n"), tmp_path / "out", defaults
    )

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    assert traces[MPA_RECORD]["qc"].tolist() == synthetic.cone_resistances(1.0)
    assert traces[MPA_RECORD]["u"].isna().all()


def test_a_pore_pressure_named_in_one_header_row_is_taken_by_its_name(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # The row above the names is a sentence spread over the cells; joined to
    # the names it would put "depth" over the pore pressure, a word that
    # rules a column out as the pore pressure.
    sentence = ["Time", "at", "penetration", "depth", 13.0, 58.0]
    names = [
        "Depth",
        "Channel 1 qc",
        "Channel 2 fs",
        "Channel 3 u2",
        "Channel 4 Incl.X",
        "Channel 5 T",
    ]
    rows = [
        [depth, qc, fs, u, inclination, -25.0]
        for (depth, qc, fs, u, _time), inclination in zip(
            synthetic.trace_rows(), synthetic.inclinations(), strict=True
        )
    ]

    traces = extract(
        _one_sheet(tmp_path, [sentence, names, *rows]), tmp_path / "out", defaults
    )

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    assert traces[MPA_RECORD]["u"].tolist() == pytest.approx(
        [row[3] for row in synthetic.trace_rows()]
    )


def test_an_ags_file_of_one_sounding_is_extracted(
    defaults: CptParameters, tmp_path: Path
) -> None:
    inputs = one_record(tmp_path, synthetic.cpt_ags(), ".ags")

    traces = extract(inputs, tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    _assert_is_the_synthetic_trace(traces[MPA_RECORD])


def test_an_ags_file_of_several_soundings_is_not_read_as_one_trace(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # A project's file attached to each of its records: nothing in it says
    # which sounding is the record's.
    inputs = one_record(tmp_path, synthetic.cpt_ags(("CPT01", "CPT02")), ".ags")

    traces = extract(inputs, tmp_path / "out", defaults)

    assert traces == {}
    failed = pd.read_parquet(tmp_path / "out" / "failed" / f"{MPA_RECORD}.parquet")
    assert failed["category"].tolist() == ["ags_several_soundings"]
    assert failed["details"].tolist() == [
        "the SCPT table holds the rows of 2 soundings (CPT01, CPT02)"
    ]


def _with_a_count_of_every_second_centimetre(text: str, delimiter: str) -> str:
    """Double the count in the first column: the synthetic trace is 2 cm a row."""
    lines = []
    for line in text.splitlines():
        count, _, rest = line.partition(delimiter)
        lines.append(f"{2 * int(count)}{delimiter}{rest}" if count.isdigit() else line)
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(("delimiter", "decimal"), [(",", "."), (";", ",")])
def test_a_depth_that_counts_centimetres_is_read(
    defaults: CptParameters, tmp_path: Path, delimiter: str, decimal: str
) -> None:
    # One make of logger: with decimal points between commas, or with
    # decimal commas between semicolons.
    text = _with_a_count_of_every_second_centimetre(
        synthetic.counter_logger_file(delimiter, decimal), delimiter
    )

    traces = extract(one_record(tmp_path, text), tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    _assert_is_the_synthetic_trace(traces[MPA_RECORD])
    assert (
        "Depth was converted from cm to m"
        in set(traces[MPA_RECORD]["inferred_unit_conversions"]).pop()
    )


def test_a_column_of_whole_numbers_that_do_not_count_is_not_a_depth(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # The file's only "Depth" is zero on every row: nothing to place the
    # readings by.
    lines = []
    for line in synthetic.counter_logger_file().splitlines():
        count, _, rest = line.partition(",")
        lines.append(f"0,{rest}" if count.isdigit() else line)

    traces = extract(
        one_record(tmp_path, "\n".join(lines) + "\n"), tmp_path / "out", defaults
    )

    assert traces == {}
    failed = pd.read_parquet(tmp_path / "out" / "failed" / f"{MPA_RECORD}.parquet")
    assert failed["category"].tolist() == ["missing_columns"]


def test_a_comma_between_numbers_of_a_comma_separated_file_is_not_a_decimal_comma(
    defaults: CptParameters, tmp_path: Path
) -> None:
    # A file may quote a number with a thousands separator, or hold text
    # with commas; only a semicolon-separated file has decimal commas.
    text = synthetic.trace_csv(
        "qc (MPa)", synthetic.cone_resistances(1.0), preamble=["Job;1,5;north"]
    )

    traces = extract(one_record(tmp_path, text), tmp_path / "out", defaults)

    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()


@pytest.mark.parametrize("unnamed_first_column", ["row number", "time"])
def test_names_stand_over_their_own_values_when_the_first_column_has_no_name(
    defaults: CptParameters, tmp_path: Path, unnamed_first_column: str
) -> None:
    inputs = one_record(
        tmp_path, synthetic.right_aligned_trace(unnamed_first_column), ".txt"
    )

    traces = extract(inputs, tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()
    assert traces[MPA_RECORD]["qc"].tolist() == synthetic.cone_resistances(1.0)
    assert traces[MPA_RECORD]["fs"].tolist() == [
        row[2] for row in synthetic.trace_rows()
    ]
    assert traces[MPA_RECORD]["u"].tolist() == [
        row[3] for row in synthetic.trace_rows()
    ]


def test_a_right_aligned_text_file_is_extracted_with_its_own_columns(
    defaults: CptParameters, tmp_path: Path
) -> None:
    inputs = one_record(tmp_path, synthetic.right_aligned_trace(), ".txt")

    traces = extract(inputs, tmp_path / "out", defaults)

    assert list((tmp_path / "out" / "failed").iterdir()) == []
    # Each value is under its own name, not under the name to its left.
    assert traces[MPA_RECORD]["Depth"].tolist() == synthetic.depths()
    assert traces[MPA_RECORD]["qc"].tolist() == synthetic.cone_resistances(1.0)
    assert traces[MPA_RECORD]["fs"].tolist() == [
        row[2] for row in synthetic.trace_rows()
    ]

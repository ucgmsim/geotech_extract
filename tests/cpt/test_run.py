"""The CPT trace extraction, run on synthetic records in worker processes."""

import contextlib
import dataclasses
from collections.abc import Generator
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.cpt import one_pass, record, run
from geotech_extract.parameters import CptParameters
from tests.cpt import synthetic
from tests.test_pools import marks_within

STANDARD_COLUMNS = [
    "Depth",
    "qc",
    "fs",
    "u",
    "file_name",
    "sheet_name",
    "explicit_unit_conversions",
    "inferred_unit_conversions",
    "source_note",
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
    """Extract the traces with two workers and read them back by record.

    They are extracted by the pass that also reads the values beside them.
    """
    values = out / "values"
    one_pass.extract_traces_and_values(
        index_path=inputs.index_path,
        source_dir=inputs.source_dir,
        trace_dir=out / "trace",
        failed_dir=out / "failed",
        sheets_path=out / "reports" / "cpt_sheets.csv",
        values_path=values / "cpt_supplemental_values.csv",
        findings_path=values / "supplemental_findings.csv",
        record_values_path=values / "supplemental_values.csv",
        unread_path=values / "supplemental_unread.csv",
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


def test_extract_traces_writes_the_report_of_the_sheets(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    extract(inputs, tmp_path / "out", defaults)

    report = pd.read_csv(
        tmp_path / "out" / "reports" / "cpt_sheets.csv", keep_default_na=False
    )
    assert list(report.columns) == list(record.REPORT_COLUMNS)
    # A row for each sheet of the CPT records, in the order of the records.
    assert report[["nzgd_id", "file_name", "outcome", "qc_unit_stated"]].to_dict(
        "records"
    ) == [
        {
            "nzgd_id": KPA_RECORD,
            "file_name": "CPT_1_Raw01.csv",
            "outcome": "trace",
            "qc_unit_stated": "kpa",
        },
        {
            "nzgd_id": MPA_RECORD,
            "file_name": "CPT_2_Raw01.csv",
            "outcome": "trace",
            "qc_unit_stated": "mpa",
        },
    ]


def test_worker_processes_use_the_parameters_they_are_given(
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
    # not as the number that stood for "no measurement". Nothing else changes:
    # one wild value does not say in which unit a column is.
    assert usual[MPA_RECORD].loc[MPA_SPIKE_ROW, "qc"] == synthetic.SPIKE
    assert pd.isna(changed[MPA_RECORD].loc[MPA_SPIKE_ROW, "qc"])
    pd.testing.assert_frame_equal(
        changed[MPA_RECORD].drop(index=MPA_SPIKE_ROW),
        usual[MPA_RECORD].drop(index=MPA_SPIKE_ROW),
    )
    assert set(usual[MPA_RECORD]["inferred_unit_conversions"]) == {""}
    # A value added to the list is a placeholder as written, whatever unit its
    # column states: the same in a column that states kilopascals.
    assert usual[KPA_RECORD].loc[KPA_SPIKE_ROW, "qc"] == pytest.approx(
        synthetic.SPIKE / 1000
    )
    assert pd.isna(changed[KPA_RECORD].loc[KPA_SPIKE_ROW, "qc"])


def test_a_folder_that_is_not_of_a_record_is_passed_over(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    (inputs.source_dir / "notes").mkdir()
    (inputs.source_dir / "readme.txt").write_text("not a record")

    traces = extract(inputs, tmp_path / "out", defaults)

    assert sorted(traces) == [KPA_RECORD, MPA_RECORD]


def test_the_folders_of_the_cpt_records_are_listed_in_natural_order(
    tmp_path: Path,
) -> None:
    index = tmp_path / "index.csv"
    pd.DataFrame(
        {"nzgd_id": [10, 2, 3, 4], "Type": ["SCP", "SCP", "BH", "SCP"]}
    ).to_csv(index, index=False)
    source = tmp_path / "source"
    source.mkdir()
    for name in ("10", "2", "3"):
        (source / name).mkdir()
    # A file named as a record is not its folder; record 4 has none.
    (source / "4").write_text("x")

    assert run.cpt_record_dirs(index, source) == [source / "2", source / "10"]


def _mark_the_record(record_dir: Path, *, trace_dir: Path, **_: object) -> list:
    """Stand in for the reader of a record: leave a mark where traces go."""
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / f"{record_dir.name}.mark").write_text("")
    return []


def test_a_report_that_cannot_be_opened_stops_the_stage_before_any_record_is_read(
    inputs: Inputs,
    defaults: CptParameters,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace_dir = tmp_path / "out" / "trace"

    @contextlib.contextmanager
    def unopenable(path: Path) -> Generator[None]:
        # As long as a worker would need to read a record, had one begun.
        marks_within(trace_dir, 1.0)
        raise PermissionError(13, "made up: no report here", str(path))
        yield

    monkeypatch.setattr(record, "process_one_record", _mark_the_record)
    monkeypatch.setattr(run, "writing_text", unopenable)

    with pytest.raises(PermissionError, match="made up: no report here"):
        run.extract_traces(
            inputs.index_path,
            inputs.source_dir,
            trace_dir,
            tmp_path / "out" / "failed",
            tmp_path / "out" / "reports" / "cpt_sheets.csv",
            defaults,
            workers=2,
        )

    assert marks_within(trace_dir, 0) == []

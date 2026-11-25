"""Files as source files are written, read from the file to the trace."""

from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import record
from geotech_extract.parameters import cpt_parameters
from tests.cpt import synthetic

PARAMETERS = cpt_parameters(load_defaults()["parameters"])
QC = synthetic.cone_resistances(1.0)


def _only_result(tmp_path: Path, text: str, suffix: str = ".csv") -> record.SheetResult:
    folder = synthetic.write_record(tmp_path / "source", 7, text, suffix)
    (result,) = record.read_record(folder, PARAMETERS)
    return result


def _trace(tmp_path: Path, text: str, suffix: str = ".csv") -> pd.DataFrame:
    result = _only_result(tmp_path, text, suffix)
    assert result.made is not None, result.report["reason"]
    return result.made.data


def _assert_is_the_synthetic_trace(trace: pd.DataFrame) -> None:
    rows = synthetic.trace_rows()
    assert trace["Depth"].tolist() == pytest.approx([row[0] for row in rows])
    assert trace["qc"].tolist() == pytest.approx([row[1] for row in rows])
    assert trace["fs"].tolist() == pytest.approx([row[2] for row in rows])
    assert trace["u"].tolist() == pytest.approx([row[3] for row in rows])


def test_a_text_file_with_only_the_four_columns_of_a_trace(tmp_path: Path) -> None:
    trace = _trace(tmp_path, synthetic.trace_csv("qc (MPa)", QC, time_column=False))

    assert trace["Depth"].tolist() == synthetic.depths()
    assert trace["qc"].tolist() == QC


def test_a_text_file_with_another_table_after_its_trace(tmp_path: Path) -> None:
    # A table of soil layers follows the trace, as some sounding software
    # writes it.
    text = synthetic.trace_csv(
        "qc (MPa)",
        QC,
        footer=(
            "[LAYER DATA],,,,",
            "From,To,Code,Soil,",
            "0.00,0.35,0110,Gravelly sand to sand,",
            "0.35,0.80,0050,Clay,",
        ),
    )

    trace = _trace(tmp_path, text)

    assert trace["Depth"].tolist() == synthetic.depths()
    assert trace["qc"].tolist() == QC


def test_a_text_file_with_a_row_of_units_under_its_names(tmp_path: Path) -> None:
    _assert_is_the_synthetic_trace(
        _trace(tmp_path, synthetic.trace_with_a_row_of_units())
    )


def test_a_sheet_whose_names_carry_their_symbol_after_them(tmp_path: Path) -> None:
    # The `Data` sheet of one contractor's workbooks since 2025 (record 253899).
    header = (
        "Depth (m),Cone resistance qc (MPa),Sleeve friction fs (kPa),"
        "Dynamic pore pressure u2 (kPa),Inclination X (°),Inclination Y (°),"
        "Temperature (°C),Speed (cm/s)"
    )
    lines = [header]
    for depth, qc, fs, u, _ in synthetic.trace_rows():
        lines.append(f"{depth},{qc},{fs * 1000:.1f},{u * 1000:.1f},0.24,0.9,12.59,2.0")

    _assert_is_the_synthetic_trace(_trace(tmp_path, "\n".join(lines)))


@pytest.mark.parametrize(("scale", "unit"), [(100, "cm"), (1000, "mm")])
def test_depths_in_another_unit_are_known_by_their_step(
    tmp_path: Path, scale: int, unit: str
) -> None:
    # Centimetres and millimetres, with nothing in the header to say so.
    text = synthetic.trace_csv(
        "qc (MPa)",
        QC,
        depth_header="Depth",
        depth_values=[round(scale * depth, 1) for depth in synthetic.depths()],
    )

    result = _only_result(tmp_path, text)

    assert result.made is not None
    assert result.made.data["Depth"].tolist() == pytest.approx(synthetic.depths())
    assert result.made.judged == f"Depth was converted from {unit} to m"


def test_rows_deepest_first_keep_their_unit_and_are_put_in_order(
    tmp_path: Path,
) -> None:
    text = synthetic.trace_csv("qc (MPa)", QC, depth_values=synthetic.depths()[::-1])

    result = _only_result(tmp_path, text)

    assert result.made is not None
    assert result.made.data["Depth"].tolist() == synthetic.depths()
    assert result.made.data["qc"].tolist() == QC[::-1]
    assert result.made.judged == ""


def test_depths_divided_by_100_on_the_word_of_their_header_are_put_back(
    tmp_path: Path,
) -> None:
    # The header says centimetres; the depths are in metres.
    text = synthetic.trace_csv("qc (MPa)", QC, depth_header="Depth (cm)")

    trace = _trace(tmp_path, text)

    assert trace["Depth"].tolist() == pytest.approx(synthetic.depths())


@pytest.mark.parametrize(("delimiter", "decimal"), [(",", "."), (";", ",")])
def test_a_logger_file_whose_depth_counts_centimetres(
    tmp_path: Path, delimiter: str, decimal: str
) -> None:
    # One make of logger: a preamble of settings that hold the names of the
    # columns ("Z. Qc:"), a depth that counts centimetres, no units; with
    # decimal points between commas, or decimal commas between semicolons.
    text = synthetic.counter_logger_file(delimiter, decimal)

    result = _only_result(tmp_path, text)

    assert result.made is not None, result.report["reason"]
    rows = synthetic.trace_rows()
    assert result.made.data["Depth"].tolist() == pytest.approx(
        [0.01 * count for count in range(1, len(rows) + 1)]
    )
    assert result.made.data["qc"].tolist() == pytest.approx([row[1] for row in rows])
    assert result.made.data["fs"].tolist() == pytest.approx([row[2] for row in rows])
    assert result.made.data["u"].tolist() == pytest.approx([row[3] for row in rows])
    assert result.made.judged.startswith("Depth was converted from cm to m")


@pytest.mark.parametrize(
    "names",
    [
        "Depth,Depth (m),Qc,Fs,U2,Rf,Temp,Tilt,Dist,Speed,Qt,U2-U0,Time",
        (
            "Depth (cm),Depth (m),Qc (Mpa),Fs (kPa),U2 (kPa),Rf,Temp (Deg C),"
            "Tilt (degrees),Dist,Speed (cm/s),Qt,U2-U0,Time (s)"
        ),
    ],
)
def test_a_logger_file_with_its_depth_as_a_count_and_in_metres(
    tmp_path: Path, names: str
) -> None:
    # The same make of logger since 2024 (records 235095 and 230556): the count
    # of centimetres, then the depth in metres, both named as a depth. The
    # depth beside the readings is the one in metres.
    rows = synthetic.trace_rows()
    lines = ["Location:,", "Probe Code:,Mks868", names]
    for count, (depth, qc, fs, u, time) in enumerate(rows, start=1):
        lines.append(
            f"{count},{depth},{qc},{fs * 1000:.1f},{u * 1000:.1f},0.5,25.3,1.8,0.01,"
            f"1.7,{qc},{u * 1000 - 1:.1f},{time}"
        )

    result = _only_result(tmp_path, "\n".join(lines))

    assert result.made is not None, result.report["reason"]
    _assert_is_the_synthetic_trace(result.made.data)
    assert result.report["depth_header"] == "Depth (m)"


def test_a_depth_that_is_the_same_on_every_row_gives_no_trace(tmp_path: Path) -> None:
    # The file's only "Depth" is zero on every row: nothing to place the
    # readings by.
    lines = []
    for line in synthetic.counter_logger_file().splitlines():
        count, _, rest = line.partition(",")
        lines.append(f"0,{rest}" if count.isdigit() else line)

    result = _only_result(tmp_path, "\n".join(lines) + "\n")

    assert result.made is None
    assert result.report["reason"] == "the depths do not change from row to row"


def test_a_comma_between_numbers_of_a_comma_separated_file_is_not_a_decimal_comma(
    tmp_path: Path,
) -> None:
    text = synthetic.trace_csv("qc (MPa)", QC, preamble=["Job;1,5;north"])

    assert _trace(tmp_path, text)["Depth"].tolist() == synthetic.depths()


@pytest.mark.parametrize("unnamed_first_column", [None, "row number", "time"])
def test_a_right_aligned_text_file_has_each_value_under_its_own_name(
    tmp_path: Path, unnamed_first_column: str | None
) -> None:
    text = synthetic.right_aligned_trace(unnamed_first_column)

    trace = _trace(tmp_path, text, ".txt")

    assert trace["Depth"].tolist() == synthetic.depths()
    assert trace["qc"].tolist() == QC
    assert trace["fs"].tolist() == [row[2] for row in synthetic.trace_rows()]
    assert trace["u"].tolist() == [row[3] for row in synthetic.trace_rows()]

"""Mining every borehole record of an index."""

import dataclasses
import os
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from geotech_extract.borehole import ags_miner, miner, results, run
from geotech_extract.parameters import BoreholeParameters
from tests.borehole import synthetic

AGS_BOREHOLE = 7
OTHER_TYPE = 8
PDF_BOREHOLE = 9
NO_FILES = 10


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Build an index and the files of its records."""
    synthetic.write_index(
        tmp_path / "index.csv",
        [
            {
                "nzgd_id": AGS_BOREHOLE,
                "TypeDisplay": "Rotary Cored borehole",
                "InvestigationId": "Site A [BH01]",
            },
            {
                "nzgd_id": OTHER_TYPE,
                "TypeDisplay": "Another type of record",
                "InvestigationId": "Site B [BH02]",
            },
            {
                "nzgd_id": PDF_BOREHOLE,
                "TypeDisplay": "Wash boring",
                "InvestigationId": "Site C",
            },
            {
                "nzgd_id": NO_FILES,
                "TypeDisplay": "Sonic core drilling",
                "InvestigationId": "Site D",
            },
        ],
    )
    source = tmp_path / "source"
    synthetic.write_two_borehole_ags(source / str(AGS_BOREHOLE) / "Borehole_7.ags")
    (source / str(AGS_BOREHOLE) / "notes.txt").write_text("not a borehole log")
    synthetic.write_two_borehole_ags(source / str(OTHER_TYPE) / "Borehole_8.ags")
    synthetic.write_pdf_log(source / str(OTHER_TYPE) / "log_8.pdf")
    synthetic.write_pdf_log(source / str(PDF_BOREHOLE) / "log_9.PDF")
    return tmp_path


def _mine(
    workspace: Path, parameters: BoreholeParameters, **workers: int | None
) -> None:
    run.mine_boreholes(
        record_index=workspace / "index.csv",
        source_dir=workspace / "source",
        results_dir=workspace / "spt" / "records",
        ags_log=workspace / "spt" / "ags_log.csv",
        warnings_dir=workspace / "spt" / "ags_warnings",
        groundwater=workspace / "spt" / "ags_groundwater_readings.csv",
        increments=workspace / "spt" / "ags_spt_increments.csv",
        pdf_pages=workspace / "spt" / "pdf_pages.csv",
        parameters=parameters,
        **workers,
    )


@pytest.mark.parametrize(
    ("given", "ags", "pdf"),
    [({"workers": 3}, 3, 3), ({}, None, os.cpu_count())],
    ids=["three", "not given"],
)
def test_both_miners_use_the_number_of_workers_given(
    workspace: Path,
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
    given: dict[str, int],
    ags: int | None,
    pdf: int | None,
) -> None:
    # Not given, each miner keeps its own: the pool's default for the AGS
    # files, one worker for each processor for the PDF files.
    taken: dict[str, int | None] = {}

    def recorded(kind: str, real: Any) -> Any:
        def imap(
            function: Any, items: Any, *, processes: Any = None, **rest: Any
        ) -> Any:
            taken[kind] = processes
            return real(function, items, processes=processes, **rest)

        return imap

    monkeypatch.setattr(
        ags_miner, "imap_with_progress", recorded("ags", ags_miner.imap_with_progress)
    )
    monkeypatch.setattr(
        miner, "imap_with_progress", recorded("pdf", miner.imap_with_progress)
    )

    _mine(workspace, default_parameters, **given)

    assert taken == {"ags": ags, "pdf": pdf}
    assert synthetic.spt_reports(workspace / "spt" / "records", "PDF")


def test_the_borehole_records_of_the_index_are_mined(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    _mine(workspace, default_parameters)

    records = workspace / "spt" / "records"
    assert synthetic.spt_reports(records, "AGS") == [
        (AGS_BOREHOLE, 72.0, 2.5, 100.0, 125.0, "Borehole_7.ags")
    ]
    assert synthetic.spt_tests(records, "AGS") == [
        (AGS_BOREHOLE, 1.5, 12, 12, "2,3/3,3,3,3"),
        (AGS_BOREHOLE, 3.0, 25, 25, "4,5/6,6,6,7"),
    ]
    assert synthetic.spt_reports(records, "PDF") == [
        (PDF_BOREHOLE, 72.0, None, None, None, "log_9.PDF")
    ]
    assert synthetic.spt_tests(records, "PDF") == [
        (PDF_BOREHOLE, 1.0, 12, None, None),
        (PDF_BOREHOLE, 2.0, 25, None, None),
    ]

    log = pd.read_csv(workspace / "spt" / "ags_log.csv")
    assert list(log["nzgd_id"]) == [AGS_BOREHOLE]
    assert list(log["matched_LOCA_ID"]) == ["BH01"]
    status = pd.read_csv(
        workspace / "spt" / "ags_warnings" / "all_spt_ags_extraction_status.csv"
    )
    assert list(status["nzgd_id"]) == [AGS_BOREHOLE]
    readings = pd.read_csv(workspace / "spt" / "ags_groundwater_readings.csv")
    assert list(readings["nzgd_id"]) == [AGS_BOREHOLE, AGS_BOREHOLE]
    assert list(readings["adopted"]) == [True, False]


def test_the_record_types_mined_are_the_ones_given(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    parameters = dataclasses.replace(
        default_parameters, record_types=("Another type of record",)
    )

    _mine(workspace, parameters)

    assert synthetic.spt_reports(workspace / "spt" / "records", "AGS") == [
        (OTHER_TYPE, 68.0, 3.5, 150.0, 175.0, "Borehole_8.ags")
    ]
    assert synthetic.spt_reports(workspace / "spt" / "records", "PDF") == [
        (OTHER_TYPE, 72.0, None, None, None, "log_8.pdf")
    ]


def _mined_ags_files(workspace: Path) -> list[tuple[int, str]]:
    return [
        (result.record, result.source_file)
        for result in results.read(workspace / "spt" / "records", "AGS")
    ]


def test_a_stray_copy_of_another_records_file_is_not_mined(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    folder = workspace / "source" / str(AGS_BOREHOLE)
    (folder / "Borehole_7.ags").rename(folder / "Borehole_7_AGS01.ags")
    # The file of record 77, and a file of another record with other content.
    synthetic.write_water_ags(folder / "Borehole_77_AGS01.ags")
    synthetic.write_water_ags(folder / "Borehole_1_AGS01.ags")

    # The files left out are counted, so that they are not left out unseen.
    # A file's name can hold a person's name, and the warning goes to the
    # screen and the log: it names none.
    with pytest.warns(UserWarning, match="not mined") as caught:
        _mine(workspace, default_parameters)

    left_out = [
        str(warning.message)
        for warning in caught
        if "not mined" in str(warning.message)
    ]
    assert left_out == [
        (
            f"record {AGS_BOREHOLE}: AGS files of the record that are not mined, "
            "since a record is mined from one alone: 2; the extraction status, "
            "all_spt_ags_extraction_status.csv, names the one that is"
        )
    ]

    assert _mined_ags_files(workspace) == [(AGS_BOREHOLE, "Borehole_7_AGS01.ags")]
    log = pd.read_csv(workspace / "spt" / "ags_log.csv")
    assert list(log["AGS_file_name"]) == ["Borehole_7_AGS01.ags"]
    # The record's own file gives 2.50 m of water; the strays would give 4.10 m.
    assert [
        result.measured_gwl_m
        for result in results.read(workspace / "spt" / "records", "AGS")
    ] == [2.5]


def test_of_two_files_named_for_a_record_the_plainer_name_is_mined(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    folder = workspace / "source" / str(AGS_BOREHOLE)
    (folder / "Borehole_7.ags").rename(folder / "Borehole_7_AGS01.ags")
    synthetic.write_water_ags(folder / "Borehole_7_AGS01 (1).ags")

    _mine(workspace, default_parameters)

    assert _mined_ags_files(workspace) == [(AGS_BOREHOLE, "Borehole_7_AGS01.ags")]


def test_a_record_whose_only_file_is_named_for_nothing_is_still_mined(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    folder = workspace / "source" / str(AGS_BOREHOLE)
    (folder / "Borehole_7.ags").rename(folder / "site investigation.AGS")

    _mine(workspace, default_parameters)

    assert _mined_ags_files(workspace) == [(AGS_BOREHOLE, "site investigation.AGS")]


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (
            ["Borehole_192165_AGS01.ags", "Borehole_192161_AGS01.ags"],
            "Borehole_192161_AGS01.ags",
        ),
        (["b.ags", "a.ags"], "a.ags"),
        # The ID inside a longer number is another record's ID.
        (
            ["Borehole_1921610_AGS01.ags", "Borehole_192161_AGS02.ags"],
            "Borehole_192161_AGS02.ags",
        ),
        (["Borehole_1921610_AGS01.ags", "x.ags"], "x.ags"),
        (["notes.txt", "log.pdf"], None),
    ],
)
def test_the_ags_file_of_a_record_is_its_own_or_the_first(
    tmp_path: Path, names: list[str], expected: str | None
) -> None:
    for name in names:
        (tmp_path / name).write_text("")

    chosen = run.ags_file_to_mine(192161, tmp_path)

    assert (chosen.name if chosen else None) == expected


def test_every_pdf_file_of_a_record_is_mined_whatever_its_name(
    tmp_path: Path,
) -> None:
    # NZGD names some files of a record in the form the old site gave them
    # and others as they were uploaded: the form of a name tells nothing.
    folder = tmp_path / "7"
    folder.mkdir()
    names = (
        "Borehole_7_Raw01.pdf",
        "Borehole_7_REP02.PDF",
        "RC_7_1890.pdf",
        "BH01.pdf",
        "Borehole_77_Raw01.pdf",
        "Borehole_7_AGS01.ags",
        "notes.txt",
    )
    for name in names:
        (folder / name).write_bytes(b"")

    files = run.pdf_files_to_mine(folder)

    assert [path.name for path in files] == [
        "BH01.pdf",
        "Borehole_77_Raw01.pdf",
        "Borehole_7_REP02.PDF",
        "Borehole_7_Raw01.pdf",
        "RC_7_1890.pdf",
    ]


def test_a_record_without_a_folder_has_no_pdf_file_to_mine(tmp_path: Path) -> None:
    assert run.pdf_files_to_mine(tmp_path / "8") == []


def test_a_log_in_two_files_named_in_two_forms_is_read_whole(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    # The first part of the log under the old site's form of name, the
    # second under the name it was uploaded with.
    folder = workspace / "source" / str(PDF_BOREHOLE)
    (folder / "log_9.PDF").rename(folder / "Borehole_9_Raw01.pdf")
    synthetic.write_pdf_log(folder / "RC_9_296743.pdf", only=synthetic.PDF_DEEPER_PAGE)

    _mine(workspace, default_parameters)

    records = workspace / "spt" / "records"
    assert [row[1:3] for row in synthetic.spt_tests(records, "PDF")] == [
        (1.0, 12),
        (2.0, 25),
        (8.0, 31),
        (9.0, 33),
    ]
    assert [row[-1] for row in synthetic.spt_reports(records, "PDF")] == [
        "Borehole_9_Raw01.pdf; RC_9_296743.pdf"
    ]


def test_a_log_held_under_two_names_gives_its_readings_once(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    # `log_9.PDF` is in the folder already; a fuller version of the same log
    # stands beside it under the old site's form of name.
    synthetic.write_pdf_log(
        workspace / "source" / str(PDF_BOREHOLE) / "Borehole_9_Rep01.pdf",
        synthetic.PDF_THIRD_READING,
    )

    _mine(workspace, default_parameters)

    records = workspace / "spt" / "records"
    assert [row[-1] for row in synthetic.spt_reports(records, "PDF")] == [
        "Borehole_9_Rep01.pdf"
    ]
    assert [row[1:3] for row in synthetic.spt_tests(records, "PDF")] == [
        (1.0, 12),
        (2.0, 25),
        (3.0, 30),
    ]


def _name_the_pdf_borehole(workspace: Path, name: str) -> None:
    index = pd.read_csv(workspace / "index.csv")
    index.loc[index["nzgd_id"] == PDF_BOREHOLE, "InvestigationId"] = name
    index.to_csv(workspace / "index.csv", index=False)


def _replace_the_log_by_a_site_report(workspace: Path) -> None:
    # The record's own file cannot be read; beside it, a report on the whole
    # site holds the logs of two boreholes, BH1 and BH2, one page each.
    folder = workspace / "source" / str(PDF_BOREHOLE)
    (folder / "log_9.PDF").rename(folder / "Borehole_9_Rep01.pdf")
    (folder / "Borehole_9_Rep01.pdf").write_bytes(b"%PDF-1.4 not a document")
    synthetic.write_pdf_log(
        folder / "site report.pdf",
        synthetic.PDF_BOREHOLE_NAME,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
        more_pages=[synthetic.PDF_OTHER_BOREHOLE_PAGE],
    )


def test_a_site_report_whose_logs_are_of_other_boreholes_gives_a_record_no_log(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    _name_the_pdf_borehole(workspace, "BH3")
    _replace_the_log_by_a_site_report(workspace)

    _mine(workspace, default_parameters)

    records = workspace / "spt" / "records"
    assert synthetic.spt_reports(records, "PDF") == []
    pages = pd.read_csv(workspace / "spt" / "pdf_pages.csv")
    site_report = pages[pages["file"] == "site report.pdf"]
    # The site report is mined: the reader, not the name, keeps its logs out.
    assert len(site_report) > 0
    assert not site_report["taken"].any()
    assert site_report["note"].str.contains("none is taken").all()


def test_a_site_report_gives_a_record_the_log_that_names_its_borehole(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    _name_the_pdf_borehole(workspace, "BH2")
    _replace_the_log_by_a_site_report(workspace)

    _mine(workspace, default_parameters)

    records = workspace / "spt" / "records"
    assert [row[-1] for row in synthetic.spt_reports(records, "PDF")] == [
        "site report.pdf"
    ]
    assert [row[1:3] for row in synthetic.spt_tests(records, "PDF")] == [
        (1.0, 40),
        (2.0, 41),
        (3.0, 42),
    ]


def test_the_final_depth_in_the_index_bounds_the_parts_of_a_pdf_log(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    index = pd.read_csv(workspace / "index.csv")
    index["FinalDepth"] = [20.0, 20.0, 3.5, 20.0]
    index.to_csv(workspace / "index.csv", index=False)
    folder = workspace / "source" / str(PDF_BOREHOLE)
    (folder / "log_9.PDF").rename(folder / "Borehole_9_Rep01.pdf")
    synthetic.write_pdf_log(
        folder / "Borehole_9_Rep02.pdf", only=synthetic.PDF_DEEPER_PAGE
    )

    _mine(workspace, default_parameters)

    records = workspace / "spt" / "records"
    assert [row[1:3] for row in synthetic.spt_tests(records, "PDF")] == [
        (1.0, 12),
        (2.0, 25),
    ]


def test_a_run_reports_the_spts_it_read_from_their_increments(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    synthetic.write_increments_ags(
        workspace / "source" / str(AGS_BOREHOLE) / "Borehole_7.ags"
    )

    _mine(workspace, default_parameters)

    report = pd.read_csv(workspace / "spt" / "ags_spt_increments.csv")
    assert report["nzgd_id"].tolist() == [AGS_BOREHOLE] * 3
    assert report["depth_m"].tolist() == [1.5, 3.0, 4.5]


def test_mining_writes_a_result_for_each_report(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    _mine(workspace, default_parameters)

    folder = workspace / "spt" / "records"
    from_ags = list(results.read(folder, "AGS"))
    from_pdf = list(results.read(folder, "PDF"))
    assert [result.record for result in from_ags] == [AGS_BOREHOLE]
    assert [result.record for result in from_pdf] == [PDF_BOREHOLE]
    assert from_ags[0].source_file == "Borehole_7.ags"
    assert from_pdf[0].source_file == "log_9.PDF"
    # A result holds the totals of its tests as text, as the miner does.
    assert from_ags[0].tests[["depth_m", "main"]].values.tolist() == [
        [1.5, "12"],
        [3.0, "25"],
    ]
    assert from_pdf[0].tests[["depth_m", "main"]].values.tolist() == [
        [1.0, "12"],
        [2.0, "25"],
    ]


def test_a_borehole_run_writes_no_database(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    """The result files and the reports are all that the stage writes."""
    _mine(workspace, default_parameters)

    written = sorted(
        str(path.relative_to(workspace / "spt"))
        for path in (workspace / "spt").rglob("*")
        if path.is_file()
    )
    assert written == [
        "ags_groundwater_readings.csv",
        "ags_log.csv",
        "ags_spt_increments.csv",
        "ags_warnings/all_spt_ags_extraction_status.csv",
        "pdf_pages.csv",
        f"records/ags/{AGS_BOREHOLE}.json",
        f"records/pdf/{PDF_BOREHOLE}.json",
    ]
    # Nor beside the folder of the stage, nor among the source files.
    assert sorted(path.name for path in workspace.iterdir()) == [
        "index.csv",
        "source",
        "spt",
    ]
    assert not list(workspace.rglob("*.db"))

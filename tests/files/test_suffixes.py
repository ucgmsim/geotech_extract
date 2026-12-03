"""The ends of the names of the source files the stages read."""

from geotech_extract.cpt import grids
from geotech_extract.files import sheets, suffixes


def test_the_suffixes_are_those_the_stages_read() -> None:
    assert suffixes.WORKBOOK == frozenset({".xls", ".xlsx", ".xlsm"})
    assert suffixes.TEXT == frozenset({".csv", ".txt"})
    assert suffixes.AGS == ".ags"
    assert suffixes.PDF == ".pdf"


def test_the_cpt_stage_reads_its_loggers_files_too() -> None:
    assert sheets.SUFFIXES == frozenset({".xls", ".xlsx", ".xlsm", ".csv", ".txt"})
    assert grids.SHEET_SUFFIXES == sheets.SUFFIXES | {".cpt"}

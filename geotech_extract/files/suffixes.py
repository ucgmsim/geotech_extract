"""The ends of the names of the source files the stages read, in small letters.

Each stage of ``gex extract`` compares the end of a file's name, made small,
with these to choose the files it reads; ``sheets.SUFFIXES`` joins the
workbooks and the text files. The CPT stage also reads ``.cpt`` files
(``grids.SHEET_SUFFIXES``). A new kind of file starts here: see
docs/changing-the-code.md, section 6. ``tests/files/test_suffixes.py`` pins
the sets.
"""

WORKBOOK = frozenset({".xls", ".xlsx", ".xlsm"})
"""A workbook, or delimited text saved with the extension of one."""

TEXT = frozenset({".csv", ".txt"})
"""Delimited text."""

AGS = ".ags"
"""An AGS file."""

PDF = ".pdf"
"""A PDF file."""

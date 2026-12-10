"""Read the files that more than one stage reads, and that no stage owns.

Also write the result files that hold the rows of many records
(:mod:`geotech_extract.files.tables`).

Start at ``sheets.read_grids`` for a workbook or a text file, and at
``ags_parser.load_ags_tables`` for an AGS file (``ags.py`` gives the rows of
its groups). ``records.py`` reads the record index, and ``suffixes.py`` lists
the ends of the names of the source files that the stages read.
"""

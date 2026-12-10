"""Make the record index: the place names and model values of each record.

``gex index`` runs it. Start at ``record_index.build_record_index``: it
reads the catalog (``build.py``), names the place of each record from the
boundary files (``location.py``), and samples the model rasters
(``rasters.py``). Every input is a file on disk: nothing here asks NZGD.
"""

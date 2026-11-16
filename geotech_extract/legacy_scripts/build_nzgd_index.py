"""Rebuild nzgd_index.csv.gz from the current API investigation catalog.

The code is in ``geotech_extract.context.record_index``.
"""

import sys

from geotech_extract.context.record_index import main

if __name__ == "__main__":
    sys.exit(main())

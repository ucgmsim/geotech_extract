"""CLI entry point for cross-record CPT/SPT deduplication.

The code is in ``geotech_extract.dedup.run``.
"""

from geotech_extract.dedup.run import _script_version, app

__all__ = ["_script_version", "app"]

if __name__ == "__main__":
    app()

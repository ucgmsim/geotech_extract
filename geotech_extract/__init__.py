"""Tools for extracting and curating geotechnical investigation data.

The command ``gex`` (``cli.py``) runs each step through ``pipeline.py``;
each stage has a folder of its own, and the sync of NZGD is in ``sync/``.
Start at docs/README.md, the map of the guides.
"""

from importlib.metadata import version

__version__ = version("geotech-extract")

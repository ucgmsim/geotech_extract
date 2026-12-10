"""Run ``gex`` as ``python -m geotech_extract``, where the command ``gex`` is not found.

``python -m geotech_extract index my-workspace`` does what
``gex index my-workspace`` does.
"""

from geotech_extract.cli import run

run()

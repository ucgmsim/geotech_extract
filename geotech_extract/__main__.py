"""Run ``gex`` as ``python -m geotech_extract``, where the command ``gex`` is not found.

``python -m geotech_extract index my-workspace`` does what
``gex index my-workspace`` does. Importing this module runs nothing.
"""

from geotech_extract.cli import run

# python -m geotech_extract runs this file as __main__; an import does not.
if __name__ == "__main__":
    run()

"""Name a settings file before the database code is imported.

The code that creates and loads the database still takes its ID maps from
`geotech_extract.constants`, which reads the file named by
GEX_LEGACY_SETTINGS when it is first imported. Importing the lifted tests'
conftest sets that variable; these tests pass every path explicitly and use
none of that file's values.
"""

import tests.legacy.conftest  # noqa: F401

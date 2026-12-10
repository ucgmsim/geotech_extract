"""Sync folders in chosen states, made by real runs of ``gex sync run`` on the made-up site.

The tests of ``gex sync status`` (``tests/sync/test_status.py``) read a sync
folder in each state a person may find one in. This module makes those
folders. Each is made by real calls of ``sync.run.run``, the function behind
``gex sync run``, given the made-up API and file store of ``tests/sync/``
(``fake_api.py``, ``fake_blobs.py``) as its transport and a made-up clock:
no request leaves the machine, and the key is the made-up one.

The made-up NZGD has seven records (:data:`RECORDS_BEFORE`): four of type
SCP with seven files, two of RC and one of DMT. A day later it has
:data:`RECORDS_NOW`: one file of record 1 changed, and a new SCP record.
:func:`build` makes ``<folder>/workspace`` and ``<folder>/data`` and runs
the sync into one of :data:`STATES`; :func:`go_on` gives the next
``gex sync run``, on the site as it is now. The workspace's ``config.toml``
names the data folder by a relative path, so a copy of ``<folder>`` is a
sync of its own.

With ``practice=True``, :func:`build` first marks the data folder as a
practice one (:func:`mark_as_practice`): ``gex sync run`` and ``gex sync
verify`` then never read the key for it. The practice command of the
guides, ``python -m tests.sync.practice``, makes its folders so.
"""

import os
import unittest.mock
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from urllib.parse import urlsplit

from geotech_extract.config import RunConfig, load_config
from geotech_extract.sync import apply_run, common
from geotech_extract.sync import run as sync_run
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import made_private
from geotech_extract.sync.transport import Response, Transport
from geotech_extract.workspace import Workspace
from tests.sync.fake_api import KEY, FakeNzgd, FakeTime, file_entry, file_id, record
from tests.sync.fake_blobs import HOST, FakeBlobs, FakeSite

TYPES = ("DMT", "RC", "SCP")
"""The types of record the sync keeps, as a person means them."""
MISTYPED = ("DMT", "RC", "SPC")
"""The same, with a typo: ``SPC`` for ``SCP``, NZGD's type of CPT records."""
STATES = ("done", "stopped-at-plan", "interrupted-in-fetch", "interrupted-in-apply")
"""The states :func:`build` makes:

- ``done``: one run, ended as done.
- ``stopped-at-plan``: a run done, then, a day later, a run under
  :data:`MISTYPED` that stops at its plan, which trips two safeguards.
- ``interrupted-in-fetch``: a run done, then a run interrupted (Ctrl-C) at
  the first file it fetches.
- ``interrupted-in-apply``: a run done, then a run interrupted as its apply
  begins.
"""

RECORDS_BEFORE = (
    (1, "SCP", ((11, "CPT 1.pdf"), (12, "CPT 1.xls"))),
    (2, "SCP", ((21, "CPT 2.pdf"), (22, "CPT 2.txt"))),
    (3, "SCP", ((31, "CPT 3.pdf"),)),
    (4, "SCP", ((41, "CPT 4.pdf"), (42, "CPT 4.xls"))),
    (5, "RC", ((51, "Borehole 5.pdf"),)),
    (6, "RC", ((61, "Borehole 6.pdf"),)),
    (7, "DMT", ((71, "Dilatometer 7.xls"),)),
)
"""The made-up NZGD of the first run: each record's id, type, and files (a
number that makes the file's id and its bytes, and a name)."""
RECORDS_NOW = (*RECORDS_BEFORE, (8, "SCP", ((81, "CPT 8.pdf"),)))
"""The made-up NZGD a day later: one new SCP record; and :data:`CHANGED_NOW`."""
CHANGED_NOW = 11
"""The number of the file of :data:`RECORDS_NOW` that NZGD changed since
:data:`RECORDS_BEFORE` (its time, its size and its bytes)."""

PRACTICE_TEXT = (
    "This data folder was made by python -m tests.sync.practice. Its files are"
    " made up. gex sync never reads the API key for it.\n"
)
"""What the marker of a practice data folder holds (``common.PRACTICE_MARKER``)."""

DAY = 24 * 3600.0
"""A day, in seconds."""
_CHANGED_ON = "2026-06-01T00:00:00.0"
"""The ``LastModifiedOn`` of the changed file, later than ``file_entry``'s."""


def make_workspace(folder: Path, types: Sequence[str]) -> tuple[Workspace, RunConfig]:
    """Make ``<folder>/workspace``, whose config.toml names ``<folder>/data``.

    The configuration is written again if it is there, so that a test can
    change the types.
    """
    workspace = Workspace(folder / "workspace")
    workspace.create()
    (folder / "data").mkdir(exist_ok=True)
    named = ", ".join(f'"{each}"' for each in types)
    workspace.config_path.write_text(
        f'[source]\nname = "nzgd"\nroot = "../data"\ntypes = [{named}]\n',
        encoding="utf-8",
    )
    return workspace, load_config(workspace.config_path)


def mark_as_practice(folder: Path) -> Path:
    """Mark the data folder of ``<folder>`` as a practice one, and give its marker.

    The marker, ``<folder>/data/nzgd/practice-folder.txt``, holds
    :data:`PRACTICE_TEXT`. The data folder is made if it is not there.
    """
    data = folder / "data" / common.SOURCE
    data.mkdir(parents=True, exist_ok=True)
    marker = data / common.PRACTICE_MARKER
    marker.write_text(PRACTICE_TEXT, encoding="utf-8")
    return marker


def _content(number: int, *, changed: bool = False) -> bytes:
    """Made-up bytes of a file, told apart by its number."""
    line = f"made-up file {number}{', changed' if changed else ''}\n"
    return line.encode() * 100


def _site(
    time: FakeTime,
    records: Sequence[tuple[int, str, tuple[tuple[int, str], ...]]],
    changed: int | None,
) -> FakeSite:
    """The made-up API and file store, serving these records and their files."""
    blobs = FakeBlobs(time)
    rows = []
    for record_id, record_type, files in records:
        entries = []
        for number, name in files:
            data = _content(number, changed=number == changed)
            entry = file_entry(file_id(number), name, FileSize=len(data))
            if number == changed:
                entry["LastModifiedOn"] = _CHANGED_ON
            entries.append(entry)
            blobs.put(record_id, file_id(number), data)
        rows.append(record(record_id, record_type, files=entries))
    return FakeSite(FakeNzgd(rows, blobs=blobs), blobs)


def before_site(time: FakeTime) -> FakeSite:
    """The made-up NZGD of :data:`RECORDS_BEFORE`, on a made-up clock."""
    return _site(time, RECORDS_BEFORE, None)


def now_site(time: FakeTime) -> FakeSite:
    """The made-up NZGD of :data:`RECORDS_NOW`, on a made-up clock."""
    return _site(time, RECORDS_NOW, CHANGED_NOW)


def run_once(
    workspace: Workspace,
    config: RunConfig,
    transport: Transport,
    time: FakeTime,
    *,
    plan_only: bool = False,
    allow_large_plan: bool = False,
    abandon: bool = False,
) -> None:
    """Give one ``gex sync run`` on a made-up site, its made-up key set for it.

    ``NZGD_API_KEY`` holds the made-up key for the call; what it held before
    (or that it was not set) is put back after, however the call ends. As
    the command does, the call makes what it makes private to its user
    (``made_private``). Whatever stops the run goes on to the caller.
    """
    before = os.environ.get(common.KEY_VARIABLE)
    os.environ[common.KEY_VARIABLE] = KEY
    try:
        with made_private():
            sync_run.run(
                workspace,
                config,
                plan_only=plan_only,
                allow_large_plan=allow_large_plan,
                abandon=abandon,
                transport=transport,
                clock=time.clock,
                sleep=time.sleep,
            )
    finally:
        if before is None:
            del os.environ[common.KEY_VARIABLE]
        else:
            os.environ[common.KEY_VARIABLE] = before


class _InterruptedAtTheFirstFile:
    """A site that raises ``KeyboardInterrupt`` at the first file asked for (a GET
    to the file store), as Ctrl-C would; every other request goes to the site."""

    def __init__(self, inner: Transport) -> None:
        self.inner = inner
        self.fired = False

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        if method == "GET" and urlsplit(url).netloc == HOST and not self.fired:
            self.fired = True
            raise KeyboardInterrupt("made up: interrupted at the first file fetched")
        return self.inner.open(method, url, headers, timeout)


def build(
    folder: Path, state: str, *, now: float, practice: bool = False
) -> tuple[Workspace, RunConfig]:
    """Make a sync folder in a state of :data:`STATES`, by real runs.

    The last run of the state begins at ``now``; the run done before it, a
    day earlier. With ``practice``, the data folder is marked as a practice
    one (:func:`mark_as_practice`) before the first run. Returns the
    workspace and its configuration, as its config.toml now says
    (:data:`MISTYPED` for ``stopped-at-plan``, :data:`TYPES` for the
    others).
    """
    if state not in STATES:
        raise ValueError(f"no such state: {state!r}; the states are {STATES}")
    workspace, config = make_workspace(folder, TYPES)
    if practice:
        mark_as_practice(folder)
    first = now if state == "done" else now - DAY
    time = FakeTime(first)
    run_once(workspace, config, before_site(time), time)
    if state == "done":
        return workspace, config
    time = FakeTime(now)
    if state == "stopped-at-plan":
        workspace, config = make_workspace(folder, MISTYPED)
        try:
            run_once(workspace, config, now_site(time), time)
        except SyncStop as stop:
            if "stops at its plan" not in str(stop):
                raise
        else:
            raise AssertionError("the run under the typo did not stop at its plan")
    elif state == "interrupted-in-fetch":
        site = _InterruptedAtTheFirstFile(now_site(time))
        try:
            run_once(workspace, config, site, time)
        except KeyboardInterrupt:
            if not site.fired:
                raise
        if not site.fired:
            raise AssertionError("the run fetched no file to be interrupted at")
    else:
        interrupted = KeyboardInterrupt("made up: interrupted as the apply began")
        with unittest.mock.patch.object(
            apply_run, "apply_run", side_effect=interrupted
        ) as patched:
            try:
                run_once(workspace, config, now_site(time), time)
            except KeyboardInterrupt:
                if not patched.called:
                    raise
            if not patched.called:
                raise AssertionError("the run did not reach its apply")
    return workspace, config


def go_on(
    workspace: Workspace,
    config: RunConfig,
    *,
    now: float,
    plan_only: bool = False,
    allow_large_plan: bool = False,
) -> None:
    """Give the next ``gex sync run`` at ``now``, on the site as it is now
    (:data:`RECORDS_NOW`). Whatever stops it goes on to the caller."""
    time = FakeTime(now)
    run_once(
        workspace,
        config,
        now_site(time),
        time,
        plan_only=plan_only,
        allow_large_plan=allow_large_plan,
    )

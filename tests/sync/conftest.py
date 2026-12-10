"""What every test of the sync has."""

from collections.abc import Callable

import pytest

from geotech_extract.sync import common, report
from geotech_extract.sync.model import Run
from geotech_extract.sync.store import Store


@pytest.fixture(autouse=True)
def _no_stop_holds_what_a_recipe_searches_a_report_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Look at the words of every stop that a test of the sync records.

    A stop's words stand in the head of its report. Section 1, step 3 of
    docs/tasks/recover-a-stopped-sync.md has a person search that head for
    ``ended as done`` and the rest (``report.SEARCHED``): a stop that held
    one would be found as a run with nothing to recover. The test of
    ``test_report.py`` reads the texts of the code; this one sees the
    words as they are when a stop is recorded, also where they are built
    from parts.
    """
    note_stop = common.note_stop

    def looked_at(
        store: Store,
        current: Run,
        phase: str,
        error: BaseException,
        now: Callable[[], str],
        *,
        command: str,
    ) -> None:
        words = " ".join(common.stop_words(error).split())
        held = [searched for searched in report.SEARCHED if searched in words]
        assert held == [], words
        note_stop(store, current, phase, error, now, command=command)

    monkeypatch.setattr(common, "note_stop", looked_at)

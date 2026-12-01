"""A run after an applied baseline finds only what the baseline never held.

The baseline (``adopt``) and the comparison (``compare``) must agree on what
"held" means: after the baseline's apply, a run against the same made-up API
plans the fetches of the files the baseline left to fetch, and nothing else.
"""

from collections import Counter
from pathlib import Path

import pytest

from geotech_extract.sync import compare, model
from geotech_extract.sync.store import Store
from tests.sync.fake_api import KEY, file_entry, file_id
from tests.sync.test_baseline_run import A, D, E, F, G, Site, _every_outcome


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def _adopted(tmp_path: Path) -> Site:
    """A site whose baseline, with every kind of outcome, is applied."""
    site = _every_outcome(tmp_path)
    site.baseline()
    site.baseline(apply=True)
    return site


def _left_to_fetch(site: Site) -> list[tuple[int, str]]:
    with Store(site.layout.store) as store:
        return [
            (known.record_id, known.file_id)
            for known in store.known_files()
            if known.status == model.TO_FETCH
        ]


def _kinds(actions: list[model.Action]) -> Counter[tuple[str, str]]:
    return Counter((action.kind, action.reason) for action in actions)


def _quiet(site: Site, run_id: int) -> None:
    """The run was planned, and no safeguard would stop its plan."""
    with Store(site.layout.store) as store:
        (phase,) = store.connection_for_tests.execute(
            "SELECT phase FROM run WHERE run_id = ?", (run_id,)
        ).fetchone()
    assert phase == model.PLANNED
    assert "Safeguards: none is tripped" in site.report(run_id)
    assert "would be stopped" not in site.report(run_id)


def test_a_run_after_the_baseline_plans_only_the_fetches_of_what_it_left(
    tmp_path: Path,
) -> None:
    site = _adopted(tmp_path)
    assert sorted(_left_to_fetch(site)) == sorted([(1, D), (1, E), (1, F), (2, G)])

    site.run()

    actions = site.plan(2)
    assert _kinds(actions) == {(model.FETCH, compare.STILL_TO_FETCH): 4}
    assert sorted((a.record_id, a.file_id) for a in actions) == sorted(
        _left_to_fetch(site)
    )
    _quiet(site, 2)


def test_a_run_after_the_baseline_finds_a_new_file_and_a_file_no_longer_listed(
    tmp_path: Path,
) -> None:
    site = _adopted(tmp_path)
    new = file_id(0xB0)
    for row in site.fake.records:
        if row["Id"] == 2:
            row["Files"].append(file_entry(new, "new.pdf", EntityKey=2))
        if row["Id"] == 1:
            row["Files"] = [f for f in row["Files"] if f["FileId"] != A]

    site.run()

    actions = site.plan(2)
    assert _kinds(actions) == {
        (model.FETCH, compare.STILL_TO_FETCH): 4,
        (model.FETCH, compare.NEW_FILE): 1,
        (model.ARCHIVE, compare.NO_LONGER_LISTED): 1,
    }
    by_reason = {(a.kind, a.reason, a.file_id): a for a in actions}
    assert (model.FETCH, compare.NEW_FILE, new) in by_reason
    (archive,) = [a for a in actions if a.kind == model.ARCHIVE]
    assert (archive.record_id, archive.file_id) == (1, A)
    assert archive.source == "mirror/1/a.pdf"
    _quiet(site, 2)

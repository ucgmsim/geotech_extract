"""What the bot may say to people: the words that pass, and the words kept back.

Every name, record number and path here is made up.
"""

import pytest

from geotech_extract.bot import decide, words
from geotech_extract.bot.decide import Act, Decision
from geotech_extract.bot.words import KEPT_BACK, MAX_CHARS, MAX_LINES, line_for, safe
from geotech_extract.credentials import get_secret

SECRET = "s3cr3t-value-0123456789"


@pytest.mark.parametrize("folder", ["mirror", "archive", "staging"])
@pytest.mark.parametrize(
    "path",
    [
        "{folder}/4/CPT 4.pdf",
        "/srv/data/nzgd/{folder}/4/CPT 4.pdf",
    ],
)
def test_a_line_with_a_path_under_the_mirror_is_kept_back(
    folder: str, path: str
) -> None:
    text = f"first line\ncannot move {path.format(folder=folder)}\nlast line"
    assert safe(text) == f"first line\n{KEPT_BACK}\nlast line"


def test_a_line_that_names_only_the_syncs_own_folders_is_kept() -> None:
    text = (
        "lock held: /srv/data/nzgd/state/lock\n"
        "see /srv/data/nzgd/state/runs/run-1/report.txt\n"
        "the folder is /srv/data/nzgd/mirror"
    )
    assert safe(text) == text


def test_several_kept_back_lines_in_a_row_give_one_line() -> None:
    text = "a\nmirror/4/CPT 4.pdf\narchive/5/x.pdf\nstaging/6/y.pdf\nb\nmirror/7/z.pdf"
    assert safe(text) == f"a\n{KEPT_BACK}\nb\n{KEPT_BACK}"


def test_a_key_in_the_words_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    get_secret("GEX_TEST_SECRET")
    assert safe(f"Subscription-Key: {SECRET}") == "Subscription-Key: ***"


def test_long_words_are_cut_to_20_lines_of_300_characters() -> None:
    text = "\n".join(f"{n} " + "x" * 1000 for n in range(50))
    lines = safe(text).split("\n")
    assert len(lines) == MAX_LINES == 20
    assert all(len(line) <= MAX_CHARS == 300 for line in lines)
    assert lines[0].startswith("0 xxx")
    assert lines[-1] == "... and 31 more lines: see the log"


def test_a_few_short_lines_are_not_changed() -> None:
    assert safe("one\ntwo") == "one\ntwo"


@pytest.mark.parametrize(
    "line",
    [
        "see mirrors/4/a.pdf",
        "see my_archive/x",
        "see my-staging/x",
        "mirror/ is the folder",
        "mirror/",
    ],
)
def test_a_folder_name_inside_another_word_is_no_path_of_the_mirror(
    line: str,
) -> None:
    assert safe(line) == line


@pytest.mark.parametrize(
    "line",
    [
        "./mirror/4/a.pdf",
        "nzgd/mirror/4/a.pdf",
        '"/x/archive/20261210T051719Z-2/4/a.pdf"',
    ],
)
def test_a_folder_name_after_a_separator_is_a_path_of_the_mirror(line: str) -> None:
    assert safe(line) == KEPT_BACK


@pytest.mark.parametrize(
    "line",
    [
        'cannot move "mirror/4/CPT 4.pdf"',
        "cannot move 'mirror/4/CPT 4.pdf'",
        "cannot move (mirror/4/CPT 4.pdf)",
        "cannot move [mirror/4/CPT 4.pdf]",
        "cannot move:mirror/4/CPT 4.pdf",
        "path=mirror/4/CPT 4.pdf",
    ],
)
def test_a_path_after_a_quote_a_bracket_a_colon_or_equals_is_kept_back(
    line: str,
) -> None:
    assert safe(line) == KEPT_BACK


def test_the_line_for_people_is_one_line_of_the_act_and_the_why() -> None:
    decision = Decision(Act.TRY_LATER, "the lock is held,\n  a run  is\tworking")
    assert line_for(decision) == "try_later: the lock is held, a run is working"


def test_the_line_for_people_is_cut() -> None:
    line = line_for(Decision(Act.GO_ON, "word " * 200))
    assert len(line) == MAX_CHARS
    assert line.startswith("go_on: word word")


def test_plain_did_says_the_act_in_plain_words() -> None:
    """``gex bot status`` shows what the firing did without the code name of the act."""
    for act in decide.Act:
        line = words.plain_did(f"{act.value}: some reason.")
        assert act.value not in line, act
        assert line.endswith(": some reason.")
        assert words.ACT_WORDS[act] in line
    assert words.plain_did("needs_a_person: the note is there") == (
        "a person is needed: the note is there"
    )
    other = "the version 2027-01-09_gex-1.0.0 was built and checked"
    assert words.plain_did(other) == other
    assert words.plain_did("") == ""

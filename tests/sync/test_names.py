import random
from collections.abc import Mapping, Sequence

import pytest

from geotech_extract.sync import names as names_module
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.model import ListedFile
from geotech_extract.sync.names import cleaned, stored_names
from tests.sync.fake_api import file_id
from tests.sync.prepared import listed_file

A = file_id(0xA)
B = file_id(0xB)
C = file_id(0xC)


def _ids8(an_id: str) -> str:
    return an_id[:8]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a b-c_d.e", "a b-c_d.e"),
        ("a/b?.pdf", "ab.pdf"),
        ("report.pdf   ", "report.pdf"),
        ("a\tb\n.pdf", "ab.pdf"),
        ("../up.pdf", "..up.pdf"),
        ("Ōtautahi 2.pdf", "Ōtautahi 2.pdf"),
        ("x.PART", "x.PART"),
    ],
)
def test_the_rule_keeps_letters_digits_space_dash_underscore_and_dot(
    name: str, expected: str
) -> None:
    assert cleaned(name) == expected


@pytest.mark.parametrize("name", ["???", "", "   ", ".", "..", "x.part", "x.part  "])
def test_a_name_the_rule_cannot_store_is_refused(name: str) -> None:
    with pytest.raises(UnstorableName, match="cannot be stored"):
        cleaned(name)


def test_unstorable_name_is_a_stop_and_a_value_error() -> None:
    assert issubclass(UnstorableName, SyncStop)
    assert issubclass(UnstorableName, ValueError)


def test_names_come_in_listed_order() -> None:
    files = [listed_file(B, "b.pdf"), listed_file(A, "a?.pdf")]
    names = stored_names(files, {})
    assert list(names.items()) == [(B, "b.pdf"), (A, "a.pdf")]


def test_an_id_listed_twice_is_named_once_by_its_first_entry() -> None:
    files = [
        listed_file(A, "first.pdf"),
        listed_file(B, "other.pdf"),
        listed_file(A, "second.pdf"),
    ]
    assert stored_names(files, {}) == {A: "first.pdf", B: "other.pdf"}


def test_the_second_of_two_ids_with_one_cleaned_name_gets_its_id() -> None:
    files = [listed_file(A, "log.pdf"), listed_file(B, "log?.pdf")]
    first = stored_names(files, {})
    assert first == {A: "log.pdf", B: f"log.{_ids8(B)}.pdf"}
    # Held under those names, the next listing in the same order keeps them.
    assert stored_names(files, first) == first
    # And so does a listing in the other order.
    assert stored_names(list(reversed(files)), first) == first


def test_the_id_goes_before_the_last_suffix() -> None:
    files = [
        listed_file(A, "a.tar.gz"),
        listed_file(B, "a.tar.gz"),
        listed_file(C, "readme"),
        listed_file(file_id(0xD), "readme"),
        listed_file(file_id(0xE), ".hidden"),
        listed_file(file_id(0xF), ".hidden"),
    ]
    names = stored_names(files, {})
    assert names[B] == f"a.tar.{_ids8(B)}.gz"
    assert names[file_id(0xD)] == f"readme.{_ids8(file_id(0xD))}"
    assert names[file_id(0xF)] == f".hidden.{_ids8(file_id(0xF))}"


def test_a_held_file_keeps_its_name() -> None:
    files = [listed_file(B, "log.pdf"), listed_file(A, "log.pdf")]
    # A is held as log.pdf; B, listed first, is new.
    assert stored_names(files, {A: "log.pdf"}) == {
        B: f"log.{_ids8(B)}.pdf",
        A: "log.pdf",
    }


def test_a_held_file_whose_listed_name_changed_is_named_anew() -> None:
    files = [listed_file(A, "new name.pdf")]
    assert stored_names(files, {A: "old name.pdf"}) == {A: "new name.pdf"}


def test_a_second_file_takes_the_plain_name_once_the_first_has_gone() -> None:
    files = [listed_file(B, "log.pdf")]
    assert stored_names(files, {B: f"log.{_ids8(B)}.pdf"}) == {B: "log.pdf"}


def test_names_equal_but_for_case_are_one_name() -> None:
    files = [listed_file(A, "Log.pdf"), listed_file(B, "log.PDF")]
    assert stored_names(files, {}) == {A: "Log.pdf", B: f"log.{_ids8(B)}.PDF"}


def test_a_kept_name_is_taken_whatever_its_case() -> None:
    files = [listed_file(B, "log.pdf"), listed_file(A, "x.pdf")]
    # A was listed as LOG.PDF and is held so; it is now listed as x.pdf and
    # is named anew, so LOG.PDF is not kept and log.pdf is free for B.
    assert stored_names(files, {A: "LOG.PDF"}) == {B: "log.pdf", A: "x.pdf"}
    files = [listed_file(B, "log.pdf"), listed_file(A, "log.pdf")]
    assert stored_names(files, {A: "LOG.PDF"}) == {
        B: f"log.{_ids8(B)}.pdf",
        A: "LOG.PDF",
    }


def test_a_held_file_is_not_renamed_for_case_alone() -> None:
    files = [listed_file(A, "REPORT.pdf")]
    assert stored_names(files, {A: "report.pdf"}) == {A: "report.pdf"}


def test_a_held_name_that_the_rule_could_not_give_is_not_kept() -> None:
    files = [listed_file(A, "x.PART")]
    assert stored_names(files, {A: "x.part"}) == {A: "x.PART"}


def test_held_names_of_ids_not_listed_take_no_name() -> None:
    files = [listed_file(A, "log.pdf")]
    assert stored_names(files, {B: "log.pdf"}) == {A: "log.pdf"}


def test_of_two_held_files_claiming_one_name_the_first_listed_keeps_it() -> None:
    files = [listed_file(B, "log.pdf"), listed_file(A, "log.pdf")]
    assert stored_names(files, {A: "log.pdf", B: "log.pdf"}) == {
        B: "log.pdf",
        A: f"log.{_ids8(A)}.pdf",
    }


def test_a_name_with_its_id_that_is_taken_is_refused() -> None:
    files = [
        listed_file(A, "log.pdf"),
        listed_file(C, f"log.{_ids8(B)}.pdf"),
        listed_file(B, "log.pdf"),
    ]
    with pytest.raises(UnstorableName, match=B):
        stored_names(files, {})


def test_an_id_the_rule_would_change_cannot_name_a_second_file() -> None:
    odd = "ab/cd?ef-0000"
    files = [listed_file(A, "log.pdf"), listed_file(odd, "log.pdf")]
    with pytest.raises(UnstorableName, match="ab/cd"):
        stored_names(files, {})


def test_an_unstorable_listed_name_names_its_file() -> None:
    files: list[ListedFile] = [listed_file(A, "???")]
    with pytest.raises(UnstorableName, match=A):
        stored_names(files, {})


@pytest.mark.parametrize(
    "name",
    ["a" * 235 + ".pdf", "Ō" * 117 + "a.pdf", "a" * 239],
    ids=["ascii", "two bytes", "no suffix"],
)
def test_a_name_of_239_bytes_in_utf_8_is_stored(name: str) -> None:
    assert len(name.encode("utf-8")) == 239
    assert cleaned(name) == name


@pytest.mark.parametrize(
    "name",
    ["a" * 236 + ".pdf", "Ō" * 118 + ".pdf", "a" * 239 + "?b"],
    ids=["ascii", "two bytes", "after cleaning"],
)
def test_a_name_of_more_than_239_bytes_in_utf_8_is_refused(name: str) -> None:
    with pytest.raises(UnstorableName, match="240 bytes in UTF-8, more than 239"):
        cleaned(name)


def test_a_name_with_its_id_of_more_than_239_bytes_is_refused() -> None:
    long = "a" * 235 + ".pdf"
    files = [listed_file(A, long), listed_file(B, long)]

    with pytest.raises(UnstorableName, match=B):
        stored_names(files, {})


# A listed name the rule cannot store: the file is stored under its id, in a
# run's comparison (found by a security review). The baseline keeps its rule.


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("???", A),
        ("§§", A),
        ("a" * 300 + ".pdf", f"{A}.pdf"),
        ("a" * 300 + ".PDF2", f"{A}.PDF2"),
        ("a" * 300 + ".abcdefghij", f"{A}.abcdefghij"),
        ("a" * 300 + ".abcdefghijk", A),
        ("a" * 300 + ".pdé", A),
        ("a" * 300 + ".p-f", A),
        ("x.part", A),
        ("report.pdf.part", A),
        (".", A),
        ("..", A),
    ],
)
def test_an_unstorable_name_is_stored_under_the_file_s_id(
    name: str, expected: str
) -> None:
    files = [listed_file(A, name), listed_file(B, "b.pdf")]

    assert stored_names(files, {}, unstorable_by_id=True) == {A: expected, B: "b.pdf"}
    # The baseline's rule, the default, is as it was: a stop.
    with pytest.raises(UnstorableName, match=A):
        stored_names(files, {})


def test_a_name_by_id_that_is_taken_is_named_as_any_other() -> None:
    files = [listed_file(B, f"{A}.pdf"), listed_file(A, "a" * 300 + ".pdf")]

    assert stored_names(files, {}, unstorable_by_id=True) == {
        B: f"{A}.pdf",
        A: f"{A}.{_ids8(A)}.pdf",
    }


def test_a_held_file_named_by_its_id_keeps_its_name() -> None:
    files = [listed_file(A, "???"), listed_file(B, "b.pdf")]

    assert stored_names(files, {A: A}, unstorable_by_id=True) == {A: A, B: "b.pdf"}


def test_an_id_the_rule_cannot_store_is_still_refused() -> None:
    files = [listed_file("????????", "§§")]

    with pytest.raises(UnstorableName, match="cannot be stored"):
        stored_names(files, {}, unstorable_by_id=True)


def _old_stored_names(
    files: Sequence[ListedFile], taken: Mapping[str, str]
) -> dict[str, str]:
    """The rule as it was before a name was stored under its id: a copy."""
    first: dict[str, ListedFile] = {}
    for listed in files:
        first.setdefault(listed.file_id, listed)
    wanted: dict[str, str] = {}
    for an_id, listed in first.items():
        try:
            wanted[an_id] = cleaned(listed.name)
        except UnstorableName as error:
            raise UnstorableName(f"file {an_id}: {error}") from error
    names: dict[str, str] = {}
    used: set[str] = set()
    for an_id, name in wanted.items():
        held = taken.get(an_id)
        if (
            held is not None
            and held.casefold() == name.casefold()
            and names_module._storable(held)
            and held.casefold() not in used
        ):
            names[an_id] = held
            used.add(held.casefold())
    for an_id, name in wanted.items():
        if an_id in names:
            continue
        if name.casefold() in used:
            name = names_module._with_id(name, an_id)
            if name.casefold() in used:
                raise UnstorableName(f"file {an_id} cannot be stored: both taken")
        names[an_id] = name
        used.add(name.casefold())
    return {an_id: names[an_id] for an_id in wanted}


_PIECES = [
    "a",
    "B",
    "z",
    "0",
    "9",
    " ",
    "-",
    "_",
    ".",
    "é",
    "Ō",
    "§",
    "?",
    "/",
    "\t",
    "log",
    "pdf",
    ".pdf",
    ".PDF",
    ".part",
    "..",
    "a" * 120,
    "Ō" * 60,
    "xls",
]


def _random_name(chance: random.Random) -> str:
    return "".join(chance.choice(_PIECES) for _ in range(chance.randint(0, 8)))


def test_every_name_the_rule_could_store_is_stored_as_before() -> None:
    chance = random.Random(20261203)
    ids = [file_id(n) for n in range(1, 7)]
    agreed = 0
    for _ in range(20_000):
        files = [
            listed_file(chance.choice(ids), _random_name(chance))
            for _ in range(chance.randint(1, 6))
        ]
        taken = {an_id: _random_name(chance) for an_id in ids if chance.random() < 0.3}
        try:
            before = _old_stored_names(files, taken)
        except UnstorableName:
            continue
        assert stored_names(files, taken, unstorable_by_id=True) == before
        assert stored_names(files, taken) == before
        agreed += 1
    assert agreed > 5_000

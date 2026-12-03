import copy
import dataclasses
import pickle

import pytest

from geotech_extract.sync.errors import UnexpectedAnswer
from geotech_extract.sync.links import LinkedFile, SignedLink, parse_linked_files
from tests.sync.fake_blobs import HOST, SIGNATURE, UNASKABLE_NETLOCS

QUERY = f"sv=2025-01-05&sig={SIGNATURE}"
PATH = "/madeup-container/MadeUpBlob.pdf"


def _link(netloc: str, path: str = PATH, scheme: str = "https") -> str:
    return f"{scheme}://{netloc}{path}?{QUERY}"


# Kept from being written out.


@pytest.mark.parametrize("protocol", range(pickle.HIGHEST_PROTOCOL + 1))
def test_a_signed_link_is_neither_pickled_nor_copied_by_reduction(
    protocol: int,
) -> None:
    link = SignedLink(_link(HOST))
    linked = LinkedFile("made-up-id", "made-up.pdf", link)

    for thing in (link, linked, [linked]):
        with pytest.raises(TypeError) as raised:
            pickle.dumps(thing, protocol=protocol)
        for piece in (SIGNATURE, "sig=", "?", "MadeUpBlob", HOST):
            assert piece not in str(raised.value)
            assert piece not in repr(raised.value)
    with pytest.raises(TypeError):
        link.__reduce_ex__(protocol)
    with pytest.raises(TypeError):
        link.__reduce__()


def test_a_copy_of_a_signed_link_is_the_link_itself() -> None:
    link = SignedLink(_link(HOST))
    linked = LinkedFile("made-up-id", "made-up.pdf", link)

    assert copy.copy(link) is link
    assert copy.deepcopy(link) is link
    assert copy.copy(linked).link is link
    assert copy.deepcopy(linked).link is link
    assert dataclasses.asdict(linked)["link"] is link
    assert dataclasses.replace(linked, name="other.pdf").link is link


# The form of a link that can be asked for.


@pytest.mark.parametrize(
    ("url", "host"),
    [
        pytest.param(_link(HOST), HOST, id="a host name"),
        pytest.param(_link(f"{HOST}:443"), f"{HOST}:443", id="a port"),
        pytest.param(_link(f"{HOST}:65535"), f"{HOST}:65535", id="the last port"),
        pytest.param(_link("192.0.2.1:8443"), "192.0.2.1:8443", id="an IPv4 address"),
        pytest.param(_link("[2001:db8::1]"), "[2001:db8::1]", id="an IPv6 address"),
        pytest.param(_link("[::1]:443"), "[::1]:443", id="an IPv6 address, a port"),
        pytest.param(_link("x"), "x", id="one label"),
        pytest.param(_link(HOST, PATH + "#part"), HOST, id="a fragment"),
        pytest.param(_link(HOST, ""), HOST, id="no path"),
        pytest.param(_link(HOST, "/c/%zz"), HOST, id="an odd percent in the path"),
        pytest.param(f"HTTPS://{HOST}{PATH}", HOST, id="the scheme in capitals"),
    ],
)
def test_a_link_of_a_plain_host_can_be_asked_for(url: str, host: str) -> None:
    link = SignedLink(url)

    assert link.askable()
    assert link.host() == host


@pytest.mark.parametrize("netloc", UNASKABLE_NETLOCS)
def test_a_link_of_another_netloc_cannot_be_asked_for_nor_its_host_named(
    netloc: str,
) -> None:
    link = SignedLink(_link(netloc))

    assert not link.askable()
    assert link.host() == "no host"


@pytest.mark.parametrize(
    "url",
    [
        _link(HOST, scheme="http"),
        _link(HOST, scheme="ftp"),
        _link(HOST, PATH.replace("Blob", "Blob ")),
        _link(HOST, PATH.replace("Blob", "Blobé")),
        _link(HOST, PATH.replace("Blob", "Blob\x7f")),
        " " + _link(HOST),
    ],
)
def test_a_link_of_a_plain_host_but_another_form_cannot_be_asked_for(
    url: str,
) -> None:
    link = SignedLink(url)

    assert not link.askable()
    assert link.host() == HOST


# The answer that gives a record's files and their links.

REQUEST = "GET api.nzgd.org.nz/v1/Investigation/7/Files"


def test_a_records_files_are_read_in_order_each_id_once_by_its_first_entry() -> None:
    url = _link(HOST)
    entries = [
        {"fileId": "a", "fileName": "a.pdf", "sasUri": url, "other": 1},
        {"fileId": "b", "fileName": "", "sasUri": url},
        {"fileId": "a", "fileName": "again.pdf", "sasUri": url},
    ]

    assert parse_linked_files(REQUEST, 7, entries) == [
        LinkedFile("a", "a.pdf", SignedLink(url)),
        LinkedFile("b", "", SignedLink(url)),
    ]
    assert parse_linked_files(REQUEST, 7, []) == []


PLACE = f"{REQUEST}: 200, but entry 0 of record 7's files"


@pytest.mark.parametrize(
    ("entries", "words"),
    [
        ({}, f"{REQUEST}: 200, but the files of record 7 are not a list"),
        ([1], f"{PLACE} is not an object"),
        (
            [{"fileId": "", "fileName": "a", "sasUri": "https://x"}],
            f"{PLACE} has no fileId that is a text of at least one character",
        ),
        (
            [{"fileId": "a", "fileName": None, "sasUri": "https://x"}],
            f"{PLACE} has no fileName that is a text",
        ),
        (
            [{"fileId": "a", "fileName": "a", "sasUri": "http://x"}],
            f"{PLACE} has no sasUri that is a text beginning https://",
        ),
    ],
)
def test_an_answer_of_another_shape_is_unexpected_naming_where(
    entries: object, words: str
) -> None:
    with pytest.raises(UnexpectedAnswer) as raised:
        parse_linked_files(REQUEST, 7, entries)

    assert str(raised.value) == words

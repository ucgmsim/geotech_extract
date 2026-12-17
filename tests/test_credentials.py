import time

import pytest

from geotech_extract.credentials import MissingSecretError, get_secret, redact

SECRET = "s3cr3t-value-0123456789"


def test_get_secret_returns_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    assert get_secret("GEX_TEST_SECRET") == SECRET


@pytest.mark.parametrize("value", [None, "", "   ", "\n"])
def test_unset_or_empty_secret_is_missing(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.delenv("GEX_TEST_SECRET", raising=False)
    if value is not None:
        monkeypatch.setenv("GEX_TEST_SECRET", value)
    with pytest.raises(MissingSecretError, match="GEX_TEST_SECRET"):
        get_secret("GEX_TEST_SECRET")


def test_get_secret_strips_surrounding_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", f"  {SECRET}\n")
    assert get_secret("GEX_TEST_SECRET") == SECRET
    assert redact(f"key={SECRET}") == "key=***"


def test_redact_masks_registered_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    get_secret("GEX_TEST_SECRET")
    assert redact(f"Subscription-Key: {SECRET}") == "Subscription-Key: ***"


def test_redact_masks_signed_url_signatures() -> None:
    url = "GET https://host.example/c/f?sv=2023-11-03&sig=AbC%2Fdef%3D&se=2026-05-27"
    assert redact(url) == (
        "GET https://host.example/c/f?sv=2023-11-03&sig=***&se=2026-05-27"
    )


# A made-up signature. The forms below are written with a placeholder, {V},
# so that no signed link is spelt out in this file.
SIGNATURE = "MADEUPsig123%2Bx%3D"


@pytest.mark.parametrize(
    "form",
    [
        "https://h/c/f.pdf?sv=1&sig={V}&se=2",
        "https://h/c/f.pdf?sig={V}",
        "https://h/c/f.pdf?sv=1&amp;sig={V}&amp;se=2",
        "https://h/c/f.pdf?sv=1;sig={V};se=2",
        # The whole query percent-encoded: the value ends at the next %26.
        "https://h/c/f.pdf%3Fsv%3D1%26sig%3D{V}%26se%3D2",
        # As JSON escapes it.
        '{"url": "https://h/c/f.pdf?sv=1\\u0026sig={V}\\u0026se=2"}',
        '{"url": "https://h/c/f.pdf?sv=1\\u0026sig\\u003d{V}\\u0026se\\u003d2"}',
        # A parsed query printed.
        '{"sv": "1", "sig": "{V}", "se": "2"}',
        "{'sv': '1', 'sig': '{V}', 'se': '2'}",
        "{'sv': ['1'], 'sig': ['{V}'], 'se': ['2']}",
        "[('sv', '1'), ('sig', '{V}'), ('se', '2')]",
        # Case.
        "https://h/c/f.pdf?sv=1&SIG={V}&se=2",
        # Alone in a line of text.
        "GET sig={V} failed",
    ],
)
def test_redact_removes_a_signature_however_written(form: str) -> None:
    redacted = redact(form.replace("{V}", SIGNATURE))
    assert SIGNATURE not in redacted
    assert redacted == form.replace("{V}", "***")


def test_redact_removes_a_signature_percent_encoded_twice() -> None:
    twice = "MADEUPsig123%252Bx%253D"
    form = "https://h/c/f.pdf%253Fsv%253D1%2526sig%253D{V}%2526se%253D2"
    assert redact(form.replace("{V}", twice)) == form.replace("{V}", "***")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A quoted sig, its separator and no value: once took time in the
        # square of the length of the white space.
        ('"sig":' + " " * 100_000 + "x", None),
        ('"sig": [' + " " * 100_000 + "x", None),
        ('"sig"' + " " * 100_000 + "x", None),
        (('"sig":' + " " * 94 + "x") * 1_000, None),
        ("%" + "25" * 50_000 + "x", None),
        ("%26sig%" + "25" * 50_000 + "x", None),
        ("?sig=a%" + "25" * 50_000 + "x", "?sig=***"),
    ],
)
def test_redact_takes_little_time_on_long_runs(text: str, expected: str | None) -> None:
    started = time.perf_counter()
    redacted = redact(text)
    assert time.perf_counter() - started < 1
    assert redacted == (text if expected is None else expected)


@pytest.mark.parametrize("text", ["design=3", "signal=1", "?assignment=2"])
def test_redact_leaves_words_that_only_hold_sig(text: str) -> None:
    assert redact(text) == text


@pytest.mark.parametrize(
    "written",
    ["a+b/c=", "a%2Bb%2Fc%3D", "a%2bb%2fc%3d", "a%2Bb/c%3D"],
)
def test_redact_removes_a_registered_secret_percent_encoded(
    monkeypatch: pytest.MonkeyPatch, written: str
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", "a+b/c=")
    get_secret("GEX_TEST_SECRET")
    assert redact(f"key={written}&x=1") == "key=***&x=1"


def test_register_secret_makes_redact_remove_a_value_not_read_from_a_variable() -> None:
    from geotech_extract.credentials import register_secret

    register_secret("  a-made-up-address-from-a-file  ")
    register_secret("   ")
    assert redact("see a-made-up-address-from-a-file here") == "see *** here"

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

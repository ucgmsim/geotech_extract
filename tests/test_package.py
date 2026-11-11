import geotech_extract


def test_version_is_a_non_empty_string() -> None:
    assert isinstance(geotech_extract.__version__, str)
    assert geotech_extract.__version__

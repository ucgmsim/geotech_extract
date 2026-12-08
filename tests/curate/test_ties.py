"""What the name of a sheet of values says of the sounding of its file it is of."""

import pytest

from geotech_extract.curate import ties


@pytest.mark.parametrize(
    ("name", "residual"),
    [
        # A label counts as its letters, its number without leading zeros and
        # its last letter; the letters of a generic word count as none.
        ("General (CPT02)", {"2"}),
        ("General (CPT02a)", {"2a"}),
        ("Test(CPT02)", {"2"}),
        (" Test (CPT02a)", {"2a"}),
        ("CPTU001B", {"1b"}),
        ("CPTU 1B", {"1b"}),
        ("CPTU 1", {"1"}),
        ("CPTU002", {"2"}),
        ("CPTU002D", {"2d"}),
        ("Cone Zero 1B", {"1b"}),
        ("Cone Zero 2C", {"2c"}),
        ("Bore Log 2", {"2"}),
        ("CPT_03", {"3"}),
        ("CPT_03A", {"3a"}),
        ("CPT_Details (3A)", {"3a"}),
        ("Data_507A", {"507a"}),
        ("HN22", {"hn22"}),
        ("HN22-0005-01", {"hn22", "5", "1"}),
        ("HN22_0012 Header", {"hn22", "12"}),
        ("HN22_0012 (B3_01)", {"hn22", "12", "b3", "1"}),
        ("HN22_0007_01 Header", {"hn22", "7", "1"}),
        ("A1 Header", {"a1"}),
        ("B1", {"b1"}),
        ("402 Header", {"402"}),
        ("402 Data", {"402"}),
        ("Test (2)", {"2"}),
        ("General (4 )", {"4"}),
        # A single letter is a word, and kept.
        ("402 B Header", {"402", "b"}),
        ("402 B Data", {"402", "b"}),
        # Two letters after the digits: a word, kept whole.
        ("Data 1006ab", {"1006ab"}),
        # Seven letters before the digits, or five digits: a word.
        ("Station12", {"station12"}),
        ("12345", {"12345"}),
        # Generic words alone.
        ("Bore Log", set()),
        ("Header", set()),
        ("General", set()),
        ("Test", set()),
        ("CPT_Details", set()),
        ("Cover Page", set()),
        ("Dileneated Data", set()),
        # Excel's own name of a sheet says nothing.
        ("Sheet2", set()),
        ("", set()),
        (None, set()),
    ],
)
def test_the_residual_of_a_name(name: str | None, residual: set[str]) -> None:
    assert ties.residual(name) == residual

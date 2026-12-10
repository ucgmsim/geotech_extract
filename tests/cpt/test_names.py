"""What the header cell of a CPT table names."""

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import names
from geotech_extract.parameters import cpt_parameters

LEXICON = names.lexicon(
    cpt_parameters(load_defaults()["parameters"]).column_name_combinations
)


@pytest.mark.parametrize(
    ("cell", "quantity", "unit"),
    [
        ("Depth", "depth", None),
        ("Depth [m]", "depth", "m"),
        ("depth(m)", "depth", "m"),
        ("H [m]", "depth", "m"),
        ("Depth [cm]", "depth", "cm"),
        ("Depth (ft)", "depth", "ft"),
        ("Test length[1]", "depth", None),
        ("Penetration Depth (m)", "depth", "m"),
        ("qc", "qc", None),
        ("Qc [MPa]", "qc", "mpa"),
        ("qc (MN/m²)", "qc", "mn/m2"),
        ("Cone resistance (qc) in MPa", "qc", "mpa"),
        ("Cone resistance (qc) kg/cm2", "qc", "kg/cm2"),
        ("Cone resistance[2]", "qc", None),
        ("Measured cone resistance[2]", "qc", None),
        ("Tip pressure ( MPa)", "qc", "mpa"),
        ("(qc) in MPa", "qc", "mpa"),
        ("qc Clean (MPa)", "qc", "mpa"),
        ("Cone_Resistance", "qc", None),
        ("fs", "fs", None),
        ("fs [kPa]", "fs", "kpa"),
        ("fs (kN/m²)", "fs", "kn/m2"),
        ("Sleeve friction (fs) in MPa", "fs", "mpa"),
        ("Local friction (kPa)", "fs", "kpa"),
        ("Friction sleeve (kPa)", "fs", "kpa"),
        ("Sleeve_Friction_Resistance", "fs", None),
        ("u2", "u", None),
        ("U2 [kPa]", "u", "kpa"),
        ("u (MPa)", "u", "mpa"),
        ("Dynamic pore pressure (u2) in MPa", "u", "mpa"),
        ("Pore pressure u2[6]", "u", None),
        ("Pore 2", "u", None),
        ("Porewater_Pressure_2", "u", None),
        ("pwp", "u", None),
        ("  Pore\n pressure  (kPa) ", "u", "kpa"),
    ],
)
def test_a_cell_names_a_quantity_and_may_state_its_unit(
    cell: str, quantity: str, unit: str | None
) -> None:
    read = names.read_cell(cell, LEXICON)

    assert (read.quantity, read.unit) == (quantity, unit)


@pytest.mark.parametrize(
    "cell",
    [
        # Another quantity that holds the name of one of the four.
        "Friction ratio (Rf) in %",
        "Friction_Ratio",
        "Friction_Angle_1",
        "Corrected cone resistance (qt) in MPa",
        "Filtered_Cone_Resistance",
        "Cone_Resistance_Moving_Average",
        "Net cone resistance (qn) in MPa",
        "Dynamic pore pressure ratio (u/qc) in MPa",
        "Equilibirum pore pressure (u0) in MPa",
        "Excess pore pressure (du) in MPa",
        "In_Situ_Pore_Pressure",
        "qc-u2 [MPa]",
        "u2/qc [%]",
        "U2-U0 [kPa]",
        "Rf(qc) [%]",
        "Su(qc) [MPa]",
        "Moving average qc",
        "qc before",
        "qc after",
        "Target depth",
        "Max Depth:",
        "End depth",
        "Depth from",
        "Cone + sleeve (MPa)",
        "Cone ID",
        "Post test sleeve zero drift (kPa)",
        # The pore pressure at another place on the cone.
        "u1",
        "u3",
        "Porewater_Pressure_1",
        "Porewater_Pressure_3",
        # Words that only hold a name as a fragment.
        "Example Resource Recovery Park",
        "Samplestuffs",
        "Z. Qc:",
        # A quantity in a unit that is not known is not taken.
        "fs[raw]",
        "u2 [raw]",
        "Depth [501cm]",
        # A name whose symbol is of another quantity.
        "Sleeve friction (qc) in MPa",
        "",
        "Remarks",
        "Dist [cm]",
        "L [m]",
        # Known words that are in no combination of names seen in a header.
        "Penetration Length (m)",
        "Soil Friction (kPa)",
    ],
)
def test_a_cell_that_is_not_exactly_a_name_names_nothing(cell: str) -> None:
    assert names.read_cell(cell, LEXICON).quantity is None


@pytest.mark.parametrize(
    ("cell", "unit", "factor"),
    [
        ("m", "m", 1.0),
        ("(Meter)", "meter", 1.0),
        ("[cm]", "cm", 0.01),
        ("MPa", "mpa", 1.0),
        ("[kPa]", "kpa", 0.001),
        ("kN/m^2", "kn/m2", 0.001),
        ("bar", "bar", 0.1),
        # A bracket left over.
        ("MPa)", "mpa", 1.0),
        ("(m)    (", "m", 1.0),
    ],
)
def test_a_cell_may_hold_only_a_unit(cell: str, unit: str, factor: float) -> None:
    read = names.read_cell(cell, LEXICON)

    assert (read.quantity, read.unit, read.factor) == (None, unit, factor)


@pytest.mark.parametrize(
    ("cell", "quantity", "unit"),
    [
        ("u2 (kN/m\u00c2\u00b2)", "u", "kn/m2"),
        ("qc (MN/m\u00c2\u00b2)", "qc", "mn/m2"),
        ("kN/m\u00c2\u00b2", None, "kn/m2"),
    ],
)
def test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2(
    cell: str, quantity: str | None, unit: str
) -> None:
    # The two bytes of "²" in UTF-8 read one a character: "Â²".
    read = names.read_cell(cell, LEXICON)

    assert (read.quantity, read.unit) == (quantity, unit)


@pytest.mark.parametrize("cell", ["cm/s", "[°]", "%", "Degrees", "sec", 12.5, None])
def test_other_cells_hold_neither(cell: object) -> None:
    read = names.read_cell(cell, LEXICON)

    assert (read.quantity, read.unit) == (None, None)


def test_the_name_is_given_as_it_is_listed() -> None:
    assert names.read_cell("Pore pressure u2[6]", LEXICON).name == "pore pressure u2"
    assert names.read_cell("Sleeve_Friction_Resistance", LEXICON).name == (
        "sleeve friction resistance"
    )
    assert names.read_cell("(qc) in MPa", LEXICON).name == "qc"
    assert names.read_cell("MPa", LEXICON).name is None


def test_a_unit_of_the_wrong_kind_is_not_the_unit_of_the_quantity() -> None:
    # A pressure cannot be in metres: the cell is not what it seems.
    assert names.read_cell("qc [m]", LEXICON).quantity is None
    assert names.read_cell("Depth [MPa]", LEXICON).quantity is None


def test_a_name_listed_for_two_quantities_is_refused_with_both_as_written() -> None:
    with pytest.raises(ValueError) as raised:
        names.lexicon([["depth", "Cone", "fs", ""], ["depth", "qc", "CONE", ""]])

    assert str(raised.value) == (
        '"Cone" is listed for the cone resistance and "CONE" for the sleeve '
        "friction, and the package compares both as 'cone'"
    )


def test_a_name_with_an_apostrophe_is_refused_with_the_compared_name_in_single_quotes() -> (
    None
):
    # The names as written stand in double quotes, so that a search of the
    # settings finds them; the name as compared stands in single quotes, so
    # that it is not taken for a third name to search for.
    with pytest.raises(ValueError) as raised:
        names.lexicon(
            [
                ["Driller's depth", "qc", "fs", ""],
                ["depth", "qc", "DRILLER'S DEPTH", ""],
            ]
        )

    assert str(raised.value) == (
        '"Driller\'s depth" is listed for the depth and "DRILLER\'S DEPTH" for '
        "the sleeve friction, and the package compares both as 'driller's depth'"
    )


def test_the_names_are_those_of_the_combinations() -> None:
    assert names.lexicon([["Depth", "Cone_Resistance", "fs", ""]]) == {
        "depth": "depth",
        "cone resistance": "qc",
        "fs": "fs",
    }


@pytest.mark.parametrize(
    ("unit", "factor"), [("m", 1.0), ("cm", 0.01), ("mm", 0.001), ("ft", 0.3048)]
)
def test_a_length_is_brought_to_metres_by_the_factor_of_its_unit(
    unit: str, factor: float
) -> None:
    assert names.length_factor(unit) == factor


@pytest.mark.parametrize(
    ("unit", "to", "note"),
    [
        ("cm", "m", "was converted from cm to m"),
        ("mm", "m", "was converted from mm to m"),
        ("kpa", "MPa", "was converted from kPa to MPa"),
        ("kn/m2", "MPa", "was converted from kN/m2 to MPa"),
        ("tsf", "MPa", "was converted from tsf to MPa"),
    ],
)
def test_a_conversion_is_noted_with_the_unit_as_a_trace_writes_it(
    unit: str, to: str, note: str
) -> None:
    assert names.conversion_note(unit, to) == note

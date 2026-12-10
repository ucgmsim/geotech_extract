"""The methods of the Vs30 step: what each one is, where it is published, how it was checked.

Each method is a row of the table ``vs30_method`` of the file of estimates:
the seven CPT correlations of Vs (``cone_correlations.CONE_CORRELATIONS``),
the two SPT correlations (``spt_correlations.SPT_CORRELATIONS``) and the
three ways of making Vs30 of a profile (``profile.VS30_METHODS``). The
citations, the ranges and how each was checked come from the check of each
method against its source that was made when the step was written
(docs/methods/vs30.md, rule 1); the notes of that check are not in the
repository. A note says what the package does that a reader of an estimate
should know.

Where it sits in a run: in ``gex vs30``, ``store.write`` writes ``METHODS``
into the table ``vs30_method``. ``shape.py`` takes the words of the columns
``kind`` and ``checked_against`` from here.

When you would change it: when a correlation or a Vs30 method is added, or
when a citation, a range or a note should say more.

Be careful: these rows are stored in every file of estimates.
``tests/vs30/test_methods.py`` pins the twelve names in the code's order,
and what the notes must say.
"""

from dataclasses import dataclass

from geotech_extract.vs30 import spt

CPT_TO_VS = "cpt to vs"
SPT_TO_VS = "spt to vs"
VS_TO_VS30 = "vs to vs30"
KINDS = (CPT_TO_VS, SPT_TO_VS, VS_TO_VS30)
"""What a method makes of what."""

THE_PAPER = "the paper"
THE_AUTHORS_REPORT = "the authors' report"
SECONDARY_SOURCES = "secondary sources"
NOT_CHECKED = "not checked"
CHECKED_AGAINST = (THE_PAPER, THE_AUTHORS_REPORT, SECONDARY_SOURCES, NOT_CHECKED)
"""What the form of a method was checked against."""


@dataclass(frozen=True)
class Method:
    """A correlation or a way of making Vs30, as the file of estimates describes it.

    Attributes
    ----------
    method : str
        Its name, as the estimates name it.
    kind : str
        One of ``KINDS``.
    citation : str
        Where it is published, in full.
    checked_against : str
        One of ``CHECKED_AGAINST``.
    valid_range : str
        The data it was fitted to and the range its source states.
    note : str
        What the package does with it that a reader of an estimate should
        know.
    """

    method: str
    kind: str
    citation: str
    checked_against: str
    valid_range: str
    note: str


def either(names: tuple[str, ...]) -> str:
    """Write names as a list of which any one may be meant.

    Parameters
    ----------
    names : tuple[str, ...]
        Two or more names.

    Returns
    -------
    str
        The names separated by commas, the last after ``or``.
    """
    return f"{', '.join(names[:-1])} or {names[-1]}"


_ANDRUS_2007 = (
    "Andrus R.D., Mohanan N.P., Piratheepan P., Ellis B.S., Holzer T.L. (2007). "
    "Predicting shear-wave velocity from cone penetration resistance. 4th "
    "International Conference on Earthquake Geotechnical Engineering, "
    "Thessaloniki, Paper No. 1454."
)
_BOORE_2004 = (
    "Boore D.M. (2004). Estimating Vs(30) (or NEHRP site classes) from shallow "
    "velocity models (depths < 30 m). Bulletin of the Seismological Society of "
    "America 94(2): 591-597."
)

_ANDRUS_AGE = (
    "The age is not chosen by geology: all three correlations of Andrus et al. "
    "(2007) are computed for every sounding."
)
_ANDRUS_IC = (
    "The soil behaviour type index is taken by the stepped procedure of Robertson "
    "and Wride (1998) as Youd and Idriss (2001) and Hegazy and Mayne (2006) give "
    "it; the 1998 paper was not seen. Its middle exponent is 0.75, and the stress "
    "factor is limited at 1.7 at the second and third steps."
)
_ANDRUS_QT = (
    "Takes qt, and qc where a reading has no pore pressure, as the paper did for "
    "its data from cones without a pore pressure."
)
_CONE_STRESS = (
    "The stresses are made from the readings: the unit weight of each by "
    "Robertson and Cabal (2010), checked against secondary sources only (that "
    "paper was not seen), 1.9 x 9.81 kN/m3 where it cannot be computed "
    "(vs30_input.readings_with_default_unit_weight) and never less than 14 "
    "kN/m3; the total stress summed reading by reading, the first reading's "
    "weight from the surface down to it; the pore pressure hydrostatic below the "
    "water."
)
_N60 = (
    "N60 is N times the energy ratio over 60 and the factors of Youd and Idriss "
    "(2001), Table 2, for the borehole's diameter (the nearest of its three "
    "sizes) and for rod length (taken as the test's depth); no correction is made "
    "for a sampler without liners. The effective stress is taken at the setting "
    "spt_stress_depth_offset_m (0.3048 m by default) below the test's top, with "
    "the unit weights of the step's settings; a layer of the log runs from its "
    "top to the next layer's top."
)
_STAIRCASE = (
    "The profile is averaged as a staircase: each reading's velocity holds "
    "between the midpoints with its neighbours, the first from the surface "
    "(profile_top_m and largest_gap_m of each estimate say where its profile "
    "starts and its largest gap). Where a profile starts deeper than the setting "
    "max_profile_start_m or has a gap wider than max_profile_gap_m within the "
    "depth it averages to (the limits of vs30_run), the estimate would rest on "
    "that staircase over several metres "
    "and is not eligible; a run that raises the limits makes it, and it is less "
    "reliable."
)
_DEVIATION_OF_THE_PROFILE = (
    "The standard deviation of ln Vs30 is the profile's: the step's setting "
    "profile_ln_stddev (0.2 by default: the measurement uncertainty of Foster et "
    "al. 2019, not any correlation's own scatter)"
)
_DEVIATION_THROUGH_THE_RELATION = (
    f"{_DEVIATION_OF_THE_PROFILE}, carried through the slope of the relation and "
    "combined with the relation's own residual."
)

METHODS: tuple[Method, ...] = (
    Method(
        "mcgann_2015",
        CPT_TO_VS,
        "McGann C.R. et al. (2015). Soil Dynamics and Earthquake Engineering 75 "
        "(the journal paper, not seen); the correlation as its authors' report "
        "gives it: McGann C.R., Bradley B.A., Cubrinovski M., Taylor M.L., "
        "Wotherspoon L.M. (2014). Development and evaluation of CPT-Vs "
        "correlation for Canterbury New Zealand soils of the shallow Christchurch "
        "and Springston formations. Research Report 2014-01, Civil and Natural "
        "Resources Engineering, University of Canterbury.",
        THE_AUTHORS_REPORT,
        "Non-gravel Holocene soils of the Christchurch and Springston Formations, "
        "Canterbury, in their post-earthquake state (86 SCPTu sites). The data "
        "span an Ic of 1.15 to 3.5, a qc under 27 MPa and an fs under 0.36 MPa, at "
        "depths of 2 to 36 m, most under 16 m (Zhou et al. 2022, a secondary "
        "source).",
        "Checked against the authors' report (University of Canterbury Research "
        "Report 2014-01, eq. 4.10), not the journal paper. The exponent of fs is "
        "0.0832, as in the report; the authors' 2018 paper restates it as 0.083. "
        "Takes qc and fs as measured, and needs no pore pressure. Fitted to the "
        "non-gravel soils of Christchurch; applied here to every sounding.",
    ),
    Method(
        "mcgann_2018",
        CPT_TO_VS,
        "McGann C.R., Bradley B.A., Jeong S. (2018). Empirical correlation for "
        "estimating shear-wave velocity from cone penetration test data for Banks "
        "Peninsula loess soils in Canterbury, New Zealand. Journal of "
        "Geotechnical and Geoenvironmental Engineering 144(9): 04018054.",
        THE_PAPER,
        "Banks Peninsula loess: 26 SCPTu sites in the Port Hills. The authors "
        "recommend it where the QMAP geological map shows loess, and their "
        "general model elsewhere. The data span depths of about 2 to 30 m, a qc "
        "of about 1 to 30 MPa and an fs of about 0.005 to 0.5 MPa (read from the "
        "paper's Fig. 10).",
        "Eq. 6 of the paper. Takes qt, and qc where a reading has no pore "
        "pressure (the paper says the choice makes a negligible difference). "
        "Fitted to Banks Peninsula loess; applied here to every sounding, not "
        "chosen by geology.",
    ),
    Method(
        "andrus_2007_holocene",
        CPT_TO_VS,
        _ANDRUS_2007,
        THE_PAPER,
        "72 Holocene data pairs from California, South Carolina and Japan, with "
        "an Ic of 1.19 to 4.00, from seismic CPT readings deeper than 3 m; all at "
        "10 m or less (McGann et al. 2014, a secondary source).",
        "Eq. 5 of the paper, with the age scaling factor of 1 for Holocene soils. "
        f"{_ANDRUS_AGE} {_ANDRUS_IC} {_ANDRUS_QT} {_CONE_STRESS}",
    ),
    Method(
        "andrus_2007_pleistocene",
        CPT_TO_VS,
        _ANDRUS_2007,
        THE_PAPER,
        "Fitted to 185 Holocene and Pleistocene data pairs together; the factor "
        "1.12 is the paper's for Pleistocene soils. The Pleistocene data have an "
        "Ic of 1.16 to 3.25; 58 pairs lie above 10 m, 52 at 10 to 20 m and 3 "
        "below 20 m (McGann et al. 2014, a secondary source).",
        "Eq. 7 of the paper, with the scaling factor of 1.12 for Pleistocene "
        "soils: the fit to the Holocene and the Pleistocene data together, which "
        f"the paper prefers for Pleistocene deposits. {_ANDRUS_AGE} {_ANDRUS_IC} "
        f"{_ANDRUS_QT} {_CONE_STRESS}",
    ),
    Method(
        "andrus_2007_tertiary_cooper_marl",
        CPT_TO_VS,
        _ANDRUS_2007,
        THE_PAPER,
        "44 data pairs of the Cooper Marl (Ashley Formation) of Charleston, South "
        "Carolina, alone: a phosphatic limestone of 60 to 75 % calcium carbonate, "
        "with an Ic of 2.01 to 2.91. The authors say its large age factor is not "
        "typical of all Tertiary deposits.",
        f"Eq. 9 of the paper. {_ANDRUS_AGE} {_ANDRUS_QT} The Tertiary equation was "
        "fitted to the Cooper Marl alone.",
    ),
    Method(
        "robertson_2009",
        CPT_TO_VS,
        "Robertson P.K. (2009). Interpretation of cone penetration tests - a "
        "unified approach. Canadian Geotechnical Journal 46: 1337-1355.",
        THE_PAPER,
        "Mostly uncemented Holocene to Pleistocene soils: 1,035 data pairs from "
        "over 100 SCPT profiles at 22 Californian sites and published data, with "
        "a Qtn of 0.67 to 577, an Fr of 0.15 to 13.13 %, a Vs1 of 72 to 906 m/s "
        "and an effective stress of 19 to 580 kPa (Table 1).",
        "Eq. [9] with [8] and [11], the form the paper recommends. The normalised "
        "resistance and the soil behaviour type index are by the paper's eq. [5] "
        "to [7], iterated, with no limit on the stress normalisation (the paper "
        "has none). Needs pore pressure: a sounding with none gets no estimate by "
        f"it. {_CONE_STRESS}",
    ),
    Method(
        "hegazy_mayne_2006",
        CPT_TO_VS,
        "Hegazy Y.A., Mayne P.W. (2006). A global statistical correlation between "
        "shear wave velocity and cone penetration data. Site and Geomaterial "
        "Characterization (ASCE Geotechnical Special Publication 149), "
        "Proceedings of GeoShanghai 2006: 243-248.",
        THE_PAPER,
        "A global database of 73 sites: sands, clays, soil mixtures and mine "
        "tailings, with Vs by seismic cone, downhole, crosshole and surface-wave "
        "tests. No numeric limits are printed; the data span an Ic of about 0 to "
        "4 (the paper's Fig. 3).",
        "Eq. 6 of the paper, with its own normalised resistance (eq. 2a to 4): "
        "from qc, with the stress exponent chosen in steps (1; 0.5 where the index "
        "is under 2.6; 0.75 where the new index is over 2.6), and the stress "
        "factor limited at 1.7 at the second and third steps (Youd and Idriss "
        "2001). The first step has no limit, so the equation gives very large "
        "velocities within a centimetre or so of the surface; velocities outside "
        f"the step's bounds are not used. Needs no pore pressure. {_CONE_STRESS}",
    ),
    Method(
        "brandenberg_2010",
        SPT_TO_VS,
        "Brandenberg S.J., Bellana N., Shantz T. (2010). Shear wave velocity as "
        "function of standard penetration test resistance and vertical effective "
        "stress at California bridge sites. Soil Dynamics and Earthquake "
        "Engineering 30: 1026-1035. doi:10.1016/j.soildyn.2010.04.014. The same "
        "work as the authors' report: Brandenberg S.J., Bellana N., Shantz T. "
        "(2010). Shear wave velocity as function of standard penetration test "
        "resistance and vertical effective stress at Caltrans bridge sites. PEER "
        "Report 2010/03.",
        THE_PAPER,
        "Sand, silt and clay at Caltrans bridge sites in California: 911 data "
        "pairs, with Vs by suspension logging in the same borehole. The standard "
        "SPT sampler only; not for soft clays with an N60 under 3; too few gravel "
        "data to fit.",
        "Eq. 5 and Table 4 (p. 1030) of the paper, the same as eq. 4.1 and Table "
        "4.1 of the authors' PEER report 2010/03. The worked medians in the "
        "paper's text (p. 1031) do not follow from its own table, and the table "
        "is used. Three soil groups: every soil that is not sand or silt takes "
        "the clay coefficients (the report did not fit gravel, rock, peat or "
        "fill). The report says nothing of refusal: a refused test counts as the "
        "setting refused_test_n_value (50 by default), and any N is limited to "
        "the setting max_n_value (100 by default). A test with an N of 0 has no "
        "value by the equation, which takes ln N60: it is left out of the "
        "profile, which raises its Vs30 where the ground is very soft. "
        f"{_N60}",
    ),
    Method(
        "kwak_2015",
        SPT_TO_VS,
        "Kwak D.Y., Brandenberg S.J., Mikami A., Stewart J.P. (2015). Prediction "
        "equations for estimating shear-wave velocity from combined geotechnical "
        "and geomorphic indexes based on Japanese data set. Bulletin of the "
        "Seismological Society of America 105(4): 1919-1930. "
        "doi:10.1785/0120140326.",
        THE_PAPER,
        "Japanese K-NET sites: 16,845 data pairs at 1,102 sites, in boreholes 10 "
        "to 20 m deep with downhole Vs. Energy ratios assumed (67 % or 78 %), not "
        "measured. Separate models, for each of seven soil groups, for an N of 1 "
        "to under 50 and of 50 or more (refusal), and one model for all groups "
        "for an N of 0 (push), a case the paper met only within a few borings "
        "(p. 1922).",
        "Eq. 1 and Table 3 of the paper: seven soil groups (rock: sandstone, "
        "siltstone, basalt; gravel: gravel, cobbles, boulders; sand; silt; clay: "
        "clay, ash; organic: peat; fill: topsoil, asphalt, concrete), and for "
        "each a second row for an N of 50 or more, in which Vs does not depend on "
        "N; that split is the paper's own, not a setting. The row is chosen by "
        "the N as counted: a refused test counts as the setting "
        "refused_test_n_value (50 by default), and so takes the second row while "
        "that setting is 50 or more. A test with an N of 0, whose sampler sank "
        "with no blow (N = 0), takes the paper's model for that case (Table 4, "
        "one row for all groups), in which Vs depends on the effective stress "
        "alone, where the soil type that stands for it lets a sampler sink under "
        f"its own weight: {either(spt.SAMPLER_CAN_SINK)}, or a borehole without "
        f"a log (clay). Where it is {either(spt.SAMPLER_CANNOT_SINK)}, no "
        "sampler sinks under its own weight: the zero is taken as no count, and "
        "the test is left "
        "out of this correlation as of Brandenberg et al. (2010) "
        "(vs30_input.tests_with_n_zero_not_used). Fitted to Japanese K-NET "
        f"sites. {_N60}",
    ),
    Method(
        "direct",
        VS_TO_VS30,
        _BOORE_2004,
        THE_PAPER,
        "A profile that reaches 30 m: the average is the definition of Vs30, not "
        "a fit to data.",
        "The time-averaged velocity to 30 m (Boore 2004, eq. 1 and 2), only where "
        f"the profile reaches 30 m. {_STAIRCASE} {_DEVIATION_OF_THE_PROFILE}.",
    ),
    Method(
        "boore_2004",
        VS_TO_VS30,
        _BOORE_2004,
        THE_PAPER,
        "A profile whose deepest reading lies from 10 m to short of 30 m (a row of "
        "Table 2 for each whole metre). Fitted to 135 boreholes in California that "
        "reach at least 30 m; the formations near the surface are mostly "
        "Holocene, then Pleistocene, with a few sites of highly weathered "
        "Mesozoic rock (p. 594). The paper says that its analysis is dominated by "
        "NEHRP class C and D sites, that its methods might not work as well for "
        "class E or class B sites, and that they give the right Vs30 on average "
        "over many sites, not for any one site (p. 596).",
        "Table 2 (p. 594) of the paper, for a profile that reaches 10 m and not 30 "
        "m; the row of the whole metres of the profile's depth. The table, as that "
        "of Boore, Thompson and Cadet (2011), has been read against the paper "
        f"cell by cell. {_STAIRCASE} {_DEVIATION_THROUGH_THE_RELATION}",
    ),
    Method(
        "boore_2011",
        VS_TO_VS30,
        "Boore D.M., Thompson E.M., Cadet H. (2011). Regional correlations of "
        "VS30 and velocities averaged over depths less than and greater than 30 "
        "meters. Bulletin of the Seismological Society of America 101(6): "
        "3046-3059.",
        THE_PAPER,
        "A profile whose deepest reading lies from 5 m to short of 30 m (a row of "
        "Table 2 for each whole metre). Fitted to KiK-net profiles in Japan, "
        "without regard to site class, mostly on rock or rock-like sites. At NEHRP "
        "class E sites (Vs30 under 180 m/s) the Vs30 is lower than it predicts, by "
        "a factor of about 0.6 at 5 m and 0.7 at 10 m.",
        "Eq. 2 and Table 2 (p. 3051) of Boore, Thompson and Cadet (2011), for a "
        "profile that reaches 5 m and not 30 m. Fitted to Japanese KiK-net sites, "
        "mostly rock or rock-like; the paper says that the Vs30 of NEHRP class E "
        "sites (Vs30 under 180 m/s) is lower than it predicts, by a factor of "
        "about 0.6 at 5 m. From a profile of 200 m/s to 10 m it gives 331.0 m/s "
        "where Boore 2004 gives 257.2 m/s, about 29 % more: that is the package's "
        "own computation, not the paper's. For the stations of Japan's K-NET, "
        "mostly on soil, the authors prefer a weighting of the estimates by their "
        "equations and by those of Boore 2004 by the depth of the profile (p. "
        "3054): theirs alone at 10 m or less, Boore 2004's alone at 20 m, "
        "linearly between. The package does not weight them: it gives both, "
        "labelled. Neither is fitted to New Zealand. "
        f"{_STAIRCASE} {_DEVIATION_THROUGH_THE_RELATION}",
    ),
)
"""The methods: the CPT correlations, the SPT correlations and the Vs30
methods, each in the order the estimates give them."""

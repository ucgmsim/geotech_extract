"""Constants of the extraction code.

Nothing here depends on a run: the algorithm parameters a user may change
are in `geotech_extract.parameters`, and paths belong to a workspace.
"""

import enum

import numpy as np

# The file extensions each loader handles. The checks are case-insensitive.
FILE_EXTENSIONS = {
    "spreadsheets": [".xlsx", ".xls", ".csv", ".txt"],
    "ags": [".ags"],
    "nondata": [".pdf", ".cpt"],
}

# The standard column names of an extracted CPT trace, and what each holds
COLUMN_DESCRIPTIONS = {
    "Depth": "depth in m",
    "qc": "cone resistance (qc) in MPa",
    "fs": "sleeve friction (fs) in MPa",
    "u": "pore pressure (u2) in MPa",
    "swv": "s-wave velocity in m/s",
    "pwv": "p-wave velocity in m/s",
}

# The four columns every CPT trace must have
COLUMN_CPT_DATA_TYPES = np.array(list(COLUMN_DESCRIPTIONS.keys())[:4])

REQUIRED_NUMBER_OF_COLUMNS = 4


class NumOrText(enum.StrEnum):
    """Enumerations to describe or numeric or text data.

    Attributes
    ----------
    NUMERIC : enum.auto()
        Represents numeric cells.
    TEXT : enum.auto()
        Represents text cells.

    """

    NUMERIC = enum.auto()
    TEXT = enum.auto()


# The soil types that are read from a description. Only the names are used.
SOIL_TYPE_TO_ID = {
    "ASH": 1,
    "ASPHALT": 2,
    "BASALT": 3,
    "BOULDERS": 4,
    "CLAY": 5,
    "COBBLES": 6,
    "CONCRETE": 7,
    "GRAVEL": 8,
    "PEAT": 9,
    "SAND": 10,
    "SANDSTONE": 11,
    "SILT": 12,
    "SILTSTONE": 13,
    "TOPSOIL": 14,
}

# AGS ISPT column names used during extraction and output normalization.
ISPT_COLUMNS = [
    "ISPT_TOP",
    "ISPT_MAIN",
    "ISPT_NVAL",
    "ISPT_REP",
    "ISPT_WAT",
    "ISPT_ERAT",
]

DESIRED_ISPT_COLUMNS = [
    "Depth",
    "ISPT_MAIN",
    "ISPT_NVAL",
    "ISPT_REP",
    "ISPT_WAT",
    "ISPT_ERAT",
]

# Density keyword modifiers (ordered from most specific to least specific)
# Each tuple contains (regex_pattern, display_text)
# These modifiers can appear before density keywords to create compound phrases
DENSITY_MODIFIERS = [
    # Multi-word intensity modifiers (most specific)
    (r"very\s+high", "very high"),
    (r"very\s+low", "very low"),
    (r"very\s+well", "very well"),
    (r"very\s+poorly", "very poorly"),
    (r"medium\s+to\s+high", "medium to high"),
    (r"medium\s+to\s+low", "medium to low"),
    (r"medium\s+high", "medium high"),
    (r"loose\s+to\s+medium", "loose to medium"),
    (r"loose\s+to", "loose to"),
    (r"dense\s+to\s+very", "dense to very"),
    # Single-word intensity modifiers
    (r"very", "very"),
    (r"extremely", "extremely"),
    (r"highly", "highly"),
    (r"moderately", "moderately"),
    (r"slightly", "slightly"),
    (r"somewhat", "somewhat"),
    (r"quite", "quite"),
    (r"rather", "rather"),
    (r"fairly", "fairly"),
    (r"high", "high"),
    (r"medium", "medium"),
    (r"low", "low"),
    # Compaction/consolidation quality modifiers
    (r"well", "well"),
    (r"poorly", "poorly"),
    (r"strongly", "strongly"),
    (r"lightly", "lightly"),
    (r"heavily", "heavily"),
    (r"fully", "fully"),
    (r"partially", "partially"),
    (r"completely", "completely"),
    (r"incompletely", "incompletely"),
    (r"properly", "properly"),
    (r"improperly", "improperly"),
    (r"over", "over"),
    (r"under", "under"),
    # Packing/spacing modifiers
    (r"tightly", "tightly"),
    (r"loosely", "loosely"),
    (r"densely", "densely"),
    (r"sparsely", "sparsely"),
    (r"closely", "closely"),
    # Consistency/stiffness modifiers
    (r"firmly", "firmly"),
    (r"stiffly", "stiffly"),
    (r"softly", "softly"),
]

WATER_UNIT_WEIGHT_kN_m3 = 9.81

## The following constant was found to be added to all SPT depths in vs_calc with the following explanation:
# Spt testing driven a pile 18 inches into the ground in 3 incremental steps. the
# number of blows is ignored and only consider the total of the second and third increments. We interests
# in the vertical effective stress after second increments hence add 12 inches(0.3 m) on top of the start
# depth given
SPT_DEPTH_OFFSET_m = 0.3048

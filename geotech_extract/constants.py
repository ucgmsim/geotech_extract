"""Constants of the extraction code.

Nothing here depends on a run: the algorithm parameters a user may change
are in `geotech_extract.parameters`, and paths belong to a workspace.
"""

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

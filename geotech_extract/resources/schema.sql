-- An investigation record of a source: one upload to it, which may hold several tests.
CREATE TABLE record (
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer' AND record_id BETWEEN 10000001 AND 20000000),
    source TEXT NOT NULL CHECK (typeof(source) = 'text' AND length(source) > 0),
    source_record_id TEXT NOT NULL CHECK (typeof(source_record_id) = 'text' AND length(source_record_id) > 0),
    source_type TEXT NOT NULL CHECK (typeof(source_type) = 'text' AND length(source_type) > 0),
    investigation_name TEXT CHECK (investigation_name IS NULL OR (typeof(investigation_name) = 'text' AND length(investigation_name) > 0)),
    latitude REAL CHECK (latitude IS NULL OR (typeof(latitude) = 'real')),
    longitude REAL CHECK (longitude IS NULL OR (typeof(longitude) = 'real')),
    position_origin TEXT CHECK (position_origin IS NULL OR (typeof(position_origin) = 'text' AND length(position_origin) > 0 AND position_origin IN ('listed latitude and longitude', 'listed northing and easting'))),
    position_discrepancy_m REAL CHECK (position_discrepancy_m IS NULL OR (typeof(position_discrepancy_m) = 'real')),
    investigation_date TEXT CHECK (investigation_date IS NULL OR (typeof(investigation_date) = 'text' AND length(investigation_date) > 0 AND investigation_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')),
    source_created_at TEXT CHECK (source_created_at IS NULL OR (typeof(source_created_at) = 'text' AND length(source_created_at) > 0 AND source_created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    source_modified_at TEXT CHECK (source_modified_at IS NULL OR (typeof(source_modified_at) = 'text' AND length(source_modified_at) > 0 AND source_modified_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    source_status TEXT NOT NULL CHECK (typeof(source_status) = 'text' AND length(source_status) > 0 AND source_status IN ('listed', 'no longer listed')),
    merged_into_record_id INTEGER CHECK (merged_into_record_id IS NULL OR (typeof(merged_into_record_id) = 'integer')),
    PRIMARY KEY (record_id),
    UNIQUE (source, source_record_id),
    FOREIGN KEY (merged_into_record_id) REFERENCES record (record_id)
);

CREATE INDEX record_by_merged_into_record_id ON record (merged_into_record_id);

-- A sounding: one cone penetration test, with the values its files give beside the trace.
CREATE TABLE cpt (
    cpt_id INTEGER NOT NULL CHECK (typeof(cpt_id) = 'integer' AND cpt_id BETWEEN 20000001 AND 30000000),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    source_file TEXT NOT NULL CHECK (typeof(source_file) = 'text' AND length(source_file) > 0),
    source_sheet TEXT CHECK (source_sheet IS NULL OR (typeof(source_sheet) = 'text' AND length(source_sheet) > 0)),
    source_location TEXT CHECK (source_location IS NULL OR (typeof(source_location) = 'text' AND length(source_location) > 0)),
    trace_origin TEXT NOT NULL CHECK (typeof(trace_origin) = 'text' AND length(trace_origin) > 0 AND trace_origin IN ('file of the investigation', 'AGS file', 'AGS file digitised by the source')),
    min_depth_m REAL CHECK (min_depth_m IS NULL OR (typeof(min_depth_m) = 'real')),
    max_depth_m REAL CHECK (max_depth_m IS NULL OR (typeof(max_depth_m) = 'real')),
    reading_count INTEGER NOT NULL CHECK (typeof(reading_count) = 'integer'),
    measured_gwl_m REAL CHECK (measured_gwl_m IS NULL OR (typeof(measured_gwl_m) = 'real')),
    measured_gwl_kind TEXT CHECK (measured_gwl_kind IS NULL OR (typeof(measured_gwl_kind) = 'text' AND length(measured_gwl_kind) > 0 AND measured_gwl_kind IN ('measured', 'derived', 'stated'))),
    assumed_gwl_m REAL CHECK (assumed_gwl_m IS NULL OR (typeof(assumed_gwl_m) = 'real')),
    assumed_gwl_kind TEXT CHECK (assumed_gwl_kind IS NULL OR (typeof(assumed_gwl_kind) = 'text' AND length(assumed_gwl_kind) > 0 AND assumed_gwl_kind IN ('estimated', 'assumed'))),
    collapse_depth_m REAL CHECK (collapse_depth_m IS NULL OR (typeof(collapse_depth_m) = 'real')),
    predrill_depth_m REAL CHECK (predrill_depth_m IS NULL OR (typeof(predrill_depth_m) = 'real')),
    cone_area_ratio REAL CHECK (cone_area_ratio IS NULL OR (typeof(cone_area_ratio) = 'real')),
    termination_class TEXT CHECK (termination_class IS NULL OR (typeof(termination_class) = 'text' AND length(termination_class) > 0 AND termination_class IN ('target depth', 'tip resistance', 'total load or thrust', 'sleeve friction', 'inclination', 'anchor or reaction', 'rods', 'refusal', 'other', 'target depth not reached'))),
    termination_as_written TEXT CHECK (termination_as_written IS NULL OR (typeof(termination_as_written) = 'text' AND length(termination_as_written) > 0)),
    PRIMARY KEY (cpt_id),
    FOREIGN KEY (record_id) REFERENCES record (record_id)
);

CREATE INDEX cpt_by_record_id ON cpt (record_id);

-- One reading of a sounding's trace.
CREATE TABLE cpt_reading (
    cpt_id INTEGER NOT NULL CHECK (typeof(cpt_id) = 'integer'),
    reading_number INTEGER NOT NULL CHECK (typeof(reading_number) = 'integer'),
    depth_m REAL NOT NULL CHECK (typeof(depth_m) = 'real'),
    qc_mpa REAL CHECK (qc_mpa IS NULL OR (typeof(qc_mpa) = 'real')),
    fs_mpa REAL CHECK (fs_mpa IS NULL OR (typeof(fs_mpa) = 'real')),
    u2_mpa REAL CHECK (u2_mpa IS NULL OR (typeof(u2_mpa) = 'real')),
    PRIMARY KEY (cpt_id, reading_number),
    FOREIGN KEY (cpt_id) REFERENCES cpt (cpt_id)
) WITHOUT ROWID;

-- How the trace of a sounding was read from its file.
CREATE TABLE cpt_trace_source (
    cpt_id INTEGER NOT NULL CHECK (typeof(cpt_id) = 'integer'),
    depth_header_as_written TEXT CHECK (depth_header_as_written IS NULL OR (typeof(depth_header_as_written) = 'text' AND length(depth_header_as_written) > 0)),
    depth_unit_stated TEXT CHECK (depth_unit_stated IS NULL OR (typeof(depth_unit_stated) = 'text' AND length(depth_unit_stated) > 0)),
    depth_factor REAL CHECK (depth_factor IS NULL OR (typeof(depth_factor) = 'real')),
    qc_header_as_written TEXT CHECK (qc_header_as_written IS NULL OR (typeof(qc_header_as_written) = 'text' AND length(qc_header_as_written) > 0)),
    qc_unit_stated TEXT CHECK (qc_unit_stated IS NULL OR (typeof(qc_unit_stated) = 'text' AND length(qc_unit_stated) > 0)),
    qc_factor REAL CHECK (qc_factor IS NULL OR (typeof(qc_factor) = 'real')),
    fs_header_as_written TEXT CHECK (fs_header_as_written IS NULL OR (typeof(fs_header_as_written) = 'text' AND length(fs_header_as_written) > 0)),
    fs_unit_stated TEXT CHECK (fs_unit_stated IS NULL OR (typeof(fs_unit_stated) = 'text' AND length(fs_unit_stated) > 0)),
    fs_factor REAL CHECK (fs_factor IS NULL OR (typeof(fs_factor) = 'real')),
    u2_header_as_written TEXT CHECK (u2_header_as_written IS NULL OR (typeof(u2_header_as_written) = 'text' AND length(u2_header_as_written) > 0)),
    u2_unit_stated TEXT CHECK (u2_unit_stated IS NULL OR (typeof(u2_unit_stated) = 'text' AND length(u2_unit_stated) > 0)),
    u2_factor REAL CHECK (u2_factor IS NULL OR (typeof(u2_factor) = 'real')),
    stated_conversions TEXT CHECK (stated_conversions IS NULL OR (typeof(stated_conversions) = 'text' AND length(stated_conversions) > 0)),
    judged_conversions TEXT CHECK (judged_conversions IS NULL OR (typeof(judged_conversions) = 'text' AND length(judged_conversions) > 0)),
    reader_marks TEXT CHECK (reader_marks IS NULL OR (typeof(reader_marks) = 'text' AND length(reader_marks) > 0)),
    PRIMARY KEY (cpt_id),
    FOREIGN KEY (cpt_id) REFERENCES cpt (cpt_id)
);

-- A borehole: its standard penetration tests and the layers of its log.
CREATE TABLE borehole (
    borehole_id INTEGER NOT NULL CHECK (typeof(borehole_id) = 'integer' AND borehole_id BETWEEN 30000001 AND 40000000),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    source_file TEXT NOT NULL CHECK (typeof(source_file) = 'text' AND length(source_file) > 0),
    source_file_kind TEXT NOT NULL CHECK (typeof(source_file_kind) = 'text' AND length(source_file_kind) > 0 AND source_file_kind IN ('AGS', 'PDF')),
    spt_source_file TEXT CHECK (spt_source_file IS NULL OR (typeof(spt_source_file) = 'text' AND length(spt_source_file) > 0)),
    soil_source_file TEXT CHECK (soil_source_file IS NULL OR (typeof(soil_source_file) = 'text' AND length(soil_source_file) > 0)),
    hammer_efficiency_percent REAL CHECK (hammer_efficiency_percent IS NULL OR (typeof(hammer_efficiency_percent) = 'real')),
    measured_gwl_m REAL CHECK (measured_gwl_m IS NULL OR (typeof(measured_gwl_m) = 'real')),
    borehole_diameter_mm REAL CHECK (borehole_diameter_mm IS NULL OR (typeof(borehole_diameter_mm) = 'real')),
    casing_diameter_mm REAL CHECK (casing_diameter_mm IS NULL OR (typeof(casing_diameter_mm) = 'real')),
    PRIMARY KEY (borehole_id),
    FOREIGN KEY (record_id) REFERENCES record (record_id)
);

CREATE INDEX borehole_by_record_id ON borehole (record_id);

-- One standard penetration test of a borehole.
CREATE TABLE spt_test (
    borehole_id INTEGER NOT NULL CHECK (typeof(borehole_id) = 'integer'),
    test_number INTEGER NOT NULL CHECK (typeof(test_number) = 'integer'),
    depth_m REAL NOT NULL CHECK (typeof(depth_m) = 'real'),
    n_value INTEGER CHECK (n_value IS NULL OR (typeof(n_value) = 'integer')),
    refusal TEXT CHECK (refusal IS NULL OR (typeof(refusal) = 'text' AND length(refusal) > 0 AND refusal IN ('in the seating drive', 'in the main drive', 'reported'))),
    main_drive_blows INTEGER CHECK (main_drive_blows IS NULL OR (typeof(main_drive_blows) = 'integer')),
    main_drive_penetration_mm REAL CHECK (main_drive_penetration_mm IS NULL OR (typeof(main_drive_penetration_mm) = 'real')),
    main_as_written TEXT CHECK (main_as_written IS NULL OR (typeof(main_as_written) = 'text' AND length(main_as_written) > 0)),
    nval_as_written TEXT CHECK (nval_as_written IS NULL OR (typeof(nval_as_written) = 'text' AND length(nval_as_written) > 0)),
    reported_as_written TEXT CHECK (reported_as_written IS NULL OR (typeof(reported_as_written) = 'text' AND length(reported_as_written) > 0)),
    hammer_efficiency_percent REAL CHECK (hammer_efficiency_percent IS NULL OR (typeof(hammer_efficiency_percent) = 'real')),
    CHECK (n_value IS NULL OR refusal IS NULL),
    PRIMARY KEY (borehole_id, test_number),
    FOREIGN KEY (borehole_id) REFERENCES borehole (borehole_id)
) WITHOUT ROWID;

-- One layer of a borehole's log.
CREATE TABLE soil_layer (
    borehole_id INTEGER NOT NULL CHECK (typeof(borehole_id) = 'integer'),
    layer_number INTEGER NOT NULL CHECK (typeof(layer_number) = 'integer'),
    top_depth_m REAL NOT NULL CHECK (typeof(top_depth_m) = 'real'),
    bottom_depth_m REAL CHECK (bottom_depth_m IS NULL OR (typeof(bottom_depth_m) = 'real')),
    PRIMARY KEY (borehole_id, layer_number),
    FOREIGN KEY (borehole_id) REFERENCES borehole (borehole_id)
) WITHOUT ROWID;

-- A soil type that the log names for a layer; a layer can have several.
CREATE TABLE soil_layer_type (
    borehole_id INTEGER NOT NULL CHECK (typeof(borehole_id) = 'integer'),
    layer_number INTEGER NOT NULL CHECK (typeof(layer_number) = 'integer'),
    soil_type TEXT NOT NULL CHECK (typeof(soil_type) = 'text' AND length(soil_type) > 0 AND soil_type IN ('ash', 'asphalt', 'basalt', 'boulders', 'clay', 'cobbles', 'concrete', 'gravel', 'peat', 'sand', 'sandstone', 'silt', 'siltstone', 'topsoil')),
    PRIMARY KEY (borehole_id, layer_number, soil_type),
    FOREIGN KEY (borehole_id, layer_number) REFERENCES soil_layer (borehole_id, layer_number)
) WITHOUT ROWID;

-- A term of density or consistency that a borehole's log gives for a stretch; a stretch with several terms has a row for each. A term pairs with the soil layer of the same borehole_id, top_depth_m and bottom_depth_m (bottom_depth_m IS bottom_depth_m, as both may be empty), with both where the log describes the stretch twice; a stretch for which no soil type was read has none.
CREATE TABLE density_layer (
    borehole_id INTEGER NOT NULL CHECK (typeof(borehole_id) = 'integer'),
    layer_number INTEGER NOT NULL CHECK (typeof(layer_number) = 'integer'),
    top_depth_m REAL NOT NULL CHECK (typeof(top_depth_m) = 'real'),
    bottom_depth_m REAL CHECK (bottom_depth_m IS NULL OR (typeof(bottom_depth_m) = 'real')),
    density_term TEXT CHECK (density_term IS NULL OR (typeof(density_term) = 'text' AND length(density_term) > 0)),
    PRIMARY KEY (borehole_id, layer_number),
    FOREIGN KEY (borehole_id) REFERENCES borehole (borehole_id)
) WITHOUT ROWID;

-- A measured profile of wave velocity: the velocity of one wave from one column of one sheet, or from one test of an AGS file.
CREATE TABLE velocity_profile (
    velocity_profile_id INTEGER NOT NULL CHECK (typeof(velocity_profile_id) = 'integer' AND velocity_profile_id BETWEEN 40000001 AND 50000000),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    wave_type TEXT NOT NULL CHECK (typeof(wave_type) = 'text' AND length(wave_type) > 0 AND wave_type IN ('S', 'P')),
    depth_kind TEXT NOT NULL CHECK (typeof(depth_kind) = 'text' AND length(depth_kind) > 0 AND depth_kind IN ('interval', 'point')),
    sounding_match TEXT NOT NULL CHECK (typeof(sounding_match) = 'text' AND length(sounding_match) > 0 AND sounding_match IN ('matched', 'only', 'unmatched')),
    source_file TEXT NOT NULL CHECK (typeof(source_file) = 'text' AND length(source_file) > 0),
    source_sheet TEXT CHECK (source_sheet IS NULL OR (typeof(source_sheet) = 'text' AND length(source_sheet) > 0)),
    source_column TEXT NOT NULL CHECK (typeof(source_column) = 'text' AND length(source_column) > 0),
    source_location TEXT CHECK (source_location IS NULL OR (typeof(source_location) = 'text' AND length(source_location) > 0)),
    source_kind TEXT NOT NULL CHECK (typeof(source_kind) = 'text' AND length(source_kind) > 0 AND source_kind IN ('file of the investigation', 'AGS file')),
    test_comment TEXT CHECK (test_comment IS NULL OR (typeof(test_comment) = 'text' AND length(test_comment) > 0)),
    PRIMARY KEY (velocity_profile_id),
    FOREIGN KEY (record_id) REFERENCES record (record_id)
);

CREATE INDEX velocity_profile_by_record_id ON velocity_profile (record_id);

-- One reading of a velocity profile.
CREATE TABLE velocity_reading (
    velocity_profile_id INTEGER NOT NULL CHECK (typeof(velocity_profile_id) = 'integer'),
    reading_number INTEGER NOT NULL CHECK (typeof(reading_number) = 'integer'),
    top_depth_m REAL CHECK (top_depth_m IS NULL OR (typeof(top_depth_m) = 'real')),
    bottom_depth_m REAL CHECK (bottom_depth_m IS NULL OR (typeof(bottom_depth_m) = 'real')),
    depth_m REAL CHECK (depth_m IS NULL OR (typeof(depth_m) = 'real')),
    velocity_m_per_s REAL NOT NULL CHECK (typeof(velocity_m_per_s) = 'real'),
    lower_bound_m_per_s REAL CHECK (lower_bound_m_per_s IS NULL OR (typeof(lower_bound_m_per_s) = 'real')),
    upper_bound_m_per_s REAL CHECK (upper_bound_m_per_s IS NULL OR (typeof(upper_bound_m_per_s) = 'real')),
    PRIMARY KEY (velocity_profile_id, reading_number),
    FOREIGN KEY (velocity_profile_id) REFERENCES velocity_profile (velocity_profile_id)
) WITHOUT ROWID;

-- A flat dilatometer test: the readings of one push of the blade, with the values its file gives beside them.
CREATE TABLE dilatometer (
    dilatometer_id INTEGER NOT NULL CHECK (typeof(dilatometer_id) = 'integer' AND dilatometer_id BETWEEN 50000001 AND 60000000),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    sounding_match TEXT NOT NULL CHECK (typeof(sounding_match) = 'text' AND length(sounding_match) > 0 AND sounding_match IN ('matched', 'only', 'unmatched')),
    source_file TEXT NOT NULL CHECK (typeof(source_file) = 'text' AND length(source_file) > 0),
    source_sheet TEXT CHECK (source_sheet IS NULL OR (typeof(source_sheet) = 'text' AND length(source_sheet) > 0)),
    test_name TEXT CHECK (test_name IS NULL OR (typeof(test_name) = 'text' AND length(test_name) > 0)),
    push TEXT CHECK (push IS NULL OR (typeof(push) = 'text' AND length(push) > 0)),
    source_kind TEXT NOT NULL CHECK (typeof(source_kind) = 'text' AND length(source_kind) > 0 AND source_kind IN ('file of the investigation', 'AGS file')),
    membrane_calibration_a_kpa REAL CHECK (membrane_calibration_a_kpa IS NULL OR (typeof(membrane_calibration_a_kpa) = 'real')),
    membrane_calibration_b_kpa REAL CHECK (membrane_calibration_b_kpa IS NULL OR (typeof(membrane_calibration_b_kpa) = 'real')),
    test_comment TEXT CHECK (test_comment IS NULL OR (typeof(test_comment) = 'text' AND length(test_comment) > 0)),
    reader_marks TEXT CHECK (reader_marks IS NULL OR (typeof(reader_marks) = 'text' AND length(reader_marks) > 0)),
    measured_gwl_m REAL CHECK (measured_gwl_m IS NULL OR (typeof(measured_gwl_m) = 'real')),
    measured_gwl_kind TEXT CHECK (measured_gwl_kind IS NULL OR (typeof(measured_gwl_kind) = 'text' AND length(measured_gwl_kind) > 0 AND measured_gwl_kind IN ('measured', 'derived', 'stated'))),
    assumed_gwl_m REAL CHECK (assumed_gwl_m IS NULL OR (typeof(assumed_gwl_m) = 'real')),
    assumed_gwl_kind TEXT CHECK (assumed_gwl_kind IS NULL OR (typeof(assumed_gwl_kind) = 'text' AND length(assumed_gwl_kind) > 0 AND assumed_gwl_kind IN ('estimated', 'assumed'))),
    collapse_depth_m REAL CHECK (collapse_depth_m IS NULL OR (typeof(collapse_depth_m) = 'real')),
    predrill_depth_m REAL CHECK (predrill_depth_m IS NULL OR (typeof(predrill_depth_m) = 'real')),
    PRIMARY KEY (dilatometer_id),
    FOREIGN KEY (record_id) REFERENCES record (record_id)
);

CREATE INDEX dilatometer_by_record_id ON dilatometer (record_id);

-- One reading of a dilatometer test: what was read at one depth, and the pressures the file corrects it to.
CREATE TABLE dilatometer_reading (
    dilatometer_id INTEGER NOT NULL CHECK (typeof(dilatometer_id) = 'integer'),
    reading_number INTEGER NOT NULL CHECK (typeof(reading_number) = 'integer'),
    depth_m REAL NOT NULL CHECK (typeof(depth_m) = 'real'),
    a_kpa REAL CHECK (a_kpa IS NULL OR (typeof(a_kpa) = 'real')),
    b_kpa REAL CHECK (b_kpa IS NULL OR (typeof(b_kpa) = 'real')),
    c_kpa REAL CHECK (c_kpa IS NULL OR (typeof(c_kpa) = 'real')),
    p0_kpa REAL CHECK (p0_kpa IS NULL OR (typeof(p0_kpa) = 'real')),
    p1_kpa REAL CHECK (p1_kpa IS NULL OR (typeof(p1_kpa) = 'real')),
    p2_kpa REAL CHECK (p2_kpa IS NULL OR (typeof(p2_kpa) = 'real')),
    PRIMARY KEY (dilatometer_id, reading_number),
    FOREIGN KEY (dilatometer_id) REFERENCES dilatometer (dilatometer_id)
) WITHOUT ROWID;

-- A value that a reader found beside a test, whether or not it became the value of the test.
CREATE TABLE finding (
    finding_id INTEGER NOT NULL CHECK (typeof(finding_id) = 'integer'),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    test_kind TEXT NOT NULL CHECK (typeof(test_kind) = 'text' AND length(test_kind) > 0 AND test_kind IN ('cpt', 'borehole', 'dilatometer')),
    source_file TEXT NOT NULL CHECK (typeof(source_file) = 'text' AND length(source_file) > 0),
    source_sheet TEXT CHECK (source_sheet IS NULL OR (typeof(source_sheet) = 'text' AND length(source_sheet) > 0)),
    label_row INTEGER CHECK (label_row IS NULL OR (typeof(label_row) = 'integer')),
    label_column INTEGER CHECK (label_column IS NULL OR (typeof(label_column) = 'integer')),
    quantity TEXT NOT NULL CHECK (typeof(quantity) = 'text' AND length(quantity) > 0 AND quantity IN ('groundwater level', 'collapse depth', 'predrill depth', 'cone area ratio', 'termination reason', 'hammer efficiency')),
    value REAL CHECK (value IS NULL OR (typeof(value) = 'real')),
    kind TEXT NOT NULL CHECK (typeof(kind) = 'text' AND length(kind) > 0 AND kind IN ('measured', 'derived', 'stated', 'estimated', 'assumed', 'not encountered', 'not given', 'refused', 'target depth', 'tip resistance', 'total load or thrust', 'sleeve friction', 'inclination', 'anchor or reaction', 'rods', 'refusal', 'other', 'target depth not reached')),
    label_as_written TEXT CHECK (label_as_written IS NULL OR (typeof(label_as_written) = 'text' AND length(label_as_written) > 0)),
    value_as_written TEXT CHECK (value_as_written IS NULL OR (typeof(value_as_written) = 'text' AND length(value_as_written) > 0)),
    note TEXT CHECK (note IS NULL OR (typeof(note) = 'text' AND length(note) > 0)),
    PRIMARY KEY (finding_id),
    FOREIGN KEY (record_id) REFERENCES record (record_id)
);

CREATE INDEX finding_by_record_id ON finding (record_id);

-- The finding that gave a value of a test: one finding can give its value to several tests of a record.
CREATE TABLE value_source (
    test_kind TEXT NOT NULL CHECK (typeof(test_kind) = 'text' AND length(test_kind) > 0 AND test_kind IN ('cpt', 'borehole', 'dilatometer')),
    test_id INTEGER NOT NULL CHECK (typeof(test_id) = 'integer'),
    finding_id INTEGER NOT NULL CHECK (typeof(finding_id) = 'integer'),
    quantity TEXT NOT NULL CHECK (typeof(quantity) = 'text' AND length(quantity) > 0 AND quantity IN ('groundwater level', 'collapse depth', 'predrill depth', 'cone area ratio', 'termination reason', 'hammer efficiency')),
    PRIMARY KEY (test_kind, test_id, finding_id),
    FOREIGN KEY (finding_id) REFERENCES finding (finding_id)
) WITHOUT ROWID;

CREATE INDEX value_source_by_finding_id ON value_source (finding_id);

-- The run that made the curated database from its companion.
CREATE TABLE curation_run (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer'),
    started_at TEXT NOT NULL CHECK (typeof(started_at) = 'text' AND length(started_at) > 0 AND started_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    finished_at TEXT CHECK (finished_at IS NULL OR (typeof(finished_at) = 'text' AND length(finished_at) > 0 AND finished_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    package_version TEXT NOT NULL CHECK (typeof(package_version) = 'text' AND length(package_version) > 0),
    git_commit TEXT NOT NULL CHECK (typeof(git_commit) = 'text' AND length(git_commit) > 0),
    settings TEXT NOT NULL CHECK (typeof(settings) = 'text' AND length(settings) > 0),
    PRIMARY KEY (run_id)
);

-- A record whose tests another record now holds, because the two hold the same test.
CREATE TABLE merged_record (
    merged_record_id INTEGER NOT NULL CHECK (typeof(merged_record_id) = 'integer'),
    into_record_id INTEGER NOT NULL CHECK (typeof(into_record_id) = 'integer'),
    rule TEXT NOT NULL CHECK (typeof(rule) = 'text' AND length(rule) > 0 AND rule IN ('identical readings', 'near-identical readings')),
    distance_m REAL CHECK (distance_m IS NULL OR (typeof(distance_m) = 'real')),
    evidence TEXT CHECK (evidence IS NULL OR (typeof(evidence) = 'text' AND length(evidence) > 0)),
    PRIMARY KEY (merged_record_id),
    FOREIGN KEY (merged_record_id) REFERENCES record (record_id),
    FOREIGN KEY (into_record_id) REFERENCES record (record_id)
);

CREATE INDEX merged_record_by_into_record_id ON merged_record (into_record_id);

-- A reading that is not a row of its own, because another reading stands for the same test.
CREATE TABLE merged_test (
    test_kind TEXT NOT NULL CHECK (typeof(test_kind) = 'text' AND length(test_kind) > 0 AND test_kind IN ('cpt', 'borehole', 'velocity_profile', 'dilatometer')),
    merged_test_id INTEGER NOT NULL CHECK (typeof(merged_test_id) = 'integer'),
    into_test_id INTEGER NOT NULL CHECK (typeof(into_test_id) = 'integer'),
    rule TEXT NOT NULL CHECK (typeof(rule) = 'text' AND length(rule) > 0 AND rule IN ('same sounding in one record', 'AGS and PDF of one borehole', 'same test in a merged record', 'same profile in one record', 'same dilatometer test in one record')),
    evidence TEXT CHECK (evidence IS NULL OR (typeof(evidence) = 'text' AND length(evidence) > 0)),
    PRIMARY KEY (test_kind, merged_test_id)
) WITHOUT ROWID;

CREATE INDEX merged_test_by_test_kind_and_into_test_id ON merged_test (test_kind, into_test_id);

-- A reading that was left out of the curated database for a fault of its data.
CREATE TABLE rejected_test (
    test_kind TEXT NOT NULL CHECK (typeof(test_kind) = 'text' AND length(test_kind) > 0 AND test_kind IN ('cpt', 'borehole', 'velocity_profile', 'dilatometer')),
    test_id INTEGER NOT NULL CHECK (typeof(test_id) = 'integer'),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    reason TEXT NOT NULL CHECK (typeof(reason) = 'text' AND length(reason) > 0 AND reason IN ('constant column')),
    detail TEXT CHECK (detail IS NULL OR (typeof(detail) = 'text' AND length(detail) > 0)),
    PRIMARY KEY (test_kind, test_id)
) WITHOUT ROWID;

CREATE INDEX rejected_test_by_record_id ON rejected_test (record_id);

-- A record that has no row in the curated database, because every one of its readings was left out.
CREATE TABLE rejected_record (
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    reason TEXT NOT NULL CHECK (typeof(reason) = 'text' AND length(reason) > 0 AND reason IN ('every test rejected')),
    tests_rejected INTEGER NOT NULL CHECK (typeof(tests_rejected) = 'integer'),
    PRIMARY KEY (record_id)
);

-- A channel of a sounding that the curated database holds empty, because every reading of it had one value: it was not measured.
CREATE TABLE emptied_channel (
    cpt_id INTEGER NOT NULL CHECK (typeof(cpt_id) = 'integer'),
    channel TEXT NOT NULL CHECK (typeof(channel) = 'text' AND length(channel) > 0 AND channel IN ('pore pressure')),
    constant_value_mpa REAL NOT NULL CHECK (typeof(constant_value_mpa) = 'real'),
    reading_count INTEGER NOT NULL CHECK (typeof(reading_count) = 'integer'),
    PRIMARY KEY (cpt_id, channel),
    FOREIGN KEY (cpt_id) REFERENCES cpt (cpt_id)
) WITHOUT ROWID;

-- The names of the place of a record, as the boundary files that the build was given write them (those of Land Information New Zealand for the records of New Zealand).
CREATE TABLE record_place_name (
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    region TEXT CHECK (region IS NULL OR (typeof(region) = 'text' AND length(region) > 0)),
    district TEXT CHECK (district IS NULL OR (typeof(district) = 'text' AND length(district) > 0)),
    city TEXT CHECK (city IS NULL OR (typeof(city) = 'text' AND length(city) > 0)),
    suburb TEXT CHECK (suburb IS NULL OR (typeof(suburb) = 'text' AND length(suburb) > 0)),
    PRIMARY KEY (record_id)
);

-- A model of which this database holds the value at each record.
CREATE TABLE model (
    model TEXT NOT NULL CHECK (typeof(model) = 'text' AND length(model) > 0),
    quantity TEXT NOT NULL CHECK (typeof(quantity) = 'text' AND length(quantity) > 0 AND quantity IN ('groundwater depth', 'standard deviation of the groundwater depth', 'Vs30', 'standard deviation of ln Vs30')),
    unit TEXT CHECK (unit IS NULL OR (typeof(unit) = 'text' AND length(unit) > 0)),
    citation TEXT CHECK (citation IS NULL OR (typeof(citation) = 'text' AND length(citation) > 0)),
    raster_file TEXT NOT NULL CHECK (typeof(raster_file) = 'text' AND length(raster_file) > 0),
    raster_sha256 TEXT NOT NULL CHECK (typeof(raster_sha256) = 'text' AND length(raster_sha256) > 0),
    PRIMARY KEY (model)
);

-- The value of a model at the place of a record.
CREATE TABLE record_model_value (
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    model TEXT NOT NULL CHECK (typeof(model) = 'text' AND length(model) > 0),
    value REAL NOT NULL CHECK (typeof(value) = 'real'),
    PRIMARY KEY (record_id, model),
    FOREIGN KEY (model) REFERENCES model (model)
) WITHOUT ROWID;

-- An id that an earlier build gave to a record or a reading that is not in this build.
CREATE TABLE retired_id (
    kind TEXT NOT NULL CHECK (typeof(kind) = 'text' AND length(kind) > 0 AND kind IN ('record', 'cpt', 'borehole', 'velocity_profile', 'dilatometer')),
    id INTEGER NOT NULL CHECK (typeof(id) = 'integer'),
    record_id INTEGER CHECK (record_id IS NULL OR (typeof(record_id) = 'integer')),
    was TEXT NOT NULL CHECK (typeof(was) = 'text' AND length(was) > 0),
    last_build_id TEXT NOT NULL CHECK (typeof(last_build_id) = 'text' AND length(last_build_id) > 0),
    reason TEXT NOT NULL CHECK (typeof(reason) = 'text' AND length(reason) > 0 AND reason IN ('reading not in this build', 'record superseded at the source')),
    PRIMARY KEY (kind, id)
) WITHOUT ROWID;

-- Every id ever given, with what it was given to: a copy of the registry from which the next build numbers.
CREATE TABLE id_registry (
    kind TEXT NOT NULL CHECK (typeof(kind) = 'text' AND length(kind) > 0 AND kind IN ('record', 'cpt', 'borehole', 'velocity_profile', 'dilatometer')),
    id INTEGER NOT NULL CHECK (typeof(id) = 'integer'),
    source TEXT NOT NULL CHECK (typeof(source) = 'text' AND length(source) > 0),
    source_record_id TEXT NOT NULL CHECK (typeof(source_record_id) = 'text' AND length(source_record_id) > 0),
    source_created_at TEXT CHECK (source_created_at IS NULL OR (typeof(source_created_at) = 'text' AND length(source_created_at) > 0 AND source_created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    reading_key TEXT NOT NULL CHECK (typeof(reading_key) = 'text' AND length(reading_key) > 0),
    fingerprint TEXT CHECK (fingerprint IS NULL OR (typeof(fingerprint) = 'text' AND length(fingerprint) > 0)),
    first_build_id TEXT NOT NULL CHECK (typeof(first_build_id) = 'text' AND length(first_build_id) > 0),
    last_build_id TEXT NOT NULL CHECK (typeof(last_build_id) = 'text' AND length(last_build_id) > 0),
    PRIMARY KEY (kind, id)
) WITHOUT ROWID;

-- What this database is and how it was built: one row.
CREATE TABLE build_info (
    build_id TEXT NOT NULL CHECK (typeof(build_id) = 'text' AND length(build_id) > 0),
    role TEXT NOT NULL CHECK (typeof(role) = 'text' AND length(role) > 0 AND role IN ('as extracted', 'curated', 'site context', 'combined')),
    schema_version INTEGER NOT NULL CHECK (typeof(schema_version) = 'integer'),
    package_version TEXT NOT NULL CHECK (typeof(package_version) = 'text' AND length(package_version) > 0),
    git_commit TEXT NOT NULL CHECK (typeof(git_commit) = 'text' AND length(git_commit) > 0),
    built_at TEXT NOT NULL CHECK (typeof(built_at) = 'text' AND length(built_at) > 0 AND built_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    catalog TEXT NOT NULL CHECK (typeof(catalog) = 'text' AND length(catalog) > 0),
    settings TEXT NOT NULL CHECK (typeof(settings) = 'text' AND length(settings) > 0),
    PRIMARY KEY (build_id)
);

-- Every column of the database, with its unit and what it holds.
CREATE TABLE data_dictionary (
    table_name TEXT NOT NULL CHECK (typeof(table_name) = 'text' AND length(table_name) > 0),
    column_name TEXT NOT NULL CHECK (typeof(column_name) = 'text' AND length(column_name) > 0),
    declared_type TEXT NOT NULL CHECK (typeof(declared_type) = 'text' AND length(declared_type) > 0),
    unit TEXT CHECK (unit IS NULL OR (typeof(unit) = 'text' AND length(unit) > 0)),
    description TEXT NOT NULL CHECK (typeof(description) = 'text' AND length(description) > 0),
    PRIMARY KEY (table_name, column_name)
) WITHOUT ROWID;

-- Every word of every closed set of words, with its meaning.
CREATE TABLE vocabulary (
    table_name TEXT NOT NULL CHECK (typeof(table_name) = 'text' AND length(table_name) > 0),
    column_name TEXT NOT NULL CHECK (typeof(column_name) = 'text' AND length(column_name) > 0),
    word TEXT NOT NULL CHECK (typeof(word) = 'text' AND length(word) > 0),
    meaning TEXT NOT NULL CHECK (typeof(meaning) = 'text' AND length(meaning) > 0),
    PRIMARY KEY (table_name, column_name, word)
) WITHOUT ROWID;

-- The value of every model at each record, one column for each model.
CREATE VIEW record_model_values AS
SELECT
    record_id,
    max(CASE WHEN model = 'westerhoff_2018_gwl' THEN value END) AS westerhoff_2018_gwl,
    max(CASE WHEN model = 'nlm_2025_gwl' THEN value END) AS nlm_2025_gwl,
    max(CASE WHEN model = 'nlm_2025_gwl_stddev' THEN value END) AS nlm_2025_gwl_stddev,
    max(CASE WHEN model = 'foster_2019_vs30' THEN value END) AS foster_2019_vs30,
    max(CASE WHEN model = 'foster_2019_vs30_stddev' THEN value END) AS foster_2019_vs30_stddev
FROM record_model_value
GROUP BY record_id;

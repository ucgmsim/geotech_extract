"""Choose a fixed, representative sample of records for equivalence runs."""

import argparse
import csv
import math
import random
import re
import sqlite3
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path

import pandas as pd
import yaml

SEED = 20261112
CPT_FRACTION = 0.05
BOREHOLE_FRACTION = 0.05
MINIMUM_PER_STRATUM = 5
# Records singled out during the audit of the old code and its outputs.
ALWAYS_INCLUDE = frozenset(
    {3, 16, 1327, 6011, 10327, 142740, 152044, 218101, 229775, 229822}
)

_DATA_EXTENSIONS = frozenset({"xls", "xlsx", "csv", "txt", "ags", "pdf"})
HASH_PAIRS_PER_TYPE = 150
_RECORD_TOKEN = re.compile(r"\b(?:CPT|SCPT|BH|Borehole)_(\d+)")
# "NZGD ID 215925", "NZGD IDs 31205, 97660", "nzgd_id = 187732", "nzgd_ids = [218101]"
_RECORD_LIST = re.compile(r"(?:\bNZGD IDs?|nzgd_ids? =) \[?((?:\d+(?:, )?)+)")


def signature(record_dir: Path) -> str:
    """Summarise which kinds of data file a record folder holds."""
    present = {
        path.suffix.lower().lstrip(".")
        for path in record_dir.iterdir()
        if path.is_file()
    }
    return "+".join(sorted(present & _DATA_EXTENSIONS)) or "none"


def ids_mentioned_in_code(root: Path) -> set[int]:
    """Collect the record numbers that code or configuration names explicitly."""
    mentioned = set()
    for pattern in ("*.py", "*.yaml"):
        for path in root.rglob(pattern):
            text = path.read_text(encoding="utf-8", errors="replace")
            mentioned.update(int(number) for number in _RECORD_TOKEN.findall(text))
            for numbers in _RECORD_LIST.findall(text):
                mentioned.update(int(number) for number in re.findall(r"\d+", numbers))
    return mentioned


def ids_in_duplicate_clusters(
    rows: Iterable[tuple[str, str, int, int]], hash_pairs_per_type: int
) -> set[int]:
    """Pick records that an earlier dedup run merged across records.

    Each row is (record type, pass, kept record, merged record). Every pair
    merged by the fuzzy pass is taken, and the first `hash_pairs_per_type`
    pairs merged by the exact pass for each record type. Without these a
    sample holds almost no cross-record duplicates, and those passes would
    go unexercised.
    """
    chosen: set[int] = set()
    hash_pairs: dict[str, int] = defaultdict(int)
    for record_type, match_pass, kept, merged in rows:
        if match_pass == "fuzzy":
            chosen.update((kept, merged))
        elif match_pass == "hash" and hash_pairs[record_type] < hash_pairs_per_type:
            hash_pairs[record_type] += 1
            chosen.update((kept, merged))
    return chosen


def select_sample(
    strata: Mapping[str, Sequence[int]],
    fraction: float,
    minimum_per_stratum: int,
    must_include: Collection[int],
    seed: int,
) -> list[int]:
    """Draw the same sample every time from each stratum of record IDs.

    Each stratum contributes a fixed fraction of its IDs, and at least
    `minimum_per_stratum` (or all of them, if it has fewer). IDs in
    `must_include` are added when they belong to some stratum.
    """
    chosen: set[int] = set()
    eligible: set[int] = set()
    for key in sorted(strata):
        ids = sorted(strata[key])
        eligible.update(ids)
        wanted = max(minimum_per_stratum, math.ceil(len(ids) * fraction - 1e-9))
        chosen.update(random.Random(f"{seed}:{key}").sample(ids, min(len(ids), wanted)))
    chosen.update(record_id for record_id in must_include if record_id in eligible)
    return sorted(chosen)


def main() -> None:
    """Write the sample of record IDs for a mirror and its index."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--mirror", type=Path, required=True)
    parser.add_argument("--old-code", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--dedup-db",
        type=Path,
        help="a deduplicated database whose cross-record merges are added to the sample",
    )
    arguments = parser.parse_args()

    old_config = yaml.safe_load(
        (arguments.old_code / "nzgd" / "resources" / "config.yaml").read_text()
    )
    borehole_types = set(old_config["nzgd_TypeDisplay_values_for_boreholes"])
    index = pd.read_csv(arguments.index, low_memory=False)[
        ["nzgd_id", "Type", "TypeDisplay"]
    ]

    strata: dict[str, dict[str, list[int]]] = {
        "cpt": defaultdict(list),
        "bh": defaultdict(list),
    }
    stratum_of: dict[int, str] = {}
    for record_id, record_type, type_display in index.itertuples(index=False):
        if record_type == "SCP":
            kind = "cpt"
        elif type_display in borehole_types:
            kind = "bh"
        else:
            continue
        record_dir = arguments.mirror / str(record_id)
        if not record_dir.is_dir():
            continue
        stratum = f"{kind}:{signature(record_dir)}"
        strata[kind][stratum].append(int(record_id))
        stratum_of[int(record_id)] = stratum

    must_include = ALWAYS_INCLUDE | ids_mentioned_in_code(arguments.old_code)
    if arguments.dedup_db is not None:
        connection = sqlite3.connect(f"file:{arguments.dedup_db}?mode=ro", uri=True)
        try:
            merges = connection.execute(
                "SELECT record_type, match_pass, canonical_nzgd_id, merged_nzgd_id "
                "FROM dedup_audit WHERE match_pass IN ('hash', 'fuzzy') ORDER BY audit_id"
            ).fetchall()
        finally:
            connection.close()
        must_include |= ids_in_duplicate_clusters(merges, HASH_PAIRS_PER_TYPE)
    not_eligible = sorted(must_include - set(stratum_of))
    print(f"named records not eligible (wrong type or no folder): {not_eligible}")
    sample = sorted(
        set(
            select_sample(
                strata["cpt"], CPT_FRACTION, MINIMUM_PER_STRATUM, must_include, SEED
            )
        )
        | set(
            select_sample(
                strata["bh"], BOREHOLE_FRACTION, MINIMUM_PER_STRATUM, must_include, SEED
            )
        )
    )

    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    with arguments.out.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["nzgd_id", "stratum"])
        writer.writerows((record_id, stratum_of[record_id]) for record_id in sample)

    for kind in ("cpt", "bh"):
        count = sum(
            stratum_of[record_id].startswith(f"{kind}:") for record_id in sample
        )
        print(f"{kind}: {count} sampled from {len(strata[kind])} strata")


if __name__ == "__main__":
    main()

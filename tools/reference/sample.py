"""Choose a fixed, representative sample of records for equivalence runs."""

import argparse
import csv
import math
import random
import re
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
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
_RECORD_TOKEN = re.compile(r"\b(?:CPT|SCPT|BH|Borehole)_(\d+)")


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
    return mentioned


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

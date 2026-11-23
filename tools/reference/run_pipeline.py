"""Run the old or the new pipeline steps in the reference workspace.

The old code and the new code each run from their own snapshot folder, with
the same interpreter and libraries, on the same inputs. See README.md.
"""

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from tools.reference.workspace import (
    OLD_COMMIT,
    RunPaths,
    drop_location_rows,
    is_new,
    link_sample_mirror,
    new_config,
    old_config,
    run_paths,
    write_sample_index,
)

MINIMUM_FREE_BYTES = 20 * 10**9
LOCATION_ROWS_MODULUS = 400
OLD_RESOURCES = Path("nzgd") / "resources"
PRISTINE_FILES = {
    "config.yaml": "nzgd/resources/config.yaml",
    "index.csv.gz": "nzgd/resources/nzgd_index.csv.gz",
    "location_sidecar.csv.gz": "nzgd/resources/nzgd_id_to_location.csv.gz",
    "investigation_catalog.csv.gz": (
        "nzgd/resources/nzgd_catalogs_from_api/"
        "current_nzgd_investigation_catalog.csv.gz"
    ),
}


# Runs the new code's `gex` command from whichever copy of the package is in
# the current directory, which is the run's code snapshot.
GEX = "from geotech_extract.cli import run; run()"


@dataclass(frozen=True)
class Step:
    """One step of a run.

    The old code runs a script, named by `module`. The new code runs a `gex`
    sub-command, given with its options in `gex`.
    """

    name: str
    modes: tuple[str, ...]
    module: str = ""
    gex: tuple[str, ...] = ()
    takes_source_db: bool = False


STEPS = (
    Step("index", ("index",), "metadata.build_nzgd_index"),
    Step("cpt_traces", ("sample", "full"), "extract.cpt.extract_cpt_trace_arrays"),
    Step(
        "supplemental_search",
        ("sample",),
        "extract.cpt.extract_all_potential_cpt_supplemental_values",
    ),
    Step(
        "supplemental_filter",
        ("sample",),
        "extract.cpt.filter_potential_cpt_supplemental_values",
    ),
    Step("create_db", ("sample",), "db.create_empty_db_and_fill_support_tables"),
    Step("spt", ("sample",), "extract.bh.extract_spt"),
    Step("load_cpt", ("sample",), "db.put_cpts_in_db"),
    Step("load_spt", ("sample",), "db.put_spt_in_main_db"),
    Step("load_metadata", ("sample",), "db.put_nzgd_metadata"),
    Step("dedup", ("sample",), "db.deduplicate", takes_source_db=True),
    Step("summary", ("sample",), "metadata.make_metadata_summary_csv"),
)

# The same work as STEPS, in the same order, except that the new code makes
# the two borehole databases as part of mining them and the main database as
# part of loading it, and extracts velocity profiles, which the old code
# never did.
NEW_STEPS = (
    Step("index", ("index",), gex=("index",)),
    Step("cpt_traces", ("sample", "full"), gex=("extract", "--only", "cpt-traces")),
    Step("supplemental", ("sample",), gex=("extract", "--only", "cpt-supplemental")),
    Step("spt", ("sample",), gex=("extract", "--only", "spt")),
    Step("velocity", ("sample",), gex=("extract", "--only", "velocity")),
    Step("build_db", ("sample",), gex=("build-db",)),
    Step("dedup", ("sample",), gex=("dedup",)),
    Step("summary", ("sample",), gex=("summary",)),
)


def steps_for(mode: str, label: str) -> list[Step]:
    """List the steps a run makes in a mode, in pipeline order."""
    steps = NEW_STEPS if is_new(label) else STEPS
    return [step for step in steps if mode in step.modes]


def command_for(step: Step, python: Path, paths: RunPaths) -> list[str]:
    """Build the command that runs one step."""
    if step.gex:
        command, *options = step.gex
        return [str(python), "-c", GEX, command, str(paths.root), *options]
    command = [str(python), "-m", f"nzgd.scripts.{step.module}"]
    if step.takes_source_db:
        command += ["--source", str(paths.main_db)]
    return command


def packages_from_freeze(text: str) -> list[str]:
    """List the installed third-party packages, leaving out the project itself."""
    return sorted(
        line
        for line in text.splitlines()
        if line
        and not line.startswith("-e ")
        and not line.lower().startswith(("geotech-extract", "geotech_extract"))
    )


def _output(*command: str) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _required_directory(variable: str) -> Path:
    value = os.environ.get(variable)
    if not value:
        sys.exit(f"{variable} is not set; see tools/reference/README.md")
    return Path(value)


def _snapshot(repository: Path, commit: str, target: Path) -> None:
    """Unpack the tracked files of one commit into a fresh folder."""
    target.mkdir(parents=True)
    archive = subprocess.Popen(
        ["git", "-C", str(repository), "archive", commit], stdout=subprocess.PIPE
    )
    subprocess.run(["tar", "-x", "-C", str(target)], stdin=archive.stdout, check=True)
    if archive.wait() != 0:
        sys.exit(f"git archive of {commit} failed")
    resolved = subprocess.run(
        ["git", "-C", str(repository), "rev-parse", commit],
        capture_output=True,
        text=True,
        check=True,
    )
    (target / "COMMIT").write_text(resolved.stdout)


def _install_snapshot(environment: Path, code: Path) -> None:
    """Register the new code's snapshot in the shared environment.

    The package reads its own version from installed metadata when imported,
    so the snapshot must be installed. It is installed in place and without
    its dependencies, which leaves the shared library versions untouched.
    """
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(environment),
            "--no-deps",
            "-e",
            str(code),
        ],
        check=True,
        capture_output=True,
    )


def _ensure_pristine(old_repository: Path, pristine: Path) -> None:
    """Save the old repository's inputs exactly as committed."""
    pristine.mkdir(parents=True, exist_ok=True)
    for name, tracked_path in PRISTINE_FILES.items():
        if not (pristine / name).exists():
            content = subprocess.run(
                [
                    "git",
                    "-C",
                    str(old_repository),
                    "show",
                    f"{OLD_COMMIT}:{tracked_path}",
                ],
                capture_output=True,
                check=True,
            )
            (pristine / name).write_bytes(content.stdout)


def _sample_ids(reference: Path) -> list[int]:
    with (reference / "inputs" / "sample_ids.csv").open(newline="") as handle:
        return [int(row["nzgd_id"]) for row in csv.DictReader(handle)]


def main() -> None:
    """Prepare one run's inputs and configuration, then run its steps."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument(
        "--refresh-code",
        action="store_true",
        help="replace the label's code snapshot before running",
    )
    arguments = parser.parse_args()
    label, mode = arguments.label, arguments.mode

    reference = _required_directory("GEX_REFERENCE_DIR")
    old_repository = _required_directory("NZGD_REPO")
    mirror = _required_directory("NZGD_MIRROR")
    paths = run_paths(reference, label, mode)
    if paths.root.exists() and any(paths.root.iterdir()):
        sys.exit(f"{paths.root} already holds a run; remove it to run again")
    if shutil.disk_usage(reference).free < MINIMUM_FREE_BYTES:
        sys.exit("less than 20 GB free; not starting a run")

    code = reference / "code" / label
    if arguments.refresh_code and code.exists():
        shutil.rmtree(code)
    if not code.exists():
        if is_new(label):
            _snapshot(Path.cwd(), "HEAD", code)
            _install_snapshot(reference / "env", code)
        else:
            _snapshot(old_repository, OLD_COMMIT, code)
    code_commit = (code / "COMMIT").read_text().strip()
    if is_new(label) and code_commit != _output("git", "rev-parse", "HEAD"):
        sys.exit("the new code snapshot is not the current commit; pass --refresh-code")
    pristine = reference / "inputs" / "pristine"
    _ensure_pristine(old_repository, pristine)
    original = yaml.safe_load((pristine / "config.yaml").read_text())

    paths.logs.mkdir(parents=True)
    index_run = run_paths(reference, label, "index")
    if mode == "index":
        source_dir = mirror
        # Both sides start from the committed index (so the checks against the
        # previous index run) and from a location file with some records
        # removed (so location classification runs).
        paths.index.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pristine / "index.csv.gz", paths.index)
        shutil.copyfile(pristine / "location_sidecar.csv.gz", paths.location_sidecar)
        drop_location_rows(paths.location_sidecar, LOCATION_ROWS_MODULUS)
    elif mode == "sample":
        source_dir = reference / "inputs" / "sample_mirror"
        sample_ids = _sample_ids(reference)
        if not source_dir.exists():
            link_sample_mirror(mirror, sample_ids, source_dir)
        write_sample_index(index_run.index, sample_ids, paths.index)
    else:
        source_dir = mirror
        paths.index.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(index_run.index, paths.index)

    environment = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if is_new(label):
        config_text = new_config(
            original, source_dir, pristine / "investigation_catalog.csv.gz"
        )
        (paths.root / "config.toml").write_text(config_text)
        (paths.logs / "config.toml").write_text(config_text)
    else:
        config_text = yaml.safe_dump(
            old_config(original, paths, source_dir), sort_keys=False
        )
        (code / OLD_RESOURCES / "config.yaml").write_text(config_text)
        (paths.logs / "config.yaml").write_text(config_text)
        if mode == "index":
            shutil.copyfile(
                paths.location_sidecar,
                code / OLD_RESOURCES / "nzgd_id_to_location.csv.gz",
            )
        shutil.copyfile(paths.index, code / OLD_RESOURCES / "nzgd_index.csv.gz")

    python = reference / "env" / "bin" / "python"
    provenance = {
        "label": label,
        "mode": mode,
        "code_commit": code_commit,
        "python": _output(str(python), "--version"),
        "packages": packages_from_freeze(
            _output("uv", "pip", "freeze", "--python", str(reference / "env"))
        ),
    }
    (paths.logs / "provenance.json").write_text(json.dumps(provenance, indent=2))
    with (paths.logs / "timings.csv").open("w", newline="") as timings:
        writer = csv.writer(timings)
        writer.writerow(["step", "seconds", "exit_code"])
        for number, step in enumerate(steps_for(mode, label), start=1):
            started = time.monotonic()
            with (paths.logs / f"{number:02d}_{step.name}.log").open("w") as log:
                done = subprocess.run(
                    command_for(step, python, paths),
                    cwd=code,
                    env=environment,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
            seconds = round(time.monotonic() - started, 1)
            writer.writerow([step.name, seconds, done.returncode])
            timings.flush()
            print(f"{label} {mode} {step.name}: {seconds} s, exit {done.returncode}")
            if done.returncode != 0:
                sys.exit(done.returncode)

    if not is_new(label) and mode == "index":
        shutil.copyfile(code / OLD_RESOURCES / "nzgd_index.csv.gz", paths.index)
        shutil.copyfile(
            code / OLD_RESOURCES / "nzgd_id_to_location.csv.gz", paths.location_sidecar
        )


if __name__ == "__main__":
    main()

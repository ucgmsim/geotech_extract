"""Find the CPT records of a source."""

from pathlib import Path

from natsort import natsorted

from geotech_extract.files.records import read_index


def cpt_record_dirs(index_path: Path, source_dir: Path) -> list[Path]:
    """List the folders of the CPT records of a source.

    Parameters
    ----------
    index_path : Path
        The record index; its ``Type`` column says which records are CPTs
        (``SCP``).
    source_dir : Path
        The folder of source files, one sub-folder for each record, named
        with the record's number.

    Returns
    -------
    list[Path]
        The folder of each CPT record that has one, in natural order of
        their names.
    """
    index = read_index(index_path, empty_only=False, in_chunks=True)
    cpt_ids = {
        str(record_id) for record_id in index.loc[index["Type"] == "SCP", "nzgd_id"]
    }
    return natsorted(
        path for path in source_dir.glob("*") if path.is_dir() and path.name in cpt_ids
    )

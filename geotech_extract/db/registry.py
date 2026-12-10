"""The registry of ids: every record and reading gets a number once, and keeps it.

A build numbers what it holds through the registry. What the registry
already knows keeps its id; what is new takes the next id of its kind; what
an earlier build held and this one does not is retired, and its id is never
given to another record or reading: the same one takes it again if it comes
back, under its key or renamed with the same content. So an id that someone
has kept means the same thing in every later database.

A record is known by its source, its id in the source and the time the
source says it was created: a source that gives an old number to a new
investigation makes a new record. A reading (the trace of a sounding, the
reading of a borehole, a velocity profile, a dilatometer test) is known by
its record and a key within it, and by a fingerprint of its content, through
which it keeps its id when the source renames its file.

The key of each kind is made by the loader of the kind, which gives the
registry a :class:`Reading` for each:

- a record: its source, its number there and the time the source says it
  was created (``db/records.py::load``);
- a trace of a sounding: its file and its sheet, with a fingerprint of its
  readings (``db/soundings.py::load``, ``db/soundings.py::fingerprint``);
- a reading of a borehole: the kind of its file, AGS or PDF, with no
  fingerprint (``db/boreholes.py::load``);
- a velocity profile: its file, sheet, column and header row, or, from an
  AGS file, its file, group, location and test, with a fingerprint of its
  rows (``db/velocities.py::load``);
- a dilatometer test: its file, sheet, name and push, with a fingerprint of
  its rows (``db/dilatometers.py::load``).

Nothing is written until :meth:`Registry.commit`, so a build that fails
leaves the registry as it was. A build commits the registry before its
database takes its place, so the registry is never behind a database; and
a build beside a database first asks how the registry stands to what that
database holds (:meth:`Registry.standing`). A registry that a later build
numbered with is ahead of the database, which is what a registry shared by
several workspaces is; one that lacks what the database holds is behind it.

Where it sits in a run: ``gex build-db`` numbers with it, in
:func:`geotech_extract.db.assemble.build`. That function reads the registry
and checks it against the database that is there (``assemble._registry``);
each of the five loaders above gives its readings to
:meth:`Registry.number`; then the build refuses a mass retirement
(:meth:`Registry.newly_retired`), lists the retired ids
(:meth:`Registry.retired`), copies the registry into the database
(:meth:`Registry.copy_into`) and writes it (:meth:`Registry.commit`).
``gex restore-registry`` calls :meth:`Registry.restore`.

When you would change it: seldom. Read ``docs/methods/the-ids.md`` first:
it says why the ids and the safeguards of the registry are as they are.

Be careful: an id is given for good, and researchers cite the ids. A
change, in a loader above, to the key of a record or of a borehole reading
makes them new, as they have no fingerprint: they get new ids, and their
old ids are retired. For the other kinds a change to the key alone is taken
as a rename, and the fingerprint keeps the ids; a change to the key and the
fingerprint together makes the readings new. A change to the fingerprint
alone changes no id. A build that makes many readings new is refused as a
mass retirement: never let such a build through.
``tests/db/test_registry.py`` tests the numbering, the retired ids, the
last build and every case of :meth:`Registry.standing`;
``tests/db/test_assemble.py`` tests the refusals of a build.
"""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from geotech_extract.db import schema, shape
from geotech_extract.sql import connect_read_only

_RECORD = "record"

_CREATE = """
CREATE TABLE IF NOT EXISTS id_registry (
    kind TEXT NOT NULL,
    id INTEGER NOT NULL,
    source TEXT NOT NULL,
    source_record_id TEXT NOT NULL,
    source_created_at TEXT,
    reading_key TEXT NOT NULL,
    fingerprint TEXT,
    first_build_id TEXT NOT NULL,
    last_build_id TEXT NOT NULL,
    PRIMARY KEY (kind, id)
)
"""
_COLUMNS = (
    "kind, id, source, source_record_id, source_created_at, reading_key,"
    " fingerprint, first_build_id, last_build_id"
)
_INSERT = schema.insert_sql("id_registry")
"""The statement that writes an entry, in the registry's file and in the copy
of it in a database: the two tables have the same columns."""


type Identity = tuple[str, tuple[str, str, str], tuple[str, ...]]
"""What a reading or an entry is known by: its kind, its record and its key."""


class RegistryError(RuntimeError):
    """Raised when the registry cannot number what a build holds."""


@dataclass(frozen=True)
class Standing:
    """How a registry stands to the copy of a registry that a database holds.

    Each list holds the kind and id of the ids it names, in the order of
    kind and id.

    Attributes
    ----------
    behind : list[tuple[str, int]]
        The ids of the database that the registry does not hold, and those
        it holds under the name the reading had before the database's build
        renamed it: an earlier file of the registry was put back.
    ahead : list[tuple[str, int]]
        The ids that the registry holds and the database does not, and those
        it holds under the name a later build gave the reading: a build
        numbered with the registry after the database's.
    disagreeing : list[tuple[str, int]]
        The ids of the database that the registry gives to another record;
        to another name of the record as given by another build (an id
        given twice: a renamed reading keeps the build that gave its id);
        or under another name as last held by the same build; and those of
        the readings of the database that the registry knows by another
        id. An id may already mean two things, or a build would make it
        so.
    renamed_and_name_given_again : list[tuple[str, int]]
        Of ``disagreeing``, the ids whose reading the registry knows under
        another id while it holds the id for another name of the same
        record, as given by the same build and last held by a later one: a
        later build renamed the reading and gave its old name to a new
        reading, and the database's build saw neither.
    """

    behind: list[tuple[str, int]]
    ahead: list[tuple[str, int]]
    disagreeing: list[tuple[str, int]]
    renamed_and_name_given_again: list[tuple[str, int]] = field(default_factory=list)


@dataclass(frozen=True)
class Reading:
    """Something a build holds that has an id: a record or a reading of a test.

    Attributes
    ----------
    kind : str
        ``record``, ``cpt``, ``borehole``, ``velocity_profile`` or
        ``dilatometer``.
    record : tuple[str, str, str]
        What its record is known by: the source, the record's id in the
        source, and the time the source says the record was created (empty
        if the source gives none).
    key : tuple[str, ...]
        What tells it from the other readings of its kind in its record.
        Empty for a record; the file, sheet and location of a trace; the
        kind of file of a borehole reading; the file, sheet, column number
        and header row of a velocity profile of a sheet, and the file,
        group, location and test of one of an AGS file; the file, sheet,
        name and push of a dilatometer test.
    fingerprint : str
        A fingerprint of its content, by which it is known under another
        key; empty for a record, and for a reading that is known by its
        key alone.
    """

    kind: str
    record: tuple[str, str, str]
    key: tuple[str, ...]
    fingerprint: str = ""

    @property
    def identity(self) -> Identity:
        """What the reading is known by.

        Returns
        -------
        Identity
            Its kind, its record and its key.
        """
        return (self.kind, self.record, self.key)


@dataclass
class _Entry:
    """What the registry holds of one id.

    Attributes
    ----------
    kind : str
        What the id is of.
    id : int
        The id.
    record : tuple[str, str, str]
        What the record is known by: its source, its number in the source
        and the time the source created it.
    key : tuple[str, ...]
        What tells the reading from the others of its record; empty for a
        record.
    fingerprint : str
        A digest of the reading's content; empty where none is taken.
    first_build_id : str
        The build that gave the id.
    last_build_id : str
        The last build that held it.
    """

    kind: str
    id: int
    record: tuple[str, str, str]
    key: tuple[str, ...]
    fingerprint: str
    first_build_id: str
    last_build_id: str

    @property
    def identity(self) -> Identity:
        """What the entry is known by.

        Returns
        -------
        Identity
            Its kind, its record and its key.
        """
        return (self.kind, self.record, self.key)

    def row(self) -> tuple:
        """Give the entry as a row of ``id_registry``.

        Returns
        -------
        tuple
            Its columns, in the order of the table.
        """
        source, source_record_id, created = self.record
        return (
            self.kind,
            self.id,
            source,
            source_record_id,
            created or None,
            json.dumps(list(self.key)),
            self.fingerprint or None,
            self.first_build_id,
            self.last_build_id,
        )


def _entry(row: Sequence) -> _Entry:
    """Make an entry of a row of ``id_registry``.

    Parameters
    ----------
    row : Sequence
        The columns of the row, in the order of the table.

    Returns
    -------
    _Entry
        The entry.
    """
    kind, number, source, source_record_id, created, key, fingerprint, first, last = row
    return _Entry(
        kind,
        number,
        (source, source_record_id, created or ""),
        tuple(json.loads(key)),
        fingerprint or "",
        first,
        last,
    )


def _entries_in(path: Path, *, read_only: bool) -> list[_Entry]:
    """Read the entries of the table ``id_registry`` of a file.

    Parameters
    ----------
    path : Path
        The registry's own file, or a database that holds a copy of it.
    read_only : bool
        Whether the file is opened read-only, as a database is; the
        registry's own file is opened as it is.

    Returns
    -------
    list[_Entry]
        The entries, in the order of the table.
    """
    connection = connect_read_only(path) if read_only else sqlite3.connect(path)
    try:
        return [
            _entry(row)
            for row in connection.execute(f"SELECT {_COLUMNS} FROM id_registry")
        ]
    finally:
        connection.close()


class Registry:
    """The ids given so far, read from a file and written back on commit.

    Parameters
    ----------
    path : Path
        The file of the registry. It need not exist: a registry without a
        file has given no id yet, and its file is made by :meth:`commit`.
    """

    def __init__(self, path: Path) -> None:
        """Read the registry of a file, or begin an empty one.

        Parameters
        ----------
        path : Path
            The file of the registry; it need not exist.
        """
        self._path = path
        self._entries: dict[Identity, _Entry] = {}
        # The entries of each kind and record, and the highest id of each
        # kind: what a new reading is compared with, without a search of
        # the whole registry.
        self._of_record: dict[tuple[str, tuple[str, str, str]], list[_Entry]] = {}
        self._highest: dict[str, int] = {}
        if path.exists():
            for entry in _entries_in(path, read_only=False):
                self._keep(entry)
        # The last build that each id was held by when the registry was
        # read: what a build is compared with to see what it lets go.
        self._held_before = {
            (entry.kind, entry.id): entry.last_build_id
            for entry in self._entries.values()
        }
        # For each build, the builds known to have come after it, whatever
        # their clocks: those that last held an id it gave.
        self._known_after: dict[str, set[str]] = {}
        for entry in self._entries.values():
            if entry.first_build_id != entry.last_build_id:
                self._known_after.setdefault(entry.first_build_id, set()).add(
                    entry.last_build_id
                )

    def _keep(self, entry: _Entry) -> None:
        """Take an entry into the registry.

        Parameters
        ----------
        entry : _Entry
            The entry. One of the same kind, record and key is replaced.
        """
        self._entries[entry.identity] = entry
        of_record = self._of_record.setdefault((entry.kind, entry.record), [])
        if entry not in of_record:
            of_record.append(entry)
        self._highest[entry.kind] = max(self._highest.get(entry.kind, 0), entry.id)

    def _next_id(self, kind: str) -> int:
        """Give the next id of a kind.

        Parameters
        ----------
        kind : str
            The kind of id.

        Returns
        -------
        int
            One more than the highest id of the kind that was ever given.

        Raises
        ------
        RegistryError
            If the range of the kind is used up.
        """
        first = shape.ID_RANGES[kind]
        number = self._highest.get(kind, first - 1) + 1
        if number >= first + shape.ID_SPAN:
            raise RegistryError(
                f"the ids of kind {kind!r} are used up: the next would be {number}, "
                f"beyond the range {first} to {first + shape.ID_SPAN - 1}"
            )
        return number

    def number(self, readings: Sequence[Reading], build_id: str) -> list[int]:
        """Give each reading its id.

        A reading the registry knows by its record and key keeps its id.
        One it does not know takes the id of a reading of the same kind
        and record that is not among ``readings`` and has the same
        fingerprint, if there is one: the same content under another
        name. Any other takes the next id of its kind. Give all the
        readings of a kind in one call, so that the registry can tell a
        reading that was renamed from one that stands beside its copy.

        Parameters
        ----------
        readings : Sequence[Reading]
            The readings of the build, of one kind or several.
        build_id : str
            The id of the build, kept as the last build that held each.

        Returns
        -------
        list[int]
            The id of each reading, in the order given.

        Raises
        ------
        RegistryError
            If a reading is of no known kind, two readings have one kind,
            record and key, or a kind has no id left in its range.
        """
        # First pass: refuse a reading of no known kind, and two readings of
        # one kind, record and key, before the registry is changed at all.
        seen: set[Identity] = set()
        for reading in readings:
            if reading.kind not in shape.ID_RANGES:
                raise RegistryError(
                    f"unknown kind {reading.kind!r} of a reading; expected one of "
                    f"{', '.join(shape.ID_RANGES)}"
                )
            if reading.identity in seen:
                raise RegistryError(
                    f"two readings of kind {reading.kind!r} of record "
                    f"{' '.join(reading.record[:2])} have one key: "
                    f"{' | '.join(reading.key)}"
                )
            seen.add(reading.identity)

        # Second pass: a reading the registry knows by its kind, record and
        # key keeps its id, and its entry takes this build as the last that
        # held it, and the reading's fingerprint now. The others are left as
        # None for the third pass.
        ids: list[int | None] = []
        for reading in readings:
            known = self._entries.get(reading.identity)
            if known is not None:
                known.last_build_id = build_id
                known.fingerprint = reading.fingerprint
            ids.append(None if known is None else known.id)

        # Third pass, over the readings that wait, in their order: one with
        # the content of an entry of its record whose key is not in this
        # build takes that entry's id under its new key (a rename; only a
        # reading with a fingerprint, never a record); any other takes the
        # next id of its kind.
        for at, reading in enumerate(readings):
            if ids[at] is not None:
                continue
            renamed = self._renamed(reading, seen)
            if renamed is not None:
                del self._entries[renamed.identity]
                renamed.key = reading.key
                renamed.last_build_id = build_id
                self._keep(renamed)
                # The entry is of the reading's kind and record (`_renamed`
                # looks only there) and has the reading's key now, so its
                # identity is the reading's, which the first pass put in
                # `seen`: this line adds nothing, and is kept as it was.
                seen.add(renamed.identity)
                ids[at] = renamed.id
                continue
            entry = _Entry(
                reading.kind,
                self._next_id(reading.kind),
                reading.record,
                reading.key,
                reading.fingerprint,
                build_id,
                build_id,
            )
            self._keep(entry)
            ids[at] = entry.id
        # Every reading has its id now: the filter drops nothing, and is
        # there only so that the type checker sees a list of whole numbers.
        return [number for number in ids if number is not None]

    def _renamed(self, reading: Reading, present: set[Identity]) -> _Entry | None:
        """Find the entry of a reading whose file or sheet was renamed.

        Parameters
        ----------
        reading : Reading
            A reading that the registry does not know by its key.
        present : set[Identity]
            The kind, record and key of every reading of this build.

        Returns
        -------
        _Entry or None
            The entry of the same record with the same fingerprint whose own
            key is not among the readings of this build: the reading under
            its earlier name. Of several, the one with the lowest id. None
            if there is none, and for a record or a reading without a
            fingerprint.
        """
        if reading.kind == _RECORD or not reading.fingerprint:
            return None
        gone = [
            entry
            for entry in self._of_record.get((reading.kind, reading.record), [])
            if entry.fingerprint == reading.fingerprint
            and entry.identity not in present
        ]
        return min(gone, key=lambda entry: entry.id, default=None)

    def retired(
        self, build_id: str
    ) -> list[tuple[str, int, int | None, str, str, str]]:
        """List the ids that a build does not hold.

        Call it when every reading of the build has been numbered.

        Parameters
        ----------
        build_id : str
            The id of the build.

        Returns
        -------
        list[tuple[str, int, int | None, str, str, str]]
            For each id whose last build is another: its kind, the id, the
            id of its record (its own for a record; None if the registry
            does not know the record), what it was (the source and the
            record's id in it, and for a reading its key), the last build
            that held it, and the reason. The reason is that the source
            gave the record's number to another investigation, where this
            build holds a record of the same source and number; otherwise
            that the reading is not in this build. In the order of kind
            and id.
        """
        records = {
            entry.record: entry
            for entry in self._entries.values()
            if entry.kind == _RECORD
        }
        current = {
            entry.record[:2]
            for entry in records.values()
            if entry.last_build_id == build_id
        }
        retired = []
        for entry in self._entries.values():
            if entry.last_build_id == build_id:
                continue
            was = " ".join(entry.record[:2])
            key = " | ".join(part for part in entry.key if part)
            superseded = entry.kind == _RECORD and entry.record[:2] in current
            of_record = records.get(entry.record)
            retired.append(
                (
                    entry.kind,
                    entry.id,
                    None if of_record is None else of_record.id,
                    f"{was}: {key}" if key else was,
                    entry.last_build_id,
                    shape.RECORD_SUPERSEDED
                    if superseded
                    else shape.READING_NOT_IN_THIS_BUILD,
                )
            )
        return sorted(retired, key=lambda row: (row[0], row[1]))

    def newly_retired(self, build_id: str) -> dict[str, tuple[int, int]]:
        """Count what the last build held and a build does not.

        Call it when every reading of the build has been numbered.

        Parameters
        ----------
        build_id : str
            The id of the build.

        Returns
        -------
        dict[str, tuple[int, int]]
            For each kind of which the last build held an id: how many of
            those ids this build does not hold, and how many the last build
            held. The last build is :meth:`_last_build`'s; it is so also
            where it let go of more ids than it held, as a build may when
            told to.
        """
        if not self._held_before:
            return {}
        last = self._last_build()
        held: dict[str, int] = {}
        gone: dict[str, int] = {}
        for entry in self._entries.values():
            if self._held_before.get((entry.kind, entry.id)) != last:
                continue
            held[entry.kind] = held.get(entry.kind, 0) + 1
            if entry.last_build_id != build_id:
                gone[entry.kind] = gone.get(entry.kind, 0) + 1
        return {kind: (gone.get(kind, 0), count) for kind, count in held.items()}

    def _builds_after(self, build: str) -> set[str]:
        """Give the builds known to have come after a build.

        Parameters
        ----------
        build : str
            A build id.

        Returns
        -------
        set[str]
            Every build reached by going from it to the builds known to
            have come after, each once; the build itself where the order
            goes round through it.
        """
        seen, waiting = set(), [build]
        while waiting:
            for later in self._known_after.get(waiting.pop(), ()):
                if later not in seen:
                    seen.add(later)
                    waiting.append(later)
        return seen

    def _last_build(self) -> str:
        """Give the last of the builds that the ids were last held by when read.

        A build is known to have come after another where it last held an id
        that the other gave, whatever the clocks of the two said; and so
        after every build that one came after. The last build is one that
        no other of these builds is known to have come after; of several
        (builds that never held each other's ids), the greatest build id,
        which begins with the time of the build. Where any two builds are
        each known to have come before the other (the order goes round, as
        only a registry edited by hand or two made one can hold), the order
        is not used at all: the last build is the greatest build id of them
        all, what the clock alone gives.

        Returns
        -------
        str
            The id of the last build. The registry holds at least one id.
        """
        candidates = set(self._held_before.values())
        reached = {build: self._builds_after(build) for build in self._known_after}
        order_goes_round = any(build in later for build, later in reached.items())
        if order_goes_round:
            return max(candidates)
        latest = []
        for build in candidates:
            # The builds known to have come after this one, against the
            # other candidates: where none of them is after it, it is among
            # the latest. A build that no build is known to have come after
            # is not in `reached`, and has none.
            if not reached.get(build, set()) & (candidates - {build}):
                latest.append(build)
        # Where the order does not go round, some build is the latest, so
        # "or candidates" is never taken: no input can reach it, and it is
        # kept as it was.
        return max(latest or candidates)

    def standing(self, database: Path) -> Standing:
        """Say how the registry stands to what a database holds.

        A renamed reading keeps its id under its new name, and the build
        that gave the id: of an id that the two hold for one record under
        two names and as given by one build, the one whose last build is the
        later is ahead (build ids begin with the time of the build). An id
        that the two hold as given by two builds was given twice, whatever
        the times: they disagree.

        For an id of the database: the registry holds it as the database
        does (its kind, record and name, under that id), and it counts
        nowhere; it holds the reading under another id, or the id for
        another record, or for another name as given by another build, or
        as last held by the same build: disagreeing; it holds neither the
        reading nor the id: behind; it holds the id for another name of the
        record as given by the same build: ahead where its last build is
        the later, behind where it is the earlier. An id that the registry
        holds and the database does not is ahead. Of the ids disagreeing,
        those whose reading the registry knows under another id while it
        holds the id for another name of the record, as given by the same
        build and last held by a later one, are also said to have been
        renamed with their name given again.

        Parameters
        ----------
        database : Path
            A database that holds a copy of the registry it was built
            with.

        Returns
        -------
        Standing
            The ids by which the registry is behind the database, ahead of
            it, or disagrees with it.
        """
        # Where an id of the database goes. `known` is the registry's entry
        # of the database's reading (its kind, record and name); `given` is
        # the registry's entry of the id. "Same giver": `given` is of the same
        # record and was given by the same build. "Last builds": the last
        # build of `given` against that of the database's entry.
        #
        #   known       given     same giver  last builds         list
        #   this id     -         -           -                   none
        #   None        None      -           -                   behind
        #   another id  -         -           -                   disagreeing (*)
        #   None        an entry  no          -                   disagreeing
        #   None        an entry  yes         the same            disagreeing
        #   None        an entry  yes         the registry's      ahead
        #                                     later
        #   None        an entry  yes         the registry's      behind
        #                                     earlier
        #
        # (*) Also renamed and given again (`renamed_and_reused`) where
        # `given` has the same giver and the registry's last build is later.
        # An id that the registry holds and the database does not is ahead.
        by_id = {(entry.kind, entry.id): entry for entry in self._entries.values()}
        behind, ahead, disagreeing, renamed_and_reused = [], [], [], []
        held = set()
        for entry in _entries_in(database, read_only=True):
            number = (entry.kind, entry.id)
            held.add(number)
            known = self._entries.get(entry.identity)
            if known is not None and known.id == entry.id:
                continue
            given = by_id.get(number)
            if known is None and given is None:
                behind.append(number)
                continue
            # The same build gave the id to the same record, under another
            # name: a rename keeps the id and the build that gave it. It is
            # another name because, under the database's own name, the
            # registry would know the reading as `known`, with this id, and
            # that case was passed over above.
            same_giver = (
                given is not None
                and given.record == entry.record
                and given.first_build_id == entry.first_build_id
            )
            if known is not None:
                disagreeing.append(number)
                if same_giver and given.last_build_id > entry.last_build_id:
                    renamed_and_reused.append(number)
                continue
            if not same_giver or given.last_build_id == entry.last_build_id:
                disagreeing.append(number)
                continue
            if given.last_build_id > entry.last_build_id:
                ahead.append(number)
            else:
                behind.append(number)
        ahead.extend(number for number in by_id if number not in held)
        return Standing(
            sorted(behind), sorted(ahead), sorted(disagreeing), renamed_and_reused
        )

    def rows(self) -> list[tuple]:
        """Give every id ever given, with what it was given to.

        Returns
        -------
        list[tuple]
            A row for each id, in the columns of the table ``id_registry``
            of a database and in the order of kind and id: what has been
            numbered since the registry was read is among them, committed
            or not.
        """
        return sorted(
            (entry.row() for entry in self._entries.values()),
            key=lambda row: (row[0], row[1]),
        )

    def commit(self) -> None:
        """Write the registry to its file, whole or not at all."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._path)
        try:
            with connection:
                connection.execute(_CREATE)
                connection.execute("DELETE FROM id_registry")
                connection.executemany(_INSERT, self.rows())
        finally:
            connection.close()

    def copy_into(self, connection: sqlite3.Connection) -> None:
        """Copy every id ever given into the table ``id_registry`` of a database.

        Parameters
        ----------
        connection : sqlite3.Connection
            A connection to a database of the declared shape. The caller
            commits.
        """
        connection.executemany(_INSERT, self.rows())

    @classmethod
    def restore(cls, path: Path, database: Path) -> "Registry":
        """Make the registry again from the copy of it in a database.

        Parameters
        ----------
        path : Path
            Where to write the registry. No file may be there.
        database : Path
            A database that holds a copy of the registry (the as-extracted
            database of the latest build).

        Returns
        -------
        Registry
            The registry, written to ``path``.

        Raises
        ------
        FileExistsError
            If a file is at ``path``: a registry is never written over.
        """
        if path.exists():
            raise FileExistsError(f"a registry is already at {path}")
        registry = cls(path)
        for entry in _entries_in(database, read_only=True):
            registry._keep(entry)
        registry.commit()
        return registry

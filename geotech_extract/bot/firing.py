"""One firing of the bot: the order of what it does, from the lock to the end.

A timer starts the bot once a week. One start is one *firing*. The firing
makes no decision about the sync of its own: it asks ``decide.py``. It does
what the rules below say, and no more. The rule that holds everywhere: when
the bot cannot go on safely, it writes the note ``NEEDS_A_PERSON``, ends with
status 1, and starts nothing again until a person gives ``gex bot resume``.
It never mends anything, never deletes anything, and never gives a
dangerous option.

The order of one firing, as :func:`fire` does it:

1. Hold ``<folder>/lock`` alone, without waiting. If another firing holds
   it, say so in one line and end with status 0. Nothing is read or written.
2. Read the memory and the note. If either cannot be read, say so in one
   line on standard error and end with status 1. Nothing is written.
3. If the note is there, count the firing, write the memory and end with
   status 1. No command is given, not even the status.
4. Where a version or ``latest`` is not yet up, check that the settings of
   the storage give the hash that the memory saved when that work began
   (``upload_target``). If they do not, or no storage is set, ask for a
   person at once. Nothing is read or written on the storage.
   The sync (:meth:`_Firing._sync`). Read the status; where it lists no
   reader and no writer, try the sync's lock for an instant, so that a
   reader that left no note is found (it counts as a holder); keep the wait that NZGD
   asked for in the memory; ask ``decide.before_a_run``. A holder of the
   sync's lock: sleep and ask again, up to ``tries_for_a_holder`` times.
   A run is given, the status read again, and ``decide.after_a_run`` asked.
   At most 4 runs are given in one firing. Right before a run, if the memory
   holds the mark ``one_run_allowed`` (``gex bot resume`` sets it), the firing
   saves it as False first, so that one run at most is let past the stops by
   count and by age.
   Every other end that the bot has not foreseen (an error of this program)
   writes the note too, with the class of the error only, and then raises the
   same error again, so that the journal of the service keeps its traceback.

5. After a run that ended as done, in this order:

   a. mark a build that an earlier firing began and did not end;
   b. where the settings keep a storage copy of the mirror, add to it what
      the runs since the last copy moved (the moves that were made, read
      from the sync's store), and the manifests of their archives. The copy
      holds the sync's lock shared while it works, so other readers can
      work, and it refuses a run that was applied by half. A copy that
      fails once is tried again by the next firing in which a run ends as
      done, and the steps below go on; at the second failure a person is
      asked;
   c. take up a version that is built and not yet up (a version whose dated
      folder was on the storage before the bot's first write is never written:
      a person is asked at once);
   d. bring ``latest`` up to date;
   e. ask whether a build is due; if not, the firing ends;
   f. check that the folder of the builds is there, and the free disk;
   g. check the bot's own code, and read its version and commit;
   h. make the new workspace, and note it as unfinished;
   i. give the steps of the build;
   j. check the build;
   k. keep a copy of the registry of ids;
   l. stage the version and put it up (the same look and the same writes as
      in c), then bring ``latest`` up to date.

6. Every end writes the memory with the firing's one line, and says that
   line on standard output.

After every call that can start a child, and after every sleep, the firing
looks at ``told_to_stop``. If the bot was told to stop, the firing writes the
memory and ends with status 143, and it decides nothing from what the
call returned.

The note: when a person is needed, the firing writes ``NEEDS_A_PERSON`` with
one plain sentence, the state of the sync, the words that the package itself
said (never a log, never a path of a file of the mirror), and the page to read.
The pages are in :data:`READS`.

When you would change it: a new reason to ask for a person is a new heading
of ``docs/the-bot.md`` and a new slug in :data:`READS`, given through
``_person``; the test ``test_every_read_is_a_known_slug`` checks that. A new
step of a firing is a new method here and a new line in the list above.
"""

import contextlib
import dataclasses
import re
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any, NoReturn

import geotech_extract
from geotech_extract import locks, provenance
from geotech_extract.bot import build, decide, memory, upload, words
from geotech_extract.bot import settings as bot_settings
from geotech_extract.bot.build import BuildError, Checked
from geotech_extract.bot.commands import Commands
from geotech_extract.bot.decide import Act, Decision
from geotech_extract.bot.memory import (
    BotMemoryError,
    Firing,
    Memory,
    Note,
    Pending,
    Version,
)
from geotech_extract.bot.settings import BotSettings
from geotech_extract.bot.settings import Storage as BotStorage
from geotech_extract.bot.upload import UploadError, VersionIsThereError
from geotech_extract.credentials import redact
from geotech_extract.fileio import writing_text
from geotech_extract.locks import LockHeldError
from geotech_extract.logs import say
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.reading import refuse_half_applied
from geotech_extract.times import utc_text

LOCK = "lock"
"""The bot's lock file, in the bot's folder."""

NOT_TO_BE_USED = "NOT_TO_BE_USED.txt"
"""The file that marks a build folder that must not be used."""

MAX_RUNS = 4
"""The most runs of the sync that one firing gives."""

TRIES_OF_AN_UPLOAD = 2
"""Failed tries of one upload (or of ``latest``, or of the storage copy of the
mirror) after which a person is asked."""

_PAGE = "docs/the-bot.md#"

_SLUGS = (
    "another-command-holds-the-lock-each-week",
    "the-upload-failed-twice",
    "the-upload-destination-changed",
    "latest-could-not-be-brought-up",
    "the-last-build-cannot-be-read",
    "the-disk-is-nearly-full",
    "the-bots-code-is-not-a-release",
    "the-new-workspace-is-not-right",
    "a-step-of-the-build-failed",
    "the-build-failed-a-check",
    "the-registrys-copy-could-not-be-made",
    "the-firing-gave-too-many-runs",
    "the-version-could-not-be-staged",
    "the-folder-of-the-builds-is-not-there",
    "the-storage-copy-of-the-mirror-failed-twice",
    "the-version-is-on-the-storage-already",
    "the-bot-met-an-error-it-does-not-know",
)
READS = tuple(_PAGE + slug for slug in _SLUGS)
"""Every ``read`` that the firing itself gives: the page and a heading of it."""

_COMMIT = re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*")
_TOLD = "the bot was told to stop, so the firing ended early"


def _person(slug: str, why: str, said: str = "") -> "_NeedsAPersonError":
    """Make the error that asks for a person, with a page of ``READS`` to read.

    Every place of the firing that asks for a person (but those that pass a
    decision of ``decide.py`` on) comes here, so that no page is named that
    ``READS`` does not hold.

    Parameters
    ----------
    slug : str
        The heading, one of ``_SLUGS``.
    why : str
        One plain sentence.
    said : str
        What the package said, already made safe.

    Returns
    -------
    _NeedsAPersonError
        The error to raise.

    Raises
    ------
    ValueError
        If the slug is not one of ``_SLUGS``.
    """
    if slug not in _SLUGS:
        raise ValueError(f"{slug!r} is not a page of the bot that READS holds")
    return _NeedsAPersonError(Decision(Act.NEEDS_A_PERSON, why, _PAGE + slug), said)


def _sentence(text: str) -> str:
    """Make words that a package's module gave fit for one line of a note.

    Parameters
    ----------
    text : str
        The words.

    Returns
    -------
    str
        The words with the lines that name a file of the mirror kept back,
        on one line.
    """
    return " ".join(words.safe(text).split())


class _EndedError(Exception):
    """The firing ends here, with status 0. The text is the firing's one line."""


class _NeedsAPersonError(Exception):
    """A person is needed. It holds the decision, and the words for the note.

    Parameters
    ----------
    decision : Decision
        Why, and the page to read.
    said : str
        What the package said, made safe.
    """

    def __init__(self, decision: Decision, said: str = "") -> None:
        """Keep the decision and the words.

        Parameters
        ----------
        decision : Decision
            Why, and the page to read.
        said : str
            What the package said, made safe.
        """
        super().__init__(decision.why)
        self.decision = decision
        self.said = said


class _ToldToStopError(Exception):
    """The bot was told to stop."""


@dataclasses.dataclass
class _Loop:
    """What the loop of the sync counts in one firing.

    Attributes
    ----------
    runs : int
        Runs of the sync given.
    tries : int
        Times a holder of the lock made the bot wait.
    unchanged : int
        Runs in a row that ``after_a_run`` answered with ``TRY_LATER``; it
        is kept when the loop goes back to its top.
    """

    runs: int = 0
    tries: int = 0
    unchanged: int = 0


def fire(
    settings: BotSettings, commands: Commands, *, clone: Path | None = None
) -> int:
    """Do one firing of the bot, and give the exit status of ``gex bot run``.

    Parameters
    ----------
    settings : BotSettings
        The settings of the bot.
    commands : Commands
        What the bot may ask of the world: the clock, the sleep, the
        children.
    clone : Path or None
        The folder of the bot's own code. None means the folder above the
        package that runs.

    Returns
    -------
    int
        0 if the firing ended well or quietly, 1 if a person is needed, 143
        if the bot was told to stop.
    """
    here = clone or Path(geotech_extract.__file__).resolve().parent.parent
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(
                locks.hold(settings.folder / LOCK, shared=False, holder="gex bot run")
            )
        except LockHeldError:
            say("another firing of the bot holds its lock, so this one ends")
            return 0
        return _Firing(settings, commands, here).run()


class _Firing:
    """The state of one firing, and its steps.

    Parameters
    ----------
    settings : BotSettings
        The settings of the bot.
    commands : Commands
        What the bot may ask of the world.
    clone : Path
        The folder of the bot's own code.
    """

    def __init__(self, settings: BotSettings, commands: Commands, clone: Path) -> None:
        """Keep what the steps need.

        Parameters
        ----------
        settings : BotSettings
            The settings of the bot.
        commands : Commands
            What the bot may ask of the world.
        clone : Path
            The folder of the bot's own code.
        """
        self.settings = settings
        self.commands = commands
        self.clone = clone
        self.memory = Memory()
        self.status: dict[str, Any] = {}
        self.said: list[str] = []
        self.copy_failed = ""
        self.began = ""
        self.today = ""

    # ---- the order of a firing -------------------------------------------

    def run(self) -> int:
        """Run the firing from the memory to the end (steps 2 to 6 of the list above).

        Returns
        -------
        int
            The exit status.
        """
        self.began = utc_text(self.commands.now())
        try:
            self.memory = memory.read(self.settings.folder)
            note = memory.needs_a_person(self.settings.folder)
        except BotMemoryError as error:
            line = " ".join(redact(f"Error: {error}").splitlines())
            sys.stderr.write(line + "\n")
            return 1
        try:
            if note is not None:
                return self._waiting()
            if self.memory.not_yet_up or self.memory.latest_behind:
                storage = self.settings.storage
                if (
                    storage is None
                    or storage.upload_target() != self.memory.upload_target
                ):
                    raise _person(
                        "the-upload-destination-changed",
                        "The bot cannot confirm the original settings for a pending upload.",
                    )
            self._sync()
            return self._end(self._after_a_done_run(), 0)
        except _EndedError as end:
            return self._end(str(end), 0)
        except _NeedsAPersonError as person:
            return self._ask(person)
        except _ToldToStopError:
            return self._end(_TOLD, 143)
        except Exception as error:
            self._leave_a_note_for(error)
            raise

    def _leave_a_note_for(self, error: Exception) -> None:
        """Write the note and the memory for an error that the bot does not know.

        The caller raises the same error again. What fails here is swallowed:
        the first error must reach the journal, and it is the one that counts.
        The note holds the class of the error only, never its words, which
        can name a path.

        Parameters
        ----------
        error : Exception
            The error that nothing foresaw.
        """
        person = _person(
            "the-bot-met-an-error-it-does-not-know",
            f"The bot met an error that it does not know: {type(error).__name__}. "
            "Its traceback is in the journal of the bot's service.",
        )
        with contextlib.suppress(Exception):
            self._write_the_note(person)
        with contextlib.suppress(Exception):
            self.memory = dataclasses.replace(self.memory, firings_waiting=0)
            self._end(words.line_for(person.decision), 1)

    def _waiting(self) -> int:
        """A note is there: count the firing, give no command, end with 1.

        Returns
        -------
        int
            1.
        """
        self.memory = dataclasses.replace(
            self.memory, firings_waiting=self.memory.firings_waiting + 1
        )
        return self._end(
            "needs_a_person: the note is there, and no command was given", 1
        )

    def _end(self, did: str, exit_status: int) -> int:
        """End the firing: write the memory with its line, and say the line.

        Parameters
        ----------
        did : str
            What the firing did, in one line.
        exit_status : int
            The exit status.

        Returns
        -------
        int
            ``exit_status``.
        """
        ended = utc_text(self.commands.now())
        if self.copy_failed:
            did = f"{did.rstrip('.')}. {self.copy_failed}"
        self.memory = dataclasses.replace(
            self.memory, last_firing=Firing(self.began, ended, did, exit_status)
        )
        memory.write(self.settings.folder, self.memory)
        say(did)
        return exit_status

    def _ask(self, person: _NeedsAPersonError) -> int:
        """Write the note, and end with 1.

        Parameters
        ----------
        person : _NeedsAPersonError
            Why, and the words for the note.

        Returns
        -------
        int
            1.
        """
        self._write_the_note(person)
        self.memory = dataclasses.replace(self.memory, firings_waiting=0)
        return self._end(words.line_for(person.decision), 1)

    def _the_state(self) -> str | None:
        """Give the state of the sync for the note, only if the bot knows it.

        Returns
        -------
        str or None
            None if no status was read; the state if it is a known one; else
            ``unknown``, so that no free text of the status reaches the note.
        """
        state = self.status.get("state")
        if state is None:
            return None
        if isinstance(state, str) and state in decide.KNOWN_STATES:
            return state
        return "unknown"

    def _write_the_note(self, person: _NeedsAPersonError) -> None:
        """Write the note, never over one that is there.

        Parameters
        ----------
        person : _NeedsAPersonError
            Why, and the words for the note.
        """
        decision = person.decision
        memory.ask_for_a_person(
            self.settings.folder,
            Note(
                at=utc_text(self.commands.now()),
                reason=decision.why,
                state=self._the_state(),
                words=person.said,
                read=decision.read,
            ),
        )

    def _look(self) -> None:
        """Stop the firing if the bot was told to stop.

        Raises
        ------
        _ToldToStopError
            If ``commands.told_to_stop`` is set.
        """
        if self.commands.told_to_stop:
            raise _ToldToStopError

    @contextlib.contextmanager
    def _watched(self) -> Generator[None]:
        """Look at the stop after a call, before its result or its error is used.

        Yields
        ------
        None
            Control, while the call runs.

        Raises
        ------
        _ToldToStopError
            After the block, if the bot was told to stop. It hides the
            block's own error: a result that came after a stop is no failure.
        """
        try:
            yield
        finally:
            self._look()

    def _save(self, **changes: Any) -> None:
        """Change the memory and write it.

        Parameters
        ----------
        **changes : Any
            The fields of the memory to change.
        """
        self.memory = dataclasses.replace(self.memory, **changes)
        memory.write(self.settings.folder, self.memory)

    # ---- the sync (step 4 of the list above) -----------------------------

    def _read_status(self) -> None:
        """Read the status, and keep the wait that it or the memory holds.

        The memory is written before any command is given after this.
        """
        self.status = self.commands.status()
        self.said += self.commands.errors_of_last_child()
        self._look()
        data = self.status.get("data_folder")
        # A reader with no write access leaves no note. Treat a busy lock
        # with an empty list as readers unknown, for the decision table only.
        if (
            isinstance(data, str)
            and self.status.get("working_now") is False
            and self.status.get("readers") == []
            and locks.in_use(SourceLayout(Path(data)).lock)
        ):
            self.status = {**self.status, "readers": None}
        kept = decide.wait_to_remember(
            self.status, self.memory, now=self.commands.now()
        )
        self._save(wait_until=kept)

    def _before(self) -> Decision:
        """Ask the table what to do before a run.

        Returns
        -------
        Decision
            The decision.
        """
        data = self.status.get("data_folder")
        where = Path(data) if isinstance(data, str) else self.settings.folder
        if not where.is_dir():
            where = self.settings.folder
        return decide.before_a_run(
            self.status,
            memory=self.memory,
            limits=self.settings.limits,
            now=self.commands.now(),
            free_bytes=self.commands.free_bytes(where),
        )

    def _sync(self) -> None:
        """Read the status and give runs until the table says to go on.

        Raises
        ------
        _EndedError
            If the table says to wait for NZGD or to end quietly, or a
            holder keeps the lock for the last try.
        _NeedsAPersonError
            If the table asks for a person.
        """
        loop = _Loop()
        self._read_status()
        decision = self._before()
        while decision.act is not Act.GO_ON:
            if decision.act is Act.GIVE_A_RUN:
                decision = self._give_a_run(loop)
            elif decision.act is Act.TRY_LATER:
                # After the sleep the loop goes back to its top: no run is
                # given before ``before_a_run`` has seen a status read now.
                self._wait_for_a_holder(loop)
                self._read_status()
                decision = self._before()
            else:
                self._end_by(decision)

    def _end_by(self, decision: Decision) -> NoReturn:
        """End the firing by a decision that is not to go on.

        Parameters
        ----------
        decision : Decision
            Wait for NZGD, end quietly, or a person.

        Raises
        ------
        _NeedsAPersonError
            For ``NEEDS_A_PERSON``, with the words that the package said.
        _EndedError
            For the others.
        """
        if decision.act is Act.NEEDS_A_PERSON:
            raise _NeedsAPersonError(decision, words.safe("\n".join(self.said)))
        raise _EndedError(words.line_for(decision))

    def _give_a_run(self, loop: _Loop) -> Decision:
        """Give a run of the sync, read the status again, and ask the table.

        Parameters
        ----------
        loop : _Loop
            The counts of this firing.

        Returns
        -------
        Decision
            What ``after_a_run`` says.

        Raises
        ------
        _NeedsAPersonError
            If this would be the fifth run of the firing.
        """
        if loop.runs >= MAX_RUNS:
            raise _person(
                "the-firing-gave-too-many-runs",
                f"The firing gave {MAX_RUNS} runs of the sync and the table "
                "still asks for one.",
                words.safe("\n".join(self.said)),
            )
        loop.runs += 1
        # Changed in memory only; it reaches the disk when the status after
        # the run is read (``_read_status`` writes the memory).
        self.memory = dataclasses.replace(self.memory, firings_held=0)
        if self.memory.one_run_allowed:
            # One run at most is let past the stops by count and by age, also
            # a run that is cut off: the mark is on the disk before the run.
            self._save(one_run_allowed=False)
        before = self.status
        code = self.commands.sync_run()
        self.said = list(self.commands.errors_of_last_child())
        self._look()
        self._read_status()
        decision = decide.after_a_run(
            before,
            code,
            self.status,
            memory=self.memory,
            limits=self.settings.limits,
            now=self.commands.now(),
            runs_given=loop.runs,
            unchanged_in_a_row=loop.unchanged + 1,
        )
        loop.unchanged = loop.unchanged + 1 if decision.act is Act.TRY_LATER else 0
        return decision

    def _wait_for_a_holder(self, loop: _Loop) -> None:
        """Sleep before the next try; at the last try, end the firing.

        Parameters
        ----------
        loop : _Loop
            The counts of this firing.

        Raises
        ------
        _EndedError
            After the last try, if firings in a row that a holder ended have
            not reached the limit.
        _NeedsAPersonError
            After the last try, if they have.
        """
        limits = self.settings.limits
        loop.tries += 1
        if loop.tries >= limits.tries_for_a_holder:
            held = self.memory.firings_held + 1
            # Changed in memory only; ``_end`` writes it with the firing's line.
            self.memory = dataclasses.replace(self.memory, firings_held=held)
            if held >= limits.firings_held:
                raise _person(
                    "another-command-holds-the-lock-each-week",
                    f"Another command held the lock at each of the last {held} "
                    "firings.",
                    words.safe("\n".join(self.said)),
                )
            raise _EndedError(
                f"another command still holds the lock after {loop.tries} tries; "
                "the firing ends and the next one tries again"
            )
        self.commands.sleep(limits.minutes_between_tries * 60)
        self._look()

    # ---- after a done run (step 5 of the list above) ---------------------

    def _after_a_done_run(self) -> str:
        """Do the steps a to l of step 5 of the module's list.

        Returns
        -------
        str
            The firing's line, when it ended well.

        Raises
        ------
        _EndedError
            If the firing ends before a version is made.
        _NeedsAPersonError
            If a person is needed.
        """
        self.today = utc_text(self.commands.now())[:10]
        self._mark_a_cut_off_build()
        self._copy_the_moves()
        earlier = self.memory.latest_behind is not None
        self._take_up_the_version()
        self._bring_latest(check_saved=earlier)
        last = self._last_build()
        due = self._is_due(last)
        if due is not None:
            return due
        self._room()
        version, commit = self._the_code()
        workspace = self._new_workspace(last)
        files = self._files()
        self._steps(workspace, files)
        checked = self._check(workspace, last, commit, files)
        self._keep_the_registry(workspace)
        return self._put_up(workspace, version, commit, checked, files)

    def _files(self) -> tuple[str, ...]:
        """Give the databases that a build makes.

        Returns
        -------
        tuple[str, ...]
            The files of the storage, or the default files of the settings.
        """
        storage = self.settings.storage
        return storage.files if storage else bot_settings.DEFAULT_FILES

    def _mark(self, workspace: Path, why: str) -> None:
        """Write the file that marks a build folder as not to be used.

        Parameters
        ----------
        workspace : Path
            The build folder.
        why : str
            One line.
        """
        with writing_text(workspace / NOT_TO_BE_USED) as stream:
            stream.write(why + "\n")

    def _mark_a_cut_off_build(self) -> None:
        """A build that an earlier firing began and did not end: mark it (a)."""
        cut = self.memory.unfinished_build
        if cut is None:
            return
        folder = Path(cut)
        if folder.is_dir() and not (folder / NOT_TO_BE_USED).exists():
            self._mark(folder, "a firing was cut off while it built here")
        self._save(unfinished_build=None)

    def _copy_the_moves(self) -> None:
        """Add what the runs since the last copy moved to the storage copy (b).

        The copy goes through the last run that the status names as done.
        A failure is counted in the memory and never holds the next steps
        back, but at the second failure in a row.

        Raises
        ------
        _NeedsAPersonError
            At the second failed try in a row.
        """
        storage = self.settings.storage
        if storage is None or storage.mirror_copy is None:
            return
        done = self.status.get("last_done")
        through = done.get("name") if isinstance(done, dict) else None
        data = self.status.get("data_folder")
        after = self.memory.storage_copy_through or storage.mirror_copy_through or ""
        try:
            with self._watched():
                if not isinstance(through, str) or not isinstance(data, str):
                    raise UploadError(
                        "The status names no last run that ended as done."
                    )
                folder = Path(data)
                # Keep a manual sync from moving files while rclone reads them.
                layout = SourceLayout(folder)
                with locks.hold(layout.lock, shared=True, holder="gex bot copy"):
                    refuse_half_applied(layout)
                    runs = upload.runs_to_copy(folder, after=after, through=through)
                    places = upload.what_runs_moved(folder, runs)
                    upload.copy_what_runs_moved(
                        folder,
                        places,
                        storage,
                        self.commands,
                        list_folder=self.settings.folder,
                    )
        except (UploadError, LockHeldError, SyncStop) as error:
            why = (
                _sentence(str(error))
                if isinstance(error, UploadError)
                else "The sync is busy or needs attention."
            )
            tries = self.memory.storage_copy_tries + 1
            self._save(storage_copy_tries=tries)
            if tries >= TRIES_OF_AN_UPLOAD:
                raise _person(
                    "the-storage-copy-of-the-mirror-failed-twice",
                    f"The storage copy of the mirror failed {tries} times: {why}",
                ) from None
            self.copy_failed = (
                f"The storage copy of the mirror failed: {why} "
                "The next firing in which a run of the sync ends as done tries again."
            )
        else:
            self._save(storage_copy_through=through, storage_copy_tries=0)

    def _upload_failed(
        self, what: str, tries: int, error: Exception, *, latest: bool = False
    ) -> NoReturn:
        """Count a failed try of an upload; ask for a person at the second.

        Parameters
        ----------
        what : str
            Words for the line: what failed.
        tries : int
            The tries that failed, this one counted.
        error : Exception
            The error of the upload; its words are the package's own.
        latest : bool
            True if it was ``latest`` that failed, not a version.

        Raises
        ------
        _NeedsAPersonError
            If ``tries`` has reached the limit.
        _EndedError
            Otherwise.
        """
        if tries >= TRIES_OF_AN_UPLOAD:
            why = f"{what} failed {tries} times: {_sentence(str(error))}"
            if latest:
                raise _person("latest-could-not-be-brought-up", why)
            raise _person("the-upload-failed-twice", why)
        raise _EndedError(
            f"{what} failed: {_sentence(str(error))} The next firing tries again."
        )

    def _version_is_up(self, workspace: Path, name: str) -> None:
        """Note that a version is up, and that ``latest`` is behind.

        Parameters
        ----------
        workspace : Path
            The build of the version.
        name : str
            The name of the version.
        """
        up = Version(name, workspace, utc_text(self.commands.now()))
        self._save(
            last_version=up, not_yet_up=None, latest_behind=Pending(workspace, name, 0)
        )

    def _try_to_put_up(
        self, staged: Path, storage: BotStorage, *, check_bytes: bool = False
    ) -> None:
        """Try once to put up the version that the memory holds as not yet up.

        The one method of the first try and of the take-up. While the bot has
        not made sure that the dated folder is absent (``began`` is False), it
        looks first. A folder that is there was not made by the bot: nothing is
        written, the build is marked, and a person is asked. A failed look is
        a failed try, and ``began`` stays False. After a good look the memory
        says ``began`` before the next call, so a cut-off copy is finished by
        the next try, which then makes no look.

        Parameters
        ----------
        staged : Path
            The folder to upload.
        storage : BotStorage
            The storage.
        check_bytes : bool
            Check the sums again on a later firing.

        Raises
        ------
        UploadError
            If a step failed: the caller counts a try.
        _NeedsAPersonError
            If a folder of the version's name was on the storage before the
            bot's first write.
        """
        pending = self.memory.not_yet_up
        assert pending is not None
        with self._watched():
            upload.check_staged(staged, storage, check_bytes=check_bytes)
        if not pending.began:
            try:
                with self._watched():
                    upload.refuse_if_there(pending.name, storage, self.commands)
            except VersionIsThereError:
                self._mark(
                    pending.workspace,
                    "a folder of this version's name was on the storage already",
                )
                self._save(not_yet_up=None, upload_target=None)
                raise _person(
                    "the-version-is-on-the-storage-already",
                    f"A folder named {pending.name} was on the storage before "
                    "the bot wrote anything there. The bot wrote nothing into it.",
                ) from None
            pending = dataclasses.replace(pending, began=True)
            self._save(not_yet_up=pending)
        with self._watched():
            upload.put_up(staged, pending.name, storage, self.commands, resume=True)

    def _count_a_failed_try(self, error: UploadError) -> NoReturn:
        """Count a failed try of the version that is not yet up, and end or ask.

        Parameters
        ----------
        error : UploadError
            What failed.

        Raises
        ------
        _NeedsAPersonError
            At the second failed try.
        _EndedError
            At the first.
        """
        pending = self.memory.not_yet_up
        assert pending is not None
        tries = pending.tries + 1
        self._save(not_yet_up=dataclasses.replace(pending, tries=tries))
        self._upload_failed("the upload of a version", tries, error)

    def _take_up_the_version(self) -> None:
        """A version that is not yet up: put it up again (c).

        Raises
        ------
        _EndedError
            At the first failed try.
        _NeedsAPersonError
            At the second, or where a folder of the version's name was on
            the storage before the bot wrote anything.
        """
        pending = self.memory.not_yet_up
        storage = self.settings.storage
        if pending is None or storage is None:
            return
        staged = pending.workspace / "upload" / pending.name
        try:
            self._try_to_put_up(staged, storage, check_bytes=True)
        except UploadError as error:
            self._count_a_failed_try(error)
        else:
            self._version_is_up(pending.workspace, pending.name)

    def _bring_latest(self, *, check_saved: bool = False) -> None:
        """Bring ``latest`` up to date.

        Parameters
        ----------
        check_saved : bool
            Check the dated folder again when an earlier firing put it up.

        Raises
        ------
        _EndedError
            At the first failed try.
        _NeedsAPersonError
            At the second.
        """
        behind = self.memory.latest_behind
        storage = self.settings.storage
        if behind is None or storage is None:
            return
        try:
            with self._watched():
                if check_saved:
                    staged = behind.workspace / "upload" / behind.name
                    upload.check_dated(staged, behind.name, storage, self.commands)
                upload.bring_latest(behind.name, storage, self.commands)
        except UploadError as error:
            tries = behind.tries + 1
            self._save(latest_behind=dataclasses.replace(behind, tries=tries))
            self._upload_failed("bringing latest up to date", tries, error, latest=True)
        else:
            self._save(latest_behind=None, upload_target=None)

    def _last_build(self) -> Path:
        """Give the workspace of the last good build.

        Returns
        -------
        Path
            The workspace of the last version, or the last build by hand.
        """
        last = self.memory.last_version
        return last.workspace if last else self.settings.last_build_by_hand

    def _is_due(self, last: Path) -> str | None:
        """Ask whether a build is due (e).

        Parameters
        ----------
        last : Path
            The workspace of the last good build.

        Returns
        -------
        str or None
            None if a build is due; else the line that says why not.

        Raises
        ------
        _NeedsAPersonError
            If the last build cannot be read.
        """
        kept = self.memory.last_version
        try:
            due, why = build.is_due(
                self.status,
                last,
                last_uploaded_at=kept.uploaded_at if kept else None,
                limits=self.settings.limits,
                now=self.commands.now(),
            )
        except BuildError as error:
            raise _person(
                "the-last-build-cannot-be-read", _sentence(str(error))
            ) from None
        return None if due else why

    def _room(self) -> None:
        """Check that the builds folder is there, and its free disk (f).

        Raises
        ------
        _NeedsAPersonError
            If it is below the limit.
        """
        if not self.settings.builds.is_dir():
            raise _person(
                "the-folder-of-the-builds-is-not-there",
                "The folder of the builds named in bot.toml is not there.",
            )
        need = self.settings.limits.free_gb_before_a_build
        if self.commands.free_bytes(self.settings.builds) < need * decide.GB:
            raise _person(
                "the-disk-is-nearly-full",
                f"The free disk of the builds folder is below {need} GB.",
            )

    def _the_code(self) -> tuple[str, str]:
        """Check the bot's own code, and read its version and commit (f).

        Returns
        -------
        tuple[str, str]
            The version and the commit.

        Raises
        ------
        _NeedsAPersonError
            If the code is not a release, or its version or commit is not
            of the form that a version's name needs.
        """
        with self._watched():
            why = build.check_the_code(self.commands, self.clone)
        if why is not None:
            raise self._not_a_release(why)
        with self._watched():
            code, text = self.commands.output("--version")
        lines = text.splitlines()
        version = lines[0] if code == 0 and len(lines) == 1 else ""
        commit = provenance.code_commit(self.clone)
        if not _VERSION.fullmatch(version):
            raise self._not_a_release(
                "gex does not print one version of the form 1.2.3"
            )
        if not _COMMIT.fullmatch(commit):
            raise self._not_a_release(
                "the commit of the bot's code is not a whole commit"
            )
        return version, commit

    def _not_a_release(self, why: str) -> _NeedsAPersonError:
        """Make the error for a code that is not a release.

        Parameters
        ----------
        why : str
            The sentence.

        Returns
        -------
        _NeedsAPersonError
            The error to raise.
        """
        return _person("the-bots-code-is-not-a-release", _sentence(why))

    def _new_workspace(self, last: Path) -> Path:
        """Make the new workspace, and note it as unfinished (g).

        Parameters
        ----------
        last : Path
            The workspace of the last good build.

        Returns
        -------
        Path
            The new workspace.

        Raises
        ------
        _NeedsAPersonError
            If it cannot be made.
        """
        builds = self.settings.builds
        seen = {p.name for p in builds.iterdir()} if builds.is_dir() else set()
        try:
            with self._watched():
                workspace = build.new_workspace(
                    self.settings, last, self.commands, today=self.today
                )
        except BuildError as error:
            self._mark_a_refused_workspace(seen)
            raise _person(
                "the-new-workspace-is-not-right", _sentence(str(error))
            ) from None
        self._save(unfinished_build=str(workspace))
        return workspace

    def _mark_a_refused_workspace(self, seen: set[str]) -> None:
        """Mark the folder that a refused new workspace left, if it can be told.

        ``build.new_workspace`` does not give the folder back when it raises,
        so it is found as the one folder of the builds that begins with
        today's date and was not there before the call. If it cannot be told
        which one it is (none, or more than one), nothing is marked.

        Parameters
        ----------
        seen : set[str]
            The names in the builds folder before the call.
        """
        builds = self.settings.builds
        new = [
            p
            for p in (builds.iterdir() if builds.is_dir() else ())
            if p.is_dir() and p.name not in seen and p.name.startswith(self.today)
        ]
        if len(new) == 1:
            self._mark(new[0], "a new workspace was refused here")

    def _steps(self, workspace: Path, files: tuple[str, ...]) -> None:
        """Give the steps of the build (h).

        Parameters
        ----------
        workspace : Path
            The new workspace.
        files : tuple[str, ...]
            The databases to make.

        Raises
        ------
        _NeedsAPersonError
            If a step failed.
        """
        with self._watched():
            failed = build.build(workspace, self.commands, files)
        if failed is None:
            return
        self._mark(workspace, "a step of the build failed")
        self._save(unfinished_build=None)
        first, _, rest = failed.partition("\n")
        raise _person("a-step-of-the-build-failed", first, rest)

    def _check(
        self, workspace: Path, last: Path, commit: str, files: tuple[str, ...]
    ) -> Checked:
        """Check the build (i).

        Parameters
        ----------
        workspace : Path
            The new workspace.
        last : Path
            The workspace of the last good build.
        commit : str
            The commit of the bot's code.
        files : tuple[str, ...]
            The databases that were to be made.

        Returns
        -------
        Checked
            The result, which is good.

        Raises
        ------
        _NeedsAPersonError
            If a check failed.
        """
        with self._watched():
            checked = build.check_the_build(
                workspace, last, self.commands, clone_commit=commit, files=files
            )
        if checked.good:
            return checked
        why = _sentence(checked.why or "a check of the build failed")
        self._mark(workspace, f"a check of the build failed: {why}")
        self._save(unfinished_build=None)
        raise _person("the-build-failed-a-check", why)

    def _keep_the_registry(self, workspace: Path) -> None:
        """Keep a dated copy of the registry of ids (j).

        Parameters
        ----------
        workspace : Path
            The new workspace; its folder name dates the copy.

        Raises
        ------
        _NeedsAPersonError
            If the copy cannot be made.
        """
        # The build passed every check: it is good, and it is not marked.
        self._save(unfinished_build=None)
        try:
            build.keep_a_copy_of_the_registry(
                self.settings, build.registry_of(self.settings), today=workspace.name
            )
        except BuildError as error:
            raise _person(
                "the-registrys-copy-could-not-be-made",
                f"The build in {workspace.name} is good; only the copy of the "
                f"registry of ids could not be made: {_sentence(str(error))}",
            ) from None

    def _put_up(
        self,
        workspace: Path,
        version: str,
        commit: str,
        checked: Checked,
        files: tuple[str, ...],
    ) -> str:
        """Stage the version and put it up, then bring ``latest`` up to date (k).

        Parameters
        ----------
        workspace : Path
            The new workspace.
        version : str
            The release of the package.
        commit : str
            The commit of the bot's code.
        checked : Checked
            The good result of the checks.
        files : tuple[str, ...]
            The databases of the version.

        Returns
        -------
        str
            The firing's line.

        Raises
        ------
        _EndedError
            If an upload fails the first time.
        _NeedsAPersonError
            If the version cannot be staged, or a folder of its name was on
            the storage before the bot wrote anything.
        """
        name = upload.name_of(self.today, version)
        storage = self.settings.storage
        if storage is None:
            self._save(
                last_version=Version(name, workspace, utc_text(self.commands.now()))
            )
            return (
                f"the version {name} was built and checked; no storage is set, "
                "so nothing went up"
            )
        staged = self._stage(workspace, name, version, commit, checked, files)
        self._save(
            not_yet_up=Pending(workspace, name, 0),
            upload_target=storage.upload_target(),
        )
        try:
            self._try_to_put_up(staged, storage)
        except UploadError as error:
            self._count_a_failed_try(error)
        self._version_is_up(workspace, name)
        self._bring_latest()
        return f"the version {name} was built, checked and put up, and latest is equal"

    def _stage(
        self,
        workspace: Path,
        name: str,
        version: str,
        commit: str,
        checked: Checked,
        files: tuple[str, ...],
    ) -> Path:
        """Make the folder that goes up, with its note.

        Parameters
        ----------
        workspace : Path
            The new workspace.
        name : str
            The name of the version.
        version : str
            The release of the package.
        commit : str
            The commit of the bot's code.
        checked : Checked
            The good result of the checks.
        files : tuple[str, ...]
            The databases of the version.

        Returns
        -------
        Path
            The staged folder.

        Raises
        ------
        _NeedsAPersonError
            If it cannot be made.
        """
        done = self.status.get("last_done")
        run = done.get("name") if isinstance(done, dict) else None
        last = self.memory.last_version
        facts = {
            "built_on": self.today,
            "version": version,
            "commit": commit,
            "sync_run": run if isinstance(run, str) else "unknown",
            "counts": checked.facts.get("counts", {}),
            "compare_lines": checked.facts.get("compare_lines", []),
            "compared_with": last.name if last else None,
        }
        try:
            staged = upload.stage(workspace, name, files)
            upload.write_the_note(staged, name=name, facts=facts)
        except UploadError as error:
            raise _person(
                "the-version-could-not-be-staged",
                f"The version could not be staged: {_sentence(str(error))}",
            ) from None
        return staged

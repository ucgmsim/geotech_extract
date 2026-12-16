# The bot

- **What this page is for:** it shows you how to look after the bot: see
  what it did, mend what stopped it, give it new code, and set it up.
- **When you need it:** when `gex bot status` says that the bot waits for a
  person, when a version did not come on the storage, when a new release of
  the code is ready, or when the bot must move to another machine.
- **Before you start:** you need a person who may act as the bot (the
  members of the group sudo of the machine, and root). The bot's folder is
  `<bot folder>`. Practise on made-up data first (see
  [Practise first](#practise-first)).

The bot is a program that a timer starts once a week. One start is a
*firing*. The bot runs the sync, and after a run that ended as done it
builds a new *version* of the databases, if one is due, and puts it on the
group's storage. The words of the package are in the
[glossary](glossary.md). The README gives every key and exit status of the
three commands, in [The bot: `gex bot`](../README.md#the-bot-gex-bot).

Words that stand in angle brackets are names that this page does not know.
Put the names of your machine in their place:

| Word | What it is |
| --- | --- |
| `<drive>` | The drive where the data and the bot live. |
| `<data folder>` | `root` of every `config.toml`. The sync's folder is `<data folder>/nzgd`. |
| `<bot folder>` | The bot's own folder. |
| `<clone>` | The bot's own clone of the repository, in the folder code/geotech_extract of the bot's folder. |
| `<bot>` | The bot's account. |
| `<readers>` | The group of the people who may read the data. |
| `<remote>:<folder of the versions>` | Where the versions go on the group's storage. |
| `<remote>:<folder of the copy>` | Where the storage copy of the mirror and the archive is, if the bot keeps one. |
| `<remote>:<a trial folder>` | A folder on the storage that a person makes for the test of the hash (step 13), and that no setting names. |

## What the bot does

One firing, in this order (the code is `geotech_extract/bot/firing.py`):

1. It holds its lock alone. If another firing holds it, the firing ends with status 0.
2. It reads its memory and its note. If it cannot, it ends with status 1.
3. If the note `NEEDS_A_PERSON` is there, it gives no command and ends with status 1.
4. Where a version or `latest` is not yet up, it checks that the settings of the storage are those that it had when that work began. If they are not, it asks for a person, and does nothing on the storage.
5. It reads the status of the sync, and asks the table of `geotech_extract/bot/decide.py` what to do. Where the status lists no reader, it tries the sync's lock for an instant: a reader that left no note is then found, and the bot waits.
6. It gives `gex sync run` while the table says so, at most 4 times.
7. After a run that ended as done, it marks a build that an earlier firing cut off.
8. Where `bot.toml` sets a storage copy of the mirror, it adds to that copy the files that the runs since the last copy moved (the moves that were made, read from the sync's store). It copies the manifest of each archive too. It holds the sync's lock shared while it copies, and refuses a run that is half applied. A copy that fails once does not hold anything back; the next firing in which a run of the sync ends as done tries again.
9. It takes up a version that is built and not yet up, and brings `latest` up to date.
10. It asks whether a build is due. If not, the firing ends.
11. It checks the free disk and the bot's own code.
12. It makes a new workspace, gives the steps of the build, and checks the build.
13. It keeps a dated copy of the registry of ids.
14. It puts the version up, and brings `latest` up to date. Every end writes the memory.

**A version** is a dated folder on the storage, such as
`2027-01-09_gex-1.0.0`. Once it is whole, nobody changes it. `latest` is a
folder that the bot makes equal to the newest version, so that one share
link always points to the same folder. The bot writes the files of `latest`
one at a time. While a copy runs, or after a copy failed, `latest` can hold
files of two versions. For research, do not take the files of `latest`.
Download a dated version, check it with `sha256sum --check SHA256SUMS.txt`,
and check that you have every file that its note lists. Cite its date and
its release.

**The storage copy of the mirror and the archive.** The sync keeps the
files of NZGD in its `mirror/`, and moves a file that NZGD withdraws or
changes into `archive/<run>/`: after that, the archive is the only place
where that file still is. The group keeps a copy of both on its storage
(`mirror_copy` in `bot.toml`). After each run that ended as done, the bot
reads from the sync's store the moves that the runs since the last copy
made, and adds those files to the copy. It checks them after. While it
copies, it holds the sync's lock shared: other readers can work, but a
`gex sync run` that you give by hand must wait until the copy ends. With
the archive of each run it copies that run's `manifest.tsv`, which says why
each file was archived. It only adds and writes over. It never deletes or
renames on the storage. So a file that NZGD renamed is there under both
names, and a file that NZGD withdrew stays. The copy keeps old files, and
it is not an exact copy of the mirror. A file that two runs moved between
two copies reaches the copy under its last name only. The copy is never in
the folder of the versions. The list of the names of the files is a file in the bot's
folder, named `copy-list-<time>-<letters>.txt`, that only the bot can read.
It is removed when the copy ends. If a firing was killed and left one, the
next copy removes it first (a folder or a link of that name is left alone).
Once the bot has made a copy, it goes by the mark in its memory (the run
through which it has copied); `mirror_copy_through` is read only while the
memory holds no mark. `gex bot status` says how far the copy has come (the
line `The storage copy`).

A build is due when both are true. The mirror or the catalog changed since
the last build. The last version is at least 28 days old (the limit
`days_between_builds`).

**What the bot never does.** It never gives one of the four dangerous
options (rule 3 of [AGENTS.md](../AGENTS.md) names them). It never mends
anything. It removes nothing on the storage, and on the machine only its own
temporary files: the list of a copy, a staged folder that failed, and a file
that ends in `.part`. It never starts again by itself after a stop. It never
asks NZGD inside a wait that NZGD asked for.

## See what it did

Give this, as yourself:

```bash
gex bot status "<bot folder>/bot.toml"
```

It writes nothing and needs no key. For a bot that waits for a person, it
prints lines like these (a made-up example):

```text
Waits for a person: yes, since 2027-03-06T22:41:07Z; 2 firings have passed since.
  Why: the upload of a version failed 2 times: The step 'copy the version' failed: rclone ended with status 1; the dated folder stays on the storage as it is, and the next try can go on with it.
  State of the sync: done
  Read: docs/the-bot.md#the-upload-failed-twice
  When you have looked: gex bot resume <bot folder>/bot.toml
Last firing: began 2027-03-13T22:00:03Z, ended 2027-03-13T22:00:03Z, exit status 1.
  It did: a person is needed: the note is there, and no command was given
Last version that is up: 2027-02-06_gex-1.0.0, since 2027-02-06T23:10:41Z, built in <bot folder>/builds/2027-02-06.
A version that is not yet up: 2027-03-06_gex-1.0.0, tried 2 times and failed.
Firings in a row that another command held the lock: 0.
The next run is let past the stops by count and by age: no.
The key file secret/nzgd.env: set.
```

The line `Read:` names the heading of this page to read. The systemd tools say
whether the service and the timer are alive (as root, or as yourself):

```bash
systemctl status gex-bot.service
systemctl list-timers gex-bot.timer
```

The log of each firing is a file in the folder `log` of the bot's folder,
named by its start time.

**The bot sends no message when it stops, and nothing else tells you.** We
recommend a look after each weekly firing, by a person that the group
names. As yourself, give these commands:

```bash
gex bot status "<bot folder>/bot.toml"
systemctl status gex-bot.timer gex-bot.service
```

The line `Last firing` of `gex bot status` should be at most 8 days old. If it
is older, the service did not start, or it failed before it wrote the
memory (for example the key file is gone, or the drive is not mounted). Read
the journal with `journalctl -u gex-bot.service`.
Then read the date in the note of `latest` on the storage (the file
`README.txt` in the folder `latest`).

## It stopped

A stop is the file `NEEDS_A_PERSON` in the bot's folder. The firing ends
with status 1. Every later firing does nothing, until a person gives
`gex bot resume`.

The note names one heading below. Find the heading, do its steps, and only
then give the last command (`gex bot resume`, as the bot: see
[Act as the bot](#act-as-the-bot)). The bot never mends. If you resume
before the cause is mended, the bot meets it again and stops again.
`gex bot resume` also lets the next run that the bot gives go past the two
stops by count and by age ([Too many runs did not end](#too-many-runs-did-not-end)
and [No done run for too long](#no-done-run-for-too-long)), once.

**A wait that NZGD asked for is not a stop.** The bot gives no command and
no note, and tries again at the next firing. Only a wait with no end that a
clock can show asks for a person: see
[NZGD asked for a wait that has no end](#nzgd-asked-for-a-wait-that-has-no-end).

### The sync needs a person

**What the bot saw.** The status of the sync says that the sync needs a
person (`needs_a_person` is true).

**What it means.** The sync stopped, and says itself that it cannot go on
alone. The note holds its own words.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read the lines `State:`, `Why:` and `Do:`.
2. Find its message in [what the message means and what to do](tasks/recover-a-stopped-sync.md#2-what-the-message-means-and-what-to-do), and do what it says.
3. A run that mends it needs the key: see [Act as the bot](#act-as-the-bot).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once `gex sync status` says that no person is needed.

### The status cannot be read

**What the bot saw.** `gex sync status --json` gave an error, or a format
that is not 1, or left out a key that the table reads.

**What it means.** The sync's store is of another schema than the bot's
code knows, or it is not a sync store, or a command was cut off.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read its one line `Error:`.
2. If it says that the store is of schema version n and that the next `gex sync run` brings it there, the store is of an EARLIER schema. Give one `gex sync run` as the bot ([Act as the bot](#act-as-the-bot) shows how). It brings the store on.
3. If it says that this version of gex does not know that schema, the store is of a LATER schema than the bot's code knows. The bot's code is older than the store: give the bot the release that wrote it ([Give the bot a new release of the code](#give-the-bot-a-new-release-of-the-code)).
4. For any other line, follow [`gex sync status` was refused](tasks/recover-a-stopped-sync.md#gex-sync-status-was-refused).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once `gex sync status` prints its lines with no error.

### The bot's memory cannot be read

**What the bot saw.** The wait that the bot remembers in `state.json` is
not a time it can read. Or `state.json` cannot be read at all: then
`gex bot run` and `gex bot status` end with one line `Error:`, and no note is written.

**What it means.** The bot's memory is damaged. The memory holds only
what the bot did last, so it can be begun again. It holds no id: the ids are
in the registry of ids. A wait that NZGD asked for is in the sync's store,
and the bot reads it from the status at every firing.

**What to do.** All steps as the bot, in `<bot folder>`.

1. Copy `state.json` to a name with the date, such as `state-2027-03-13.json`, and keep it.
2. Read in that copy the key `last_version`: its `workspace` is the build of the last version that is up. Read the key `not_yet_up` too, if it holds a name.
3. Move `state.json` aside to a second name with the date. The bot then begins with an empty memory.
4. In `bot.toml`, set `last_build_by_hand` to that `workspace`, so that the next build is compared with it and not with an older one.
5. If a version was not yet up, its dated folder on the storage may be half filled. A person looks at it. Delete nothing: the next build makes a version of a later date. A build made on the same date would meet that folder, write nothing into it, and ask for a person: see [The version is on the storage already](#the-version-is-on-the-storage-already).
6. Give `gex bot status "<bot folder>/bot.toml"`. It must print its lines.

An empty memory also forgets how far the storage copy of the mirror has come,
so the bot copies again every run since `mirror_copy_through`: this is slower,
and harmless.

An empty memory also forgets WHEN the last version went up, so the next
build is due as soon as the mirror has changed, not 28 days later. It forgets
a `latest` that was behind (it stays so until the
next version), a build that was cut off (its folder is not marked
`NOT_TO_BE_USED.txt`: look in the folder `builds` and mark it by hand), and
the counts of firings.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. If `state.json` could not be read at all, no note is there: give no `gex bot resume`. The next firing goes on.

### The first run is a person's

**What the bot saw.** The sync's state is `no_run_yet`: no run of the sync
was ever given in the folder that the bot looks at.

**What it means.** Either this is a new set-up, or `root` in the sync's
`config.toml` leads to an empty folder. The first run is always a person's.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"`. The line `Data folder:` must show `<data folder>/nzgd`.
2. If it shows another folder, `root` is wrong: mend `config.toml` of the sync's workspace.
3. If the folder is right and has never been synced, give the first run by hand with a plan that you read first: see [Part 1: bring the mirror up to date](tasks/run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once a run has ended as done.

### Too many runs did not end

**What the bot saw.** The last 3 runs or more (the limit `runs_not_done`)
stopped, and none ended as done since.

**What it means.** Something stops each run. The bot reads the same numbers
from `gex sync status` at each firing, and stops before any run until a
person has mended the cause and given `gex bot resume`.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read the line `Why:`, and the reports of the last runs.
2. Find that message in the page on recovery, and mend its cause: [find the run and read what it says](tasks/recover-a-stopped-sync.md#1-find-the-run-and-read-what-it-says).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, when nothing is wrong any more. The next run that the bot gives is let past this stop once. If it ends as done, the bot goes on. If not, the bot stops here again, and the message of that run is what to mend. Give no run by hand.

### No done run for too long

**What the bot saw.** The last run that ended as done ended more than 21
days ago (the limit `days_without_a_done_run`). Or no run ever ended as
done, and the unfinished run began that long ago.

**What it means.** Either the firings did not run (the machine was off, the
drive was not there), or each run stopped. The bot looks at the same dates at
each firing and stops before any run until a person has mended the cause and
given `gex bot resume`.

**What to do.**

1. As root, give `systemctl list-timers gex-bot.timer`, and read the last log in the folder `log` of the bot's folder.
2. As the bot, give `gex sync status "<bot folder>/sync"` and read the lines `Run:` and `Why:`, and the reports of the last runs.
3. Mend what you find: [find the run and read what it says](tasks/recover-a-stopped-sync.md#1-find-the-run-and-read-what-it-says).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, when nothing is wrong any more (the machine was off, NZGD was down). The next run that the bot gives is let past this stop once. If it ends as done, the bot goes on. If not, the bot stops here again, and the message of that run is what to mend. Give no run by hand.

### The disk is nearly full

**What the bot saw.** The free disk is below a limit. The note says which:
the data folder, below `free_gb_before_a_run` GB (before a run), or the
folder of the builds, below `free_gb_before_a_build` GB (before a build).

**What it means.** A run or a build could stop half way for lack of room,
and a stopped run must be recovered by a person.

**What to do.**

1. Give `df -h <data folder>` and `df -h <bot folder>/builds`.
2. Add room, or ask the group which old build may go. Never delete what [What you must never delete](getting-started.md#4-what-you-must-never-delete) lists.
3. Keep the build that `gex bot status` names as `built in` for the last version, and the last build made by hand. Give `gex bot status "<bot folder>/bot.toml" --json` and keep the `workspace` of `last_version`, of `not_yet_up` and of `latest_behind`, where they are not `null`. Keep the folder of the registry's copies too (the key `registry_copies` of `bot.toml`).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the free disk is above the limit.

### NZGD asked for a wait that has no end

**What the bot saw.** NZGD asked the sync to wait, and no clock can show
when the wait ends (`nzgd_wait_unknown` is true).

**What it means.** A wait with an end is not a stop (see above). One with
no end asks for a person, so that nobody asks NZGD too early.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync" --json` and read `nzgd_wait_unknown`.
2. Find out from NZGD what is wrong, and when it is safe to ask again. Send NZGD no request before that.
3. Then give a `gex sync run "<bot folder>/sync"` by hand, as the bot, with the key as [Act as the bot](#act-as-the-bot) shows.
4. Read [the API asks this client to wait](tasks/recover-a-stopped-sync.md#the-api-asks-this-client-to-wait-n-s-more-than-the-3600-s-it-waits).

**Then:** once that run has ended as done, `gex bot resume "<bot folder>/bot.toml"`, as the bot. The bot goes on from there.

### A run was refused before it began

**What the bot saw.** `gex sync run` ended with a status that is not 0, and
the status of the sync shows no change. No other command holds the lock.

**What it means.** The run was refused before it did anything: the key is
not set, the sync's folder is owned by another account, the configuration
is wrong, or similar. The note holds the package's `Error:` line.

**What to do.**

1. Give `gex bot status "<bot folder>/bot.toml"`. The line `The key file` says `set`, `not set` or `not for you to read`.
2. Read the line `The package said:` and find it in [the command was refused before it began](tasks/recover-a-stopped-sync.md#the-command-was-refused-before-it-began).
3. If the key file is `not set`, the person who owns the key writes it (see [Set the bot up on a machine](#set-the-bot-up-on-a-machine), the secrets).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the cause is mended.

### Another command holds the lock each week

**What the bot saw.** At each of the last 3 firings (the limit
`firings_held`), another command held the sync's lock. At each, the bot
tried 6 times, an hour apart (`tries_for_a_holder`, `minutes_between_tries`).

**What it means.** A person works on the sync every Saturday night, or a
command stays stuck and holds the lock.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read who holds the lock.
2. Where the status lists no holder, a reader may hold the lock and have left no note (an account that may read the data and not write there does so). Find the process: as yourself, give

   ```bash
   lslocks -u -o PID,COMMAND,MODE,PATH | grep "<data folder>/nzgd/state/lock"
   ```

   The program lslocks lists each lock of the machine with the process id of its holder. On a test machine, a shared lock that a program held on a temporary file was listed with its process id, its command, the mode READ and its path. If the line names no path, ask a person who has root to give the same command with sudo. If it prints nothing, no process on this machine holds the lock now: see step 4.
3. Never stop a `gex` command that you did not start. Wait until the command of that person ends, or ask them to end it.
4. If no command runs and the lock stays held, follow [the lock cannot be held exclusively now](tasks/recover-a-stopped-sync.md#the-lock-rootnzgdstatelock-cannot-be-held-exclusively-now).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once no command holds the lock.

### The lock stays held

**What the bot saw.** In one firing, the run was refused 3 times in a row,
and a holder of the lock showed each time.

**What it means.** The same as
[Another command holds the lock each week](#another-command-holds-the-lock-each-week),
within one firing.

**What to do.** Do the steps of that section.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once no command holds the lock.

### The apply does not finish

**What the bot saw.** After 2 runs in one firing, the state of the sync is
still `half_applied`: a run carried out its plan only in part.

**What it means.** The apply stops again at the same place (a full disk, a
folder that cannot take a move, or a file that is not what was fetched).

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read the lines `Why:` and `Log:`.
2. Follow [the run stopped in its apply or its catalog](tasks/recover-a-stopped-sync.md#the-run-stopped-in-its-apply-or-its-catalog).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the status no longer says `half_applied`.

### The bot does not know what it sees

**What the bot saw.** The state and the next action of the sync fit no row
of the table. For example, a run ended with status 0, and the state is not
`done`.

**What it means.** The bot never guesses. A person must read what the sync
says, and judge.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read the lines `State:`, `Why:` and `Do:`.
2. Read the report of the run, and the plan if it stopped at one. Mend the cause (a typo in `types`, say).
3. Follow [what the message means and what to do](tasks/recover-a-stopped-sync.md#2-what-the-message-means-and-what-to-do).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the cause is mended. The next firing gives a run again, and stops again if the cause is still there.

### The firing gave too many runs

**What the bot saw.** The firing gave 4 runs of the sync, and the table
still asked for one.

**What it means.** Each run ends in a state that asks for another run, and
the firing does not go on for ever.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read the line `Why:`.
2. Read the report of the last run: [find the run and read what it says](tasks/recover-a-stopped-sync.md#1-find-the-run-and-read-what-it-says).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once a run has ended as done.

### The run is more than a day old and did not end

**What the bot saw.** The bot gave a run of the sync, and after it the status
says `next_run_ends_it`: a run that has not ended, and that the next run would
end and replace.

**What it means.** The sync gives this state when the run that has not ended
began 24 hours ago or more and is before its fetch, or when it kept other types
than those configured now. The sync itself says that no person is needed: the
next `gex sync run` ends that run and lists NZGD again from the start. But the
bot's own run should not be old and unfinished. A run that stopped at a
safeguard of its plan is before its fetch too, and once it is a day old the
status reads it this way, and `needs_a_person` is false. Only the line `Why:` of
`gex sync status` still names what stopped the run. So the bot asks for a
person, to be sure that no safeguard is passed over.

**What to do.**

1. As the bot, give `gex sync status "<bot folder>/sync"` and read the lines `State:`, `Why:` and `Do:`, then the report and the log of the last run: why did it stop?
2. Where a safeguard of the plan stopped it, follow [the run stopped at its plan](tasks/recover-a-stopped-sync.md#the-run-stopped-at-its-plan-a-safeguard).
3. If the types in `config.toml` were changed during the run, check that they are the types that you want.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once you know why the run stopped. The next run that the bot gives ends that run and lists NZGD again from the start.

### The upload destination changed

**What the bot saw.** A version, or an update of `latest`, is not yet up
(`gex bot status` says `A version that is not yet up` or `A latest that is
behind`). The settings of the storage in `bot.toml` are not those that the
bot had when it began that upload, or they are not there. The bot stopped
before the sync. It wrote nothing on the storage.

**What it means.** The bot saves a hash of the program of rclone, the file of
its configuration, the folder of the versions and the list `files`, with the
work that is not done. It cannot say that the new settings point to the same
place, and a dated folder that it began in one place must not be finished in
another. The hash does not see a change inside the rclone configuration: a
remote name may now point to another account. A memory that holds waiting
work and no hash (it was changed by hand) stops the bot too.

**What to do.**

1. Check that `bot.toml` still names the original program, configuration
   file, folder of the versions and list `files`, and that the remote still
   uses the same account and folder. Do not edit `state.json`.
2. If the settings were changed by mistake, put the original ones back. Then
   give `gex bot resume "<bot folder>/bot.toml"`, as the bot. The next firing
   finishes the upload at the old place.
3. If the original settings cannot be put back (the old storage is gone, or
   the memory holds no hash), give up the work that waits. Follow the steps of
   [The bot's memory cannot be read](#the-bots-memory-cannot-be-read), and in its
   step 4 give for `last_build_by_hand` the `workspace` of
   `last_version`, the last version that IS up. Where the memory holds no
   `last_version`, leave `last_build_by_hand` as it is. The empty memory holds
   no waiting work and no hash, so the bot no longer asks for the old place.
   For a version that was not yet up, nothing of it is on the new place: the
   bot builds again, and puts up the new version there. For a `latest` that is
   behind, the version itself is up at the old place, and nothing goes to the
   new place until the bot puts up its next version.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The bot builds
again when a build is next due (as for an empty memory, see the end of
[The bot's memory cannot be read](#the-bots-memory-cannot-be-read)), and puts
that version up at the new place. The build that was given up stays in the
folder `builds`. The bot never takes it as the last build: it compares the next
build with `last_build_by_hand` only, and with nothing from the folder `builds`.
Delete nothing there, and nothing on the storage.

### The upload failed twice

**What the bot saw.** A version was built and checked, and the copy to the
storage failed 2 times. `gex bot status` says `A version that is not yet up`.

**What it means.** The note ends with the words of the last failure. They
tell the cause:

- `The step '...' failed: rclone ended with status ...`: `rclone` could not
  copy, or look at the storage. The token of the storage ran out, the storage
  is full, or the network is down. The dated folder on the storage may hold
  only some of the files.
- `The staged files no longer match their SHA-256 sums.`,
  `The staged files differ from the list for this version.`,
  `The staged folder is missing or is a link.` or
  `The staged files cannot be checked (...)`: the files that the bot meant to
  put up are not as they were when the build passed its checks. A file was
  changed, taken away, added or replaced by a link, or the folder is gone.

**What to do.** Read the end of the note, and take the steps of its cause.

Where `rclone` failed:

1. Read the last log in the folder `log` of the bot's folder. It holds the words of `rclone`.
2. As the bot, try the storage: `rclone --config <bot folder>/secret/rclone.conf lsf <remote>:<folder of the versions>`.
3. If the token ran out, the person who owns the account renews it. The file rclone.conf is then copied again (see [Set the bot up on a machine](#set-the-bot-up-on-a-machine)).
4. Delete nothing on the storage. The bot finishes a half copied dated folder itself.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the storage answers. The next firing takes the version up.

Where the staged files are not as they were: never change the sums to make
the files pass. A version of which no one can say that it is the one that was
checked must not go up, and the bot refuses it at every firing. Give it up.
Follow the steps of [The bot's memory cannot be read](#the-bots-memory-cannot-be-read), and in its step 4 give for `last_build_by_hand` the `workspace` of `last_version`, the last version that IS up. Where the memory holds no `last_version`, leave `last_build_by_hand` as it is.
The empty memory holds no waiting version. The bot builds again when a build
is next due (see the end of that section), and puts the new version up. The
build that was given up stays in the folder `builds`, and the bot never
takes it as the last build. If its dated folder is on the storage and holds
only some of the files, look at it and delete nothing (step 5 of that
section).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot.

### The version is on the storage already

**What the bot saw.** The bot built a version, and a folder of that version's
name was on the storage before the bot wrote anything there. A name that
differs only in capitals counts as the same name, also on a storage that
tells the two apart. The bot wrote nothing into it. The build's folder is marked with the file
`NOT_TO_BE_USED.txt`.

**What it means.** The bot never writes into a dated folder that it did not
make. There are two usual causes. The memory of the bot was moved aside (see
[The bot's memory cannot be read](#the-bots-memory-cannot-be-read)), and a build
fell on the date of an earlier version. Or a person made a folder of that name.

**What to do.**

1. As the bot, look at the folder on the storage, and read its `README.txt`:

   ```bash
   rclone lsf "<remote>:<folder of the versions>/<name of the version>" --config "<bot folder>/secret/rclone.conf"
   rclone cat "<remote>:<folder of the versions>/<name of the version>/README.txt" --config "<bot folder>/secret/rclone.conf"
   ```
2. Never delete or rename a folder that holds a version.
3. Keep the marked build in the folder `builds`. A person may remove it once the cause is understood.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The bot builds again when a build is next due, on a later day, and puts that version up under that day's name. The build that was not put up stays in the folder `builds` with its mark.

### `latest` could not be brought up

**What the bot saw.** The version is on the storage, and making `latest`
equal to it failed 2 times. `gex bot status` says `A latest that is behind`.

**What it means.** `latest` is not whole: it can hold files of two versions.
The people who use the link to `latest` see an older version, or a mixture.
The version itself is safe, in its dated folder. The note ends with the words
of the last failure. They tell the cause:

- `The step 'copy the version into latest' failed`,
  `The step 'copy the note into latest' failed` or
  `The step 'check latest' failed`: the storage could not be reached, or a file in `latest` is not
  in the new version (the list `files` was changed before this version was built, say). The bot
  only adds to `latest`, so its check fails at each firing.
- `The step 'check the saved version' failed`: before it tries again, the
  bot compares the staged folder (the copy that it keeps in the build's folder)
  with the dated folder on the storage. They differ.
- `The staged files no longer match their SHA-256 sums.`,
  `The staged files differ from the list for this version.` or
  `The staged folder is missing or is a link.`: the staged folder is not as
  it was when the build passed its checks.

**What to do.** `latest` is only a copy: each file of it is also in a dated
folder. Before you remove a file from `latest`, make sure that it is in a
dated folder that you have checked. If you are not sure, leave it.

Where the cause is the storage or a file of `latest` that is not in the new version:

1. Read the name of the version in `gex bot status` (the line `A latest that is behind`).
2. As the bot, list `latest` and that dated folder on the storage:

```bash
rclone --config "<bot folder>/secret/rclone.conf" lsf "<remote>:<folder of the versions>/latest"
rclone --config "<bot folder>/secret/rclone.conf" lsf "<remote>:<folder of the versions>/<name of the version>"
```

3. A file that is in `latest` and NOT in the dated folder may be removed from `latest`, by a person, and from nowhere else. Nothing is ever removed from a dated folder. As the bot, give this one command for each such file:

```bash
rclone deletefile "<remote>:<folder of the versions>/latest/<name of the file>" --config "<bot folder>/secret/rclone.conf"
```

   This is the ONLY removal on the storage that this page ever asks for, with one more in the next case.
4. If every file of `latest` is in the dated folder, the cause is the storage: see steps 1 to 3 of [The upload failed twice](#the-upload-failed-twice).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The next firing brings `latest` up to date.

Where the staged folder and the dated folder differ (`check the saved version`):

1. As the bot, give `gex bot status "<bot folder>/bot.toml" --json`, and read the `name` and the `workspace` of `latest_behind`. The staged folder is the folder `upload/<name>` in that workspace.
2. As the bot, let `rclone` compare the two. It names each file that differs:

```bash
rclone --config "<bot folder>/secret/rclone.conf" check "<workspace>/upload/<name>" "<remote>:<folder of the versions>/<name>"
```

   A line `<file>: file not in ...` says that one side has a file that the other lacks. A line `<file>: ... differ` says that the file has other bytes on the two sides.
3. Read the sums of the dated folder, and the sums of the staged folder, and the bytes of the staged files:

```bash
rclone --config "<bot folder>/secret/rclone.conf" cat "<remote>:<folder of the versions>/<name>/SHA256SUMS.txt"
cat "<workspace>/upload/<name>/SHA256SUMS.txt"
cd "<workspace>/upload/<name>" && sha256sum --check SHA256SUMS.txt
```

Then take the first case that fits.

- The only differences are files that the dated folder holds and the staged folder lacks, and the sums of the dated folder (`SHA256SUMS.txt`, which does not list itself) do not list them, and the staged files pass `sha256sum --check`. A person put those files there: they are no part of the version. The person who put them there takes them out. As the bot, give this command for each such file, ONLY for a file that the sums of the dated folder do not list:

```bash
rclone deletefile "<remote>:<folder of the versions>/<name>/<name of the file>" --config "<bot folder>/secret/rclone.conf"
```

  Then give `gex bot resume "<bot folder>/bot.toml"`, as the bot.
- Anything else differs: a file of the version is missing, or has other bytes, on the storage, or the staged copy changed. Do not mend a dated folder. Give up bringing `latest` for this version. Follow the steps of [The bot's memory cannot be read](#the-bots-memory-cannot-be-read), and in its step 4 give for `last_build_by_hand` the `workspace` of `last_version`, the last version that IS up. Where the memory holds no `last_version`, leave `last_build_by_hand` as it is.
  Then give `gex bot resume "<bot folder>/bot.toml"`, as the bot. `latest` stays as it is until the bot puts up its next version, which it builds when a build is next due: it is the version before this one, or, where the failure came in the middle of a copy, a mixture of the two. The people who use the link to `latest` see that meanwhile. Tell them to download a dated version. Delete nothing in the dated folder.

### The storage copy of the mirror failed twice

**What the bot saw.** Adding the files of the last runs to the storage copy
of the mirror and the archive failed 2 times in a row. `gex bot status`
says `The storage copy of the mirror holds the moves up to the run ...;
failed tries in a row: 2`.

**What it means.** The sync itself is fine. The note ends with the words of
the last failure. They tell the cause:

- `The step 'copy the files of the runs' failed` or
  `The step 'check the files of the runs' failed`: `rclone` could not copy or
  check. The storage cannot be reached, the token ran out, or there is no
  room.
- `The sync is busy or needs attention.`: another command holds the sync's
  lock alone, or a run of the sync is half applied.
- `A file due for the storage copy is missing or is a link.`: a file that a
  run moved is not at its place (the manifest of an archive too). The sync
  never leaves a file out: a file of the mirror or the archive was moved or
  removed by hand, or a link took its place.
- `The copy mark or the last run does not match the sync's store.`: the mark
  of the copy is not a run that ended as done, or a run ended after the bot
  read the status.
- `The runs could not be read (...)`, `The moves could not be checked (...)`
  and `The status names no last run that ended as done.`: the store of the
  sync cannot be read, or there is no run that ended as done.

Until a copy is made, a file that NZGD withdrew may be on one disk only (the
archive of this machine). The bot has not copied any later run either: the
next copy takes all the runs since the last good one.

**What to do.**

Where `rclone` failed, or the sync was busy:

1. Read the last log in the folder `log` of the bot's folder. It holds the words of `rclone`.
2. As the bot, try the storage: `rclone --config <bot folder>/secret/rclone.conf lsf <remote>:<folder of the copy>`.
3. If the storage does not answer, or the token ran out, the person who owns the account renews it. The file rclone.conf is then copied again (see [Set the bot up on a machine](#set-the-bot-up-on-a-machine)).
4. Look whether the storage has room for the files.
5. If the sync was busy, wait until the command ends (see [Another command holds the lock each week](#another-command-holds-the-lock-each-week)).
6. Delete nothing on the storage, and change nothing in the copy by hand.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the storage answers. The next firing copies what the runs since the last good copy moved.

Where a file is missing:

1. Find which files. As the bot, in `<clone>`, give this program. It reads the store of the sync and writes nothing. Give it while no firing and no `gex sync` command runs: at this point the bot waits for a person and gives no command, and `gex sync status` names a command that works now. It prints the places that the moves of the runs since the mark name and that are not there. Put in `after` the run that `gex bot status` names in the line `The storage copy of the mirror holds the moves up to the run` (where the bot has made no copy yet, the name that `mirror_copy_through` has in `bot.toml`), and in `through` the name `last_done.name` of `gex sync status "<bot folder>/sync" --json`. The places hold names of files: read them on the screen and paste them nowhere.

```bash
uv run --no-sync python - <<'EOF'
from pathlib import Path

from geotech_extract.bot import upload

sync = Path("<data folder>/nzgd")
runs = upload.runs_to_copy(sync, after="<run of the mark>", through="<last_done.name>")
print(*upload.places_not_there(sync, runs), sep="\n")
EOF
```

2. Put each file back at its place, from where it was moved to (a person knows: the archive of this machine, or a backup). Never change the store.
3. If every file is back, give `gex bot resume "<bot folder>/bot.toml"`, as the bot.
4. If a file cannot be found again, a person must decide to accept the gap. Follow the steps of [The bot's memory cannot be read](#the-bots-memory-cannot-be-read), and set `mirror_copy_through` in `bot.toml` to `last_done.name`, the last run that ended as done. Know what this does: the files of the runs in between that are not on the copy are then left out of it for good. Then give `gex bot resume`.

Where the mark does not fit the store, give `gex bot status "<bot folder>/bot.toml"` and `gex sync status "<bot folder>/sync" --json`. If the mark that the bot names is not a run that ended as done (`last_done.name` is the last one), follow the steps of [The bot's memory cannot be read](#the-bots-memory-cannot-be-read) and set `mirror_copy_through` to a run that ended as done: the last run that the copy holds, as far as you know it. If a run only ended after the bot read the status, the next firing mends it: give `gex bot resume`.

### The last build cannot be read

**What the bot saw.** The bot could not tell whether a build is due. The
note's sentence says which of three causes it is: the statement `index.json`
of the last build is missing or cannot be read; the status of the sync holds
no reading of the mirror; or the time of the last upload in the bot's memory
is not a time.

**What it means.** The bot compares the mirror with the last build's
statement, and the last upload with the clock. Without them, it cannot judge.

**What to do.**

1. Read the sentence in the note.
2. For the statement: give `gex bot status`, and find the folder named `built in` (or the last build made by hand, in `bot.toml`). Look in it for `results/statements/index.json`. If the folder was moved, put it back. If a build is lost, stop: [What you must never delete](getting-started.md#4-what-you-must-never-delete) says why, and ask the people who look after the code.
3. For the reading of the mirror: the sync works now, or has never run. As the bot, give `gex sync status "<bot folder>/sync" --json`, and look at `mirror`. Wait until no command works, and a run has ended as done.
4. For the time of the upload: the memory is damaged. Follow [The bot's memory cannot be read](#the-bots-memory-cannot-be-read).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the cause is mended.

### The folder of the builds is not there

**What the bot saw.** The folder that `builds` names in `bot.toml` is not
a folder.

**What it means.** The drive is not mounted, or the path in `bot.toml` is wrong.

**What to do.**

1. Look at that path with ls, and give `systemctl status gex-bot.service` as root.
2. If the drive is not mounted, mount it. The unit has `RequiresMountsFor`, so a mount that is missing at the start is the first thing to check.
3. If the path is wrong, mend `bot.toml`. The bot never writes it.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the folder is there.

### The bot's code is not a release

**What the bot saw.** One of these failed: the clone has a change that is
not committed, it is not at a tag of the form v1.2.3, `gex --version` does not print
that version, or the libraries are not those of the lock file.

**What it means.** The bot builds only from a clone that stands exactly at
a release's tag, with the libraries of its lock file. Otherwise it builds
nothing, because the databases must name a code that others can find.

**What to do.** As the bot, in `<clone>`:

1. Give `git status --porcelain`. It must print nothing.
2. Give `git describe --tags --exact-match`. It must print `v` and a version.
3. Give `gex --version`. It must print that version alone.
4. Give `uv sync --check --frozen --all-extras --dev`. It must end well.
5. If one fails, follow [Give the bot a new release of the code](#give-the-bot-a-new-release-of-the-code).

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the four commands end well.

### The new workspace is not right

**What the bot saw.** The new workspace of the build was refused. For
example: the last build lacks `config.toml` or `location_assignments.csv.gz`,
`gex init` failed, or the configuration names another `root` or source than
the sync's, or sets `id_registry`, `files_dir` or `investigation_catalog`.

**What it means.** The bot builds only from the sync's own folder, with the
sync's registry of ids. A folder that it made is marked with the file
`NOT_TO_BE_USED.txt`, if the bot could tell which one it is.

**What to do.**

1. Read the sentence in the note.
2. Compare `config.toml` of the last build with the one of the sync's workspace. Mend the last build's: see "the last build by hand" in [Set the bot up on a machine](#set-the-bot-up-on-a-machine).
3. Never build on a folder with `NOT_TO_BE_USED.txt`, and never put it up. A person may remove it, once the cause is understood.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the configuration is right.

### A step of the build failed

**What the bot saw.** A step of the build ended with a status that is not
0. The note's `Why:` line says which step. The next lines are the package's words.

**What it means.** The build is cut off. Its folder is marked with the file
`NOT_TO_BE_USED.txt`: a build that was cut off, failed a step or failed a
check is never built on and never put up.

**What to do.**

1. Read the note, and the log of the firing.
2. Find the message in [If it refuses](tasks/run-a-sync-and-a-build.md#if-it-refuses), and mend its cause.
3. Keep the marked folder until you understand the cause. A person may remove it then.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The next firing makes a new folder for the build.

### The build failed a check

**What the bot saw.** The build ran to its end, and one check failed. The
note says which: a database is missing, a database was not built by the
bot's commit, the new build does not keep an id of the last one, a database
is damaged, or a table has fewer rows by more than 1 in 100.

**What it means.** The version is not put up. The folder is marked with the
file `NOT_TO_BE_USED.txt`. Lost ids are the gravest case: researchers cite them.

**What to do.**

1. Read the note. Then read [How to check the result](tasks/run-a-sync-and-a-build.md#how-to-check-the-result).
2. For lost ids or a fall in rows, find out why before anything else. Never begin a new registry of ids.
3. Keep the folder until you understand the cause. A person may remove it then.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The next firing builds again.

### The registry's copy could not be made

**What the bot saw.** The build is good. Only the dated copy of the
registry of ids could not be made or kept.

**What it means.** The copy is the way to make a lost registry again. A
version is not put up without it. The folder is not marked.

**What to do.**

1. Read the sentence in the note.
2. Look at the folder `id_registry` of the bot's folder (the key `registry_copies` of `bot.toml`): room, owner, and a copy of the same name.
3. Never overwrite or delete a copy. If one of the same name is there, ask the people who look after the code.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The next firing makes a new build. The earlier folder stays.

### The version could not be staged

**What the bot saw.** The folder that goes up could not be made: a database
that the list `files` of the storage settings names is not in the build, the staged folder is
there already, or a file could not be linked.

**What it means.** The build is good, and nothing went up.

**What to do.**

1. Read the sentence in the note.
2. Compare the list `files` in `bot.toml` with the files in `databases` of the build. Mend `bot.toml`. The bot never writes it.
3. Remove nothing from the folder `upload` of the build.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot. The next firing makes a new build.

### The bot met an error it does not know

**What the bot saw.** An error that the bot's program does not expect ended
the firing. The note holds the name of the error's class (for example
`FileExistsError`) and nothing more: the error's own words can name a path, so
the bot keeps them out. The firing ended with status 1, and the traceback is in
the journal of the bot's service.

**What it means.** Something that the bot's program cannot judge went wrong.
The usual causes are a folder that is not there or cannot be written, a
`state.json` that was changed by hand, and a full disk.

**What to do.**

1. Read the traceback in the journal: `journalctl -u gex-bot.service`. The traceback of a step (a child that the bot started) is in the log file of the firing, the newest file in the folder `log` of the bot's folder.
2. Find the cause, and mend it. Do not edit `state.json` by hand; where it is damaged, follow [The bot's memory cannot be read](#the-bots-memory-cannot-be-read).
3. A traceback that comes at each firing after you mended the cause is a fault of the package: give the traceback to the people who look after the code.

Also read the journal when `gex bot status` ends with one line `Error:`: then
`bot.toml` or the memory cannot be read.

**Then:** `gex bot resume "<bot folder>/bot.toml"`, as the bot, once the cause is mended.

## Give the bot a new release of the code

A release that changes what is stored is a person's decision first: see
rule 8 of [AGENTS.md](../AGENTS.md) and
[A change that is meant to change what is stored](changing-the-code.md#a-change-that-is-meant-to-change-what-is-stored).
The bot builds only from a clone that stands exactly at a release's tag,
with the libraries of its lock file. Otherwise it stops (see
[The bot's code is not a release](#the-bots-code-is-not-a-release)).

1. As root, stop the timer: `systemctl stop gex-bot.timer`.
2. If a firing runs, WAIT for it to end. Never stop it (rule 6 of [AGENTS.md](../AGENTS.md)). `systemctl status gex-bot.service` shows whether one runs.
3. As the bot, in `<clone>`: `git fetch --tags`.
4. Then `git checkout v<version>`, with the release's version.
5. Then `uv sync --frozen --all-extras --dev`.
6. `gex --version` must print that version alone.
7. Run the tests of the bot: `uv run --no-sync pytest tests/bot`.
8. Give `gex bot status "<bot folder>/bot.toml"`. It must read without an error.
9. As root, start the timer: `systemctl start gex-bot.timer`.

If the new release changes the form of the sync's store, the first firing stops
at [The status cannot be read](#the-status-cannot-be-read): the status of the
sync says that the store is of an earlier schema, and the next `gex sync run`
brings it there. Follow the steps of that section. The message of `gex sync
status` says to copy the store aside first if an earlier release must still open
it, because the change is one way.

## Set the bot up on a machine

For a person with root on the machine. Do each step once, in this order.
The secrets are typed by the person who owns them. Never let a coding
assistant type a key or read a secret. Commands marked "as the bot" are given
as the bot, with the session of [Act as the bot](#act-as-the-bot).

**The accounts.** Make the group first, and then the bot's account with that
group as its first group, so that what the bot writes by hand has that group.
The account has a shell but no password: no person logs in to it.

```bash
groupadd <readers>
useradd --system --gid <readers> --home-dir "<bot folder>" --no-create-home --shell /bin/bash <bot>
```

Add every person who may read the data to `<readers>`. A new person later:
`usermod -aG <readers> <account>`, as root.

**The folders, and who owns them.** As root, make them with their owner, group
and mode in one command each (`install -d` does all three at once):

```bash
install -d -o <bot> -g <readers> -m 2750 "<data folder>"
install -d -o <bot> -g <readers> -m 2750 "<bot folder>"
for name in tools code inputs sync builds log; do
  install -d -o <bot> -g <readers> -m 2750 "<bot folder>/$name"
done
install -d -o <bot> -g <readers> -m 700 "<bot folder>/secret"
```

1. `<data folder>` belongs to `<bot>`, group `<readers>`, mode 2750. Keep it so until the sync has made its own folder: only the bot can make an entry there. Check that the owner of this path and of the bot's path can be trusted, and that no default ACL lets another account write there. Stop if a new set-up already holds `nzgd`, a link too.
2. `<bot folder>` has mode 2750: the bot writes, the readers read, others have nothing, and what the bot makes in it keeps the group `<readers>` (the 2). The folder `secret` has mode 700: the bot alone.
3. `<data folder>/nzgd` is the bot's alone to write. Do NOT make it by hand. Where the set-up is new, the sync's first run makes it, with folders 750 and files 640. Where a sync folder that exists is copied in, follow [Move the bot to another machine](#move-the-bot-to-another-machine).
4. The sync refuses a sync folder that another account owns, or that others may write. After the sync has made `nzgd` (see below), the readers may be given leave to make folders of their own in `<data folder>`. Not before: the sticky bit stops others from removing or renaming an entry that is there, but it does not keep a name free before the folder is made.

**What goes where in `<bot folder>`.**

| Folder | What it holds |
| --- | --- |
| tools | `uv`, and its cache. |
| code/geotech_extract | The clone, at a release's tag, with its environment (`<clone>`). |
| inputs | The rasters and boundaries that `[context]` of a `config.toml` names. |
| sync | The sync's workspace. |
| builds | The builds. |
| secret | The three secrets below. |
| log | The log of each firing. |

**The program and the code.** All as the bot.

5. Put the program uv into the folder tools. It is one program file named uv, from a release of uv for this kind of machine, found on uv's own page of releases. A person downloads it and looks at it, and the bot installs it. Never run a command that pipes a download into a shell:

```bash
install -m 750 uv "<bot folder>/tools/uv"
```
6. Make the clone over https from the package's public repository, at the address that the install line of the [README](../README.md) names, and check out a release's tag:

```bash
git clone https://github.com/ucgmsim/geotech_extract "<bot folder>/code/geotech_extract"
cd "<bot folder>/code/geotech_extract"
git checkout v<version>
```

7. In the clone, make its environment from the lock file, with `UV_CACHE_DIR` set as the unit sets it:

```bash
export UV_CACHE_DIR="<bot folder>/tools/uv-cache"
"<bot folder>/tools/uv" sync --frozen --all-extras --dev
```

8. `"<clone>/.venv/bin/gex" --version` must print that version alone.

**The three secrets.**

9. `secret/nzgd.env`: one line, the name `NZGD_API_KEY`, `=` and the key. Its owner is `<bot>`, and its mode is 600. It is the one file that holds the key. A service that no one watches has no other way to get it. Never open it, never print it.
10. `secret/rclone.conf`: the section for the storage, and nothing else. Mode 600, and the bot's, because rclone writes its renewed token back into it. Best is a storage account of the bot's own, with access only to the folders that the bot needs. Where only a person's own token can be had, that token reaches all of that person's storage: that person must agree to it knowingly before the service is enabled.
11. `bot.toml`: copy `geotech_extract/resources/bot/bot.toml` to `<bot folder>/bot.toml` and fill in every word in angle brackets.

**What the bot does with the key, and what it does not.** The bot keeps the key
out of the environment of every step but `gex sync run`. This guards against a
leak by chance: a step that logs its environment, or a crash report. It is NOT a
wall against code that a harmful source file might make a step run. Such code
runs as the bot's account, and that account can read the key file.

**The last build by hand.**

12. Make the last build by hand, as [Run a sync and a build](tasks/run-a-sync-and-a-build.md) says. Its `config.toml` must name this machine's `root` and input files. It must set none of `files_dir`, `investigation_catalog` and `id_registry`, or the bot's first build stops and asks for a person.

After the sync and the build, give `namei -l "<data folder>/nzgd"` and check
that `nzgd` is a real folder, owned by `<bot>`, that no other account can
write. Where the readers need folders of their own beside it, root may now
give `chmod 3770 "<data folder>"`. Otherwise keep 2750. Keep `<bot folder>`
outside any folder where the readers can make entries.

**The storage.**

13. A person makes the folder of the versions on the storage, once.
    Give only the bot write access. Limit the share link to the people who
    may read the databases. Keep the copy of the mirror outside every folder
    that a share link reaches, the folder of the versions among them: the
    names of the raw files can hold names and addresses of people. This holds
    also where two remote names name the same storage. Use
    paths without `.` or `..` parts. Do not change the storage, the
    account or the list `files` while a version is not yet up or a `latest`
    is behind.

    The storage must give `rclone` a hash to compare, or the bot cannot
    find a file that has other bytes and the same size and time. Test it with
    made-up files. A person makes a folder `<remote>:<a trial folder>` on the
    storage for this, and then, as the bot, gives these commands, in one shell:

    ```bash
    trial=$(mktemp -d)
    echo "$trial"
    ```

    If the second line prints nothing, stop. Then:

    ```bash
    printf 'abc' > "$trial/test.txt"
    touch -d "2026-01-01 00:00:00" "$trial/test.txt"
    rclone --config "<bot folder>/secret/rclone.conf" copy "$trial" "<remote>:<a trial folder>"
    printf 'xyz' > "$trial/test.txt"
    touch -d "2026-01-01 00:00:00" "$trial/test.txt"
    rclone --config "<bot folder>/secret/rclone.conf" check "$trial" "<remote>:<a trial folder>"
    ```

    The file has other letters, the same size and the same time. The last
    command must report a difference (`test.txt: ... differ`) and end with status 1.
    If it reports no difference, the storage gives `rclone` no hash to compare:
    do not enable the timer. Then:

    ```bash
    rclone --config "<bot folder>/secret/rclone.conf" copy --checksum "$trial" "<remote>:<a trial folder>"
    rclone --config "<bot folder>/secret/rclone.conf" check "$trial" "<remote>:<a trial folder>"
    ```

    The second `check` must report 0 differences and end with status 0. The
    person removes the folder `<remote>:<a trial folder>` afterwards in the
    storage's own program, not by a command of this page. Remove `$trial` on
    this machine too, as the bot: `rm -r "$trial"`.

    Where the bot also keeps the storage copy of the mirror and the archive,
    a person makes its folder on the storage too, once (`<remote>:<folder of the copy>`),
    and it may not be the same folder as the folder of the versions, nor inside it, nor hold it (a difference of capital letters or of repeated `/` does not make it another folder). The group's copy
    of the mirror and the archive is put there by hand first. Then two settings go
    into `bot.toml`, and they go together. `mirror_copy` is
    `<remote>:<folder of the copy>`: the folder that holds `mirror/` and `archive/`.
    `mirror_copy_through` is the name of the last run of the sync whose moves are
    already in that copy on the day of the set-up. It must be a run that ended as done, and that run exactly. A
    name that is too early copies runs again (nothing is lost). A name that is too
    late leaves files out of the copy for good. A run's name is the name of its
    folder under `<data folder>/nzgd/state/runs/`; `gex sync status --json` names the last
    run that ended as done (the key `last_done.name`). Leave both settings
    out where the bot keeps no copy.

    Later, a person may point `mirror_copy` at a new folder. The bot's memory
    still holds its mark (the run through which it has copied; `gex bot status`
    shows it in the line `The storage copy`). So the new folder must hold
    everything through that mark, and a person makes sure of it before the next
    firing. Do it in this order. A firing during the copy would add a week's
    files to one folder only.

    1. As root, stop the timer: `systemctl stop gex-bot.timer`. Make sure that no
       firing runs: `systemctl is-active gex-bot.service` must say "inactive".
    2. As the bot, copy the old folder into the new one, and check that everything
       of the old folder is in the new one (the second command changes nothing; it
       must end well):

       ```bash
       rclone copy "<remote>:<old folder of the copy>" "<remote>:<folder of the copy>" --config "<bot folder>/secret/rclone.conf"
       rclone check --one-way "<remote>:<old folder of the copy>" "<remote>:<folder of the copy>" --config "<bot folder>/secret/rclone.conf"
       ```
    3. Only after the check ended well, change `mirror_copy` in `bot.toml`.
    4. As root, start the timer: `systemctl start gex-bot.timer`.

    Where you cannot make sure, keep the old folder in `bot.toml`.
14. After the first version is up, a person whose account stays makes ONE share link to `latest`, once.

**The units.**

15. Copy `geotech_extract/resources/bot/gex-bot.service` and `geotech_extract/resources/bot/gex-bot.timer` to `/etc/systemd/system/`. Fill in every word in angle brackets. Then, as root, give systemctl daemon-reload. Do NOT enable the timer yet.

**The checks of the set-up.**

16. Give `namei -l` on the path of the sync's folder. It lists the owner and mode of each folder above it. Each must belong to the bot or to root, and none may be writable by an account other than its owner, but for `<data folder>`, which the readers may write only where you gave it mode 3770.
17. As the bot, `id -gn` must print the group `<readers>`. `getent group <readers>` lists its members.
18. Give a firing of [the rehearsal](#practise-first).
19. Give a plan that you read, as the run recipe says, as the bot, with the key. First look for a wait that NZGD asked for, as [Act as the bot](#act-as-the-bot) says. This is the whole command, with the option in its place:

```bash
nohup bash -c 'set -a; . "$1/secret/nzgd.env"; set +a; gex sync run "$2" --plan-only; echo "ended with status $?"' _ "<bot folder>" "<bot folder>/sync" > "<bot folder>/log/sync-by-hand.log" 2>&1 &
```
20. Give the first real firing by hand, with a person present: `systemctl start gex-bot.service`, as root. When it has ended, give `gex bot status "<bot folder>/bot.toml"` and read it.

**The timer, last.**

21. Only now, as root: `systemctl enable --now gex-bot.timer`. Until then a Saturday cannot start an unattended first firing.

## Act as the bot

Some commands are given as the bot, never as yourself. The members of the
group sudo of the machine give this, and then set the session as the unit does.
The bot's account has no `gex` on its path, so the second line adds it:

```bash
sudo -u <bot> -i
export PATH="<clone>/.venv/bin:<bot folder>/tools:/usr/bin:/bin"
export UV_CACHE_DIR="<bot folder>/tools/uv-cache"
```

The same can be given with the full path of the program, which is the file gex in the folder .venv/bin of the clone. After
these lines, every command of this page may say `gex`.

As the bot, you give `gex bot resume`, a `gex sync run` that mends a stop,
and a plan that you read before you carried it out. Everything else
(`gex bot status`, systemctl status) is for any account.

Before any run by hand, give `gex bot status "<bot folder>/bot.toml"` and
`gex sync status "<bot folder>/sync" --json`. If the line `A wait that NZGD
asked for ends:` or the key `nzgd_wait_until` names a time that has not come,
give no run before the later of the two. Look at `nzgd_wait_unknown` too: if
it is true, follow [NZGD asked for a wait that has no end](#nzgd-asked-for-a-wait-that-has-no-end).
If a firing is running, wait until it ends. Before work by hand, ask a
person to stop the timer, and to start it again when you are done.

A `gex sync run` needs the key. Never put it on a command line. This one form
reads it from the bot's key file into one process only, and keeps the run
alive when the terminal closes. Put `--plan-only` after the workspace to
give a plan only:

```bash
nohup bash -c 'set -a; . "$1/secret/nzgd.env"; set +a; gex sync run "$2"; echo "ended with status $?"' _ "<bot folder>" "<bot folder>/sync" > "<bot folder>/log/sync-by-hand.log" 2>&1 &
tail -n 3 "<bot folder>/log/sync-by-hand.log"
```

A run takes hours. [Long steps and a closed terminal](tasks/run-a-sync-and-a-build.md#long-steps-and-a-closed-terminal) says how to read its log.

## Practise first

The rehearsal gives the bot a made-up NZGD and a made-up storage. It never
touches real data. It refuses any `bot.toml` that its own `make` did not make.
The clone belongs to the bot, so give the commands as the bot, with the session
of [Act as the bot](#act-as-the-bot). Use a new folder outside `<bot folder>`;
make a private folder of your own, and give all the commands below in the same shell:

```bash
cd "<clone>"
practice=$(mktemp -d)
echo "$practice"
```

If the last line printed nothing, stop: there is no folder, and the next
lines would write in the wrong place. Otherwise give:

```bash
uv run --no-sync python -m tests.bot.rehearsal make "$practice/quiet"
uv run --no-sync python -m tests.bot.rehearsal run "$practice/quiet/bot/bot.toml"
```

`make` takes some seconds, and prints where the made-up bot is and the
command to give next. `run` gives one firing, prints the firing's one line
and the exit status, and ends with that status. The clock is the real one.

At its start, `run` gives the real check of the code once, on the clone that
runs. If the clone stands clean at a release's tag, with the lock file's
libraries (the case on the server), the rehearsal uses the real answers.
If not (a developer's checkout), it prints one line that says so, and
answers the check of the code itself for this firing.

Try three things. First, a quiet firing: the `run` above. The NZGD has not
changed, so no build is due, and nothing goes on the storage.

Second, a changed NZGD. It has a new record and a changed file, so a version
and `latest` are made on the made-up storage, in the folder `storage/versions`
of the rehearsal. `gex bot status` names the version. A second version on the
same day is not built: the rehearsal's `days_between_builds` is 1, and the
version is less than a day old.

```bash
uv run --no-sync python -m tests.bot.rehearsal run "$practice/quiet/bot/bot.toml" --nzgd-changed
gex bot status "$practice/quiet/bot/bot.toml"
```

Third, in a new folder, a broken NZGD. It has lost most of its records, so
the sync stops at a safeguard of its plan, and the bot asks for a person.
Read the note: it says that the sync needs a person. The cause is the made-up
NZGD, which you cannot mend. So end the stopped run by hand, in the workspace
`$practice/broken/workspace`, with the option of `gex sync run` that ends
a run (when this is right: [the run stopped at its plan](tasks/recover-a-stopped-sync.md#the-run-stopped-at-its-plan-a-safeguard)).
Then give `gex bot resume`, and a `run` without the option.

```bash
uv run --no-sync python -m tests.bot.rehearsal make "$practice/broken"
uv run --no-sync python -m tests.bot.rehearsal run "$practice/broken/bot/bot.toml" --nzgd-broken
gex bot status "$practice/broken/bot/bot.toml"
gex bot resume "$practice/broken/bot/bot.toml"
uv run --no-sync python -m tests.bot.rehearsal run "$practice/broken/bot/bot.toml"
```

## Move the bot to another machine

The package is made for ONE machine and a local disk. From the day of the
move, everyone runs `gex` on the new machine. The old folder is an old copy,
and is never synced again.

**Two bots, or a bot and a person on two machines, must never ask NZGD at
the same time.** NZGD allows only so many requests, and the sync counts only
its own (rule 1 of [AGENTS.md](../AGENTS.md)).

On the OLD machine:

1. As root, stop the timer for good: `systemctl disable --now gex-bot.timer`. A reboot then cannot start a second bot.
2. Check that no firing and no `gex` command runs (`systemctl status gex-bot.service`). If one runs, WAIT for it to end. Never stop it.
3. As the bot, `gex sync status "<bot folder>/sync"` must say `done`.
4. Write down the SHA-256 of the registry of ids and of the sync's store, and the counts of files of the mirror and the archive.
5. As root, copy `<data folder>` and `<bot folder>` with a tool that keeps owners, modes and times, such as `rsync -a`.

On the NEW machine:

6. Make the accounts and the group, as in [Set the bot up on a machine](#set-the-bot-up-on-a-machine). Give the copied folders to the bot and its group, and set the modes as there:

```bash
chown -R <bot>:<readers> "<data folder>/nzgd" "<bot folder>"
chown <bot>:<readers> "<data folder>"
chmod 2750 "<data folder>"
```

Give the mode of `<data folder>` WITHOUT `-R`: the other folders in it belong
to the people who made them. Keep 2750 until the checks of the owner and the
content of `<data folder>/nzgd` have passed (see the checks after the first
build). Then give `chmod 3770 "<data folder>"` only where the readers need
folders of their own there.
7. Keep `<bot folder>` and `<data folder>` at the same full paths on the new machine. If you cannot, the memory of the bot (`state.json`) names the old paths, and the bot cannot read the last build. Do this before the first firing on the new machine: after the copy, follow the steps of [The bot's memory cannot be read](#the-bots-memory-cannot-be-read), and in its step 4 give the path of that build on the new machine (the build was copied with the bot's folder).
8. Mend `root` and the input paths in the sync workspace's `config.toml`, in the last build's `config.toml`, and in `bot.toml`. Make the clone and its environment again there (steps 5 to 8 of the set-up).
9. `gex sync status` there must give the same state and run. The registry's hash must be unchanged.
10. Do the last steps of the set-up: the units, the checks, the first firing by hand, and last the timer. Before a plan by hand (step 19), look for a wait that NZGD asked for, as [Act as the bot](#act-as-the-bot) says.

After the new machine's first firing has ended well, on the OLD machine:

11. The people who own the secrets empty the folder `secret` there: the key file and the rclone token must not stay.
12. Mark the old sync folder as an old copy that is never synced again. Put one file with one sentence BESIDE it, in the old `<data folder>`, never inside `nzgd`: nothing is added to a sync's folder by hand (rule 4 of [AGENTS.md](../AGENTS.md)).

## Stop the bot for good

1. As root: `systemctl disable --now gex-bot.timer`.
2. Keep what [What you must never delete](getting-started.md#4-what-you-must-never-delete) lists.
3. The person who owns the key removes the key file, `secret/nzgd.env`.

## Where the code is

- The order of one firing: `geotech_extract/bot/firing.py`.
- The table that decides what to do with the status of the sync: `geotech_extract/bot/decide.py`.
- When a build is due, the steps of the build, and its checks: `geotech_extract/bot/build.py`.
- The putting up of a version and of `latest`: `geotech_extract/bot/upload.py`.
- The commands that the bot starts, and the options it never gives: `geotech_extract/bot/commands.py`.
- What the bot remembers, and the note: `geotech_extract/bot/memory.py`.
- The settings file `bot.toml`: `geotech_extract/bot/settings.py`.
- The words that go in a note: `geotech_extract/bot/words.py`.
- The unit files and the template of `bot.toml`: `geotech_extract/resources/bot/`.
- The rehearsal: `tests/bot/rehearsal.py`.

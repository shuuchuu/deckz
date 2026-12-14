# Domain libraries

Below the analyses are libraries for the domains deckz manages besides decks: lab
notebooks, videos, side services, worktrees, commit trailers and publish remotes. Each library is plain
code, with no dependency on the build pipeline. Several of them shell out (to `git`,
`ssh`, `manim`, `ffmpeg`) or call a remote service, and their optional dependencies are
deckz's extras.

## `labs`

| | |
|---|---|
| **Responsibility** | Lab notebooks: format, IDs, fr/en comparison, execution (local, container, rented GPU), outputs, secrets, publishing |
| **Owns** | The notebooks' canonical JSON form (`notebook.canonical_dump`); `labs/published/`'s assembly; the GPU machines' state in `.run/gpu/<name>/` |
| **Depends on** | `configuring`, `commits` (`Lab-outputs-current`), `worktrees` (a GPU pass), `upstream` and `remotes` (publishing), `extras` (optional imports), `exceptions` |
| **Never** | Imports `analyzing` or `pipelines`: `analyzing.content_checks` uses `labs`, not the reverse |
| **Fails with** | `LabIdConflictError`, `LabContainerError`, `LabPublishRefusedError`, `LabOutputsMismatchError`, `LabOutputsHookError`, `LabRunNeedsError`, `GpuRunError` (`GpuPriceError`) |

| Module | What it does |
|---|---|
| [`notebook`][deckz.labs.notebook] | Read and edit notebooks without churning their JSON; `pair` finds a notebook's other language |
| [`normalize`][deckz.labs.normalize], [`ids`][deckz.labs.ids], [`inspecting`][deckz.labs.inspecting], [`comparison`][deckz.labs.comparison] | Colab conventions, lab IDs, read-only views, fr/en comparison |
| [`execution`][deckz.labs.execution], [`container`][deckz.labs.container] | Run a notebook's cells in a scratch directory, or in the published repository's dev container |
| [`needs`][deckz.labs.needs] | A notebook's run needs (`labs.run`): fill its variables and secrets from the environment in the copy that runs, redact the secrets from what comes back, run its hook; shared by `container` and `gpu` |
| [`gpu`][deckz.labs.gpu], [`gpu_pass`][deckz.labs.gpu_pass] | Rent a GPU machine (`GpuBackend`, `VastBackend`), run notebooks there as Colab would, destroy it; a pass's `--max-price` is checked where the offers are picked (`GpuBackend.rent`), so for each one tried |
| [`outputs`][deckz.labs.outputs], [`stale_outputs`][deckz.labs.stale_outputs], [`images`][deckz.labs.images] | Write executed outputs back, and find demos whose code changed since |
| [`secrets`][deckz.labs.secrets] | What looks like a credential (a blocking check, and `labs publish`'s refusal) |
| [`publishing`][deckz.labs.publishing] | Force-push one parentless commit of the published notebooks to the labs remote, refusing to drop a published ID |

## `videos`

| | |
|---|---|
| **Responsibility** | Discover `@register_scene` Manim scenes, render them and their posters, publish the renders |
| **Owns** | The renders under `assets/videos/` and their stamps |
| **Depends on** | `stamps`, `remotes` (publishing), `components.protocols`/`progress` (progress reporting), `configuring`, `utils` |
| **Never** | Imports Manim to discover or list scenes: only rendering needs `deckz[videos]`, and it shells out to `manim`/`ffmpeg` |
| **Fails with** | `VideoSceneError`, `VideoFetchError`, `VideoPublishRefusedError` |

`deckz.videos` (`register_scene`, `video_file`, `quality`…) is imported by the managed
repository's scenes and templates (see [plugins](plugins.md)).

## `extras`

| | |
|---|---|
| **Responsibility** | Side services: Google Drive uploads ([`Uploader`][deckz.extras.uploading.Uploader], `deckz upload`), GitHub issues (`github_querying`, `deckz extras issue`), mailing (`mailing`, `deckz extras random`) |
| **Owns** | The Drive files `deckz upload --reserve` creates (with `drive_links`), and the content of those it adopts (`--link`), the user's credentials files in the config directory |
| **Depends on** | `configuring`, `models`, `utils`, `exceptions`; the `deckz[extras]` dependencies |
| **Never** | Is imported at module level outside `cli/extras/`, `cli/upload.py` and the optional parts of `labs`/`analyzing`. Those import it inside [`extras_imports`][deckz.extras.extras_imports], which turns a missing optional dependency into a `MissingExtraError` naming the extra to install |

The user's `github-issues.yml` and `mails.yml` (`IssuesConfig`, `MailsConfig`) are read
with `utils.load_user_file`: an unknown key is an error, as in `calendar.yml`.

`extras.uploading` draws its own progress bars with `rich`, an exception to the
`terminal` contract (see [Known exceptions](index.md#known-exceptions)).

`extras.calendar` is the only module importing schedz (the `deckz[calendar]` extra):
it reads the user's `calendar.yml` (`UserCalendarSettings`, schedz's
`CalendarSettings` plus `calendars`, `intra_pattern` and `cache_hours`) and the calendar's events
and engagements, turning schedz's failures into `CalendarUnavailableError` (not set
up: no extra, settings or valid login) or `CalendarError`. It reads and refreshes
schedz's token itself unless asked to log in: schedz's `credentials()` opens a browser
when a refresh is refused. `sessions` imports it lazily.

## `sessions`

| | |
|---|---|
| **Responsibility** | Which deck each engagement of the user's calendar teaches (`deckz sessions`): [`read_calendar`][deckz.sessions.read_calendar] (the cache, `extras.calendar`; each of several `calendars` read on its own, its engagements labelled), [`read_decks`][deckz.sessions.read_decks] (the decks' `calendar` claims), [`match_sessions`][deckz.sessions.match_sessions] (a pure function: decks, orphans with their fix, claims matching nothing) |
| **Owns** | The cache of raw events, `<user cache dir>/calendar/<calendar id digest>.json` (0600, in a 0700 directory: the titles name clients) |
| **Depends on** | `configuring` (`sessions` of `deckz.yml`), `models` (`CalendarClaim`), `utils` (`all_deck_settings`), `exceptions`; `extras.calendar`, lazily |
| **Never** | Writes in a repository, or logs in to Google unless asked (`login=True`, `deckz sessions --login`): a missing token, or one Google no longer refreshes, raises `CalendarUnavailableError`, which a caller such as the dashboard reads as "no sessions" |

## `worktrees`

| | |
|---|---|
| **Responsibility** | Worktrees as workspaces: add (seeded with the main checkout's builds), list, land (rebase, fast-forward), remove; a worktree's builds handed over to the main checkout on land and remove (`hand_over`) |
| **Owns** | `../<repo>--<name>` checkouts on `ws/<name>` branches |
| **Depends on** | `configuring` (`worktree.seed`), `stamps` (`set_aside`), `utils`, `exceptions` |
| **Never** | Removes a worktree holding work found nowhere else; overwrites a build of the main checkout's |
| **Entry points** | `deckz worktree …`, `agent_checkouts`, `labs.gpu_pass`, studioz's workspaces |
| **Fails with** | [`WorktreeError`][deckz.exceptions.WorktreeError] |

## `agent_loop`

| | |
|---|---|
| **Responsibility** | One prompt run in fresh headless Claude Code sessions (`claude -p`), one after another, each ending with a `DECKZ-LOOP: continue\|done\|stop` line that says whether to start the next |
| **Owns** | `PROTOCOL` (what is appended to the prompt), `RESUME_PROMPT` (what a reopened session is told), `BACKGROUND_WAIT` (how long a session waits for its subagents after a turn, set in its environment), the sessions' logs under `<git_dir>/.run/agent-loop/<start time>/`, with the `lock` a running loop holds there and the `stop` file that asks it to end (`request_stop`) |
| **Depends on** | `utils` (`file_lock`), `exceptions`; `claude`, as a subprocess, with the user's own login, the events it prints (`--output-format stream-json`): `assistant`, `rate_limit_event`, `result`, its `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` variable and what it writes to stderr when that wait ends ("Background tasks still running … stopping them") |
| **Never** | Answers a session, ends one that hasn't given its `DECKZ-LOOP:` line, retries a failed one, or starts one after a `stop`, a failure or `max_sessions`. Two exceptions, both reopening a session that didn't end by itself (`claude --resume`): one the usage limit stopped (`limit`), when asked for (`wait_on_limit`), once the limit has reset, `MAX_LIMIT_WAIT` later at most; and one Claude Code ended while it waited for its subagents (`cut`), at once and one time |
| **Entry points** | `deckz agent loop`, `deckz agent stop` |
| **Fails with** | Nothing for a loop: a failed session is an outcome (`error`, `limit` or `cut`), and the command exits 1 on it. `request_stop` raises a `DeckzError` when no loop runs in the repository |

A plan done block by block in one agent session carries every past block in its
context. A coordinating session that hands each block to a fresh subagent works too (a
subagent can start subagents of its own, as a review skill's block does), but it still
grows with every block's brief and report, and only as long as it remembers to
delegate. A top-level session per block, started from outside, carries nothing over:
it rereads the plan instead.

A usage limit is a failure a session is reopened after rather than replaced: it
stops the session mid-share, with uncommitted edits only that session can account
for. The reset time is read from the limit's message (`limit_reset`), the only place
Claude Code gives it; when it can't be read, the session is tried again every
`LIMIT_POLL` (a session started under the limit fails at once and costs nothing).

The other is a session cut while it waited for its subagents. A headless session
whose turn ended lives on only as long as its background tasks run, for ten minutes by
Claude Code's default: it then stops them and exits with that turn's message as the
result, exit code 0 and no error, so that only stderr tells it from a session that
forgot its line. `BACKGROUND_WAIT` makes that rare; when it still happens, the session
is reopened once, for the same reason as after a limit, and not twice: the wording
read on stderr is Claude Code's own, and when it changes such a session is an `error`
again, which stops the loop as it did before. Claude Code holds that wait back while
a shell command of a subagent runs within its own timeout: it falls between two
commands.

A loop reads nothing while it runs, and its sessions read no one: telling one to stop
took a message to its session from another agent session. `request_stop` is the way a
person has: it finds the repository's running loops by the lock each holds in its log
directory (an `flock`, gone with the process however it ends, so that a loop killed
outright isn't taken for a running one) and leaves a `stop` file there. The loop looks
for it before starting a fresh session, never during one: a share ends recorded and
committed, or not at all. A reopened session is the same share, so a `cut` session is
still reopened; a wait for a usage limit is not worth its hours once the loop is to
end, and stops within a minute.

A session prints a `result` event per turn, not one for the session, and its outcome
is read from the last. A turn can say nothing: the notice that a subagent has finished
follows its report, and a session that ended on that report has nothing to add. That
event's empty message doesn't replace the one before (`run_session`), or a session
that said `done` would be read as having given no line. Nor does the message of a turn
that follows the session's `DECKZ-LOOP:` line and gives none: once a session has said
how it ends, only another such line changes that.

Such a turn comes from a wakeup the session scheduled for itself (ScheduleWakeup, as a
fallback while its subagents ran), and a pending wakeup has a worse effect: a headless
session stays open until it fires, up to an hour after its final message, then pays a
turn on a context the cache has dropped. `PROTOCOL` asks a session to leave none, and
`run_session` doesn't count on it: a session that has given its line and prints
nothing for `SESSION_END_GRACE` is ended (SIGTERM), its outcome the line it gave. A
subagent or a command still at work prints events, which hold that off; a session that
waits without having given a line is never ended this way.

## `commits`

[`commits`][deckz.commits] reads and writes commit trailers (`Lang-sync`,
`Lang-synced`, `Lab-outputs-current`) and makes the empty commits that record a
decision. deckz keeps no state of its own about history: what a commit settles is in its
message.

## `upstream`

| | |
|---|---|
| **Responsibility** | The branch every checkout's work meets on, which `labs publish` and `videos publish` publish from: the main checkout's branch's upstream (`origin/main`), fetched, whichever checkout runs them |
| **Owns** | `Source` (the commit published, and how to name it), what HEAD has that it lacks (`unpushed`) and lacks that it has (`missing`), every version its history holds under some paths (`known_blobs`) |
| **Depends on** | `worktrees` (`main_checkout`), `exceptions`; `git`, with the user's own credentials |
| **Never** | Publishes, pushes or moves a branch: it fetches and reads |
| **Entry points** | `labs.publishing` (`known_blobs`), `publishing` (`deckz labs publish`/`videos publish`), `status` (the Labs section compares the upstream's notebooks) |
| **Fails with** | [`RemoteError`][deckz.exceptions] when the fetch fails |

## `remotes`

| | |
|---|---|
| **Responsibility** | The git remotes `labs publish` and `videos publish` push to: their lookup, fetching a published branch, the force-push |
| **Owns** | The fix for a missing remote (`add_remote_fix`, with its URL from `deckz.yml`'s `setup.remotes`) |
| **Depends on** | `exceptions` only; `git`, with the user's own credentials |
| **Entry points** | `labs.publishing`, `videos.publishing`, `publishing` (`deckz labs publish`/`videos publish`: `require_remotes`), `setting_up` (which runs `git remote add` itself), `status` (reports a missing one) |
| **Fails with** | [`RemoteError`][deckz.exceptions], carrying git's stderr and the fix |

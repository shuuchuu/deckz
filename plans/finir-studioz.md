# Finishing what's open in deckz and studioz, one block per session

Lane K of slides' `docs/plans/finir-les-plans.md` (2026-11-25), which closes slides'
open plans before the return to the Pro plan (2026-12-09) and says how a lane asks its
questions ("Poser une question": a session finishes and records what doesn't depend on
the answer, then ends on `DECKZ-LOOP: stop question : <one sentence>`; the questions and
their answers live here, under "State"). What needs a person (the colleague's week, a
real GPU pass from studioz, see "Then, with the colleague" in `studioz.md`) is not here:
`studioz.md` stays open for it.

## Rules

- One block per session: read this file's "State", do the block it names, add its entry
  under "Log", rewrite "State", commit.
- Work in this worktree (`../deckz-fin`, branch `finir-studioz`), after `git rebase
  main`. When a block is done: `uv run doit check test`, commit (the hook runs the same;
  never bypass it), `ListAgents` to tell the slides sessions of a change of behavior, then
  `git -C /home/mog/repos/shuuchuu/deckz merge --ff-only finir-studioz`. Never push.
- Try a change of `deckz` on a slides workspace made for the trial, removed after it,
  as `studioz.md`, "Developing and trying a change", says. Never click a publishing
  button, never log in to a Google account, never start a GPU pass.
- A choice that changes what a command does for people, a new dependency (slides' `uv.lock`
  moves with it) or a release of another repository (schedz) is a question.

## Blocks

- **K1, no login page where none is promised.** On 2026-11-25 `deckz dashboard` opened
  Google's consent page, though its help says it never logs in. `fetch_events(login=False)`
  in `src/deckz/extras/calendar.py` only checks that schedz's token file exists
  (`logged_in`), and schedz's `credentials()` opens the browser when the refresh fails
  (`RefreshError`). Every caller without `login` must fail with "run `deckz sessions
  --login`" and let the cache serve. Fix it in deckz (try the refresh first, without
  schedz's login) unless schedz is the better place: then ask, it has to be released.
  Test: an expired token whose refresh fails, and no browser opened (fake the flow).
- **K2, deckz's CI.** `test_the_tree_s_memory_counts_a_child_in_its_own_session`
  (`tests/test_processes.py`) fails on every push since `60e9585` (2026-11-18), at the
  last assertion: the killed child is still in `/proc`. Unverified guess: the CI
  container has no init, so the orphan stays a zombie. Reproduce it in a container
  first (`podman` or `docker run`, the image `.github/workflows/` names), then have the
  test treat a zombie as gone, or the code, if a real leak shows.
- **K3, the timing tests.** `test_interrupt_does_not_wait_for_running_compilations`,
  `test_ctrl_c_stops_the_build_at_once`,
  `test_the_agent_asks_and_waits_for_the_answer`: wait on the event, not a fixed sleep,
  then run the suite ten times.
- **K4, the upload dialog.** `deckz upload --dry-run --json`'s `unlinked` and `unbuilt`
  shown in studioz's dialog as `outdated` is (`studioz.md`, "Open items").
- **K5, usage limits.** A warning before a workflow when the five-hour window is nearly
  full; a limit pause that survives a restart of studioz.
- **K6, what the agent panel calls a failure.** A command that fails for an ordinary
  reason (`grep` finding nothing) is not "Refusé ou en échec"; the agent's command
  descriptions in French.
- **K7, `deckz status` reading every notebook once.** Measure first: the checks share
  their work since `ee713d3` (2026-11-19), so the 6 seconds may be gone.
- **K8, smaller ones**, as time allows: Ctrl+P finds content files and scenes, recent
  ones first; a toast over the agent's send button; the Tâches log kept at its end;
  the watches, baselines' builds and agents in the memory item; the estimate of a GPU
  pass that may change before the machine starts (a `--max-price`); the frames in the
  Plan outline; dropping the slide in view from a message. A question for each choice
  of design among them that isn't obvious.
- **K9, close.** This plan to `plans/archive/`, its remains to `studioz.md`.

K1 to K3 come before the rest; K4 to K8 are what's cut first if Ultra ends before.

## State

- **Done:** K1, K2, K3, K4.
- **Next:** K5. No answer from the user is needed for it: a pause whose reset passed
  while studioz was closed offers a button rather than resume by itself, since it spends
  the person's quota. Nor for K6.
- **Questions:** none.
- **Answers:** none.

## Log

### K1, no login page where none is promised (2026-11-25)

Fixed in deckz, schedz unchanged (nothing to release): `extras.calendar` reads schedz's
token file and refreshes it itself unless `login=True`, with schedz's public pieces
(`token_path`, `SCOPES`, `calendar_service`, `fetch_events`). schedz's `credentials()`,
the one that opens the browser, is called by `deckz sessions --login` only. Four cases
now name `deckz sessions --login`: no token, a token file that can't be read, a refresh
Google refuses, and a token revoked while reading. Google's own failures (a `RefreshError`
marked retryable) and the network stay a "reading Google Calendar failed". In all of
them the cache serves, as before.

The refreshed token isn't written back: the file stays schedz's, and a read costs one
refresh per calendar every `cache_hours` (the refresh token stays valid).
`calendar.logged_in` had no other caller and is gone.

Tests (`tests/test_sessions.py`, the login flow faked): the refused refresh without and
with a cache, then with `login=True` (it does log in); `dashboard`; a retryable refusal;
an unreadable token; a token refreshed and not rewritten. All five fail on the former
code.

Tried on a slides workspace, with a scratch `XDG_CONFIG_HOME` (a made-up expired token,
which Google refuses: `invalid_client`) and `BROWSER` set to a script that only leaves a
mark: `deckz sessions` on main opens it, the new code's `sessions`, `sessions --refresh`
and `dashboard --json` don't, and `dashboard` with an old cache shows its events with the
note. Not tried: the person's own token (it reaches their account).

### K2, deckz's CI (2026-11-25)

The guess was right: the test only, no leak. Reproduced in `shuuchuu/deckz-ci:latest`
started as GitHub starts it (`docker run --entrypoint tail … -f /dev/null`, then `docker
exec`): PID 1 is `tail`, which reaps no orphan, so the killed child stays in `/proc` as
a zombie (`Zs`, 0 kB resident). With `--init`, the former test passes there three times
out of three.

The test now takes a zombie as gone (its state in `/proc/<pid>/stat`), and still fails in
the container when `kill_tree` is changed to kill the parent only (the child then lives
on, in state S with its 300 MB). `kill_tree` is unchanged.

The whole suite, run there as CI does (serial `pytest`): 1435 passed, 1 skipped. Not
seen: CI itself, until the push.

### K3, the timing tests (2026-11-25)

None was a fixed sleep to wait out; two of the causes were bugs. Reproduced by running
each test 40 to 60 times, 10 to 14 at once:

- **A Ctrl-C could be lost** (both Ctrl-C tests, about one run in 100 to 20 under load;
  the hung build's stacks showed it). `build_deck` waited for its compilations with no
  timeout: a SIGINT that comes as the main thread enters such a wait isn't seen before
  its end, so the build went on until a second Ctrl-C. It now wakes every half second
  (`_interruptible_result`). The unit test raises the signal from the compilation's
  thread, which never wakes the main one: the former code fails it every time. The CLI
  test also read `/proc` of a worker that exits (`ProcessLookupError`).
- **"Arrêter" clicked while Claude Code starts did nothing** (a fourth test,
  `test_one_turn_at_a_time_and_stop`, found by the ten runs): the turn then ran. It's now
  stopped before its message is sent, and the panel says so; the note it carried
  goes with the next message. New test, failing on the former code.
- `test_the_agent_asks_and_waits_for_the_answer` read the transcript before the
  question's entry was in it: the test now waits for it.

Measured: the CLI test 480 times under load, no failure (5 in 400 before, one of them
the `/proc` read); the whole suite ten times (load average about 25, four minutes a run),
nine clean, the tenth being the fourth test above, fixed after: its two tests then 40
times, no failure, and the whole suite once more (1436 passed, 1 skipped).

Tried on a slides workspace: the Fortinet deck interrupted during its compilation (130
in 0.6 and 0.8 s, no worker left), `decks/orsys/iyt` interrupted earlier then built
whole; in studioz, a message then "Arrêter" at once, no turn run and nothing spent.

**Left:** the figures (`typst_figures_builder`) and manim renders still wait for what
runs before a Ctrl-C ends them, as before.

### K4, the upload dialog (2026-11-25)

`actions.UploadPlan` reads `unlinked` and `unbuilt` too (empty with a deckz older than
the Drive links), and the dialog marks the first ones "sans lien Drive", lists the others
("pas construit"), disables its button as for `outdated`, and names each fix: `deckz
upload --reserve --lang … --workdir …` in a terminal (the languages of those PDFs) then a
rebuild, "Construire…", or, for a PDF the deck no longer produces, `deckz upload
--include-stale`. No button reserves links: that creates files on Drive.

Found on the way: "Construire…" couldn't build the course notes, which `deckz upload
--reserve` reserves links for, so a deck with a registry could not be made ready from
studioz. They're now one more box of both build dialogs, unticked, and may be built
alone; the command spells `--no-course-notes` otherwise, as it does for every output (a
`DECKZ_RUN_COURSE_NOTES` in a `.env` no longer adds them to studioz's builds: none is
set here).

Tests (`studioz/tests/test_jobs.py`): each of the two refusals, both and neither, the
languages to reserve, the course notes built alone.

Tried on a slides workspace with a scratch `XDG_CONFIG_HOME` holding a registry of
made-up IDs, `decks/orsys/ipy` in French, in headless Chromium: its handout built, outdated
and with no link, two reserved PDFs not built, all named, button disabled; the course
notes built alone from the dialog; a third made-up link, then the three documents built
from the dialog: nothing left, "Envoyer 3 PDF" enabled (not clicked). The dry run takes
1.3 s there. Not tried: a real `--reserve` (it reaches Google Drive).

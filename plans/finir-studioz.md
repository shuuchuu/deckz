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

- **Done:** K1, K2, K3, K4, K5, K6, K7, K8 but its `--max-price` item.
- **Next:** K9. If question 1 is still unanswered, its item goes to `studioz.md` with the
  other remains; if it's answered, the item comes first.
- **Questions:**
  1. (blocks K8's last item only.) The price of a GPU may rise between studioz's modal,
     where the person accepts it, and the machine's start. Should the run then be refused,
     naming the new price, or go on and only say so? Recommendation: refuse, through a
     `deckz labs gpu pass --max-price` off by default, which studioz sets to the price it
     showed; in a terminal nothing changes.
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

### K5, usage limits (2026-11-25)

**The pause.** Kept in `.run/studioz/agent/pause.json`, with the turn's model (a
workflow's Opus goes on as Opus). studioz takes the pauses up as it starts, with no page
open: one whose limit hasn't reset goes on and resumes by itself on time; one whose limit
reset while studioz was closed is offered in the panel ("Reprendre maintenant", or
"Annuler la reprise"), and stays offered at the next starts. A message, an answer, a new
conversation or the previous one taken back drop it, as before. A workspace closed during
its pause is no longer resumed (its directory was made again).

**The warning.** The dialog of a workflow (workspace, deck, home page) and a report's
follow-up say when the five-hour window is at 75 % or more (the panel's red) how full it
is, when it's renewed, and that the agent would pause; another sentence when it's used
up. It never blocks. The windows are kept in the main checkout's
`.run/studioz/usage.json`, so a studioz just started knows them; the panel's tooltip says
when they were seen, and a window renewed since is dropped (before, the last figure stayed
shown). A one-file "Traduire avec l'agent" doesn't warn.

Found on the way: "reprendra seul 18:30" had lost its "à"; "Annuler la reprise" wrapped
onto three lines.

Tests (`studioz/tests/test_agent.py`, `test_workflows.py`): the pause taken up and
resumed, offered, dropped, its file unreadable, its workspace closed, the route; the
warning's thresholds, the windows kept and renewed, the three dialogs.

Tried on a slides workspace, in headless Chromium (`--model claude-nonexistent-9`, no
usage spent; the pauses and the windows written by hand, removed after): a pause resumed
by itself 20 s after the start with no page open; one over for an hour offered, then
resumed from the panel; one to come kept across two starts, then cancelled; the warning
in a workspace's dialog and the home page's. studioz's fetch was off, so that the other
sessions' workspaces stayed as they were. The buttons' line fixed after, not looked at
again. Not tried: a real limit.

**Left:** the account used here reports only its seven-day window today (one Haiku turn,
read raw): no warning can show on it, and a nearly full week doesn't warn (it would on
every workflow for days). A question left by an Opus workflow and answered after a restart
goes on with studioz's model, not the workflow's.

### K6, what the agent panel calls a failure (2026-11-25)

**Failures.** Only a refusal is red now, under its author's name: "Refusé par studioz"
(its hook, `_deny`), "Refusé par une règle du dépôt" (a hook of the repository's, which
was shown as studioz's), "Refusé par Claude Code" (the auto mode's classifier, a
permission it lacks). Anything else is a muted line under the step, which the agent goes
on from: "Commande sans résultat (code 1)", "Commande en échec (code 2)" with the end of
its output (a traceback's last line was cut), "Étape en échec" for another tool. A
question left unanswered no longer adds its red line: the transcript already said it.
In the agent's sessions still on this machine (three days of November, 105 commands), the
six red lines were all ordinary failures.

**Descriptions.** No description was in English in those 105 commands, and nine were
missing ("Commande", all `python3 -c` on a notebook). The appended prompt now asks for
both, always, with an example, for subagents too.

Tests (`studioz/tests/test_agent.py`): each kind of failure and refusal, each reason
studioz refuses with, the unanswered questions, the output's end.

Tried on a slides workspace, in headless Chromium, with one real turn (Sonnet, 0.17 $,
studioz's fetch off): a `grep` finding nothing, an `ls` and a Read of what doesn't exist,
muted; `git stash list`, red; the four descriptions in French. Not tried for real: a
refusal of the repository's hooks or of Claude Code's (worded as in the transcripts of
other sessions and in 2.1.283, which studioz runs), and whether the new prompt ends the
missing descriptions: it takes a longer conversation.

**Left:** Claude Code's own words ("File does not exist") stay in English; the entries of
a transcript kept from before stay as they were.

### K7, `deckz status` reading every notebook once (2026-11-25)

**Measured first:** the 6 seconds are gone. Each of slides' 368 notebooks is parsed three
times in a `deckz status` (the checks' shared read, `lab-format`'s own copy, the published
version from git), under 2 s of CPU in all. But `status` had grown to a minute, 40 s of
it without any check, under this machine's load (other sessions, load average 10 to 20):

- the fr/en history, one pygit2 diff per commit: 11 s for 1,657 commits. Now one `git
  diff-tree --stdin`, the order of the commits still pygit2's;
- one `git show` per stale file (383) for the backlog's oldest date: now one;
- one `git cat-file` per published notebook (368): now `cat-file --batch`, 50 at a time
  (all at once weighed 100 MB), through `utils.blob_contents`, which `review` had;
- the fr/en pairs found twice and the decks several times: found once, `status` and
  `deck_status` being one `shared_run`, their checks included.

CPU time (user), old then new code, a shared content file changed, slides of today:
`status --no-decks --no-checks` 31.4 then 11.5 s; the Fortinet deck's `--no-checks` 15.6
then 2.7 s; `status --no-decks` (studioz's) 132 then 91 s. Wall: 39 then 13 s, 16 then 3,
81 then 43, the load not being the same. The three JSON outputs are identical, byte for
byte, as are `stale_files` (every stale file and its commits) and the published IDs.
`deckz i18n stale` and `deckz labs publish` use the same code. A notebook git can't read
now refuses the publication by its path, instead of a `CalledProcessError`.

Tests: a root, empty, renaming, deleting and merge commit, accented names; a single git
process for the history and for the notebooks; the unreadable one; the decks found once;
the oldest date. The whole suite: 1464 passed, 1 skipped.

**Left:** the checks are now most of it (slides' `python`, a type checker, about 27 s of
wall and 43 of CPU); `affected_decks` reads every deck's files again (7 s); `find_secrets`
runs on the published notebooks and, in `lab-secrets`, on the working tree's (1 s each).

### K8, smaller ones (2026-11-25)

One commit each, all but `--max-price` (question 1):

- **Ctrl+P** finds the content and deck files (3,020 on slides), the scenes and the
  notebooks besides the decks, what was opened last first (per browser and workspace, but
  what the page shows already); the words of a query match in any order, in a name before
  in its folders. A file opens in the page's editor; from a page without one (a
  notebook's), in the workspace page's, which has one now (`?fichier=`).
- **Toasts** sit beside the agent's panel, no longer over its send button.
- **The Tâches log**: the phase 5 fix held only while the tab was shown; a log that grew
  while it was hidden stayed at its start once shown. Fixed.
- **The memory item** opens a dialog: the watches, the last commit's builds, the running
  jobs and the agents, each with its workspace and what it takes with its children, then
  the rest of studioz. They still never wait for memory (`studioz.md`, "Machine load").
- **The frames in the Plan**, under their headings; a heading without sections starts
  closed, so that the Plan starts as before. Titles as text, there and on the agent's
  slide line (a frame without one goes by its file's name).
- **"Retirer"** beside the slide in view drops it from the message being written, until
  it's sent ("Joindre" puts it back).

Found on the way: `test_a_pass_job_is_stopped_from_the_dialog` failed once in the hook.
Python swallows a Ctrl-C raised in importlib's own callbacks while it imports (2 of 600
processes interrupted in their first 250 ms, outside pytest); the test stopped the pass
before it had begun, and now waits for it. A real pass stopped in its first second could
go on until studioz's 300 s grace ends: not changed, since a second Ctrl-C would cut short
the destruction of a machine.

Tests: the files listed and opened, the memory dialog (a watch, a baseline's build and a
job that hold memory, an agent's process found by its workspace), the agents connected.
The whole suite at each commit, clean. The JavaScript has no test of its own.

Tried on a slides workspace, in headless Chromium, studioz's fetch off and no usage spent
(`--model claude-nonexistent-9`): each item above, on the Fortinet deck's page, the
workspace's, a notebook's, a scene's and the Maintenance page, at 1500, 1300 and 650 px
wide; the dialog with a watch, a job and an agent running. Not looked at: a baseline's
build in the dialog (tests only), a deck whose frames come before any heading.

**Left:** a deck's watch stopped by itself once during the trial (studioz started it
again): `watchfiles` raises `FileNotFoundError` when a file it found (a `.stamp` under
`assets/typ`) is gone as it starts watching; `pipelines.watch` could try again. The
Problèmes and Modifications panels still open a file on a deck's page only (the
workspace's page has an editor now, which they don't use).

In the history, `8c612f1` and the next ones have some CSS rules a few lines off (staged by
hunk); the last commit puts them in place.

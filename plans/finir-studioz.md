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
  main`. When a block is done: `uv run doit check test`, commit (the hook runs the same,
  its timing tests fail about one run in three until K3: retry the commit, never
  bypass it), `ListAgents` to tell the slides sessions of a change of behavior, then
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

- **Done:** nothing.
- **Next:** K1. No answer from the user is needed for K1 to K4.
- **Questions:** none.
- **Answers:** none.

## Log

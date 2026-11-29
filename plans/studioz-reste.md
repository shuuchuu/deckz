# studioz: what is still open

`archive/studioz.md`, the plan studioz was built from, was closed on 2026-11-29 by the
user, who dropped the work with the colleague (the week's acceptance test, phase 6's
increment 5). This list keeps what was still open there, one line each; the place
named in parentheses has the details. It was gathered from "Open items" and the
**Left** of phases 5 to 8; the **Left** of phases 2 to 4 were taken up by the later
phases, apart from one (undoing more than the last turn). Nothing here was checked against the code again on
2026-11-29: a line may be out of date, look before fixing.

Take an item in a deckz worktree, as `CLAUDE.md` says; strike it through here once
done, and archive this file when only the user's lines are left.

## The user's (needs a person, money or an account)

- A real GPU pass from studioz, once the user says so: a machine costs money (phase 5,
  increment 5; "A GPU whose price rises", `--max-price` seen only with fakes).
- Seen only by the user: `deckz sessions` with their own expired Google token (K1); a
  real `deckz upload --reserve` (K4); a real usage limit, and the warning before a
  workflow on an account that reports its five-hour window (K5); a refusal by the
  repository's hooks or by Claude Code in a longer conversation, and whether the agent
  describes each command (K6) ("Open items", "Left by `archive/finir-studioz.md`").
- `deckz labs publish` from a stale workspace, for real (phase 8, increment 1), if not
  seen since 2026-10-23.
- `claude auth login` after a wrong code, and a fresh account's terms never accepted
  (phase 7, increment 1).

## Bugs

- A deck's watch stops when a file it found is gone as it starts watching
  (`watchfiles` raises `FileNotFoundError`): `pipelines.watch` could try again (K8).
- A GPU pass stopped in its first second may go on until studioz's 300 s grace ends
  (Python swallows a Ctrl-C raised while it imports; a job stopped then logs a
  traceback) (K8; phase 5, increment 1).
- A Ctrl-C still waits for the Typst figures and Manim renders already running (K3).
- A GPU pass killed (`kill -9`) leaves its machine rented, as `status` shows; a pass
  stopped while renting has no machine in the dialog (phase 5, increments 4 and 5).
- A crash of studioz (not a stop) leaves a step's process running until its next log
  line finds the pipe closed (phase 5, increment 1).

## studioz

- A question left by an Opus workflow and answered after a restart goes on with
  studioz's model (K5).
- A nearly full week doesn't warn, as it would on every workflow for days (K5).
- deckz's messages, and Claude Code's own failure messages, are in English in a French
  UI ("Open items", K6).
- The Problèmes and Modifications panels open a file on a deck's page only, though the
  workspace's page has an editor (K8).
- Watches, baselines' builds and agents aren't jobs and are never held under the
  memory threshold ("Risks", "Machine load").
- Not looked at in a browser: a baseline's build in the memory dialog, the Plan of a
  deck whose frames come before any heading (K8).
- Phase 8: nothing tells a busy workspace's person that its fast-forward waits for the
  job or the turn, and the setup's details show in a tooltip only (increment 2); among
  several fresh renders the first checkout's wins, even a draft, and the copy isn't a
  hard link (increment 3); nothing stops a `deckz run --watch` left in the main
  checkout from seeing its files move (increment 4); a chained "Synchroniser puis
  publier" if "Synchroniser d'abord" turns out to be a step too many (increment 1).
- The VS Code layout: a deck's labs waiting to be published show in both Problèmes and
  Publication; no keyboard navigation in the deck tree; the workspace page's workflows
  duplicate the Avec l'agent view; no maximise button on the panel; one ratio for both
  split directions, the editor never on the left; Firefox keeps Ctrl+Maj+P ("The VS
  Code layout", increments 1 to 4).
- Previews: a video's before has no poster; renders made while studioz never saw the
  scene unchanged have no before; a long Manim render can't be told from a stuck one; a
  notebook's markdown cell changes show as source, code lines aren't diffed word by
  word (phase 5, increments 2 and 3).
- The agent: a bare URL in its text stays text (`linkify-it-py` would relock slides);
  the account's claude.ai connectors load despite `setting_sources=["project"]`; only
  the last turn can be undone (phase 7, increment 2; phase 6, increment 6; phase 3,
  increment 3).
- What phase 6's increment 5 would have weighed: a `deckz` command giving a content
  file's rendered pages as PNGs, to save the agent's page hunting (a few percent).

## deckz

- `deckz status`: the checks are most of its time (slides' `python`, 27 s of wall),
  `affected_decks` reads every deck's files again (7 s), `find_secrets` runs on the
  published notebooks then on the working tree's (1 s each) (K7).

# Tasks

The modules just below the command line each back one task a person (or an agent)
does: see where their work stands, set up a clone, start new content, guard a shared
checkout. Each one composes the layers below it and returns plain data (items, sections,
verdicts), which the CLI renders and studioz reads as `--json`.

## Agent hooks

`agent_hooks` sits above `agent_checkouts`. Together they are the top of the core.

| | |
|---|---|
| **Responsibility** | Claude Code hooks: guard rails for agent sessions sharing a checkout |
| **Owns** | Each hook's verdict (allow, deny with a reason, a report to the session) |
| **Depends on** | `agent_checkouts`, `analyzing.i18n_stale` (fr/en pairing), the factories (content checks, `pandoc_command`), [`load_hook`][deckz.components.hooks.load_hook] (the repository's `templates/hooks.py`) |
| **Never** | Is the only guard of a repository rule: the git hooks and CI are |
| **Entry points** | `deckz hooks <event>` (`cli/hooks/`), installed into `.claude/settings.json` by [`install_claude_hooks`][deckz.hooks_install.install_claude_hooks] |
| **Fails with** | Nothing: a hook that fails lets the action through |

[`agent_hooks`][deckz.agent_hooks] handles the events that need no rule about checkouts:

- before a Bash command, it refuses skipping the git hooks, staging everything, and
  discarding uncommitted changes;
- after an edit, it converts the edited content file and runs the content checks on it
  alone;
- on Stop, it flags a fr/en pair changed on one side only.

[`agent_checkouts`][deckz.agent_checkouts] holds the rule that an agent changes a
repository only from its own worktree (`deckz.yml`'s `worktree.required_for_agents`).
It refuses edits and commands that change the main checkout, reports what a command
changed there anyway, and maps Claude Code's worktrees onto `deckz worktree`'s: the
WorktreeCreate hook fails only on what the worktree lacks of its own, and prints the
`shared` setup items left missing to stderr, which Claude Code doesn't show the agent
after a hook that succeeded.

These hooks are for the risks only agents create. Every repository rule they apply is
also applied by a git hook or a check, which every contributor passes.

## `status`

| | |
|---|---|
| **Responsibility** | Where a person's work stands, and what is left to do, each item with its fix |
| **Owns** | `StatusSection`/`StatusItem` (sections told apart by their `key`); "your changes" (`base_revision`, `changed_paths`) |
| **Depends on** | `pipelines` (what is outdated), `analyzing` (checks, i18n, affected decks, overflow, reviews), `course_notes`, `labs`, `videos`, `remotes`, the factories |
| **Never** | Touches the network unless `fetch` |
| **Entry points** | [`status`][deckz.status.status], [`deck_status`][deckz.status.deck_status] (`deckz status [DECK]`), [`unpublished`][deckz.status.unpublished] (what `deckz push --publish` publishes) |
| **Fails with** | `DeckzError` from what it reads (settings, git) |

studioz's Problems panel is `deckz status --json --no-decks`, so the JSON shape of a
section is a contract with studioz (see [studioz](studioz.md)). The `review` section
(only with `review.dir`) is computed even under `--no-decks`: it parses each deck
once and hashes only the files a report records, under a second for a few dozen
decks; studioz shows only the keys it knows. The `course-notes` section (only with
a course notes directory) is too: it parses each deck once more, and looks up both
languages' chapters.

A `status` is one `shared_run` (`run_cache`): its sections and its checks find the
decks, read the notebooks and parse the decks once. What it reads from git (the
history of the fr/en pairs, the published notebooks) comes from a few git processes
(`diff-tree --stdin`, `cat-file --batch` through `utils.blob_contents`), not one per
commit or per notebook.

## `dashboard`

| | |
|---|---|
| **Responsibility** | What of the repository needs care: the totals, each deck at its five levels, each section, the next sessions |
| **Owns** | `Dashboard` and its rows and levels; what a deck's levels, a section's state, a past INTRA deck are |
| **Depends on** | `analyzing` (`review`'s `ranking` and `deck_review`, `findings`, `dated_facts`), `course_notes` (`repository_coverage`), `sessions` (`sessions_report`, `read_decks`) |
| **Never** | Writes anything; logs in to the calendar; recomputes what those modules measure |
| **Entry points** | [`dashboard`][deckz.dashboard.dashboard] (`deckz dashboard`) |
| **Fails with** | `ReviewError` without `review.dir`, `DeckzError` when a deck doesn't parse; a `CalendarError` only drops the sessions |

It parses every deck about three times (the ranking, each deck's review, the course
notes coverage): 15 s on a repository of 40 decks. `deckz dashboard --json` is a
contract with studioz (see [studioz](studioz.md)).

## `setting_up`

| | |
|---|---|
| **Responsibility** | Set up a clone: every step idempotent, `check=True` changes nothing |
| **Owns** | `SetupItem` (`ok`, `done`, `missing`, `failed`, with its fix; `shared` when it's about the machine or what every checkout shares) |
| **Depends on** | `hooks_install`, `remotes` (`setup.remotes`), `videos` (renders a build needs), `deckz.yml`'s `setup.requires`/`setup.steps`/`ci.user_variables` |
| **Never** | Fails half-way silently: each step reports its own item |
| **Entry points** | [`setup`][deckz.setting_up.setup] (`deckz setup`), [`incomplete`][deckz.setting_up.incomplete] |
| **Fails with** | Items with status `failed`, the CLI exiting 1 |

Most items are `shared`: deckz's own checkout, the data sets clone the course notes
link to (`course_notes.code.datasets`), the executables, the remotes, the videos, the
builds set aside, the user's variables (the keys of `ci.user_variables` their own
`variables.yml` lacks, written with their stand-ins to `variables.yml.example` for the
user to copy: never to `variables.yml`, so no deck goes out with a stand-in). A new
worktree has them as the main checkout does, and
can't fix them, so `incomplete(items, shared=False)` leaves them out: it's what
`deckz worktree add` and the WorktreeCreate hook fail on, only a step that failed or
the git hooks. Otherwise one tool the machine lacks would block every agent's
worktree. studioz's workspaces follow the same rule (`Created.ready`); `deckz setup`
itself counts every item.

## `publishing`

| | |
|---|---|
| **Responsibility** | Publish the labs and the videos from the upstream branch, refusing what would replace the published ones with older or unchecked files |
| **Owns** | Nothing on disk: the publishing remotes' branches are `labs.publishing`'s and `videos.publishing`'s |
| **Depends on** | `checking` (the upstream's tree, checked), the factories (the checks runner), `labs`, `videos`, `upstream`, `remotes` |
| **Never** | Publishes from anything but the upstream branch (HEAD without one) |
| **Entry points** | [`publish_labs`][deckz.publishing.publish_labs] (`deckz labs publish`), [`videos_preview`][deckz.publishing.videos_preview] and [`publish_videos`][deckz.publishing.publish_videos] (`deckz videos publish`) |
| **Fails with** | `LabPublishRefusedError`, `VideoPublishRefusedError`, `RemoteError` |

## `pushing`

| | |
|---|---|
| **Responsibility** | Push what a session of work leaves local, in order: deckz's checkout, the labs' repositories, the other repositories the content links to (`push.repos`, plain git), the repository; then publish what's left |
| **Owns** | `PushReport` (`RepoPush`, `BranchPush`, `PublishResult`) |
| **Depends on** | `setting_up` (`own_checkout`), `worktrees` (the main checkout), `status` (`unpublished`), `publishing` |
| **Never** | Forces deckz's or the repository's branch; pushes anything after a deckz push that failed or diverged; pushes the repository, or publishes, after a lab repository or one of `push.repos` failed (the others are still pushed) |
| **Entry points** | [`push`][deckz.pushing.push] (`deckz push`) |
| **Fails with** | Nothing raised: a failed push or publish, a diverged branch, are in the report (`ok`), the CLI exiting 1 |

The order is a dependency: the repository's CI installs deckz from its remote, and its
content links to the labs' repositories' branches. A repository only skipped (no
clone) is no failure: it doesn't stop the repository. Every repository goes through
`branch_push`, one branch at a time: the labs' and `push.repos`' every branch tracking a
remote branch, whatever it holds (a lab's starting branch may hold only its README).
The labs' branches are stacked (`solution` on `main`), so a fix to a base rewrites the
branches above it: `branch_push` tells such a branch from a diverged one by its
remote's tip being in its reflog, and force-pushes it under `--force` with
`--force-with-lease` on that tip, so a push made since fails instead of being lost.

## `scaffolding`

| | |
|---|---|
| **Responsibility** | The files a new deck, shared section or lab notebook pair needs, in both languages |
| **Owns** | Nothing it didn't create: it refuses to overwrite |
| **Depends on** | `labs` (IDs, notebook format), the repository's `templates/scaffold/` |
| **Entry points** | `deckz new deck`, `deckz new section`, `deckz labs new` |
| **Fails with** | [`ScaffoldRefusedError`][deckz.exceptions.ScaffoldRefusedError] |

## `ci_report`

| | |
|---|---|
| **Responsibility** | Turn a scheduled CI run's failures into one GitHub issue (or a comment on the open one) |
| **Depends on** | `exceptions` only; GitHub's API through `urllib`, with the job's `GITHUB_TOKEN` |
| **Entry points** | `deckz hooks ci-report` |

## `hooks_install`

`hooks_install` is in a lower layer (with `labs` and `videos`), since `setting_up` uses
it.

| | |
|---|---|
| **Responsibility** | Write deckz's git hooks, its Claude Code hooks and its CI workflow into a managed repository |
| **Owns** | The `pre-commit` and `commit-msg` hook files that carry deckz's marker line, in the hooks directory (git's `core.hooksPath`, else `.git/hooks/`); deckz's own entries in `.claude/settings.json`; the CI workflow file |
| **Never** | Overwrites a hook file deckz didn't write, unless `--force` |
| **Entry points** | `deckz hooks install [--ci]`, `deckz setup` |
| **Fails with** | [`HookInstallRefusedError`][deckz.exceptions.HookInstallRefusedError] |

Every hook it installs is a thin script that runs `deckz` again (`deckz_command`: from
the `PATH`, else `uv run --quiet deckz`), so the rules stay in deckz:

- `pre-commit` runs `deckz check --staged`, the checks on the staged tree only (see
  [Analyses and checks](analyzing.md#content-checks));
- `commit-msg` runs `deckz hooks check-commit-msg`, which marks a commit changing one
  side of a fr/en pair `Lang-sync: pending`;
- the CI workflow runs the same checks, plus `deckz hooks check-commits`.

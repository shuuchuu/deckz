# Strict `deckz.yml` settings (#178)

Make every settings model of `configuring/settings.py` refuse unknown keys, as the
user's `github-issues.yml`, `mails.yml` and `calendar.yml` already do (#176, commit
`605a05c`). Read issue #178 first (`gh issue view 178`): it is the specification.
This file is the handoff: what was found, what was decided, how to go about it.

## Status

- [ ] 1. Worktree `../deckz-strict-settings`, branch `strict-settings`
- [ ] 2. Base model and `studioz` field
- [ ] 3. Messages naming the file, and the newer-deckz hint
- [ ] 4. Tests (deckz's and studioz's fixtures included)
- [ ] 5. Docs
- [ ] 6. Trial on slides, every `deckz.yml`
- [ ] 7. Tell the running slides sessions, ff-merge into `main`, archive this plan

The user pushes; don't.

## What was found (2026-12-14)

- Models in `src/deckz/configuring/settings.py`, each with
  `model_config = ConfigDict(frozen=True)` unless noted: `GlobalPaths`
  (`validate_default=True, frozen=True`) and `DeckPaths`, `LabsGpuSettings`,
  `LabsRunSettings`, `LabsOutputsHook`, `LabsOutputsSettings`, `RepoCloneSettings`,
  `LabRepoSettings`, `PushSettings`, `LabsSettings`, `I18nSettings`,
  `FindingOutcomes`, `FindingsSettings`, `ReviewRule`, `DatedFactsSettings`,
  `ReviewSettings`, `CatalogIntra` (already `extra="forbid"`), `SessionsSettings`,
  `ChecksSettings`, `DatasetsSettings`, `CourseNotesCodeSettings`,
  `CourseNotesSettings`, `VideosSettings`, `SetupRequirement`, `SetupStep`,
  `SetupSettings`, `WorktreeSettings`, `CiLabsSettings` (already forbid),
  `CiSettings`, `GlobalSettings`, `DeckSettings`. Recheck the list with
  `grep -n "^class " src/deckz/configuring/settings.py`: a model added since must not
  be missed.
- `GlobalSettings.from_yaml` merges the `deckz.yml` files of
  `utils.dirs_hierarchy(git_dir, user_config_dir, path)` with a shallow
  `{**a, **b}`, then validates once and wraps a `ValidationError` in
  `InvalidConfigurationError("invalid deckz.yml settings:\n{e}")`: no file named.
- slides' only unknown key, across its `deckz.yml` files: `studioz` (top level), the
  workflows read by `studioz/src/studioz/workflows.py`, which loads
  `workspace / "deckz.yml"` itself. `.github/workflows/deckz.yml` also matches
  `*deckz.yml` but is never loaded as settings (`dirs_hierarchy` only takes the
  directories from the git root down to the current one).
- `utils.invalid_file_message(path, model, error)` and `utils._model_keys` (from
  #176) render an `extra_forbidden` error with the closest key. `_model_keys` only
  follows fields whose annotation is a model itself: settings nest models inside
  `tuple[...]`, `dict[str, ...]`, `X | None` (e.g. `sessions.catalog_intras`,
  `setup.steps`, `labs.repos`), whose `loc` carries an index or a mapping key. It
  must unwrap those (`typing.get_origin`/`get_args`, skipping the index or key in
  `loc`) to name the expected keys there.

## Decisions

- One private base, e.g. `class _Settings(BaseModel)` with
  `model_config = ConfigDict(extra="forbid", frozen=True)`, that every model above
  derives from. `GlobalPaths` adds `validate_default=True` to it. No model keeps
  `extra="ignore"`.
- `studioz: Any = None` on `GlobalSettings` (or `dict[str, Any]`), with a docstring:
  read by studioz (its README, "Workflows"), not by deckz. Not a general escape
  hatch such as `x-` keys.
- Naming the file: keep the one validation after the merge, and for each
  `extra_forbidden` error find which of the merged files holds that key path (walk
  each file's raw dict along `loc`). Simpler than validating the files one by one
  against partial models. The message lists, per file, what
  `invalid_file_message` would say. Other errors keep pydantic's text, with the
  files that were merged.
- The newer-deckz hint, on an unknown key in any `deckz.yml`: after the closest
  key, say that a key added by a newer deckz needs deckz updated (`git pull` in
  deckz's checkout and `uv sync`, or `uv sync --upgrade-package deckz`). Without
  it, someone behind gets every command failing, `deckz setup` included, which is
  the command that would otherwise tell them.
- Behavior change: every command fails on a stray key. Hence step 7.

## How

- Work in the worktree only (CLAUDE.md, "This working tree is live"); docs-only
  edits to this plan can go on `main`.
- `uv run doit check`, and `uv run pytest -n auto` (about 2 min 20 s, more than
  Bash's default timeout: give 400000 ms or run in the background). Fixtures with
  their own `deckz.yml`: `tests/test_cli/deckz.yml` and others under `tests/`,
  `studioz/tests/`. A test that writes a stray key on purpose now fails: fix the
  test, or the key if it was a mistake.
- Trial from slides, without touching its `.venv`:
  `cd ../slides && uv run --frozen --with-editable ../deckz-strict-settings deckz …`.
  Use `deckz setup --check`, never plain `deckz setup`: from that layered
  environment slides' `uv sync` step looks missing and would run. Then load every
  deck's settings, e.g. `deckz check --plain` (or `deckz status`) and a
  `deckz run --dry-run` in one deck, and `deckz show settings`. Each must pass with
  only `studioz` declared. Then a scratch copy of a `deckz.yml` with a typo, at the
  root and nested, to see the messages.
- Before merging: `ListAgents`, and `SendMessage` to each slides session that
  deckz now refuses an unknown `deckz.yml` key, with the message's form.
- Docs: `docs/architecture/foundations.md` (`configuring`: the base model, the
  per-file message), `docs/guide/` where `deckz.yml` is described, README's
  `deckz.yml` section, `docs/architecture/studioz.md` (deckz now declares
  `studioz`).

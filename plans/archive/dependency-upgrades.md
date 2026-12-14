# Dependency upgrades

Bring deckz's and studioz's dependencies up to date after the switch from `appdirs`
to `platformdirs` (commit `5280318`, slides `2658f8a02`). This file is the handoff:
what was found, what was decided, how to go about it.

## Status

- [x] 1. Relock within the current constraints (`uv lock --upgrade`), which also
      replaces the yanked `av` 19.0.1. Done 2026-12-14 with a two-week cooldown
      (`--exclude-newer 2026-11-30`, as `npm install --before` does for studioz's
      JavaScript): 91 packages moved, `av` 19.0.2, `ruff` 0.17.6, `pyrefly` 1.5.1,
      `typst` 0.15.2, `fastapi` 0.168, `pydantic` 2.14, `manim` 0.22.1. No new
      finding in deckz: pyrefly 1.5 only prints by default the same warnings 1.4 hid.
      slides keeps `manim` 0.21 (its own `< 0.22` cap). Found on slides:
      - pyrefly 1.5 finds 4 errors in slides' figures that 1.4 didn't (seaborn's
        `histplot` given a `Series`, `ax2` bound in one branch): silenced in slides'
        lock commit, as `1bdb4f85e` silenced the others.
      - playwright 1.65 wants a newer Chromium than the one downloaded; `parity`
        already falls back to `/usr/bin/chromium`.
      - studioz (fastapi 0.168, starlette 1.10, uvicorn 0.55) opens a deck, builds
        it and shows its slides and plan; `deckz run` builds `orsys/pyt` with typst
        0.15.2.
- [x] 2. pillow 13 (extras `labs`, `parity`). Done 2026-12-14: `pillow >= 13, < 14`,
      locked 13.0.0 (released 2026-10-16, inside the cooldown); no other dependency
      caps it, `manim` 0.21 (slides) and 0.22 included. The 12.x and 13.0 notes break
      nothing deckz calls: their one change to `resize`'s output is for RGBA/LA
      images, and deckz resizes only `L` and `RGB` ones. Trials, against pillow 11:
      - `deckz check parity --plain` on `orsys/pyt` (626 slides, 157 contact
        sheets): same scores, slide for slide.
      - `deckz labs outputs --max-image-kb 20` on a 2 MB demo: byte-identical
        notebook.
      - slides caps pillow itself (`>= 11, < 12`), for
        `figures/plots/nn/data_augmentation.py` (`fromarray` on floats, `rotate`,
        `resize`): raised to `>= 13, < 14` in its lock commit; the figure renders
        pixel-identical.
- [x] 3. rich 15. Done 2026-12-14: `rich >= 15, < 16`, locked 15.0.0 (released
      2026-04-12). Its only breaking change drops Python 3.8. Its fixes (empty `print`
      and `end`, `Text.from_ansi` newlines, `FileProxy.isatty`, inline code in
      Markdown tables) change nothing deckz relies on. No other dependency caps rich.
      Trial on slides: `setup --check`, `check --plain`, `status --json`,
      `run --dry-run`, `show tree`/`settings`/`variables`, `--help`'s panels and the
      error panel all render as before.
- [x] 4. cyclopts 5 (deckz and studioz). Done 2026-12-14: `cyclopts >= 5, < 6` in
      both, locked 5.5.3 (2026-11-24; 5.6 and later are inside the cooldown). No code
      change: the v5 migration guide's breaks are in meta apps, exit codes, fuzzy
      command names and `version`/`help` parameters, and none bites deckz:
      - `main` already turns a usage error into exit 2, which v5 now does itself
        (studioz's usage errors go from 1 to 2).
      - The meta app now parses hierarchically ("fallthrough"): `-v`, `-q`, `--debug`
        still work before or after the command. The one subcommand option sharing a
        name, `asset deps --verbose`, now binds to `asset deps` rather than to the
        global flag (same output on slides; its default is already on).
      - A `--` the user types is now forwarded through `_launch`: `deckz show tree
        -- --x` passes `--x` as a positional, where v4 refused it.
      - `--help` shows a placeholder after each option's name (`--workdir PATH`,
        `--lang CHOICE...`): kept, it says what the option takes.
      Trial on slides, against cyclopts 4: `setup --check`, `check --plain` (same
      stdout and stderr), `status --json` (byte-identical), `run --dry-run` in
      `orsys/pyt` with the global flags before and after the command, `--version`,
      usage errors (exit 2); studioz starts, opens `orsys/pyt` and serves its plan.
- [x] 5. studioz's JavaScript. Done 2026-12-14, pinned with `--before=2026-11-30`:
      CodeMirror's patch releases (`view` 6.44.2, `language` 6.13.1, which adds
      `@codemirror/streamparser`), `@lezer/highlight` 1.2.5, `pdfjs-dist` 6.5.438.
      `lang-yaml` 6.1.4 and `view` 6.44.3 are inside the cooldown; htmx 4 is only on
      npm's `next` tag (`latest` is still 2.0.11, the pinned one). What was found:
      - pdf.js 6.5 can draw in a worker of its own (`pdf.renderer.min.mjs`), but only
        once `GlobalWorkerOptions.rendererSrc` is set: studioz doesn't set it, so it
        still draws on the main thread and the vendored files are the same (plus one
        image `pdf_viewer.css` names). pdfjs-dist asks for Node >= 22.13 (`npm ci`
        warns under 20, as with 6.3); Node only installs it, the browser runs it.
      - CodeMirror: fixes, and `EditorView.scrollMargins` deprecated, which studioz
        doesn't use.
      - The notebook frame marked its Markdown `tex2jax_process` and its body
        `tex2jax_ignore`, names MathJax (3 as 4) doesn't know: it typeset everything
        outside `<pre>`/`<code>`, outputs included. Now `mathjax_process`/
        `mathjax_ignore`, spelled out in `notebook.js`, and tested.
      - MathJax stays 3.2.2 (the user's choice): MathJax 4 has no single-file build
        any more; self-hosted, it fetches its glyph ranges (`\mathbb`, `\mathcal`,
        arrows…) and the TeX extensions v3's `tex-svg-full.js` bundled at run time:
        about 10 MB more to vendor (3.2 MB compressed), loader paths, and its
        speech tools turned off so that no worker starts in the sandboxed frame.
        The reason is next to the vendored file, in `dodo.py`.
      Trial on slides, studioz started from this worktree: `orsys/pyt`'s 626 pages
      drawn by pdf.js, a click opens the frame's source in the editor, highlighted;
      a lab's notebook typesets its 27 formulas, only in Markdown cells, no error.
- [x] 6. `claude-agent-sdk` (studioz). Done 2026-12-14: pinned `== 0.2.189`
      (2026-11-25, bundling Claude Code 2.1.332; 0.2.190 and later are inside the
      cooldown). The SDK's own changes don't touch what studioz calls (the CLI's
      version now read from its `init` message, settings that can't load now
      raise, `client_app`, `on_failure` on hook matchers, typed hook outputs).
      Tried for real on a slides workspace, studioz's `Conversation` driven
      through each behaviour its comments tie to 2.1.283, against 0.2.160 too:
      - Unchanged: a hook's refusal (`PreToolUse:Bash hook error:`, « Refusé par
        studioz »), sandboxed commands, `unifiedWindows`, the session's cost
        counted across processes, a stopped turn (`aborted_tools`), the login
        check; studioz opens a deck and answers a message through its routes.
      - **Regression**: resuming a session on an answered question, 2.1.332
        sometimes runs studioz's `PreToolUse` hook on the call again (4 runs out
        of 7, never when the question came in the session's first turn), which
        deferred it again: the turn ended at
        once and the answers were lost. The hook now lets that call through to
        `can_use_tool` (`_defer_questions(resumed)`).
      - **Found, older (2.1.283 too)**: Claude Code runs the deferred call as the
        session resumes, unasked, and ends that turn itself; studioz then sent
        `ANSWERED`, whose reply the next turn read as its own, every reply after
        it one turn late. The same for a message written instead of an answer.
        Now no message goes with answers, and a refused question ends its turn at
        once (`interrupt`), the person's message sent after it.
      - `DeferringClient`, the tests' Claude Code, now resumes as the real one does
        (the hook run again, the turn ended before any prompt).
      - Claude Code now blocks a lone `sleep N` (« use Monitor »); the agent goes on.
- [x] 7. Archive this plan. Done 2026-12-14: what is left is the user's, pushing deckz
      (`5280318` to `d9e0a55`) before slides (`2658f8a02` to `2cce8a0e6`).

One step per "go ahead". The user pushes (deckz before slides); don't.

## How each step goes

1. Worktree: `git worktree add ../deckz-deps-<step> -b deps-<step>` (this checkout is
   live, see `CLAUDE.md`). Run `uv` with `env -u VIRTUAL_ENV`: the shell's
   `VIRTUAL_ENV` points at the main checkout's `.venv`. Lock with
   `--exclude-newer <two weeks ago>`, as studioz's JavaScript is pinned: the option
   doesn't stay in `uv.lock` once a plain `uv lock` runs, the versions do.
2. Read the changelog between the locked and the new version before changing a cap;
   note what breaks under the step, below.
3. `uv run doit check` and `uv run doit test` in the worktree.
4. Trial on slides with the worktree's deckz (a scratch environment, not slides'
   `.venv`): at least `deckz setup --check`, `deckz check --plain`,
   `deckz status --json`, `deckz run --dry-run` in a deck; for pillow, a labs and a
   parity command; for studioz, start it and open a deck.
5. Commit in the worktree, check `git -C ../slides status` is clean, ff-merge into
   `main`, then at once `uv lock` in slides and commit its `uv.lock` (with slides'
   `.venv/bin` first on `PATH`, or its python check fails spuriously). Remove the
   worktree and the branch.
6. A step that changes behavior (output, a check's verdict): tell the running slides
   sessions (`ListAgents`, `SendMessage`) before merging.
7. Tick the step here, with what was found, in the same commit as the change.

## What was found (2026-12-14)

`uv tree --outdated --depth 1`, from deckz's root:

- **Yanked:** `av` 19.0.1 ("Memory corruption (double free) when decoding audio with
  custom channel layouts. Use 19.0.2 or later"), transitive through `manim` (extra
  `videos`). `uv lock` warns about it on every run. slides' lock likely holds it too:
  its relock in step 1 fixes it there.
- **Caps holding back a major:**
  - `pillow >= 11, < 12` in extras `labs` and `parity`: locked 11.3.0, latest 13.0.0.
    `manim`, `borb`, `moderngl-window`, `qrcode[pil]` depend on it as well: check
    their own constraints accept 13 (`uv lock` will say).
  - `rich >= 14, < 15`: locked 14.3.4, latest 15.0.0. Only the CLIs import `rich`
    (an import-linter contract), so the change stays in `deckz.cli` and studioz's CLI.
  - `cyclopts >= 4, < 5` in deckz and studioz: locked 4.25.3, latest 5.7.6. Every
    command is registered with it: expect the most work here, and check `--help`'s
    task groups and `docs/architecture/cli.md` still hold.
  - `mathjax` 3.2.2 (studioz's `package.json`), latest 4.1.3: a new major of the
    renderer of the decks' formulas in studioz.
- **Pinned on purpose:** `claude-agent-sdk == 0.2.160`, latest 0.2.193. The comment
  in `studioz/pyproject.toml` says why (it bundles the Claude Code the agent runs;
  `can_use_tool` needing a `PreToolUse` hook, how an interrupted turn ends): try the
  new version on those behaviors before pinning it.
- **Minor and patch releases within the caps**, which step 1 takes: among others
  `vastai` 1.0.9 → 1.14.0 (extra `gpu`), `fastapi` 0.143 → 0.168, `uvicorn`,
  `pydantic` 2.13 → 2.14, `pygit2` 1.20 → 1.21, `typst` 0.15.0 → 0.15.2,
  `watchfiles`, `platformdirs`, `playwright`, `manim` 0.21 → 0.22, Google clients,
  and dev tools (`ruff` 0.17.1 → 0.17.7, `pyrefly` 1.4 → 1.5, `pytest`, `prek`,
  `import-linter`, `mkdocs-material`). New `ruff`/`pyrefly` releases may flag new
  findings: fix them in the same step.
- **studioz's JavaScript** (`npm outdated` in `studioz/`): patch releases of the
  CodeMirror packages (`@codemirror/*`, `@lezer/highlight`) and `pdfjs-dist`
  6.3.289 → 6.5.438. Pin with `npm install --save-exact --before=<two weeks ago>`,
  then `uv run doit vendor` (commits `studioz/src/studioz/static/vendor/`).
- Nothing unmaintained left among the direct dependencies, as `appdirs` was.

# studioz

Notes for working on studioz, loaded when Claude works under `studioz/`. What
studioz is, and its rule that anything it needs goes into deckz, are in the root
`CLAUDE.md` (its "studioz" section).

`studioz.app` holds the FastAPI routes (server-rendered Jinja pages in French,
`templates/`, with htmx), `studioz.workspaces` what the pages show of `deckz
worktree`'s worktrees (studioz's own state goes in each workspace's
`.run/studioz/`), and `studioz.local_only` refuses requests not naming a local host,
and changes not coming from studioz's own pages (DNS rebinding, cross-site
requests): every route that changes something is a POST.
A workspace's pages share VS Code's layout (`workspace_base.html`, `static/layout.js`):
an activity bar choosing the sidebar's one view (Formations, a tree of the decks
without the folders they all share; Vidéos; TP; Modifications; Publication;
Maintenance; Avec l'agent), the
page above a panel of tabs (Problèmes; a deck's Construction, opening by itself
when a build fails; Tâches, where a job started from a dialog goes on, the dialog
closing on the response's `job-started` event), the agent on the right, all resizable
and hidden by Ctrl+B / Ctrl+J / Ctrl+Alt+B (kept per browser), and a status bar. On
a deck page the PDF and the editor share the page by a ratio (`--split`), side by
side or, when narrow, one above the other. Ctrl+P (or the title bar's search) finds a
deck, a scene, a notebook (the sidebar's lists) or a content or deck file
(`sources.material`), what was opened last first (kept per browser and workspace),
Ctrl+Maj+P, F1 or ">" a command (`static/palette.js`): the commands are hidden
buttons (`_commands.html`) carrying what the page's own buttons carry, so running one
clicks it. A file picked opens in the page's editor (the `open-file` event,
`editor.js`), or on a page without one (a notebook's) in the workspace page's
(`?fichier=`, `workspace.js`).
Mind class names: pdf.js's stylesheet and pages use `.page`, `.sidebar`, and the deck
page has `.deck`, `.waiting` (`[hidden]` wins over any of them).
`studioz.watches` runs one `deckz run --watch` per workspace (the workspace's
own deckz, every option spelled out) for the deck page in front of the person,
and reads its state from the log (`deckz.pipelines.watch`'s messages: keep them
in step); the page follows it through server-sent events and shows the
handout in pdf.js, and the watch stops once no page has followed it for 30 s.
A watch that ends says why in the Construction tab (replaced by another page's,
or deckz's exit code and last lines), and one where deckz stopped by itself
after running 30 s is started again by the page following it, studioz's
terminal printing why.
A link out of studioz (the PDF's, the agent's Markdown, a notebook's) opens a new
tab.
The PDF's own outline (Typst's headings: parts and sections), each heading followed by
its frames (`/cadres`), is the Formations view's "Plan" on a deck's page (`deck.js`,
`pdf.getOutline()`), below the deck list: a click goes to the page, the frame of the
page in view is marked. A frame's title is Pandoc's Markdown: the pages show it as text
(`static/titles.js`).
A click on a page opens its frame's source (`deckz.analyzing.frames`, from
what the build recorded, never compiling in studioz's process) in the editor
beside it (`static/editor.js`, CodeMirror), which saves through
`studioz.sources`: only content and deck files, and never over a version of
the file the editor didn't read.
`studioz.problems` fills the panel's Problèmes tab: the workspace's own
`deckz status --json --no-decks`, run again in the background whenever the
workspace's files changed (`git status`), plus the deck on screen's build
failure and the frames its build recorded as shrunk; each problem naming a
file links to the editor.
`studioz.changes` fills the Changes panel (`studioz.background` runs a
workspace's slow commands, `deckz status` and `deckz show affected`, again
when its files change), `studioz.baselines` keeps each deck's handout as of
the last commit (from the live build of a clean workspace, else built in a
scratch checkout next to it), and `studioz.comparison` matches frames by
title and compares their rendered pages for the "Avant/après" view.
`studioz.commits` backs the Commit dialog: the chosen files as they are on
disk (the index is reset, then exactly those are staged), git's hooks run
by the workspace's own deckz (its `.venv/bin` first on the `PATH`), and the
`Lang-sync` rule asked beforehand from deckz's `i18n_stale.one_sided` with
the pairs `changes.LangPairs` keeps per workspace (about a second to find). Its draft
(message, files chosen, `Lang-sync` answer) is kept in `.run/studioz/commit-draft.json`
as the person writes it, and an opening dialog starts from it.
`studioz.sync` backs the Synchronisation dialog: fetch and rebase onto the
main checkout's upstream branch (a conflict fixed in the editor, then
continued, or aborted), the commits checked as they'd be pushed (`deckz
check --staged` with a temporary `GIT_INDEX_FILE` holding the commit, and
`deckz hooks check-commits`), then a push of exactly the commit checked,
never forced. The dialogs open through `static/dialogs.js`, so that a panel
reloading under its button doesn't drop the answer.
`studioz.updates` keeps the workspaces current: the upstream branch fetched at
startup, every 15 minutes (`create_app(fetch_every=…)`) and when a page opens (at
most once a minute; the tests' conftest turns that off), with no `FETCH_HEAD`; a
workspace behind it with nothing of its own (no commit, nothing uncommitted, no
job nor agent turn running) fast-forwarded at once, any update (that one, or the
person's from the Sync dialog) followed by the workspace's `deckz setup`, and the
top bar's banner (`_currency.html`) saying what it brought and what the setup
reported, or offering the update; the build and upload dialogs warn when behind.
`studioz.jobs` runs the long commands a person starts (`studioz.actions`: a
deck's or every deck's full build, course notes included if asked, `deckz upload` after
showing `deckz upload --dry-run` and what deckz would refuse, each with its fix, `deckz
labs|videos publish`), each workspace's one after the other,
their logs in the panel's Tâches tab; deckz's own refusals still decide. Jobs are
kept in the workspace's `.run/studioz/jobs/`, so they outlive studioz (those it
stopped or a crash left running are "interrompues"); a build runs again as is, an
upload or a publication reopens its dialog. A build or a render waits while the
machine has less memory available than `studioz --min-free-memory` (3 GiB;
`studioz.memory`, `/proc/meminfo`, shown in the status bar), one held job started per
check, unless "Lancer quand même"; uploads, publications and GPU passes never wait (a
`down` held back would leave a machine billing). A click on the memory item lists what
studioz runs and what each takes (`memory.uses`: the watches, the baselines' builds, the
jobs, the agents, each with its children; `deckz.processes`). `static/notifications.js`
notifies each job's end as VS Code does (a toast beside the agent's panel, the status
bar's bell, a desktop notification when the page is hidden), from the status bar's jobs
item, and keeps a job's log at its end unless the person scrolled up in it.
`studioz.videos` backs the Vidéos view and a scene's page (`static/video.js`):
the workspace's `deckz videos list --json`, its render in a `<video>` beside its
module in the editor (`studioz.sources` edits `.py` under the scenes' directory
only), "Brouillon" and "Rendu final" as jobs, and the before/after: renders
aren't committed, so the last commit's are hard links studioz keeps under
`.run/studioz/videos/`, which survive the next render because deckz moves a
render into place rather than writing into it (keep it so). `deckz status`
runs again when a render's stamp or quality changes (`problems.renders`).
`studioz.labs` backs the TP view and a lab notebook's page (`static/lab.js`): the
workspace's `deckz labs list --json` (cached while the notebook files are the same,
since the pages poll: a notebook edited in the person's own editor fires no event),
the notebook rendered as Colab shows it, or its changes since the last commit cell by
cell, by `studioz.notebooks` (markdown-it, Pygments, MathJax in the browser; no
nbconvert nor nbdime). The page holding the notebook is served sandboxed, its scripts
studioz's own (`notebooks.frame_headers`): outputs carry the notebook's HTML, and
nothing in it may reach studioz's routes. A notebook isn't edited in studioz (it's
JSON): "Ouvrir dans mon éditeur" opens it with the system's application.
`studioz.gpu` runs GPU passes: "Exécuter sur GPU…" (a notebook's page, or the
notebooks ticked in the TP view) opens a modal from the workspace's `deckz labs gpu
pass --dry-run --json` (the GPU, its price, the estimate, the ceiling), its button
naming the cost and the focus on Annuler (Enter in a field only estimates again);
the pass is a job of its own lane (`Job.lane`: it doesn't hold the builds back),
every option spelled out, the price shown as its `--max-price` (a price risen since
fails the job: `gpu.refusal` reads both prices from deckz's message, and "Accepter le
nouveau prix…" reopens the modal with the pass's choices), given 300 s to destroy its
machine when stopped before
being killed. The status bar shows each machine billing from `deckz labs gpu status
--plain --offline` (run again only when a machine's `state.json` changes), so a
machine a crash left rented shows too; "Arrêter la machine" stops the pass running
it, asked first, else runs `deckz labs gpu down`. A pass that wrote outputs links
its notification to the notebook's before/after (`Job.link`).
`studioz.agent` backs the agent panel beside every workspace and deck page:
one Claude Code conversation per workspace through the Agent SDK, logged in as
the person (never an API key: studioz removes `ANTHROPIC_API_KEY`), on `studioz
--model` (`sonnet`) unless a workflow declares its own model for its turns
(`set_model` on the running process), in the
workspace with the repository's project settings (its skills only, none of Claude
Code's own, and without the tools of `agent.UNUSED_TOOLS`), `auto` permissions in the
sandbox, which no command may leave (`agent.SANDBOX`; until `agent.sandbox_problem`
finds bubblewrap working, `app.Sandbox` keeps the agent from taking a turn, the panel
naming the fix), and a `PreToolUse` hook refusing the `git` commands that commit, push
or move a branch (the person commits from studioz), and `deckz labs gpu up|run|pass`
but a dry run (a pass starts from its modal, which gives the cost). An API error
Claude Code answers with (`AssistantMessage.error`: not logged in, a wrong model) is
one entry naming its fix (`agent._API_ERRORS`), and Claude Code exiting shows its
stderr's last lines (`options(stderr=…)`); either makes `Login` check again at once
(`Agents.on_failure`). A tool's error result is an error for the person only when it's a
refusal (studioz's, a hook of the repository's, Claude Code's); any other is a muted
`failed` entry, which the agent goes on from (`agent._failed_tool`). A question it asks
(`AskUserQuestion`) is a form in the panel: a `PreToolUse` hook defers it, so
the turn ends on it and it waits in `.run/studioz/agent/question.json`, across
restarts, until the answers resume the session, where Claude Code runs the call
again through `can_use_tool` as it starts, unasked, and ends that turn: studioz
sends no message with answers, and a person's message instead of them goes once the
refusal ended that turn (`Conversation._replies`); the hook lets that call through,
since Claude Code 2.1.332 may run it again (a question alongside other tool calls
can't be deferred: the turn then waits in `can_use_tool`). `studioz.checkpoints` snapshots the workspace's files around
each turn (a private index, trees under `refs/studioz/`), so that "Annuler ce
tour" puts back what the last one changed. The panel shows the account's usage
windows and each turn's usage (its model, and its cost: Claude Code reports what
its session spent so far, `Conversation._turn_cost`); a turn stopped by a usage limit pauses the
conversation, which resumes by itself at the reset time. The pause is kept
(`pause.json`), and taken up at startup (`Agents.load_paused`); where the limit reset
while studioz was closed, the panel offers to resume instead (`Conversation.offered`).
The windows are kept too, in the main checkout's `.run/studioz/usage.json`, one renewed
since being dropped (`Account`): a workflow's dialog, and a report's follow-up, warn
when the five-hour one is nearly full (`agent.long_task_warning`). `studioz.asks` holds
what the dialogs ask it ("Traduire avec l'agent", "Demander à l'agent de
corriger", of resolving a conflict: prompts studioz writes from the dialog) and
the Commit dialog's proposed message (one exchange, no tool). Its session and transcript
are kept in `.run/studioz/agent/`, resumed after a restart; the page follows it
through server-sent events, which end when studioz stops (`Studio.closing`). Each
message reads the whole conversation again: the panel shows the context's size (the
last call's, kept in `context`) and suggests a new conversation past `agent.LONG`. A
conversation is about one file: the editor's "Demander à l'agent" names it (`about`),
and from `agent.ASIDE_FROM` a message about another file sets the conversation aside
(`precedente/`, one, which "Reprendre la précédente" exchanges back) for a new one;
a follow-up typed in the panel stays, and a workflow's conversation (`MANY`) is never
set aside. The person may keep a conversation for other files (`stays`): the panel says
before sending that a message would start a new one (`agent.js`'s `upcoming` follows
`Conversation.target` and `afresh_for`, from the state's `afresh`), and its "Rester dans
celle-ci" keeps it for that file (`Conversation.stay`); taking one back keeps it for the
file of the one set aside in its place. On a deck's page, `deck.js` puts the slide in view (its frame from
`/cadres`; none on a frameless page nor in the before/after view) in `body`'s
`data-slide`, the panel shows it above the message box and posts it, unless the person
drops it from their message ("Retirer"): the agent is
told it in a line before the message (`agent.Slide`), the transcript shows it under
the person's words, and its file is the message's `about` when the last message
written on a deck's page had another file's slide (`slide`, kept with the
conversation), so that "merci" stays a follow-up. A session's total so far, which
a turn's cost subtracts, is kept in `spent`, since a resumed session counts from it.
`studioz.maintenance` backs the Maintenance view and page: the workspace's own
`deckz dashboard --json` (no `--all`), run only from their button (never on a file
change nor a page opening: about 15 s on slides), its last result kept with its time
in `.run/studioz/maintenance.json`, shown until the next run. The page lays out what
deckz decides: the totals, the decks in its order, the sections whose `needs_care`,
and each row's `opens`, which a click opens in the editor beside the dashboard
(`static/maintenance.js`; the editor pane is `_editor_pane.html`, shared with the deck
and scene pages); a deck with nothing to open links to its page.
`studioz.workflows` reads the workflows a workspace's own `deckz.yml` declares
(`studioz.workflows`, its schema in studioz, refusing unknown keys; deckz declares
the section as opaque, `GlobalSettings.studioz`, and never reads it): each a form on the workspace page or a deck
page whose answers fill a prompt naming one of the repository's skills, sent to the
conversation like a message; a file given goes into `.run/studioz/fichiers/`. The
home page offers those of the main checkout's `HEAD` (read through git,
`declared_at`), each opening a new workspace from it where the agent starts. A
workflow with `report: true` has the agent write its findings as a Markdown task
list in `.run/studioz/rapports/`, which the sidebar's Rapports panel shows as a
checklist, `then` sending the ticked ones to a follow-up skill. `studioz.backlog`
runs the workspace's `deckz i18n stale --json` again when its HEAD moves, for the
sidebar's "À traduire" panel, each file with "Traduire avec l'agent" and "Rien à
porter…" (the workspace's `deckz i18n mark-synced`: an empty commit whose
`Lang-synced: <path>` trailer settles the pair, which the agent's hook refuses like a
commit); the Commit dialog presets the `Lang-sync` answer of a commit porting only
backlog files.

Its tests are in `studioz/tests/`, driving the app with FastAPI's test client
on a temporary repository, the watches with a fake `deckz` printing the
same log lines, and the agent with a fake Agent SDK client.

# studioz

A local web UI to work on a deckz repository: workspaces (`deckz worktree`), live
previews of the material, editing, committing and syncing, and a Claude agent in
each workspace. It runs on each person's machine, for that person,
and its pages are in French. `plans/archive/studioz.md`, in the deckz repository,
is the plan it was built from, `plans/studioz-reste.md` what is still open.

studioz is a member of the uv workspace rooted at the deckz repository, released with
deckz's version. A deckz-managed repository depends on it next to deckz; from that
repository:

```console
uv run studioz
```

starts it on `http://localhost:8421/` and opens the browser (`--port`, `--no-browser`).
It only answers requests naming a local host, and only accepts changes from its own
pages (`studioz.local_only`).

The agent is Claude Code (bundled with the Agent SDK), logged in with the person's own
Claude account: `uv run studioz login` logs it in, once per machine (a `claude`
already logged in counts); studioz never handles credentials, and ignores an
`ANTHROPIC_API_KEY` set in its environment. The
agent edits the workspace's files but never commits nor pushes: the person does, from
studioz.

The person works in workspaces only. The main checkout is their source: a new one
starts from its last commit, with its builds, and studioz writes in it only when the
person clicks "Actualiser" under "Source des espaces" on the home page (a fast-forward
to its upstream branch, refused while it holds uncommitted changes or commits of its
own, then its `deckz setup`), and when a workspace is closed (Fermer, as `deckz
worktree remove`), which copies there the figures and videos built in the workspace
that it lacks, and sets aside in the git directory those it holds built from other
sources, for it to take once Actualiser brings it the same sources (30 days at most);
the confirmation says how many of each before anything is done. studioz fetches the
upstream branch by itself (at startup, every 15 minutes, when a page opens),
fast-forwards the workspaces holding nothing of their own, and offers the others
their update.

## The agent's sandbox

The agent runs its commands in Claude Code's sandbox, with no way out of it: on
Linux, each command runs in bubblewrap, in a network namespace of its own. studioz
checks that bubblewrap starts so, and until it does, the agent panel says why and
the agent takes no message (`studioz.agent.sandbox_problem`).

It needs `bwrap` and `socat`:

```console
sudo apt install bubblewrap socat
```

On Ubuntu 23.10 and later, AppArmor keeps unprivileged programs from using user
namespaces, and bubblewrap fails with `bwrap: loopback: Failed RTM_NEWADDR:
Operation not permitted`. Let bubblewrap alone use them, with an AppArmor profile
of its own:

```console
sudo tee /etc/apparmor.d/bwrap <<'EOF'
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,

  include if exists <local/bwrap>
}
EOF
sudo apparmor_parser -r /etc/apparmor.d/bwrap
```

Run them in a terminal of your own: `sudo` needs one to ask for your password, which
Claude Code's `!` prefix doesn't give it. The profile is loaded again at every boot.
`bwrap --ro-bind / / --unshare-net true; echo $?` then prints 0, and the panel sees
the fix within a minute (this fixed it on Ubuntu 24.04). Turning the restriction off for every
program (`kernel.apparmor_restrict_unprivileged_userns=0`) works too, but weakens
the whole machine.

## Workflows

A repository offers its routine agent work as workflows, in its `deckz.yml`
(deckz declares the section but never reads it):

```yaml
studioz:
  workflows:
    - name: Nouvelle formation          # or { fr: ..., en: ... }
      description: Créer une formation à partir de son programme.
      skill: nouvelle-formation         # .claude/skills/<skill>/SKILL.md
      inputs:
        - { name: programme, kind: file, label: Programme, accept: ".pdf,.md" }
        - { name: precisions, kind: long-text, label: Précisions, required: false }
      prompt: "Crée la formation à partir du programme {programme}. {precisions}"
    - name: Relire la formation (QA)
      skill: qa-formation
      scope: deck                       # on a deck's page; `{deck}` is its path
      prompt: "Fais le QA de la formation {deck}."
      model: opus                       # its turns' model, if not `studioz --model`'s
      report: true                      # its findings as a checklist
      then:                             # what to do with the ones ticked
        name: Appliquer les corrections
        skill: qa-fix
        prompt: "Applique ces corrections du QA de {deck} ({report}) : {chosen}"
```

Each is a form, on the workspace page (and, for `scope: deck`, behind a deck page's
"Avec l'agent…"), whose answers fill `prompt`; the agent then receives it with the
instruction to follow `skill`. An input is `text` (one line, the default),
`long-text` or `file` (kept in the workspace's `.run/studioz/fichiers/`, the prompt
getting its path); each is required unless `required: false`. A workflow's turns
(its `then`'s too) run on its `model` when it declares one (as Claude Code names it:
`opus`, `haiku`, a model's id), else on studioz's (`studioz --model`, `sonnet` by
default); the person's next message goes back to studioz's. The prompt says what to
work on, never how: that belongs in the skill, which also asks its own questions. A
workspace reads its own `deckz.yml`, so a branch can add a workflow with its skill;
an invalid section, or a skill the workspace lacks, is shown on its page. The home
page offers the workflows of the main checkout's last commit, each opening a new
workspace from that commit (named as the person says, else after the deck or the
workflow) where the agent starts it.

With `report: true`, studioz also asks the agent to write its findings into the
workspace's `.run/studioz/rapports/` as a Markdown task list (`## ` per category,
`- [ ] ` per finding: the format is studioz's, the content the skill's). The
navigator's "Rapports" panel opens each report as a checklist, the ticks kept in the
file; `then` is the button under it, a workflow whose prompt gets `{chosen}` (the
findings ticked, as a list), `{report}` (the file) and, for a deck's workflow,
`{deck}`. A new run of the workflow on the same deck replaces its report.

The JavaScript it serves is pinned in `package.json` and copied into
`src/studioz/static/vendor/` (CodeMirror as one bundle of what `codemirror.mjs`
exports), which is committed, so that installing studioz needs no
npm: `uv run doit vendor` (at the deckz root) refreshes it after a version change.

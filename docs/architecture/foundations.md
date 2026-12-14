# Foundations

The bottom layers: settings, the deck model, errors and utilities. Every other layer
uses them, and they use nothing above them, except for the
[known exceptions](index.md#known-exceptions).

## `configuring`

| | |
|---|---|
| **Responsibility** | Load and validate `deckz.yml` into settings, and `variables.yml` into a deck's variables |
| **Owns** | `GlobalSettings`, `DeckSettings` and their paths (`GlobalPaths`, `DeckPaths`) |
| **Depends on** | `models`, `utils`, `exceptions` |
| **Never** | Is mutated after construction: a variant (a preview's scratch output) is a copy (`with_output_dirs`) |
| **Entry points** | `GlobalSettings.from_yaml`, `DeckSettings.from_yaml`, [`get_variables`][deckz.configuring.variables] |
| **Fails with** | [`InvalidConfigurationError`][deckz.exceptions.InvalidConfigurationError], `GitRepositoryNotFoundError` |

[`settings`][deckz.configuring.settings] defines Pydantic models. A path field declared
as a template string, such as `"{git_dir}/content"`, is resolved against the fields
computed before it (a `BeforeValidator`, `_convert`/`_Path`). `deckz.yml` is merged from three places, in order: the repository's
root, the user's config directory, then each directory from the root down to the
current one (`utils.dirs_hierarchy`). So a company or a deck can override a setting by
placing a `deckz.yml` deeper in the tree. The merge is shallow: a top-level key's whole
value comes from the deepest file setting it.

Every model derives from `_Settings`, frozen and refusing unknown keys (`extra="forbid"`),
at every level: a misspelled key is an error, not a setting left at its default without
a word. The files are merged before validation, so `from_yaml` reports each error under
the file its top-level key comes from, in `utils.invalid_lines`' form (the key, the
closest expected one, the keys expected there), and ends an unknown key's message with how
to update deckz: a repository may already use a key the contributor's deckz is too old to
know. A deck's paths (`DeckPaths`) are valid in any `deckz.yml`: `GlobalSettings` drops
them before validating. The `studioz` key is declared as opaque (`Any`): studioz reads and
checks its workflows itself.

| Settings | Scope | Used by |
|---|---|---|
| `GlobalSettings` | The repository | Repository-wide commands: `run decks`, assets, checks, labs, status |
| `DeckSettings` | One deck (the current directory is inside it) | `run [deck]`, `run file`, `show`, `upload` |

[`get_variables`][deckz.configuring.variables] merges the `variables.yml`
files from the repository's root down to the deck. The same variables apply to every
file of a deck, plus `lang`.

## `models`

| | |
|---|---|
| **Responsibility** | The deck domain model: definitions (as parsed from YAML) and the resolved tree |
| **Owns** | `DeckDefinition`, `SectionDefinition`…; `Deck` → `Part` → `Section` → `File`; `ResolvedPath`/`UnresolvedPath`; `Lang`; `CompileResult` |
| **Depends on** | Nothing of deckz |
| **Never** | Reads files or YAML: [`Parser`][deckz.components.parser.Parser] builds the model, and the rest of the code works on the model |

The `Deck` tree is frozen, with tuples of nodes. A transformation (`Deck.filter`, the
synthetic decks of `checking`, `course_notes.chapters_deck`) builds a new tree with
`dataclasses.replace`. A `NodeVisitor` walks a tree. A `ParsedDeck` (from
`utils.all_decks`) is a deck with the variables its files render with, for the analyses
that render content (assets usage).

## `exceptions`

[`DeckzError`][deckz.exceptions] is the base of every error a person can fix.
The CLI turns it into a message and exit code 1. A subclass exists when some code needs
to tell that error apart (to catch it, or to render it like `DeckParsingError`'s tree),
otherwise a plain `DeckzError` with a message naming the fix is enough. `exceptions`
imports `models` only, for the deck a `DeckParsingError` carries.

## `utils`

[`utils`][deckz.utils] holds helpers with no better home: atomic writes, copying a file
only when it changed, `file_lock`, `sync_tree`, YAML loading, finding the git root,
importing a module from a path, the content files of a repository. `load_user_file`
reads a file the user writes in their config directory into its model, which forbids
unknown keys: `invalid_file_message` names a misspelled key with the closest expected
one, rather than letting it be dropped without a word (its lines, `invalid_lines`, also
report `deckz.yml`'s errors, following models through tuples, mappings and `X | None`). Its deck parsing
helpers (`parse_deck`, `all_decks`, `all_deck_settings`) belong to a higher layer (see
[Known exceptions](index.md#known-exceptions)). A new helper about one domain goes in
that domain's module, not here.

[`processes`][deckz.processes], beside it, watches the memory of a child process and its
descendants (`labs.memory_max`, `course_notes.code.memory_max`): deckz stops a run of code
it didn't write itself, with a message, rather than leave the kernel's OOM killer to pick
a process. It also keeps a run's scratch directory off a `/tmp` in memory.

[`run_cache`][deckz.run_cache], below them, shares the work of one run of checks,
or of one `deckz status`, its checks included:
inside `shared_run()`, a function decorated with `shared` computes its result once per
arguments, for every check that asks (the repository's files, its decks, its
notebooks), and `run_resource` keeps a process pool open until the run ends. Outside a
run, a shared function computes on every call: a long process (`--watch`, studioz)
never gets a stale result. `load_yaml` keeps what it read, by path and stat, and hands
out copies.

## `render_inputs`

[`render_inputs`][deckz.render_inputs] tells a fragment's output from its source's: what
its rendering read besides that source, each file by the digest of its bytes, or of the
part it read: `depends_on_json` for a value of a JSON file, `depends_on_presence` for its
existence. Filters declare their reads with `depends_on`, and deckz's own code does too
(`AssetsMetadataRetriever` for a credit file, `videos.video_file` for a scene). The deck
builder writes what a render declared to `<fragment>.md.inputs`, next to the build copy,
and `inputs_changed` compares it on the next build. A fragment with no record counts as
changed, which covers a build killed midway and a build directory from before records.

deckz can't see a read without its declaration, so a choice had to be made between
declaring and observing. Auditing `open()` (`sys.addaudithook`) would need no declaration,
but misses a file that doesn't exist and anything a memoized function read for an earlier
fragment, which are the reads that go wrong silently.

The check is on `--watch`'s fast path: digests and records stay in memory while a file's
time and size don't change, so a rebuild costs one `stat` per fragment and per input.
Times only ever skip a read within a process, unlike a stored `(time, size)`, which a
checkout would invalidate.

## `stamps`

[`stamps`][deckz.stamps] decides whether a built file is up to date from a digest of its
inputs' bytes (`<output>.stamp`), never from modification times, which a checkout, a
`git stash` or a copy into a worktree changes. Assets builders and `videos` use it.
Committed outputs come with their stamps, so a fresh clone rebuilds nothing. An
output missing or stale in one checkout is copied from another checkout of the
repository where its stamp matches (`adopt`, which `is_fresh` calls), with the
`companions` a build writes next to it (a video's poster and quality): stamps
digest bytes, never paths, so the copy is what a build here would make. The
checkouts are read from git's own files (`.git`, `commondir`, `worktrees/*/gitdir`),
not by running git: about 0.7 ms per output not fresh here, on slides with five
checkouts. A worktree going away sets aside the outputs the main checkout holds
stamped otherwise (`set_aside`, from `worktrees.hand_over`) in a store in the
shared git directory (`<git common dir>/deckz/renders/<stamp>/`), which `adopt`
searches after the checkouts; `prune` (from `deckz setup`) drops an entry a
checkout holds again, or older than `STORE_DAYS` (30). Within `adoptions()` (each
assets build, each deckz command), the copies are logged at debug level and summed
up in one line at the end.

## `drive_links`

[`drive_links`][deckz.drive_links] reads and writes a deck's registry of Google Drive
links (`paths.drive_links`: `<user config dir>/drive-links/<deck path>.yml`, keyed by
`paths.deck_path`, the deck's directory relative to the repository, so every checkout
shares it): each PDF's path, mapped to the
Drive file `deckz upload --reserve` made for it. Builds read it, through the factory,
to give each PDF its link. Only `deckz upload` reaches Drive.

`Uploader.reserve` creates an empty Drive file for a PDF (or reuses the one already
online) and records it, before any build shows the link. `DeckBuilder._links` gives each
main template `links` (`self`, `handout`, `course_notes`: those the registry has) and
records them next to the build (`.links`). `plan()` reports `links_changed`, which
`pipelines.outdated_pdfs` counts, so a new link rebuilds the PDF. `Uploader.upload`
writes a PDF to its reserved file by ID, wherever it is, and never deletes a reserved
file.

`deckz upload --reserve --link <pdf>=<link>` reserves an existing Drive file instead,
to keep a link already handed out: `drive_links.adoptions` checks the requests against
the deck's PDFs and its registry (a PDF never changes link), `extras.uploading.adopt` reaches
the files. deckz's OAuth scope is `drive.file`, the files it created and those the
user picked for it, never the whole Drive: a file put on Drive by hand is out of its
reach until the user confirms it in Google's Picker (the installed-app flow, an
authorization URL with `trigger_onepick`, whose redirect gives `picked_file_ids`).
The grant is the OAuth client's, for good, so the usual token reaches the file
afterwards and the Picker's is thrown away. An adopted file stays where its owner put
it, with its name, and is shared read-only with anyone with its link, as the deck's
folder is. `--links <file>` does it for several decks (`drive_links.links_file`
groups the file's PDFs by deck): every deck's requests are checked before Drive is
reached, one `adopt` covers every file, then each deck's registry is saved as its
reservations are made, so a run stopped halfway resumes where it stopped.

A PDF can also have aliases, the registry's `aliases:` section: other Drive files, links
handed out before (an older name, a copy elsewhere), which `Uploader.upload` fills with
the PDF's content after the PDF itself, where they are and with their names, so that
every link handed out shows the current version. The PDF shows its own link only. An
alias gone from Drive is skipped with a warning, and an alias is never deleted.
`--reserve --alias <pdf>=<link>` (and the `aliases:` section of a `--links` file,
`drive_links.aliases_file`) records them: `drive_links.alias_requests` checks that a
file follows one PDF, never a PDF's own file, and `adopt` grants them in the same Picker
as the `--link` files. `drive_links.save` keeps the registry's aliases unless given
others.

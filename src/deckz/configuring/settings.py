import re
from collections.abc import Iterable
from datetime import date, datetime
from functools import reduce
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ByteSize,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from .. import app_name
from ..exceptions import InvalidConfigurationError
from ..models import SCHEMA_VERSION, Lang, SchemaVersion
from ..utils import dirs_hierarchy, get_git_dir, invalid_lines, load_yaml

if TYPE_CHECKING:
    from pydantic_core import ErrorDetails


def _convert(input_value: str | Path, info: ValidationInfo) -> Path:
    if isinstance(input_value, str):
        return Path(input_value.format(**info.data))
    return input_value


_Path = Annotated[Path, BeforeValidator(_convert), AfterValidator(Path.resolve)]


CONFIG_DIR_VARIABLE = "DECKZ_CONFIG_DIR"
"""Environment variable moving the user's config directory: deckz's own, \
where `XDG_CONFIG_HOME` would move every program's. Only from the \
environment: the user's `.env` is in that directory."""


def default_user_config_dir() -> Path:
    """The user's config directory for deckz, looked up on each call.

    `DECKZ_CONFIG_DIR` when it is set, else the XDG one (`~/.config/deckz` on \
    Linux).

    Returns:
        The directory. It may not exist.
    """
    from os import environ

    if configured := environ.get(CONFIG_DIR_VARIABLE):
        return Path(configured).expanduser().resolve()
    import platformdirs

    return Path(platformdirs.user_config_dir(app_name)).resolve()


class _Settings(BaseModel):
    """Base of every model of `deckz.yml`: frozen, refusing unknown keys.

    At every level, so that a misspelled key is reported \
    (`GlobalSettings.from_yaml` names its file) rather than leaving its \
    setting at its default without a word.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


# ruff: file-ignore[missing-f-string-syntax]
class GlobalPaths(_Settings):
    model_config = ConfigDict(validate_default=True)
    current_dir: _Path
    user_config_dir: _Path = Field(default_factory=default_user_config_dir)
    git_dir: _Path = Field(
        default_factory=lambda data: get_git_dir(data["current_dir"])
    )
    settings: _Path = cast("Path", "{git_dir}/settings.yml")
    assets_dir: _Path = cast("Path", "{git_dir}/assets")
    content_dir: _Path = cast("Path", "{git_dir}/content")
    labs_notebooks_dir: _Path = cast("Path", "{git_dir}/labs/notebooks")
    labs_published_dir: _Path = cast("Path", "{git_dir}/labs/published")
    labs_gpu_dir: _Path = cast("Path", "{git_dir}/.run/gpu")
    assets_lock: _Path = cast("Path", "{git_dir}/.run/assets.lock")
    scenes_dir: _Path = cast("Path", "{git_dir}/figures/scenes")
    videos_dir: _Path = cast("Path", "{assets_dir}/videos")
    templates_dir: _Path = cast("Path", "{git_dir}/templates")
    jinja2_dir: _Path = cast("Path", "{templates_dir}/jinja2")
    jinja2_main_template: _Path = cast("Path", "{jinja2_dir}/main.typ")
    jinja2_html_main_template: _Path = cast("Path", "{jinja2_dir}/main.html")
    jinja2_course_notes_main_template: _Path = cast(
        "Path", "{jinja2_dir}/course-notes.typ"
    )
    course_notes_dir: _Path = cast("Path", "{git_dir}/course-notes")
    jinja2_env_module: _Path = cast("Path", "{jinja2_dir}/env.py")
    assets_builders_module: _Path = cast("Path", "{templates_dir}/assets_builders.py")
    checks_module: _Path = cast("Path", "{templates_dir}/checks.py")
    hooks_module: _Path = cast("Path", "{templates_dir}/hooks.py")
    github_issues: _Path = cast("Path", "{user_config_dir}/github-issues.yml")
    mails: _Path = cast("Path", "{user_config_dir}/mails.yml")
    gdrive_secrets: _Path = cast("Path", "{user_config_dir}/gdrive-secrets.json")
    gdrive_credentials: _Path = cast(
        "Path", "{user_config_dir}/gdrive-credentials.pickle"
    )


class DeckPaths(GlobalPaths):
    build_dir: _Path = cast("Path", "{current_dir}/.build")
    pdf_dir: _Path = cast("Path", "{current_dir}/pdf")
    course_notes_pdf_dir: _Path = cast("Path", "{pdf_dir}/course-notes")
    html_dir: _Path = cast("Path", "{current_dir}/html")
    local_content_dir: _Path = cast("Path", "{current_dir}/content")
    deck_definition: _Path = cast("Path", "{current_dir}/deck.yml")
    deck_path: Path = Field(
        default_factory=lambda data: data["current_dir"].relative_to(data["git_dir"])
    )
    """The deck's directory relative to the repository, the same in every \
    checkout: the key of what deckz keeps for it outside the repository."""
    drive_links: _Path = cast("Path", "{user_config_dir}/drive-links/{deck_path}.yml")


class LabsGpuSettings(_Settings):
    image: str = "us-docker.pkg.dev/colab-images/public/runtime"
    """Docker image the rented machine boots: Colab's own runtime by default \
    (the one Colab's local runtimes use), so the packages are Colab's."""
    gpus: tuple[str, ...] = ("Tesla_T4", "RTX_A4000")
    """GPU names `deckz labs gpu up` rents, the first one on offer winning.

    A T4 is Colab's free GPU; any other runs faster than Colab does."""
    offer_filter: str = (
        "num_gpus=1 reliability>0.98 cpu_ram>=12 disk_space>=100 "
        "cuda_max_good>=12.4 rentable=true verified=true"
    )
    """Vast.ai offer query, on top of the GPU name (`vastai search offers`): \
    Colab's T4 runtime has 12.7 GB of RAM, and its image needs a recent CUDA \
    driver."""
    disk_gb: int = 100
    """Disk size of the rented machine, in GB."""
    boot_minutes: int = 30
    """How long a machine may take to pull the image and start before it is \
    destroyed and another one rented."""
    cpus: int = 2
    """CPUs each notebook runs on (Colab's T4 runtime has 2): hosts expose \
    dozens, which hides what Colab would hit (e.g. a deadlock with as many \
    worker processes as CPUs). The queue picks the least busy ones before \
    each notebook."""
    ssh_key: str = "~/.ssh/id_ed25519"
    """Private SSH key whose public key is registered with Vast.ai \
    (`vastai create ssh-key`)."""
    fresh_dirs: tuple[str, ...] = ("/usr/local",)
    """Directories `up` copies once the machine booted, before any notebook \
    runs, and the queue restores before each one, so every notebook starts \
    from the image's state, as on a fresh Colab VM, whatever the ones before \
    it installed or removed (pip installs into `/usr/local`)."""

    @model_validator(mode="before")
    @classmethod
    def _moved_to_run(cls, data: Any) -> Any:
        moved = (
            sorted({"metadata_key", "hooks"}.intersection(data))
            if isinstance(data, dict)
            else []
        )
        if moved:
            keys = ", ".join(f"labs.gpu.{key}" for key in moved)
            msg = (
                f"{keys} moved to labs.run (`deckz labs check --container` honors"
                " them too): rename the key in deckz.yml, and the notebooks'"
                " metadata from shuuchuu.gpu to shuuchuu.run (labs.run.metadata_key)"
            )
            raise ValueError(msg)
        return data


class LabsRunSettings(_Settings):
    metadata_key: str = "shuuchuu.run"
    """Dotted path, under a notebook's own `metadata`, of what its runs need \
    (`deckz.labs.needs`).

    `variables` and `secrets` each map a variable of the notebook, assigned \
    `""` on a line of its own, to the environment variable (or `.env` entry) \
    it is filled from in the copy `deckz labs gpu queue` sends, or `deckz \
    labs check --container` runs; a secret's value is also redacted from what \
    comes back, and `deckz labs outputs` stores no output that showed it. \
    `hook` names one of `hooks`. `labs gpu queue` refuses a notebook whose \
    variable isn't set; `labs check --container` runs it without, as a \
    trainee would, and says so."""
    hooks: dict[str, str] = Field(default_factory=dict)
    """Shell commands, by name, run from the repository's root before a \
    notebook naming one runs and once its run is done, e.g. to reset a server \
    the notebook writes to. On GPU machines, notebooks naming the same hook \
    run one at a time, across machines: the next one is held until then."""


class LabsOutputsHook(_Settings):
    run: tuple[str, ...]
    """Command to run from the git root (no shell), given the notebook's \
    path, relative to the git root, as its last argument. It edits the \
    notebook in place; deckz then writes it back in its canonical style."""
    notebooks: tuple[str, ...] = ()
    """Glob patterns (`**` for any directories), relative to \
    `paths.labs_notebooks_dir`, of the notebooks the hook runs on; unset, \
    every notebook."""


class LabsOutputsSettings(_Settings):
    hooks: dict[str, LabsOutputsHook] = Field(default_factory=dict)
    """Commands, by name, run in order on a notebook once `deckz labs \
    outputs` (or `deckz labs gpu pass --write-outputs`) wrote its outputs \
    back, e.g. to shrink what a library's outputs embed."""


class RepoCloneSettings(_Settings):
    """A GitHub repository next to this one, and its local clone."""

    repo: str
    """The repository on GitHub, as `owner/name`."""
    url: str | None = None
    """Where it's fetched from; unset, `https://github.com/<repo>.git`."""
    clone: str = "{git_dir}/../{name}"
    """Its local clone, which `deckz push` pushes the branches of: `{git_dir}` \
    stands for the repository's root, `{name}` for the repository's name (the \
    part of `repo` after the `/`)."""

    @property
    def fetch_url(self) -> str:
        return self.url or f"https://github.com/{self.repo}.git"

    def clone_path(self, git_dir: Path) -> Path:
        """Where its local clone is, `clone` filled in.

        Returns:
            Its path, whether or not it exists.
        """
        name = self.repo.rsplit("/", 1)[-1]
        return Path(self.clone.format(git_dir=git_dir, name=name)).resolve()


class LabRepoSettings(RepoCloneSettings):
    """A lab whose project lives in a repository of its own.

    The lab's hands-on notebooks are its Colab version; the repository's \
    README, on the branch a trainee opens in their language, gives the same \
    statement for a GitHub Codespace or a local clone. `deckz labs repos` \
    fetches it from `url` and reports where the branches and the READMEs \
    drift from the notebooks. A repository with several labs takes its first \
    entry's `clone`.
    """

    lab: str
    """The lab, as a path under `paths.labs_notebooks_dir`: its notebooks \
    are `<lab>/hands-on-<lang>.ipynb` (and `demo-<lang>`), the hands-on ones \
    the README's Colab version."""
    branches: dict[str, str | None] = Field(
        default_factory=lambda: {
            "main": None,
            "main-en": "main",
            "solution": "main",
            "solution-en": "solution",
        }
    )
    """Every branch, and the one it stacks on (none for the root): a branch \
    holds every commit of its base, so a change to the base is rebased into \
    it. The default is a starting point (`main`) and a solution, each with \
    its English translation. A repository with several labs (several \
    starting points) has an entry per lab, each with its own branches, whose \
    base may be another entry's branch."""
    start: dict[str, str] = Field(
        default_factory=lambda: {"fr": "main", "en": "main-en"}
    )
    """The branch a trainee opens, by language: its README is the lab's \
    statement in that language. Empty for a repository no trainee opens, \
    such as a lab's end state published as a package: `deckz push` pushes \
    its branches and `deckz labs repos` checks them, but nothing links it \
    (`statement` and `colab` don't apply, and `lab-urls` lets content link \
    it by hand)."""
    statement: bool = True
    """Whether those READMEs give the lab's statement yet. Until then, \
    `deckz labs repos` reports it, and a repository's templating can keep \
    the lab's links off the repository."""
    colab: bool = True
    """Whether the lab has a Colab version (its hands-on notebooks). False \
    for a lab Colab can't run, such as a desktop GUI: its README is then its \
    only statement, and `deckz labs repos` expects no notebook."""

    @model_validator(mode="after")
    def _known_start(self) -> Self:
        if unknown := sorted(set(self.start.values()).difference(self.branches)):
            msg = f"labs.repos {self.lab}: {', '.join(unknown)} not in its branches"
            raise ValueError(msg)
        return self

    @property
    def opened(self) -> bool:
        """Whether trainees open it (`start` names a branch).

        Only then do its READMEs give the lab's statement and content link it.
        """
        return bool(self.start)


class PushSettings(_Settings):
    """What `deckz push` pushes beyond deckz, the labs' repositories and this one."""

    repos: tuple[RepoCloneSettings, ...] = ()
    """Other repositories the content links to, which no lab holds (e.g. the \
    data sets labs download): `deckz push` pushes each branch of their clone \
    that tracks a remote branch and is ahead, with plain git (no Copier \
    answers needed, never forced), after the labs' repositories and before \
    this one."""


class LabsSettings(_Settings):
    id_metadata_key: str = "shuuchuu.id"
    """Dotted path, under a notebook's own `metadata`, of its published ID.

    `deckz labs ids`/`deckz labs publish` read and write it."""
    id_pattern: str = r"[a-z0-9]+(-[a-z0-9]+)*"
    """Regex a notebook's published ID must fully match."""
    publish_remote: str = "labs"
    """Git remote `deckz labs publish` force-pushes the published notebooks to."""
    publish_branch: str = "main"
    """Branch of `publish_remote` that `deckz labs publish` replaces."""
    published_files_remote: str | None = None
    """Git remote `deckz labs publish` force-pushes the files of \
    `paths.labs_published_dir` to, in a commit of their own (e.g. the \
    repository a Codespace opens, which holds no notebook); unset, they go \
    next to the notebooks, to `publish_remote`."""
    published_files_branch: str = "main"
    """Branch of `published_files_remote` that `deckz labs publish` replaces."""
    solution_heading: str = "Solution"
    """Markdown heading text (case-insensitive) marking a notebook's collapsed \
    answer cells, kept collapsed by `deckz labs normalize` and the \
    `deckz.labs.Notebook` library."""
    gpu: LabsGpuSettings = Field(default_factory=LabsGpuSettings)
    """Machines `deckz labs gpu` rents to run notebooks as Colab would."""
    run: LabsRunSettings = Field(default_factory=LabsRunSettings)
    """What a notebook's runs need, for `deckz labs gpu` and `deckz labs check \
    --container`."""
    outputs: LabsOutputsSettings = Field(default_factory=LabsOutputsSettings)
    """What `deckz labs outputs` does to a notebook after writing its outputs."""
    link_snippet: str | None = None
    """How a content file links a lab, printed by `deckz labs new` with \
    `{lab}` and `{kind}` filled in, e.g. \
    `{{ "{lab}" | lab("{kind}") }}` for a repository's own Jinja filter; \
    it may span several lines."""
    not_secrets: tuple[str, ...] = ()
    """Values the `lab-secrets` check (and `deckz labs publish`) would take \
    for a credential but aren't, e.g. a public dataset's read-only key."""
    repos: tuple[LabRepoSettings, ...] = ()
    """The labs with a repository of their own, which the `lab-urls` check \
    keeps content from linking by hand, and `deckz labs repos` reports on."""
    memory_max: ByteSize | None = None
    """Stop a notebook run on this machine (`deckz labs check` without \
    `--container`) whose processes use more memory than this, e.g. `6GiB`.

    The run then reports the cells it got through and the limit, instead of \
    the machine running out of memory (the kernel's OOM killer stopping any \
    process). Checked every half second, on Linux only. Unset: no limit."""
    repo_link_hint: str | None = None
    """What the `lab-urls` check says to write instead of a hand-written \
    link to a lab's repository, with `{lab}` filled in, e.g. the call of a \
    repository's own Jinja filter."""

    @model_validator(mode="after")
    def _one_repo_per_lab(self) -> Self:
        labs = [repo.lab for repo in self.repos]
        if duplicates := sorted({lab for lab in labs if labs.count(lab) > 1}):
            msg = f"labs.repos: several repositories for {', '.join(duplicates)}"
            raise ValueError(msg)
        for repo in {repo.repo for repo in self.repos}:
            branches: dict[str, str | None] = {}
            for entry in self.repos:
                if entry.repo != repo:
                    continue
                for branch, base in entry.branches.items():
                    if branches.get(branch, base) != base:
                        msg = f"labs.repos {repo}: {branch} stacks on two branches"
                        raise ValueError(msg)
                    branches[branch] = base
            bases = {base for base in branches.values() if base is not None}
            if unknown := sorted(bases.difference(branches)):
                msg = f"labs.repos {repo}: {', '.join(unknown)} not in its branches"
                raise ValueError(msg)
        return self

    def repo_branches(self, repo: str) -> dict[str, str | None]:
        """Every branch of a repository, over the entries of its labs.

        Returns:
            Each branch and the one it stacks on.
        """
        return {
            branch: base
            for entry in self.repos
            if entry.repo == repo
            for branch, base in entry.branches.items()
        }

    def repo_of(self, lab: str) -> LabRepoSettings | None:
        """The repository of `lab`, if it has one.

        Returns:
            Its settings, or None.
        """
        return next((repo for repo in self.repos if repo.lab == lab), None)


class I18nSettings(_Settings):
    synced_at: str | None = None
    """Commit (sha or any revision git resolves) up to which every fr/en \
    pair is known to be in sync, e.g. where a repository moved to \
    `Lang-sync` trailers from markers of its own.

    `deckz i18n stale` ignores that commit and its ancestors: they carry \
    no trailers, yet their one-sided changes were already settled."""


class FindingOutcomes(_Settings):
    """The words of a finding's outcome, each written emphasized (`*word*`)."""

    open: str
    """Still to do, e.g. `ouvert`."""
    done: str
    """Fixed, e.g. `fait`."""
    refused: str
    """Decided against, e.g. `refusé`: a later review doesn't propose it \
    again."""

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        words = (self.open, self.done, self.refused)
        if len(set(words)) < len(words) or not all(w.strip() for w in words):
            msg = "`review.findings.outcomes` needs three distinct, non-empty words"
            raise ValueError(msg)
        return self


def _rubric_letters(rubrics: dict[str, str]) -> dict[str, str]:
    if not rubrics:
        msg = "`review.findings.rubrics` needs at least one rubric"
        raise ValueError(msg)
    if bad := [key for key in rubrics if not re.fullmatch(r"[A-Z]+", key)]:
        msg = (
            "`review.findings.rubrics`' keys are a finding id's capital letters "
            f"(`E`, `CR`…): {', '.join(bad)}"
        )
        raise ValueError(msg)
    return rubrics


class FindingsSettings(_Settings):
    """The grammar of the review reports' findings (`deckz.analyzing.findings`).

    A finding is a top-level list item, under the findings heading, that \
    starts with its id in bold: a rubric's letters and a number \
    (`- **P3** — …`). Its outcome is the last outcome word of the item, \
    emphasized (`*ouvert*`).
    """

    heading: str
    """The text of the heading the findings are under, e.g. `Constats` \
    (any level: the findings run to the next heading of that level or \
    above)."""
    rubrics: Annotated[dict[str, str], AfterValidator(_rubric_letters)]
    """Each rubric's letters and heading, e.g. `{E: Erreurs}`: the \
    headings one level below the findings heading; a finding under one of \
    them has its letters."""
    outcomes: FindingOutcomes
    critical: tuple[str, ...] = ()
    """The rubrics whose open findings `deckz dashboard` counts apart, e.g. \
    `[E]` for errors: a deck with one isn't fit to teach as it is."""

    @model_validator(mode="after")
    def _known_critical(self) -> Self:
        if unknown := [key for key in self.critical if key not in self.rubrics]:
            msg = (
                "`review.findings.critical` names rubrics `review.findings.rubrics` "
                f"lacks: {', '.join(unknown)}"
            )
            raise ValueError(msg)
        return self


class ReviewRule(_Settings):
    """A rule added after files were reviewed: those reviewed before it are due.

    A file it covers whose review predates `since` is *due*: reviewed at \
    its version, but not against this rule (`deckz review status`).
    """

    paths: str
    """The files it covers: a glob relative to the git root, `**` for any \
    depth (`PurePosixPath.full_match`), e.g. `course-notes/**`."""
    since: datetime | date
    """When it took effect: a day (a mark from that day on read it), or a \
    time with its offset, e.g. the commit adding the rule's, \
    `2026-10-23T16:15:18+02:00` (a mark whose base commit is older didn't; \
    a base this clone lacks counts by its mark's day)."""
    why: str
    """What it asks, shown next to each file it makes due, e.g. `the \
    hierarchy rules (main thread first, details in an aside)`."""


class DatedFactsSettings(_Settings):
    """When the dated facts of a section's report are due for a check again.

    A shared section's report says when its dated facts (versions, prices, \
    the state of the art) were last checked, on a line starting with \
    `line` and followed by the date (`YYYY-MM-DD`); without one, the day \
    the report was added counts. Each report is due in a month of its own, \
    no later than that date plus its delay, the reports of one delay spread \
    over the months (`deckz.analyzing.dated_facts`). The \
    `review-dated-facts` check (opt-in) fails on the reports due, and \
    `deckz review dated-facts` prints their lists.
    """

    line: str
    """The start of the line giving the date, e.g. `State of the art \
    checked on` (the date follows it, after a space)."""
    months: int = Field(default=12, gt=0)
    """The delay, in months, of the sections `sections` doesn't name."""
    sections: dict[str, Annotated[int, Field(gt=0)]] = {}
    """A delay for some sections and their subsections, by section path \
    (relative to the shared content directory), e.g. `{genai: 6}` for the \
    fast-moving ones; the longest path matching a report's section wins."""
    heading: str | None = None
    """The heading of a section report's list of its dated facts, e.g. \
    `Dated facts`: after the findings, at their heading's level, a table \
    with a row per fact (file, frame, the fact, as of when, its source), \
    which a check of the facts reads instead of the content files. Unset, \
    no list is read, and the `review-facts-list` check passes."""


class ReviewSettings(_Settings):
    """The review registry of `deckz review` (`deckz.analyzing.review`)."""

    dir: str | None = None
    """Directory of the review reports, relative to the git root, e.g. \
    `docs/qa`: every Markdown file under it, at any depth, is a report, \
    whose front matter's `reviewed` key deckz writes (`deckz review mark`) \
    and nothing else. Its path gives its kind: under `sections/`, a shared \
    section's report; `<deck directory>.md` (e.g. `decks/orsys/pyt.md`), \
    that deck's report, its deck pass; under the course notes directory's \
    path (e.g. `course-notes/`), a report on course notes chapters; the \
    `review-headers` check fails on any other. Unset, `deckz review` \
    refuses, and the `review-headers` check and `deckz status` leave \
    reviews alone."""
    findings: FindingsSettings | None = None
    """The findings grammar of the reports (`deckz review findings`). \
    Unset, `deckz review findings` refuses and the `review-findings` check \
    passes."""
    rules: tuple[ReviewRule, ...] = ()
    """Rules added after files were reviewed, e.g. a course notes \
    convention: a file a rule covers, reviewed before it, is due."""
    dated_facts: DatedFactsSettings | None = None
    """When section reports' dated facts are due for a check again \
    (`review-dated-facts`). Unset, that check passes."""


def _casefold_unique[T](mapping: dict[str, T]) -> dict[str, T]:
    folded: dict[str, str] = {}
    for key in mapping:
        if (other := folded.setdefault(key.casefold(), key)) != key:
            msg = f"{other!r} and {key!r} are the same key, casing ignored"
            raise ValueError(msg)
    return mapping


class CatalogIntra(_Settings):
    """INTRA sessions taught with their catalog's deck, as it is.

    Named without their client: the company and training code of their \
    title, and the first day of one's root session, or no day for every \
    INTRA of that training (e.g. a client's recurring sessions).
    """

    company: str
    """The company of the session's title, casing ignored (a key of \
    `companies`)."""
    training: str
    """The training code of the session's title, casing ignored."""
    start: date | None = None
    """The first day of the engagement's root session; unset, every INTRA \
    of the training (a deck's own `calendar` claim still wins)."""


class SessionsSettings(_Settings):
    """Which deck each session of the user's calendar teaches (`deckz sessions`).

    A session's title names a company and a training code (the user's \
    `calendar.yml`, outside the repository, says how). `companies` gives the \
    company's catalog directory; the training code, casing ignored, names \
    the deck directory of that name in it, unless `trainings` says \
    otherwise. An INTRA session (its title's extra part matching the user's \
    `intra_pattern`) belongs to the deck whose `deck.yml` claims it \
    (`calendar: {training, start}`), or to its catalog deck when \
    `catalog_intras` says so; otherwise no deck matches it: its program may \
    differ from the catalog's. Nothing here names a client.
    """

    companies: Annotated[dict[str, str | None], AfterValidator(_casefold_unique)] = {}
    """Each calendar company key, casing ignored, and its catalog directory \
    relative to the git root (e.g. `{orsys: decks/orsys}`), or null for a \
    company whose sessions use no deck of this repository."""
    trainings: Annotated[dict[str, str | None], AfterValidator(_casefold_unique)] = {}
    """The training codes whose deck directory isn't the catalog's directory \
    of that name, keyed `<company>/<code>` (casing ignored): the deck \
    directory relative to the git root (e.g. `{orsys/dpl: \
    decks/orsys/dpl-2026}`), or null for a training taught without a deck of \
    this repository."""
    catalog_intras: tuple[CatalogIntra, ...] = ()
    """The INTRA sessions taught with their catalog's deck as it is: one \
    (with its `start`), or all of a training's (without)."""
    since: date | None = None
    """Ignore the sessions ending before this day, e.g. those from before \
    the repository's decks."""

    @model_validator(mode="after")
    def _check_companies(self) -> Self:
        known = {company.casefold() for company in self.companies}
        unknown = sorted(
            {
                key
                for key in self.trainings
                if "/" not in key or key.partition("/")[0].casefold() not in known
            }
            | {
                f"{intra.company}/{intra.training}"
                for intra in self.catalog_intras
                if intra.company.casefold() not in known
            }
        )
        if unknown:
            msg = (
                f"sessions: {', '.join(unknown)} must start with a company of "
                "sessions.companies, then a slash and the training code"
            )
            raise ValueError(msg)
        return self


class ChecksSettings(_Settings):
    opt_in: tuple[str, ...] = ()
    """Checks `deckz check` runs only when named, e.g. `deckz check lab-outputs`.

    Built-in or plugin checks too slow, networked or not yet passing to \
    run on every commit (the pre-commit hook runs `deckz check --staged`, \
    i.e. every other check). They add to deckz's own opt-in checks \
    (`content_checks.OPT_IN`: `course-notes-code`, which runs the course \
    notes' code), which stay opt-in. A name no check has is ignored."""
    deferred: tuple[str, ...] | None = None
    """Checks whose findings `deckz check` prints without failing, unless named.

    Unset, deckz's built-in deferred checks (`content_checks.DEFERRED`: \
    those whose harm comes after the commit); a list replaces them, `[]` \
    making every check block a commit. A plugin check blocks unless listed. \
    A name no check has is ignored."""
    not_after_edit: tuple[str, ...] = ()
    """Checks the agents' edit hook (`deckz hooks post-edit`) leaves to `deckz check`.

    Those whose verdict depends on files written later: the other \
    language's version of the file, a chapter it refers to. Reported after \
    each edit, they'd ask for that file at once. `deckz check --staged` \
    (the pre-commit hook) leaves them out too, its deferred checks reading \
    only the staged files. A name no check has is ignored."""
    in_thread: tuple[str, ...] = ()
    """Checks `deckz check` runs in threads, alongside the others.

    Those that wait on a subprocess, e.g. a type checker of the \
    repository's Python tooling taking most of a run's time: the other \
    checks run meanwhile. A check doing its work in Python gains nothing \
    there (the threads would contend for the GIL), and a check run in a \
    thread must leave the process's state alone (no `redirect_stdout`, no \
    `chdir`). A name no check has is ignored."""
    staged_triggers: dict[str, tuple[str, ...]] = {}
    """Checks `deckz check --staged` (the pre-commit hook) runs only for some changes.

    Each check named maps to patterns (`fnmatch`, on paths relative to the \
    repository, `*` crossing directories): unless named on the command line, \
    the check runs on a commit only when a staged change (an added, \
    modified or deleted file) matches one, e.g. a slow type check of the \
    repository's Python tooling: `["*.py", pyproject.toml, uv.lock]`. A \
    commit changing nothing it reads can't change its verdict; `deckz \
    check` without `--staged` (CI) still runs it. A name no check has is \
    ignored."""

    def runs_on_staged(self, name: str, changed: Iterable[str]) -> bool:
        """Whether `deckz check --staged`, run unnamed, runs check `name`.

        Args:
            name: The check.
            changed: The staged changes, relative to the repository (POSIX).

        Returns:
            True unless `staged_triggers` lists it and no change matches.
        """
        from fnmatch import fnmatchcase

        patterns = self.staged_triggers.get(name)
        return patterns is None or any(
            fnmatchcase(path, pattern) for path in changed for pattern in patterns
        )

    def runs_unnamed(self, name: str) -> bool:
        """Whether `deckz check`, run without naming checks, runs check `name`.

        Returns:
            True unless it's opt-in.
        """
        from ..analyzing.content_checks import OPT_IN

        return name not in OPT_IN and name not in self.opt_in

    def blocking(self, name: str) -> bool:
        """Whether a finding of check `name` fails `deckz check` run unnamed.

        Returns:
            True unless it's deferred.
        """
        from ..analyzing.content_checks import DEFERRED

        return name not in (DEFERRED if self.deferred is None else self.deferred)


class DatasetsSettings(_Settings):
    """The repository holding the data sets course notes chapters read.

    A chapter links each file or directory it reads to that repository \
    (`<url>/raw/refs/heads/main/<path>` for a file, `<url>/tree/main/<path>` \
    for a directory, or `bash /tmp/ghsparse.sh <directory>`, the sparse \
    clone script the repository serves): `deckz check course-notes-code` \
    puts each in the chapter's working directory under the name a download \
    gives it, from a local clone, and `deckz setup` reports that clone \
    missing or behind its upstream.
    """

    url: str
    """Its web address (`https://github.com/<owner>/<repository>`)."""
    path: str = "{git_dir}/../datasets"
    """Its local clone; `{git_dir}` stands for the repository's root."""


class CourseNotesCodeSettings(_Settings):
    """How `deckz check course-notes-code` runs the chapters' Python code.

    Each chapter runs in a process of its own, in a scratch working \
    directory, its `pycon` sessions, `python` blocks and `console` commands \
    compared with the outputs it shows (see `deckz.code_runner`).
    """

    python: tuple[str, ...] = ()
    """The command running Python with the libraries the chapters use, at \
    the versions their labs use; deckz adds the runner script and its \
    arguments. `{git_dir}` stands for the repository's root, and an element \
    `{with}` for `--with <package>` for each of the chapter's \
    `requirements` (or for nothing), e.g. `[uv, run, --no-project, \
    --with-requirements, "{git_dir}/requirements.txt", "{with}", python]`. \
    Unset, deckz's own interpreter."""
    timeout: int = 30
    """Seconds one example may run (a `pycon` prompt, a `python` block, a \
    console command)."""
    memory_max: ByteSize | None = None
    """Stop a chapter whose processes (its interpreter and what it starts, \
    Spark's JVM) use more memory than this, e.g. `3GiB`, and report it, \
    instead of the machine running out of memory. Checked every half \
    second, on Linux only. Unset: no limit."""
    env: dict[str, str] = Field(default_factory=dict)
    """Environment variables for the chapters' interpreter, `{scratch}` \
    standing for the chapter's scratch directory, deleted after its run \
    (e.g. `SPARK_LOCAL_DIRS: "{scratch}/spark"`: Spark's shuffle files \
    otherwise go to `/tmp`, which may be in memory)."""
    jobs: int = 4
    """Chapters run at the same time. Each loads its libraries and data: \
    lower it for chapters with big data sets."""
    setup: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    """What chapters need before their own code: `<pattern>: [<path>...]`. \
    The patterns match chapters' paths relative to the course notes \
    directory, without extension nor `en/`, as `PurePosixPath.full_match` \
    reads them (`python/pandas/**`). The paths, relative to the repository's \
    root, are chapters, whose code runs first, in the same namespace, its \
    outputs unchecked (an English chapter runs the setup chapter's English \
    version when there is one), or other files, linked into the working \
    directory (a data set the examples read)."""
    requirements: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    """The packages chapters need beyond `python`'s: `<pattern>: \
    [<requirement>...]`, the patterns as `setup`'s (`python/web/flask/**: \
    [flask >= 3, < 4]`), passed to `python` where its `{with}` stands."""
    commands: tuple[str, ...] = ()
    """The programs a ```` ```console ```` block may run (`python`, \
    `pytest`, `ruff`): its commands run, their outputs compared, only when \
    each program it runs is listed. Leave out those changing a project or \
    reaching outside the machine (`uv add`, `git push`)."""
    datasets: DatasetsSettings | None = None
    """The data sets repository chapters link to, if any."""


class CourseNotesSettings(_Settings):
    """A deck's course notes, built by `deckz run course-notes`.

    A deck's written-out reference, one chapter per content file: the chapter \
    of `<content_dir>/<path>.md` is `<course_notes_dir>/<path>.md`, its \
    English version `en/<same name>` next to it, like content's (see \
    `deckz.course_notes`).
    """

    skip: tuple[str, ...] = ()
    """Content files that have no chapter, on purpose (a deck's practical \
    information, lab frames, quizzes): patterns on their paths relative to \
    the content directory, without extension, as `PurePosixPath.full_match` \
    reads them (`about/**`, `**/quiz-*`). A chapter written for one is used \
    all the same: these only keep it from being reported missing."""
    same_as: dict[str, str] = Field(default_factory=dict)
    """Content files another one's chapter covers (a short variant of a \
    file): `<path>: <path of the file whose chapter covers it>`, both \
    relative to the content directory, without extension."""
    suffix: str = "course-notes"
    """What a deck's course notes PDF is named after: `<deck>-<suffix>.pdf`, \
    in `paths.course_notes_pdf_dir`."""
    code: CourseNotesCodeSettings = Field(default_factory=CourseNotesCodeSettings)
    """How `deckz check course-notes-code` runs the chapters' code."""


class VideosSettings(_Settings):
    publish_remote: str = "videos"
    """Git remote `deckz videos publish` force-pushes the published renders to."""
    publish_branch: str = "main"
    """Branch of `publish_remote` that `deckz videos publish` replaces."""
    published_quality: str = "h"
    """Manim quality flag (`l`, `m`, `h`, `p` or `k`) a render must be at to publish.

    Also `deckz videos render`'s default `--quality`."""
    max_publish_size_mb: int = 100
    """Refuse to publish a render over this size, in MB (GitHub's own limit)."""
    warn_publish_size_mb: int = 50
    """Warn, but still publish, a render over this size, in MB."""


class SetupRequirement(_Settings):
    command: str
    """Executable that must be on the `PATH`."""
    why: str
    """What needs it, shown when it's missing."""
    install: str | None = None
    """How to install it, e.g. `apt install poppler-utils`."""


class SetupStep(_Settings):
    name: str
    """What the step does, shown in `deckz setup`'s report."""
    run: tuple[str, ...]
    """Command to run, from the git root (no shell)."""
    creates: str | None = None
    """Path, relative to the git root, the step creates: when it exists, \
    the step is done and skipped (`deckz setup --force` runs it anyway)."""
    check: tuple[str, ...] | None = None
    """Command, from the git root (no shell), that exits 0 when the step is \
    done, e.g. `[uv, sync, --check]`: then the step is skipped, as with \
    `creates` (both must hold when both are given). What `deckz setup \
    --check` runs to tell. Without `creates` nor `check`, the step runs \
    every time, and `--check` can only report it as to run."""


class SetupSettings(_Settings):
    requires: tuple[SetupRequirement, ...] = ()
    """Executables the repository needs besides deckz's own (pandoc, git)."""
    steps: tuple[SetupStep, ...] = ()
    """Commands that set up a clone or a worktree, e.g. `uv sync` (its \
    `check`: `uv sync --check`) or vendoring JavaScript (its `creates`: the \
    vendor directory)."""
    remotes: dict[str, str] = Field(default_factory=dict)
    """Git remotes a clone needs besides `origin`, by name: their URLs, e.g. \
    `labs: git@github.com:owner/labs.git` for the remotes `deckz labs \
    publish` and `deckz videos publish` push to. `deckz setup` adds the \
    missing ones, and leaves one already there alone, whatever its URL."""


class WorktreeSettings(_Settings):
    seed: tuple[str, ...] = ()
    """Paths, relative to the git root, whose ignored files (the builds a \
    fresh checkout lacks, e.g. rendered figures and videos) `deckz worktree \
    add` copies from the main checkout into a new worktree."""
    required_for_agents: bool = False
    """Whether a Claude Code session changes the repository only from a \
    worktree: deckz's hooks then deny it any change in the main checkout, \
    which every session shares (see `deckz.agent_checkouts`)."""


class CiLabsSettings(_Settings):
    """The labs the scheduled CI job runs every Sunday (`deckz labs check`).

    In an environment of their own, apart from the repository's (which \
    lacks the labs' libraries): a virtual environment the job creates with \
    `python` and fills with `requirements` and `packages`, every week \
    anew, so that a library's new release shows what it breaks or \
    deprecates in a lab (an error, or a deprecation a cell's own code \
    meets) before a session does, without an agent. A failure goes to the \
    `ci.report_to` issue. The runner is `deckz labs check`'s own, without \
    `--container`: on a CPU, without the run needs' variables and secrets, \
    running no shell command but the data fetches; so only the labs that \
    run that way belong here (no GPU-only lab, none that installs its own \
    libraries with `!pip install` unless `packages` has them).
    """

    notebooks: tuple[str, ...] = Field(min_length=1)
    """Notebooks to run, or directories searched recursively for them, \
    relative to the repository's root (a lab's directory runs both of its \
    languages)."""
    requirements: str | None = None
    """A requirements file installed in the labs' environment, relative to \
    the repository's root, e.g. the one a Codespace installs."""
    packages: tuple[str, ...] = ()
    """More requirements, as `pip install` takes them, e.g. `torch`."""
    index_urls: tuple[str, ...] = ()
    """Extra package indexes, e.g. `https://download.pytorch.org/whl/cpu` \
    for PyTorch without CUDA (gigabytes fewer to install)."""
    python: str = "3.12"
    """The labs' Python version (`uv venv --python`)."""
    timeout: int = Field(default=600, gt=0)
    """Seconds each notebook may run (`deckz labs check --timeout`)."""
    smoke: bool = True
    """Cap every Lightning Trainer (`deckz labs check --smoke`), so that a \
    training finishes on the runner's CPU."""

    @model_validator(mode="after")
    def _something_to_install(self) -> Self:
        if self.requirements is None and not self.packages:
            msg = (
                "`ci.labs` installs nothing: name the labs' libraries, a "
                "`requirements` file or `packages`"
            )
            raise ValueError(msg)
        return self


class CiSettings(_Settings):
    deckz_repository: str | None = None
    """GitHub repository (`owner/name`) of the deckz the repository installs \
    from a sibling checkout (a uv path dependency on `../deckz`): the workflow \
    checks it out next to the repository. Unset: deckz comes from the index."""
    deckz_ref: str = "main"
    """Branch, tag or commit of `deckz_repository` to check out."""
    apt_packages: tuple[str, ...] = ()
    """Debian packages the repository's dependencies need to install, e.g. \
    `libcairo2-dev` and `pkg-config` to build pycairo."""
    nightly_checks: tuple[str, ...] = ()
    """Checks too slow for every push (usually some of `checks.opt_in`), run \
    every night, e.g. `missing-en`. A night fails on the problems the last \
    one didn't find only (`deckz check --baseline`, its list kept with \
    `actions/cache`): a backlog is reported once, and `deckz check` lists it \
    all."""
    weekly_checks: tuple[str, ...] = ()
    """Checks run every Sunday instead, e.g. a dead links check: those too \
    slow, or too costly in runner minutes, for every night, or whose \
    problem would come back in the issue every night until it's fixed."""
    builds: tuple[Lang, ...] = ()
    """Languages a scheduled job builds the handouts of the decks the \
    period's commits reach in (`deckz run decks --since`), so a deck broken \
    by a change to shared content shows before it's taught; none, no build. \
    A deck whose translation is incomplete isn't built in that language \
    (`--skip-untranslated`): the `missing-en` check reports what it lacks. \
    The image has the toolchain deckz needs (pandoc, poppler); \
    `apt_packages` adds the repository's assets builders'."""
    builds_schedule: Literal["weekly", "nightly"] = "weekly"
    """When `builds` run: `weekly` (Sundays at 04:00 UTC, the decks the last \
    7 days' commits reach) or `nightly` (every night, the last day's). A \
    build reaching every deck takes about 45 runner minutes on a large \
    repository, which a private one pays for."""
    videos_repository: str | None = None
    """GitHub repository (`owner/name`) the videos are published to, which \
    the scheduled builds fetch the renders from first (`deckz videos fetch`): \
    a deck showing a video needs its render."""
    user_variables: dict[str, Any] = Field(default_factory=dict)
    """Written as the CI machine's own `variables.yml` (deckz's user config \
    directory) before the scheduled builds: what each person's own file sets \
    (a trainer's name, an email), which a template may need to render, \
    with stand-in values."""
    report_to: tuple[str, ...] = ()
    """GitHub logins a scheduled run's problems are reported to: an issue \
    labeled `deckz-ci` mentioning and assigning them, which GitHub emails \
    them, written to be pasted to an agent (`deckz hooks ci-report`); a \
    comment on it while it's open. None: the run only fails."""
    cache_paths: tuple[str, ...] = ()
    """Directories, relative to the repository's root, of what the scheduled \
    builds generate and keep from one build to the next (`actions/cache`), \
    e.g. the assets builders' outputs, which are only rebuilt when stale: \
    built from nothing, they can take longer than the decks. Never a \
    directory holding committed files, which a restore would overwrite."""
    labs: CiLabsSettings | None = None
    """The labs a scheduled job runs every Sunday, with their libraries at \
    their latest versions the requirements allow, to catch what a release \
    breaks or deprecates in them. Unset, no lab runs in CI."""


class GlobalSettings(_Settings):
    schema_version: SchemaVersion = SCHEMA_VERSION
    """Version of the `deckz.yml` format."""
    typst_parallel_compilations: int = Field(default=1, ge=1)
    """How many Typst compilations (one per PDF) may run at once.

    Each one can take a few GB on a large deck, and Typst already uses every \
    core within a single compilation, so more than 1 mostly trades memory for \
    a small speedup.
    """
    typst_machine_compilations: int | None = Field(default=None, ge=1)
    """How many Typst compilations may run at once on this machine, across \
    every deckz process of the user: builds in other checkouts and \
    worktrees, a `--watch` next to an agent's build.

    `typst_parallel_compilations` only bounds one process. A compilation \
    waits for a slot (saying so once) while they're all taken. Machine-wide \
    by nature, so the user's own `deckz.yml` is the place to set it, or a \
    repository's as a default. Unset: no machine-wide limit.
    """
    typst_memory_max: ByteSize | None = None
    """Stop a Typst compilation whose process uses more memory than this.

    E.g. `5GiB`. The PDF then fails to build, with a message naming the \
    limit, instead of the machine running out of memory on a large deck. \
    Checked every half second, on Linux only. Unset: no limit.
    """
    typst_font_paths: tuple[str, ...] = ()
    """Directories Typst searches for fonts, on top of its embedded ones.

    Relative to the git root; `{git_dir}`, `{assets_dir}` and \
    `{templates_dir}` are substituted.
    """
    typst_ignore_system_fonts: bool = False
    """Don't let Typst use the system's fonts.

    Builds then only depend on `typst_font_paths` and Typst's embedded \
    fonts, identical on every machine, and each PDF skips a system font scan.
    """
    overflow_marker_label: str = "formation-overflow"
    """Typst label `deckz check overflow` queries for shrunk-to-fit frames.

    The target repo's Typst theme emits one `<label>` metadata value per \
    frame it had to shrink to fit the page, with `ratio` and `page` keys; \
    this setting is only the label's name, not the shrinking mechanism \
    itself, which stays entirely the theme's business.
    """
    table_marker_label: str = "formation-table"
    """Typst label `deckz check overflow --tables` queries for tables.

    The target repo's Typst theme emits one `<label>` metadata value per \
    table, with `page`, `wrap` (the table's height over its height with no \
    cell wrapped, as a percentage) and `overflow` (whether its longest words \
    alone are wider than the frame) keys; the table layout itself stays \
    the theme's.
    """
    line_marker_label: str = "formation-line"
    """Typst label `deckz check overflow` queries for lines that wrap.

    The target repo's Typst theme emits one `<label>` metadata value per \
    page whose header or footer line, meant to fit on one line, wraps: \
    `page`, `line` (which one, e.g. `footer`), `text` (its plain text), \
    `ratio` (its width over its room, as a percentage), `fix` (what to \
    shorten, in the repo's terms) and, optionally, `frame` (true when \
    that's in the page's frame, whose `# Title` line is then reported); \
    the check itself stays the theme's.
    """
    pandoc_command: tuple[str, ...] = ()
    """Command converting a rendered Markdown fragment to Typst.

    deckz appends the fragment's name and `-o <output>`, and runs it from \
    the fragment's directory. `{git_dir}` and `{templates_dir}` are \
    substituted.
    """
    html_pandoc_command: tuple[str, ...] = ()
    """Same as `pandoc_command`, converting to HTML for `--html` builds, \
    whose main template is `paths.jinja2_html_main_template`."""
    html_static_dirs: tuple[str, ...] = ()
    """Directories of the build directory (i.e. of `assets/`) copied whole \
    into every HTML output, on top of the files its page references.

    For files only scripts load, which packaging can't find by itself, e.g. \
    a math renderer's fonts and extensions.
    """
    file_extensions: tuple[str, ...] = (".md",)
    labs: LabsSettings = Field(default_factory=LabsSettings)
    push: PushSettings = Field(default_factory=PushSettings)
    checks: ChecksSettings = Field(default_factory=ChecksSettings)
    i18n: I18nSettings = Field(default_factory=I18nSettings)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    """Where `deckz review`'s reports are."""
    sessions: SessionsSettings = Field(default_factory=SessionsSettings)
    """Which deck each session of the user's calendar teaches."""
    videos: VideosSettings = Field(default_factory=VideosSettings)
    course_notes: CourseNotesSettings = Field(default_factory=CourseNotesSettings)
    setup: SetupSettings = Field(default_factory=SetupSettings)
    """What `deckz setup` checks and runs on top of deckz's own needs."""
    worktree: WorktreeSettings = Field(default_factory=WorktreeSettings)
    """What `deckz worktree add` brings into a new worktree."""
    ci: CiSettings = Field(default_factory=CiSettings)
    """What `deckz hooks install --ci`'s workflow runs and needs."""
    studioz: Any = None
    """The repository's workflows for studioz, which reads and checks them \
    itself (studioz's README, "Workflows"). deckz doesn't read them: it \
    declares the key only so as not to refuse it."""
    paths: GlobalPaths

    @classmethod
    def from_yaml(cls, path: Path, *, git_dir: Path | None = None) -> Self:
        """Load the settings in effect at `path`, merging every `deckz.yml` above.

        Args:
            path: Directory to load the settings for, e.g. a deck's.
            git_dir: Root of the repository containing `path`, when the \
                caller already knows it (e.g. while walking every deck), to \
                skip discovering it again.

        Returns:
            The settings.

        Raises:
            InvalidConfigurationError: If a `deckz.yml` is invalid.
        """
        resolved_path = path.resolve()
        git_dir = (get_git_dir(resolved_path) if git_dir is None else git_dir).resolve()
        user_config_dir = default_user_config_dir()
        files = [
            d
            for p in dirs_hierarchy(git_dir, user_config_dir, resolved_path)
            if (d := p / "deckz.yml").is_file()
        ]
        loaded = [(file, load_yaml(file) or {}) for file in files]
        content: dict[str, Any] = reduce(
            lambda a, b: {**a, **b}, (data for _, data in loaded), {}
        )
        paths = content.get("paths") or {}
        if isinstance(paths, dict):
            if cls.model_fields["paths"].annotation is not DeckPaths:
                # A deck's paths (`pdf_dir`…) are valid in any deckz.yml:
                # only the settings of a deck use them.
                deck_only = DeckPaths.model_fields.keys() - GlobalPaths.model_fields
                paths = {k: v for k, v in paths.items() if k not in deck_only}
            # Pass what was just discovered rather than letting validation
            # look it up again.
            content["paths"] = {
                "current_dir": path,
                "git_dir": git_dir,
                "user_config_dir": user_config_dir,
                **paths,
            }
        try:
            return cls.model_validate(content)
        except ValidationError as e:
            raise InvalidConfigurationError(_invalid_message(cls, loaded, e)) from e


_NEWER_DECKZ_HINT = (
    "A key deckz doesn't know may also come from a newer deckz than yours: "
    "update it (`git pull` in deckz's checkout, then `uv sync` in the "
    "repository; or `uv sync --upgrade-package deckz` if it comes from a "
    "package index)."
)


def _invalid_message(
    model: type[GlobalSettings],
    loaded: list[tuple[Path, Any]],
    error: ValidationError,
) -> str:
    """Say what is wrong in the merged `deckz.yml` files, file by file.

    The merge being shallow, a top-level key's whole value comes from the \
    last file holding it: an error is reported under that file, or under \
    every file merged when none holds its key (a required one missing).

    Returns:
        The message, ending on how to update deckz when a key is unknown: \
        a repository may use a key its contributor's deckz is too old for.
    """
    files = [file for file, _ in loaded]
    by_file: dict[Path | None, list[ErrorDetails]] = {}
    for item in error.errors(include_url=False):
        key = item["loc"][0] if item["loc"] else None
        holders = [
            file for file, data in loaded if isinstance(data, dict) and key in data
        ]
        by_file.setdefault(holders[-1] if holders else None, []).append(item)
    parts = ["invalid deckz.yml settings:"]
    for file in [*files, None]:
        if items := by_file.get(file):
            merged = ", ".join(map(str, files)) or "no deckz.yml"
            title = (
                f"{file} is invalid:"
                if file
                else f"the settings merged from {merged} are invalid:"
            )
            parts.extend([title, *invalid_lines(model, items)])
    if any(i["type"] == "extra_forbidden" for items in by_file.values() for i in items):
        parts.append(_NEWER_DECKZ_HINT)
    return "\n".join(parts)


class DeckSettings(GlobalSettings):
    paths: DeckPaths

    def with_output_dirs(self, build_dir: Path, pdf_dir: Path, html_dir: Path) -> Self:
        """Copy of these settings writing to other build and output directories.

        Args:
            build_dir: Absolute path of the new build directory.
            pdf_dir: Absolute path of the new PDF directory.
            html_dir: Absolute path of the new HTML directory.

        Returns:
            The copy. These settings are left untouched. The course notes' \
            PDF directory moves with the PDF one when it's under it (by \
            default), else to its `course-notes/`.
        """
        old_pdf_dir, notes_dir = self.paths.pdf_dir, self.paths.course_notes_pdf_dir
        notes_dir = pdf_dir / (
            notes_dir.relative_to(old_pdf_dir)
            if notes_dir.is_relative_to(old_pdf_dir)
            else "course-notes"
        )
        paths = self.paths.model_copy(
            update={
                "build_dir": build_dir,
                "pdf_dir": pdf_dir,
                "course_notes_pdf_dir": notes_dir,
                "html_dir": html_dir,
            }
        )
        return self.model_copy(update={"paths": paths})

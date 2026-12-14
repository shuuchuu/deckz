"""Set up a clone of a deckz-managed repository: what `deckz setup` does.

Every step is idempotent and reports what it found or did as a
[`SetupItem`][deckz.setting_up.SetupItem]: whether deckz itself, when it runs
from a git checkout, is behind its upstream branch; whether the clone of the
data sets the course notes link to (`course_notes.code.datasets`) is there and
up to date; deckz's own executables (git,
pandoc), those the repository declares (`deckz.yml`'s `setup.requires`), the
git hooks, the git remotes it declares (`setup.remotes`, e.g. those the labs
and videos are published to), the repository's own steps (`setup.steps`), the
videos a deck build needs rendered, the builds a removed worktree set
aside that no checkout needs anymore, and the user's own variables the
repository's decks render with (`ci.user_variables`). With `check`, nothing
is changed: each item only says what's missing, and how to fix it.

Most items are `shared`: about the machine, or about what every checkout of the
repository shares. A new worktree can't fix those, and works without them, so
only the others stop one being made (`incomplete(items, shared=False)`).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from os import environ
from os.path import relpath
from pathlib import Path
from shutil import which
from subprocess import TimeoutExpired, run
from typing import TYPE_CHECKING

from .hooks_install import HOOKS, hooks_dir, install_claude_hooks, install_hooks

if TYPE_CHECKING:
    from .components.protocols import ProgressReporterProtocol
    from .configuring.settings import GlobalSettings, SetupRequirement, SetupStep


class Status(Enum):
    OK = "ok"
    """Already in place."""
    DONE = "done"
    """Done by this run."""
    MISSING = "missing"
    """Not in place, and not done (`check`, or something a person must do)."""
    FAILED = "failed"
    """Tried, and failed."""


@dataclass(frozen=True)
class SetupItem:
    name: str
    status: Status
    detail: str = ""
    """What's missing or failed and how to fix it, or what was done."""
    shared: bool = False
    """About the machine or what every checkout shares, rather than this checkout.

    The same in a new worktree as in the main checkout: missing there, it \
    doesn't stop the worktree being made (`incomplete`).
    """


def setup(
    settings: "GlobalSettings",
    *,
    check: bool = False,
    force: bool = False,
    videos: bool = False,
    claude: bool = False,
    progress: "ProgressReporterProtocol | None" = None,
) -> list[SetupItem]:
    """Check, and unless `check`, set up everything a clone needs.

    Args:
        settings: The repository's settings.
        check: Only report, change nothing.
        force: Run the steps already done (their `creates`, `check`) too.
        videos: Render the videos never rendered (otherwise only reported).
        claude: Also add deckz's Claude Code hooks to `.claude/settings.json`.
        progress: Advanced while rendering videos.

    Returns:
        One item for deckz, then one per requirement, hook set, remote, step,
        the videos and the builds set aside, then the user's variables when \
        the repository declares them.
    """
    items = [deckz_checkout(settings)]
    if (datasets := datasets_checkout(settings)) is not None:
        items.append(datasets)
    items.extend(requirements(settings))
    items.append(git_hooks(settings, check=check))
    items.extend(remotes(settings, check=check))
    if claude:
        items.append(claude_hooks(settings, check=check))
    items.extend(steps(settings, check=check, force=force))
    items.append(
        rendered_videos(settings, render=videos and not check, progress=progress)
    )
    items.append(set_aside_builds(settings, check=check))
    if (variables := user_variables(settings, check=check)) is not None:
        items.append(variables)
    return items


def _git(checkout: Path, *args: str) -> str | None:
    result = run(
        ["git", "-C", str(checkout), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return None if result.returncode else result.stdout.strip()


def own_checkout() -> Path | None:
    """The git checkout deckz runs from, if it runs from one (an editable install).

    Returns:
        Its root, or None.
    """
    package = Path(__file__).resolve().parent
    top = _git(package, "rev-parse", "--show-toplevel")
    # From a wheel inside a repository's `.venv`, git finds that repository instead.
    if top is None or Path(top).resolve() / "src" / "deckz" != package:
        return None
    return Path(top)


def deckz_checkout(
    settings: "GlobalSettings", checkout: Path | None = None
) -> SetupItem:
    """Whether the deckz checkout this deckz runs from is behind its upstream branch.

    A repository installing deckz from a sibling checkout relies on fixes that \
    may be newer than any release: an old checkout fails in ways that don't \
    point to it. Fetches the upstream branch first (fetching only moves its \
    remote-tracking branch, so `check` does it too); offline, compares with \
    the last fetch. Pulling is left to the person: the checkout may hold their \
    own work.

    Args:
        settings: The repository's settings, to name the checkout relative to it.
        checkout: The checkout to look at; the one deckz runs from by default.

    Returns:
        Its item: ok when deckz isn't a git checkout or its branch has no upstream.
    """
    checkout = checkout or own_checkout()
    if checkout is None:
        return SetupItem("deckz", Status.OK, "not run from a git checkout", shared=True)
    return _up_to_date(
        "deckz", checkout, settings, "may lack fixes this repository needs"
    )


def datasets_checkout(settings: "GlobalSettings") -> SetupItem | None:
    """Whether the clone of the data sets the course notes link to is there and current.

    `deckz check course-notes-code` places in each chapter's working \
    directory the data sets it links to (`course_notes.code.datasets`) from \
    that clone: without it, or behind, the chapters reading them fail. \
    Fetches like `deckz_checkout`; cloning and pulling are left to the \
    person (the repository may be big, the clone may hold their own work).

    Args:
        settings: The repository's settings.

    Returns:
        Its item, or None when the repository names no data sets.
    """
    datasets = settings.course_notes.code.datasets
    if datasets is None:
        return None
    clone = Path(datasets.path.replace("{git_dir}", str(settings.paths.git_dir)))
    if not clone.is_dir():
        path = _shown(clone, settings)
        return SetupItem(
            "datasets",
            Status.MISSING,
            f"{path} doesn't exist, and `deckz check course-notes-code` reads the "
            f"data sets the course notes link to from it: `git clone {datasets.url} "
            f"{path}`",
            shared=True,
        )
    return _up_to_date(
        "datasets", clone, settings, "may lack data sets the course notes link to"
    )


def _shown(checkout: Path, settings: "GlobalSettings") -> str:
    # `../deckz` for the usual sibling checkout, the full path for any other.
    path = relpath(checkout, settings.paths.git_dir)
    return str(checkout) if path.count("..") > 1 else path


def _up_to_date(
    name: str, checkout: Path, settings: "GlobalSettings", lacks: str
) -> SetupItem:
    # Whether `checkout` is behind its upstream branch, once fetched.
    upstream = _git(
        checkout, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
    )
    if not upstream:
        return SetupItem(name, Status.OK, "its branch has no upstream", shared=True)
    try:
        fetched = not run(
            ["git", "-C", str(checkout), "fetch", "--quiet"],
            capture_output=True,
            check=False,
            timeout=60,
            env={**environ, "GIT_TERMINAL_PROMPT": "0"},
        ).returncode
    except TimeoutExpired:
        fetched = False
    behind = int(_git(checkout, "rev-list", "--count", f"HEAD..{upstream}") or 0)
    if not behind:
        return SetupItem(
            name,
            Status.OK,
            "" if fetched else "compared with the last fetch",
            shared=True,
        )
    path = _shown(checkout, settings)
    detail = (
        f"{path} is {behind} commit{'s' if behind > 1 else ''} behind {upstream}"
        f"{'' if fetched else ' (as of the last fetch)'}, and {lacks}: "
        f"`git -C {path} pull`, then `deckz setup` again"
    )
    return SetupItem(name, Status.MISSING, detail, shared=True)


def _requirement(requirement: "SetupRequirement") -> SetupItem:
    if which(requirement.command):
        return SetupItem(requirement.command, Status.OK, shared=True)
    detail = f"needed for {requirement.why}"
    if requirement.install:
        detail += f"; install it: {requirement.install}"
    return SetupItem(requirement.command, Status.MISSING, detail, shared=True)


def requirements(settings: "GlobalSettings") -> list[SetupItem]:
    """The executables deckz needs, then the repository's `setup.requires`.

    Returns:
        One item per executable.
    """
    from .configuring.settings import SetupRequirement

    pandoc = settings.pandoc_command[0] if settings.pandoc_command else "pandoc"
    own = (
        SetupRequirement(command="git", why="deckz itself", install="apt install git"),
        SetupRequirement(
            command=pandoc,
            why="converting the Markdown content",
            install="apt install pandoc, or a release from github.com/jgm/pandoc",
        ),
    )
    return [_requirement(r) for r in (*own, *settings.setup.requires)]


def git_hooks(settings: "GlobalSettings", *, check: bool) -> SetupItem:
    """The pre-commit and commit-msg hooks `deckz hooks install` writes.

    Not `shared`, although a worktree usually runs the main checkout's \
    (`hooks_dir`): a checkout whose commits skip the repository's checks isn't \
    one to work in.

    Returns:
        Their item.
    """
    from .exceptions import HookInstallRefusedError

    git_dir = settings.paths.git_dir
    directory = hooks_dir(git_dir)
    stale = [
        name
        for name, body in HOOKS.items()
        if not (directory / name).is_file()
        or (directory / name).read_text(encoding="utf-8") != body
    ]
    if not stale:
        return SetupItem("git hooks", Status.OK)
    if check:
        return SetupItem(
            "git hooks",
            Status.MISSING,
            f"{', '.join(stale)} missing or outdated in {directory}: run `deckz setup`",
        )
    try:
        install_hooks(git_dir)
    except HookInstallRefusedError as error:
        return SetupItem(
            "git hooks",
            Status.FAILED,
            f"{error}: keep yours, or replace it with `deckz hooks install --force`",
        )
    return SetupItem("git hooks", Status.DONE, f"installed in {directory}")


def remotes(settings: "GlobalSettings", *, check: bool) -> list[SetupItem]:
    """The git remotes `setup.remotes` lists: added when missing.

    A remote already there is left alone, even at another URL (https rather
    than ssh, a fork).

    Returns:
        One item per remote.
    """
    from .remotes import add_remote_fix, remote_url

    git_dir = settings.paths.git_dir
    items = []
    for name, url in settings.setup.remotes.items():
        label = f"remote {name}"
        if remote_url(git_dir, name) is not None:
            items.append(SetupItem(label, Status.OK, shared=True))
        elif check:
            items.append(
                SetupItem(label, Status.MISSING, add_remote_fix(name, url), shared=True)
            )
        elif _git(git_dir, "remote", "add", name, url) is None:
            items.append(
                SetupItem(
                    label,
                    Status.FAILED,
                    f"`git remote add {name} {url}` failed",
                    shared=True,
                )
            )
        else:
            items.append(SetupItem(label, Status.DONE, f"added, at {url}", True))
    return items


def claude_hooks(settings: "GlobalSettings", *, check: bool) -> SetupItem:
    """The Claude Code hooks deckz provides, for those who work with Claude Code.

    Returns:
        Their item.
    """
    path = settings.paths.git_dir / ".claude" / "settings.json"
    if check:
        present = path.is_file() and "deckz" in path.read_text(encoding="utf-8")
        return SetupItem(
            "Claude Code hooks",
            Status.OK if present else Status.MISSING,
            "" if present else "run `deckz setup --claude`",
        )
    install_claude_hooks(settings.paths.git_dir, settings.file_extensions)
    return SetupItem("Claude Code hooks", Status.DONE, f"in {path}")


def _step_done(step: "SetupStep", git_dir: Path) -> bool:
    """Whether the step's `creates` and `check` say it's done: both, if both given.

    Returns:
        True if so; False for a step with neither, which can't tell.
    """
    if step.creates is None and step.check is None:
        return False
    if step.creates is not None and not (git_dir / step.creates).exists():
        return False
    if step.check is None:
        return True
    if not which(step.check[0]):
        return False
    return not run(step.check, cwd=git_dir, capture_output=True, check=False).returncode


def steps(settings: "GlobalSettings", *, check: bool, force: bool) -> list[SetupItem]:
    """The repository's own `setup.steps`, in order.

    A step done (`_step_done`) is skipped unless `force`. With `check`, one \
    not done is reported as to run, and so is one that can't tell.

    Returns:
        One item per step.
    """
    git_dir = settings.paths.git_dir
    items = []
    for step in settings.setup.steps:
        if not force and _step_done(step, git_dir):
            items.append(SetupItem(step.name, Status.OK))
            continue
        command = " ".join(step.run)
        if check:
            detail = f"run `deckz setup` ({command})"
            if step.creates is None and step.check is None:
                detail += (
                    "; whether it's needed can't be told: its deckz.yml entry has "
                    "no `creates` nor `check`"
                )
            items.append(SetupItem(step.name, Status.MISSING, detail))
            continue
        if not which(step.run[0]):
            items.append(
                SetupItem(step.name, Status.FAILED, f"{step.run[0]} isn't installed")
            )
            continue
        result = run(step.run, cwd=git_dir, capture_output=True, text=True, check=False)
        if result.returncode:
            output = (result.stdout + result.stderr).strip()[-2000:]
            items.append(
                SetupItem(
                    step.name,
                    Status.FAILED,
                    f"`{command}` exited {result.returncode}:\n{output}",
                )
            )
        else:
            items.append(SetupItem(step.name, Status.DONE, f"ran `{command}`"))
    return items


def rendered_videos(
    settings: "GlobalSettings",
    *,
    render: bool,
    progress: "ProgressReporterProtocol | None" = None,
) -> SetupItem:
    """Whether every registered scene has its renders: a deck using one fails without.

    Only the renders that don't exist at all count; `deckz videos render` also \
    redoes outdated ones. One up to date in another checkout of the repository \
    is copied from there (`deckz.stamps.adopt`) rather than counted. `shared`: \
    a worktree gets the main checkout's renders (`worktree.seed`), and one never \
    rendered is missing from every checkout alike.

    Returns:
        Their item.
    """
    from .videos import renders, scenes, state

    quality = settings.videos.published_quality
    missing = [
        r
        for scene in scenes(settings)
        for r in renders(settings.paths.videos_dir, scene)
        if not r.file.is_file() and state(r, quality) == "missing"
    ]
    if not missing:
        return SetupItem("videos", Status.OK, shared=True)
    if not render:
        return SetupItem(
            "videos",
            Status.MISSING,
            f"{len(missing)} never rendered, and decks using them fail to build: "
            "`deckz videos fetch` puts the published ones in place, `deckz setup "
            "--videos` (or `deckz videos render`) renders them (slow at the "
            "published quality, `--quality l` for drafts)",
            shared=True,
        )
    from .videos.rendering import render_all

    failed = render_all(
        missing, settings.videos.published_quality, settings.paths.scenes_dir, progress
    )
    if failed:
        return SetupItem("videos", Status.FAILED, "\n".join(failed), shared=True)
    return SetupItem("videos", Status.DONE, f"rendered {len(missing)}", shared=True)


def set_aside_builds(settings: "GlobalSettings", *, check: bool) -> SetupItem:
    """Drop the builds `deckz worktree remove` set aside that are done with.

    Those a checkout of the repository holds again (adopted, or rebuilt the \
    same), and those older than `deckz.stamps.STORE_DAYS` (`deckz.stamps.prune`).

    Returns:
        Their item.
    """
    from .stamps import prune

    if check:
        return SetupItem("builds set aside", Status.OK, shared=True)
    dropped = prune(settings.paths.git_dir)
    if not dropped:
        return SetupItem("builds set aside", Status.OK, shared=True)
    return SetupItem(
        "builds set aside",
        Status.DONE,
        f"dropped {len(dropped)} a checkout holds again, or kept 30 days",
        shared=True,
    )


USER_VARIABLES_EXAMPLE = "variables.yml.example"


def user_variables(settings: "GlobalSettings", *, check: bool) -> SetupItem | None:
    """Whether the user's `variables.yml` sets what the repository expects of it.

    What it expects is `ci.user_variables`, the stand-ins its CI builds with \
    (a trainer's name, an email). Unless `check`, the missing ones are \
    written with those stand-ins to `variables.yml.example` next to it, for \
    the user to copy with their own values: deckz never reads it, so a deck \
    never goes out with a stand-in. `shared`: the user's, every checkout's.

    Returns:
        Their item, or None when the repository declares none.
    """
    from yaml import safe_dump

    from .exceptions import InvalidConfigurationError
    from .utils import load_yaml, write_atomic

    expected = settings.ci.user_variables
    if not expected:
        return None
    name = "your variables"
    path = settings.paths.user_config_dir / "variables.yml"
    try:
        own = load_yaml(path) if path.is_file() else {}
    except InvalidConfigurationError as e:
        return SetupItem(name, Status.FAILED, str(e), shared=True)
    missing = [key for key in expected if key not in (own or {})]
    if not missing:
        return SetupItem(name, Status.OK, shared=True)
    detail = f"{path} lacks {', '.join(missing)}, which the decks render with"
    if check:
        detail += (
            f": `deckz setup` writes them, with stand-in values, to "
            f"{USER_VARIABLES_EXAMPLE} next to it"
        )
        return SetupItem(name, Status.MISSING, detail, shared=True)
    example = path.with_name(USER_VARIABLES_EXAMPLE)
    example.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(
        example,
        (
            "# Written by `deckz setup`: what your variables.yml lacks, with the\n"
            "# stand-in values of the repository's deckz.yml (ci.user_variables).\n"
            "# Copy each key into variables.yml with your own value: deckz never\n"
            "# reads this file.\n"
            + safe_dump(
                {key: expected[key] for key in missing},
                allow_unicode=True,
                sort_keys=False,
            )
        ).encode("utf8"),
    )
    detail += f": copy them from {example}, with your own values"
    return SetupItem(name, Status.MISSING, detail, shared=True)


def incomplete(items: Iterable[SetupItem], *, shared: bool = True) -> bool:
    """Whether anything is still missing or failed.

    Args:
        items: What `setup` reported.
        shared: Count the `shared` items too. Without them, it's whether the \
            checkout lacks something of its own (a step that failed, its git \
            hooks): what keeps a new worktree from being worked in.

    Returns:
        True if so.
    """
    return any(
        item.status in (Status.MISSING, Status.FAILED) and (shared or not item.shared)
        for item in items
    )

"""What a deck's and a workspace's buttons start: build, upload, publish.

Each runs as a job (`studioz.jobs`), by the workspace's own deckz with every
option spelled out (never a default from the person's `.env`), once the
person has seen what it does: what a build produces, the PDFs an upload
sends (and those deckz would refuse it for, `deckz upload --dry-run`), what a
publication replaces. deckz's own refusals still apply (outdated PDFs, a
published lab or video link that would disappear, uncommitted notebooks).
"""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from deckz.models import LANGS, Lang

from .watches import workspace_environment

KINDS = {
    "handout": "Support (sans animations)",
    "presentation": "Présentation (avec animations)",
    "print": "Version à imprimer",
    "part-handouts": "Un support par partie, en plus",
    "html": "Page HTML (reveal.js)",
    "course-notes": "Support de cours (chapitres rédigés), en plus",
}
"""`deckz run`'s outputs, in French."""

DEFAULT_KINDS = frozenset({"handout", "presentation", "print"})

DOCUMENTS = frozenset(KINDS) - {"part-handouts"}
"""Those a build may produce alone (part handouts come with the handout)."""

PUBLISHABLE = {
    "labs": (
        "les TP",
        "Les carnets de la branche partagée remplacent ceux que les "
        "stagiaires ouvrent depuis les PDF (Colab, Codespaces), quel que soit "
        "l'espace d'où l'on publie.",
    ),
    "videos": (
        "les vidéos",
        "Les rendus de l'espace remplacent ceux que les QR codes des PDF "
        "ouvrent ; deckz refuse si ses scènes ne sont pas celles de la "
        "branche partagée.",
    ),
}
"""What can be published, and what publishing does, in French: deckz publishes
the labs of the main checkout's upstream branch, and the renders of a checkout
whose scenes are that branch's (`deckz.upstream`)."""

_PLAN_TIMEOUT = 300


def _deckz(workspace: Path) -> str:
    return str(workspace / ".venv" / "bin" / "deckz")


def build_steps(
    workspace: Path,
    kinds: frozenset[str],
    langs: list[Lang],
    *,
    every_deck: bool = False,
) -> list[list[str]]:
    """`deckz run` of a deck, or `deckz run decks`, every output named, on or off.

    Returns:
        The job's one step, to run in the deck's directory (the workspace \
        for every deck).
    """
    command = ["run", "decks"] if every_deck else ["run"]
    options = [f"--{kind}" if kind in kinds else f"--no-{kind}" for kind in KINDS]
    # `--sync` removes only what this build made obsolete (see `deckz run`).
    return [[_deckz(workspace), *command, *options, "--sync", "--lang", *langs]]


def build_title(deck: str, kinds: frozenset[str], langs: list[Lang]) -> str:
    names = ", ".join(
        KINDS[kind].split(" (")[0].lower() for kind in KINDS if kind in kinds
    )
    return f"Construire {deck} ({', '.join(langs)} : {names})"


@dataclass(frozen=True)
class UploadPlan:
    pdfs: tuple[str, ...]
    """The deck's PDFs, relative to the workspace."""
    outdated: tuple[str, ...]
    """Those that don't match the deck's content anymore: deckz refuses them."""
    unlinked: tuple[str, ...] = ()
    """Those with no Drive link, in a deck that has some (`deckz upload
    --reserve`): deckz refuses them, they'd go out without theirs."""
    unbuilt: tuple[str, ...] = ()
    """The PDFs with a Drive link that aren't built, in the languages the others
    are in: deckz refuses the upload, the others link to them."""
    error: str | None = None

    @property
    def refused(self) -> bool:
        """Whether deckz would refuse the upload, its content checks aside."""
        return bool(self.outdated or self.unlinked or self.unbuilt)

    @property
    def unlinked_langs(self) -> tuple[Lang, ...]:
        """The languages to reserve links in for `unlinked`."""
        # Where `deckz.models.lang_dir` puts a language's PDFs: French ones in
        # the output directory itself, the others' in one named after it.
        found = {PurePosixPath(pdf).parent.name for pdf in self.unlinked}
        others = tuple(lang for lang in LANGS if lang in found)
        return ("fr", *others) if found - set(others) else others


def upload_plan(workspace: Path, deck: Path) -> UploadPlan:
    """What `deckz upload` would send from the deck, without connecting.

    Without the content checks, which the upload runs itself: they take
    several seconds (every check, then those about the deck's files).

    Returns:
        Its PDFs and those deckz would refuse it for, or why deckz couldn't \
        tell.
    """
    try:
        result = subprocess.run(
            [_deckz(workspace), "upload", "--dry-run", "--json", "--skip-checks"],
            cwd=deck,
            env=workspace_environment(workspace),
            capture_output=True,
            text=True,
            timeout=_PLAN_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return UploadPlan((), (), error=str(error))
    try:
        found = json.loads(result.stdout)
        # A workspace's deckz older than the Drive links doesn't list the last two.
        return UploadPlan(
            tuple(found["pdfs"]),
            tuple(found["outdated"]),
            tuple(found.get("unlinked", ())),
            tuple(found.get("unbuilt", ())),
        )
    except (ValueError, KeyError, TypeError):
        lines = (result.stderr or result.stdout).strip().splitlines()
        error = lines[-1] if lines else f"code {result.returncode}"
        return UploadPlan((), (), error=error.replace(f"{workspace}/", ""))


def upload_steps(workspace: Path, *, skip_checks: bool = False) -> list[list[str]]:
    """`deckz upload`, which refuses what the dialog showed and the deck's problems.

    Args:
        workspace: The workspace.
        skip_checks: Upload despite the content checks' problems in the \
            deck's files (`--skip-checks`), once the person has seen them.

    Returns:
        The job's one step, to run in the deck's directory.
    """
    return [[_deckz(workspace), "upload", *(["--skip-checks"] if skip_checks else [])]]


def publish_steps(workspace: Path, what: str) -> list[list[str]]:
    """`deckz labs publish` or `deckz videos publish`.

    Returns:
        The job's one step, to run in the workspace.

    Raises:
        ValueError: For anything but `PUBLISHABLE`.
    """
    if what not in PUBLISHABLE:
        msg = f"Rien à publier sous le nom « {what} »"
        raise ValueError(msg)
    return [[_deckz(workspace), what, "publish"]]

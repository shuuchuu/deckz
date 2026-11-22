from pathlib import Path

from .._options import Langs, unique
from . import app


@app.command(name="decks")
def run_decks(
    *,
    handout: bool = False,
    presentation: bool = True,
    print: bool = False,  # ruff: ignore[builtin-argument-shadowing]
    html: bool = False,
    part_handouts: bool = True,
    sync: bool = True,
    course_notes: bool = False,
    langs: Langs = ("fr",),
    since: str | None = None,
    skip_untranslated: bool = False,
    report: Path | None = None,
    dry_run: bool = False,
    workdir: Path = Path(),
) -> None:
    """Compile every deck in the repository, end to end.

    By far the slowest of the three `run` validation subcommands on a repo
    with many decks: every shared section gets recompiled once per deck
    that includes it, rather than once. Prefer `run shared` or `run all`
    while iterating on shared content.

    Args:
        handout: Produce PDFs without animations
        presentation: Produce PDFs with animations
        print: Produce printable PDFs
        html: Produce an HTML deck (whole deck, with a table of contents)
        part_handouts: With --handout, also produce one handout per part,
            besides the whole deck's
        sync: Once everything compiled, remove the PDFs that no build of
            the deck produces anymore (a removed or renamed part, a renamed
            deck, a stray file), in the languages this run built. What
            this run merely skips (another language, presentations after
            --no-presentation, other parts with --parts) is kept
        course_notes: Also compile the course notes of every deck that has
            chapters, in the languages it has them in (see `deckz run
            course-notes`)
        langs: Languages to compile every deck in, each to its own output
            paths. English is strict across the whole repository: the first
            deck missing any translation aborts the whole run, before
            anything is compiled (see --skip-untranslated)
        since: Only the decks the changes since this revision reach (the
            working tree's included), as `deckz show affected --since` lists
            them, e.g. before pushing, or every night in CI
        skip_untranslated: Leave out of a translation's build the decks
            whose translation is incomplete, with a warning naming each,
            instead of aborting: what they lack is `deckz i18n missing-en`'s
            to say (and the `missing-en` check's), not a build failure
        report: Build every deck whatever fails, a deck that doesn't parse
            included, then write the failures to this file, in Markdown, each
            with the command reproducing it and its errors (for a person or
            an agent to fix); nothing is written when every deck builds
        dry_run: Only print the outputs that would be compiled and the content
            fragments each would re-render, without building anything
        workdir: Path to move into before running the command

    Raises:
        BuildsFailedError: When a deck failed to build, with --report.

    """
    from logging import getLogger

    from ...exceptions import BuildFailure, BuildsFailedError
    from ...pipelines import OutputKinds, build, decks_targets, failure_report
    from .._presentation import (
        RUN_NOTES_VARIABLES,
        RichProgress,
        announce_build,
        print_plan_of,
    )

    langs = unique(langs)
    outputs = OutputKinds(
        handout=handout,
        presentation=presentation,
        print=print,
        html=html,
        part_handouts=part_handouts,
        sync=sync,
        course_notes=course_notes,
    )
    what = "every deck" if since is None else f"the decks changed since {since}"
    announce_build(what, langs, outputs, RUN_NOTES_VARIABLES)
    # With --report, a deck that doesn't parse is one more failure to report.
    failures: list[BuildFailure] = []
    targets = decks_targets(
        workdir,
        langs,
        course_notes=course_notes,
        since=since,
        skip_untranslated=skip_untranslated,
        failures=None if report is None else failures,
    )
    if not targets and not failures:
        # Not even the assets: nothing would use them.
        getLogger(__name__).info("No deck to build")
        return
    if dry_run:
        print_plan_of(targets, outputs)
    else:
        try:
            build(targets, outputs, RichProgress(), keep_going=report is not None)
        except BuildsFailedError as error:
            failures.extend(error.failures)
    if not failures:
        return
    if report is not None and not dry_run:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(failure_report(failures, outputs, what), encoding="utf8")
        getLogger(__name__).info("Wrote the failures to %s", report)
    failed = ", ".join(f"{f.label} ({f.lang})" for f in failures)
    msg = f"{len(failures)} build(s) failed: {failed}, see the errors above"
    raise BuildsFailedError(msg, failures)

from collections.abc import (
    Iterable,
    Mapping,
    MutableSequence,
    MutableSet,
    Sequence,
    Set,
)
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from json import JSONDecodeError, dumps, loads
from logging import getLogger
from multiprocessing import cpu_count
from pathlib import Path, PurePosixPath
from shutil import copyfile
from time import perf_counter
from traceback import extract_tb
from typing import Any

from jinja2 import TemplateError, TemplateSyntaxError, UndefinedError

from ..exceptions import DeckzError, RenderError
from ..models import (
    CompileResult,
    Deck,
    File,
    NodeVisitor,
    Part,
    PartName,
    PartSlides,
    ResolvedPath,
    Section,
    Title,
    TitleOrContent,
)
from ..render_inputs import inputs_changed, recording, write_record
from ..utils import copy_file_if_changed, file_changed, sync_tree
from .protocols import (
    CompilerProtocol,
    DeckBuilderProtocol,
    MarkdownConverterProtocol,
    ProgressReporterProtocol,
    RendererProtocol,
)

_logger = getLogger(__name__)


# How long a Ctrl-C may go unnoticed, see `_interruptible_result`.
_INTERRUPT_POLL_SECONDS = 0.5


def _interruptible_result[T](future: Future[T]) -> T:
    """`future.result()`, which a Ctrl-C always interrupts.

    Python raises `KeyboardInterrupt` in the main thread only once it runs \
    again. A signal interrupts the wait it's blocked in, but one that comes \
    just before the wait blocks (or that another thread receives) doesn't: \
    without a timeout, the build would then go on to its end.

    Returns:
        The future's result.
    """
    while not future.done():
        wait([future], timeout=_INTERRUPT_POLL_SECONDS)
    return future.result()


class Format(Enum):
    """What a compilation produces.

    A PDF through Typst, an HTML directory, or course notes, a PDF through \
    Typst with their own main template.
    """

    Typst = "typst"
    Html = "html"
    CourseNotes = "course-notes"


class CompileType(Enum):
    Handout = "handout"
    Presentation = "presentation"
    PrintHandout = "print-handout"
    Html = "html"
    CourseNotes = "course-notes"

    @property
    def format(self) -> Format:
        if self is CompileType.Html:
            return Format.Html
        if self is CompileType.CourseNotes:
            return Format.CourseNotes
        return Format.Typst


@dataclass(frozen=True)
class OutputFormat:
    """How to build one [`Format`][deckz.components.deck_builder.Format].

    A compilation renders `template` to `<name><template suffix>` in its \
    build dir, next to its fragments converted by `markdown_converter` to \
    `fragment_suffix` files, then `compiler` turns it into an artifact next \
    to it, `<name><artifact_suffix>`: a file (the PDF) or a directory (the \
    packaged HTML), published to `output_dir` as `<name><output_suffix>`.
    """

    template: Path
    fragment_suffix: str
    markdown_converter: MarkdownConverterProtocol
    compiler: CompilerProtocol
    output_dir: Path
    artifact_suffix: str
    output_suffix: str

    def output_path(self, name: str) -> Path:
        return self.output_dir / f"{name}{self.output_suffix}"


def render_fingerprint(
    converter_fingerprint: str, renderer_fingerprint: str, variables: Mapping[str, Any]
) -> str:
    """A stable hash of what renders every fragment besides its own source.

    A build copy is re-rendered when its source changed, but a change of the \
    Markdown converter's command or filters, of the Jinja environment, or of \
    the deck's variables, touches no source: a build dir whose stored \
    fingerprint differs renders every fragment again. What only some \
    fragments read is their inputs instead (`deckz.render_inputs`).

    Returns:
        A hex digest of both fingerprints and `variables`'s content.
    """
    return sha256(
        dumps(
            [converter_fingerprint, renderer_fingerprint, variables],
            sort_keys=True,
            default=str,
        ).encode("utf8")
    ).hexdigest()


def dependency_relative_path(
    resolved_path: Path, basedirs: Iterable[Path]
) -> PurePosixPath:
    """The extensionless path used both to `#include` a fragment and to name it.

    Relative to whichever of `basedirs` contains `resolved_path` -- the single \
    place this naming scheme is decided, so the main template's content \
    reference (built by `_SlidesNodeVisitor`) and the on-disk rendered copy \
    (built by \
    [`copy_dependencies`][deckz.components.deck_builder.copy_dependencies]) \
    always agree.

    Returns:
        `resolved_path`, relative to its `basedirs` entry, without its \
        suffix.

    Raises:
        ValueError: If `resolved_path` isn't relative to any of `basedirs`.
    """
    for basedir in basedirs:
        if resolved_path.is_relative_to(basedir):
            relative_path = resolved_path.relative_to(basedir)
            break
    else:
        msg = f"could not find file {resolved_path}"
        raise ValueError(msg)
    return PurePosixPath(relative_path.with_suffix(""))


@dataclass(frozen=True)
class PlannedCompile:
    """One PDF or HTML output a build would produce, and what it would render first."""

    name: str
    """Name of the compilation, e.g. `"abc-handout"`."""

    output_path: Path
    """Where the output would be written."""

    fragments: int
    """How many content fragments the output includes."""

    full_render: bool
    """Whether every fragment would be rendered: on a first build, or after a \
    change of the Markdown converter's command or filters, of the Jinja \
    environment or of the variables."""

    changed_fragments: tuple[ResolvedPath, ...]
    """Fragments new or changed since this output's last build, or reading a \
    file that did (`deckz.render_inputs`), rendered even without `full_render`."""

    links_changed: bool = False
    """Whether the Drive links the output shows changed since its last build \
    (`deckz.drive_links`): one was reserved, or the output was never built \
    with them."""


@dataclass(frozen=True)
class CompileItem:
    parts: Sequence[PartSlides]
    dependencies: Set[ResolvedPath]
    compile_type: CompileType
    toc: bool


class DeckBuilder(DeckBuilderProtocol):
    def __init__(
        self,
        variables: dict[str, Any],
        deck: Deck,
        build_presentation: bool,
        build_handout: bool,
        build_print: bool,
        build_html: bool,
        formats: Mapping[Format, OutputFormat],
        build_dir: Path,
        dirs_to_link: tuple[Path, ...],
        basedirs: tuple[Path, ...],
        renderer: RendererProtocol,
        progress: ProgressReporterProtocol,
        build_part_handouts: bool = True,
        build_course_notes: bool = False,
        course_notes_suffix: str = CompileType.CourseNotes.value,
        links: Mapping[Path, str] | None = None,
        course_notes_pdf_dir: Path | None = None,
    ):
        self._variables = variables
        self._links_by_path = links or {}
        self._course_notes_pdf_dir = course_notes_pdf_dir
        self._failures: list[tuple[str, str]] = []
        self._build_presentation = build_presentation
        self._build_handout = build_handout
        self._build_print = build_print
        self._build_html = build_html
        self._build_part_handouts = build_part_handouts
        self._build_course_notes = build_course_notes
        self._course_notes_suffix = course_notes_suffix
        self._deck_name = deck.name
        self._parts_slides = _SlidesNodeVisitor(basedirs).process(deck)
        self._dependencies = PartDependenciesNodeVisitor().process(deck)
        self._formats = formats
        self._build_dir = build_dir
        self._dirs_to_link = dirs_to_link
        self._basedirs = basedirs
        self._renderer = renderer
        self._progress = progress
        self._logger = getLogger(__name__)
        missing = {
            item.compile_type.format for item in self._list_items().values()
        } - formats.keys()
        if missing:
            msg = f"no output format configured for {sorted(f.value for f in missing)}"
            raise ValueError(msg)

    def output_paths(self) -> list[Path]:
        """Where `build_deck` writes its outputs, PDFs and HTML directories.

        Returns:
            One path per output, in compilation order.
        """
        return [
            self._formats[item.compile_type.format].output_path(name)
            for name, item in self._list_items().items()
        ]

    def plan(self) -> list[PlannedCompile]:
        """What `build_deck` would compile and render, without doing any of it.

        Returns:
            One entry per PDF, in compilation order.
        """
        planned = []
        for name, item in self._list_items().items():
            output_format = self._formats[item.compile_type.format]
            build_dir = self._build_dir / name
            fingerprint_path = build_dir / ".render-fingerprint"
            full_render = not fingerprint_path.is_file() or fingerprint_path.read_text(
                encoding="utf8"
            ) != self._render_fingerprint(output_format)
            changed = tuple(
                sorted(
                    dependency
                    for dependency in item.dependencies
                    if needs_render(
                        dependency,
                        build_copy_path(dependency, build_dir, self._basedirs),
                        output_format.fragment_suffix,
                    )
                )
            )
            planned.append(
                PlannedCompile(
                    name=name,
                    output_path=output_format.output_path(name),
                    fragments=len(item.dependencies),
                    full_render=full_render,
                    changed_fragments=changed,
                    links_changed=_recorded_links(build_dir) != self._links(name, item),
                )
            )
        return planned

    def failures(self) -> list[tuple[str, str]]:
        return list(self._failures)

    def build_deck(self) -> bool:
        self._failures = []
        items = self._list_items()
        if not items:
            self._logger.warning(
                "Nothing to compile: handout, presentation, print, html and course "
                "notes are all disabled"
            )
            return True
        self._render_fingerprints = {
            output_format: self._render_fingerprint(self._formats[output_format])
            for output_format in {item.compile_type.format for item in items.values()}
        }
        results = []
        # Threads, not processes: rendering is cheap next to pandoc and the
        # compiler, which both run in subprocesses. Staying in this process
        # is also what lets TypstCompiler keep its warm worker processes from
        # one `--watch` rebuild to the next.
        pool = ThreadPoolExecutor(min(cpu_count(), len(items)))
        try:
            with self._progress.track("Compiling…", len(items)) as advance:
                futures = {
                    name: pool.submit(self._build_item, name, item)
                    for name, item in items.items()
                }
                for item_name, future in futures.items():
                    results.append((item_name, _interruptible_result(future)))
                    advance()
        except BaseException:
            # E.g. Ctrl-C: let it reach the CLI at once, which kills the
            # compiler's processes, rather than wait for the compilations
            # running; and don't start those still queued.
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        pool.shutdown()
        for item_name, result in results:
            if not result.ok:
                self._logger.warning("Compilation %s errored", item_name)
                self._logger.warning(
                    "Captured %s diagnostics\n%s", item_name, result.diagnostics
                )
                self._failures.append((item_name, result.diagnostics))
        return all(result.ok for _, result in results)

    def _render_fingerprint(self, output_format: OutputFormat) -> str:
        return render_fingerprint(
            output_format.markdown_converter.fingerprint(),
            self._renderer.fingerprint(),
            self._variables,
        )

    def _name_compile_item(
        self, compile_type: CompileType, name: PartName | None = None
    ) -> str:
        suffix = (
            self._course_notes_suffix
            if compile_type is CompileType.CourseNotes
            else compile_type.value
        )
        return (
            f"{self._deck_name}-{name}-{suffix}"
            if name
            else f"{self._deck_name}-{suffix}"
        ).lower()

    def _list_items(self) -> dict[str, CompileItem]:
        to_compile = {}
        all_slides = list(self._parts_slides.values())
        all_dependencies = frozenset().union(*self._dependencies.values())
        if self._build_handout:
            to_compile[self._name_compile_item(CompileType.Handout)] = CompileItem(
                all_slides, all_dependencies, CompileType.Handout, True
            )
        if self._build_print:
            to_compile[self._name_compile_item(CompileType.PrintHandout)] = CompileItem(
                all_slides, all_dependencies, CompileType.PrintHandout, True
            )
        if self._build_html:
            to_compile[self._name_compile_item(CompileType.Html)] = CompileItem(
                all_slides, all_dependencies, CompileType.Html, True
            )
        if self._build_course_notes:
            to_compile[self._name_compile_item(CompileType.CourseNotes)] = CompileItem(
                all_slides, all_dependencies, CompileType.CourseNotes, True
            )
        for name, slides in self._parts_slides.items():
            dependencies = self._dependencies[name]
            if self._build_presentation:
                to_compile[self._name_compile_item(CompileType.Presentation, name)] = (
                    CompileItem([slides], dependencies, CompileType.Presentation, False)
                )
            if self._build_handout and self._build_part_handouts:
                to_compile[self._name_compile_item(CompileType.Handout, name)] = (
                    CompileItem([slides], dependencies, CompileType.Handout, False)
                )
        return to_compile

    def _build_item(self, name: str, item: CompileItem) -> CompileResult:
        start = perf_counter()
        output_format = self._formats[item.compile_type.format]
        fingerprint = self._render_fingerprints[item.compile_type.format]
        build_dir = setup_build_dir(self._build_dir, name, self._dirs_to_link)
        main_path = build_dir / f"{name}{output_format.template.suffix}"
        # `copy_dependencies` only re-copies (and so re-renders/re-converts) a
        # fragment whose source or render inputs changed, but a pandoc command,
        # filter, Jinja environment or variable change touches neither: force
        # a full pass whenever the render fingerprint moved since this item's
        # last successful render.
        fingerprint_path = build_dir / ".render-fingerprint"
        render_stale = (
            not fingerprint_path.is_file()
            or fingerprint_path.read_text(encoding="utf8") != fingerprint
        )
        if render_stale:
            self._logger.debug(
                "%s: rendering every fragment, first build or the Markdown "
                "converter, the Jinja environment or the variables changed",
                name,
            )
        copied = copy_dependencies(
            item.dependencies,
            build_dir,
            self._basedirs,
            output_format.fragment_suffix,
            force=render_stale,
        )
        render_dependencies(
            self._renderer,
            output_format.markdown_converter,
            copied,
            output_format.fragment_suffix,
            self._variables,
        )
        if render_stale:
            fingerprint_path.write_text(fingerprint, encoding="utf8")
        # After the fragments: a main template may inline them (`fragment`).
        links = self._links(name, item)
        self._render_main(item, output_format, main_path, links)
        rendered = perf_counter()
        result = output_format.compiler.compile(main_path)
        self._logger.debug(
            "%s: rendered %d of %d fragments in %.2fs, compiled in %.2fs",
            name,
            len(copied),
            len(item.dependencies),
            rendered - start,
            perf_counter() - rendered,
        )
        if result.ok:
            publish(
                main_path.with_suffix(output_format.artifact_suffix),
                output_format.output_path(name),
            )
            (build_dir / _LINKS_RECORD).write_text(
                dumps(links, sort_keys=True), encoding="utf8"
            )
        return result

    def _links(self, name: str, item: CompileItem) -> dict[str, str]:
        # The Drive links a compilation shows, those the registry has: its
        # own, the whole deck's handout's and the course notes', in its
        # language.
        candidates = {"self": self._formats[item.compile_type.format].output_path(name)}
        if (typst := self._formats.get(Format.Typst)) is not None:
            candidates["handout"] = typst.output_path(
                self._name_compile_item(CompileType.Handout)
            )
        if self._course_notes_pdf_dir is not None:
            notes = self._name_compile_item(CompileType.CourseNotes)
            candidates["course_notes"] = self._course_notes_pdf_dir / f"{notes}.pdf"
        return {
            key: self._links_by_path[path]
            for key, path in candidates.items()
            if path in self._links_by_path
        }

    def _render_main(
        self,
        item: CompileItem,
        output_format: OutputFormat,
        output_path: Path,
        links: Mapping[str, str],
    ) -> None:
        build_dir = output_path.parent

        def fragment(section: str) -> str:
            path = build_dir / f"{section}{output_format.fragment_suffix}"
            return path.read_text(encoding="utf8")

        try:
            self._renderer.render_to_path(
                output_format.template,
                output_path,
                variables=self._variables,
                parts=item.parts,
                handout=item.compile_type
                in [CompileType.Handout, CompileType.PrintHandout],
                toc=item.toc,
                print=item.compile_type is CompileType.PrintHandout,
                fragment=fragment,
                links=links,
            )
        except TemplateError as error:
            msg = _render_message(error, output_format.template)
            raise RenderError(msg) from error


# Next to a compilation's build, the links it was last compiled with.
_LINKS_RECORD = ".links"


def _recorded_links(build_dir: Path) -> dict[str, str]:
    # Built before deckz recorded them, or never: none, as a deck without a
    # registry has.
    try:
        recorded = loads((build_dir / _LINKS_RECORD).read_text(encoding="utf8"))
    except (OSError, JSONDecodeError):
        return {}
    return recorded if isinstance(recorded, dict) else {}


def publish(artifact: Path, output: Path) -> None:
    """Copy a compilation's artifact, a file or a directory, to `output`.

    A directory is synced: only changed files are copied, and files no \
    longer in `artifact` are removed from `output`.
    """
    if not artifact.is_dir():
        output.parent.mkdir(parents=True, exist_ok=True)
        copyfile(artifact, output)
        return
    sync_tree(
        {
            PurePosixPath(path.relative_to(artifact).as_posix()): path
            for path in artifact.rglob("*")
            if path.is_file()
        },
        output,
    )


def setup_link(source: Path, target: Path) -> None:
    if not target.exists():
        msg = (
            f"{target} could not be found. Please make sure it exists before proceeding"
        )
        raise DeckzError(msg)
    target = target.resolve()
    if source.is_symlink():
        if source.exists() and source.resolve().samefile(target):
            return
        # A link deckz made itself, left pointing elsewhere or nowhere, e.g.
        # by a rename of the directories it links to: relinking loses nothing.
        source.unlink()
    elif source.exists():
        msg = (
            f"{source} already exists in the build directory. Please clean the "
            "build directory"
        )
        raise DeckzError(msg)
    source.parent.mkdir(parents=True, exist_ok=True)
    source.symlink_to(target)


def setup_build_dir(build_dir: Path, name: str, dirs_to_link: Iterable[Path]) -> Path:
    target_build_dir = build_dir / name
    target_build_dir.mkdir(parents=True, exist_ok=True)
    for item in dirs_to_link:
        setup_link(target_build_dir / item.name, item)
    return target_build_dir


def build_copy_path(
    dependency: ResolvedPath, target_build_dir: Path, basedirs: Iterable[Path]
) -> Path:
    """Where `dependency` is copied in a build dir, to be rendered.

    Returns:
        The path of the copy, a `.j2` file next to its rendered output.
    """
    relative_path = dependency_relative_path(dependency, basedirs)
    return (target_build_dir / relative_path).with_name(
        f"{relative_path.name}{dependency.suffix}.j2"
    )


@dataclass(frozen=True)
class CopiedDependency:
    build_path: Path
    """The build copy, a template rendered next to itself."""
    source: Path
    """The content file it's a copy of."""


def _rendered_outputs(build_path: Path, fragment_suffix: str) -> list[Path]:
    # What rendering a build copy makes: the file rendered next to it, and for
    # Markdown, the fragment it's converted to.
    rendered_path = build_path.with_suffix("")
    if rendered_path.suffix == ".md":
        return [rendered_path, rendered_path.with_suffix(fragment_suffix)]
    return [rendered_path]


def _inputs_record(build_path: Path) -> Path:
    # What rendering a build copy read (`deckz.render_inputs`), next to it.
    return build_path.with_suffix(".inputs")


def needs_render(dependency: Path, build_path: Path, fragment_suffix: str) -> bool:
    """Whether `dependency`'s build copy must be rendered (and converted) again.

    A build copy matching its source stands for a rendered and converted \
    fragment (`render_dependencies` removes the copies it couldn't render), \
    unless one of its outputs is missing, or what its rendering read changed \
    (`deckz.render_inputs`). Its record of those inputs is written last and \
    removed before a copy changes, so a build killed midway leaves none, and \
    a build dir from before these records renders every fragment once.

    Returns:
        True if the copy is missing or differs from `dependency`, an output \
        of its rendering is missing, or its inputs changed or aren't known.
    """
    return (
        file_changed(dependency, build_path)
        or not all(
            output.is_file()
            for output in _rendered_outputs(build_path, fragment_suffix)
        )
        or inputs_changed(_inputs_record(build_path))
    )


def copy_dependencies(
    dependencies: Iterable[ResolvedPath],
    target_build_dir: Path,
    basedirs: Iterable[Path],
    fragment_suffix: str,
    *,
    force: bool = False,
) -> list[CopiedDependency]:
    copied = []
    for dependency in dependencies:
        build_path = build_copy_path(dependency, target_build_dir, basedirs)
        copy = CopiedDependency(build_path, dependency)
        if force:
            build_path.parent.mkdir(parents=True, exist_ok=True)
            _inputs_record(build_path).unlink(missing_ok=True)
            copyfile(dependency, build_path)
            copied.append(copy)
        elif needs_render(dependency, build_path, fragment_suffix):
            _logger.debug(
                "Re-rendering %s: new, changed, incomplete, or an input changed",
                dependency,
            )
            _inputs_record(build_path).unlink(missing_ok=True)
            copy_file_if_changed(dependency, build_path)
            copied.append(copy)
    return copied


def _template_line(error: TemplateError, template: Path) -> int | None:
    # A syntax error carries its line; a runtime one (an undefined name, a
    # failing filter) is in the traceback, which Jinja points at the template.
    if isinstance(error, TemplateSyntaxError):
        return error.lineno
    frames = extract_tb(error.__traceback__)
    return next(
        (f.lineno for f in reversed(frames) if f.filename == str(template)), None
    )


def _render_message(
    error: TemplateError, template: Path, source: Path | None = None
) -> str:
    # Named by its source (a content file's build copy renders), and line.
    line = _template_line(error, template)
    shown = source or template
    where = f"{shown}:{line}" if line else str(shown)
    msg = f"{where}: {error.message or type(error).__name__}"
    if isinstance(error, UndefinedError) and "attribute" in msg:
        # Most often a variable no variables.yml sets, here: the user's own
        # file is the one a fresh checkout or a CI job doesn't have.
        msg += (
            " (a variable? set it in a variables.yml: the repository's, the "
            "deck's, or your own, in deckz's user config directory)"
        )
    return msg


def render_dependencies(
    renderer: RendererProtocol,
    markdown_converter: MarkdownConverterProtocol,
    to_render: Iterable[CopiedDependency],
    fragment_suffix: str,
    variables: Mapping[str, Any],
) -> None:
    """Render each copied content file, and convert the Markdown ones.

    Every file is copied before the first is rendered, so a failure (Jinja, \
    pandoc, Ctrl-C) removes the copies of the failing file and of those not \
    rendered yet: each matches its source, and the next build would take it \
    as rendered and keep its previous output, or none.

    Raises:
        RenderError: Naming the content file and line, when Jinja fails.
    """
    to_render = list(to_render)
    for index, copied in enumerate(to_render):
        item_path = copied.build_path
        rendered_path = item_path.with_suffix("")
        try:
            try:
                with recording() as inputs:
                    renderer.render_to_path(
                        item_path, rendered_path, variables=variables
                    )
            except TemplateError as error:
                msg = _render_message(error, item_path, copied.source)
                raise RenderError(msg) from error
            if rendered_path.suffix == ".md":
                markdown_converter.convert(
                    rendered_path, rendered_path.with_suffix(fragment_suffix)
                )
            write_record(_inputs_record(item_path), inputs)
        except BaseException:
            for unrendered in to_render[index:]:
                unrendered.build_path.unlink(missing_ok=True)
            raise


def _resolved_path(file: File) -> ResolvedPath:
    if file.resolved_path is None:
        # Parser.validate rejects such a deck before it gets here.
        msg = f"unresolved file {file.unresolved_path} ({file.parsing_error})"
        raise ValueError(msg)
    return file.resolved_path


class PartDependenciesNodeVisitor(NodeVisitor[[MutableSet[ResolvedPath]], None]):
    def process(self, deck: Deck) -> dict[PartName, set[ResolvedPath]]:
        return {
            part_name: self._process_part(part)
            for part_name, part in deck.parts.items()
        }

    def _process_part(self, part: Part) -> set[ResolvedPath]:
        dependencies: set[ResolvedPath] = set()
        for node in part.nodes:
            node.accept(self, dependencies)
        return dependencies

    def visit_file(self, file: File, dependencies: MutableSet[ResolvedPath]) -> None:
        dependencies.add(_resolved_path(file))

    def visit_section(
        self, section: Section, dependencies: MutableSet[ResolvedPath]
    ) -> None:
        for node in section.nodes:
            node.accept(self, dependencies)


class _SlidesNodeVisitor(NodeVisitor[[MutableSequence[TitleOrContent], int], None]):
    def __init__(self, basedirs: Iterable[Path]) -> None:
        self._basedirs = tuple(basedirs)

    def process(self, deck: Deck) -> dict[PartName, PartSlides]:
        return {
            part_name: self._process_part(part)
            for part_name, part in deck.parts.items()
        }

    def _process_part(self, part: Part) -> PartSlides:
        sections: list[TitleOrContent] = []
        for node in part.nodes:
            node.accept(self, sections, 0)
        return PartSlides(part.title, sections)

    def visit_file(
        self, file: File, sections: MutableSequence[TitleOrContent], level: int
    ) -> None:
        if file.title:
            sections.append(Title(file.title, level))
        reference = dependency_relative_path(_resolved_path(file), self._basedirs)
        sections.append(str(reference))

    def visit_section(
        self, section: Section, sections: MutableSequence[TitleOrContent], level: int
    ) -> None:
        if section.title:
            sections.append(Title(section.title, level))
            level += 1
        for node in section.nodes:
            node.accept(self, sections, level)

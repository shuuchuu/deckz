"""DeckBuilder's orchestration, with fake renderer, converter and compiler.

No pandoc or Typst needed: the fakes only record calls and write files.
"""

import gc
from pathlib import Path, PurePath
from signal import SIGINT, raise_signal
from threading import Event, Thread, current_thread
from typing import Any

from jinja2 import TemplateSyntaxError
from pytest import MonkeyPatch, mark, raises

from deckz.components import deck_builder
from deckz.components.deck_builder import DeckBuilder, Format, OutputFormat
from deckz.components.progress import NullProgress
from deckz.exceptions import DeckzError, RenderError
from deckz.models import (
    CompileResult,
    Deck,
    File,
    Part,
    PartName,
    ResolvedPath,
    UnresolvedPath,
)
from deckz.render_inputs import depends_on


class FakeRenderer:
    def __init__(self) -> None:
        self.fragments: list[Path] = []
        self.links: dict[str, Any] = {}
        self.fail_next = False
        self.environment_version = "1"
        self.reads: dict[str, Path] = {}
        """The file a fragment, by name, reads while it renders."""

    def render_to_str(self, template_path: Path, /, **_: Any) -> tuple[str, Any]:
        return template_path.read_text(encoding="utf8"), {}

    def render_to_path(
        self, template_path: Path, output_path: Path, /, **kwargs: Any
    ) -> Any:
        if template_path.suffix == ".j2":
            self.fragments.append(template_path)
            if (read := self.reads.get(template_path.name.split(".")[0])) is not None:
                depends_on(read)
            if self.fail_next:
                self.fail_next = False
                msg = "oops"
                raise TemplateSyntaxError(msg, 1)
        else:
            self.links[output_path.stem] = kwargs["links"]
        text = template_path.read_text(encoding="utf8")
        if template_path.suffix == ".html":
            # An HTML main template inlines its fragments.
            text += "".join(
                kwargs["fragment"](section)
                for part in kwargs["parts"]
                for section in part.sections
                if isinstance(section, str)
            )
        output_path.write_text(f"{text}{kwargs.get('variables', {})}", encoding="utf8")
        return {}

    def fingerprint(self) -> str:
        return self.environment_version

    def environment_for(self, suffix: str) -> Any:
        raise NotImplementedError


class FakeConverter:
    def __init__(self) -> None:
        self.version = "1"
        self.converted: list[Path] = []
        self.fail_next = False

    def convert(self, source: Path, destination: Path) -> None:
        self.converted.append(source)
        if self.fail_next:
            self.fail_next = False
            msg = f"pandoc failed to convert {source}"
            raise DeckzError(msg)
        destination.write_text(source.read_text(encoding="utf8"), encoding="utf8")

    def fingerprint(self) -> str:
        return self.version


class FakeCompiler:
    def __init__(self) -> None:
        self.ok = True

    def compile(self, file: Path) -> CompileResult:
        if not self.ok:
            return CompileResult(ok=False, diagnostics="boom")
        file.with_suffix(".pdf").write_bytes(b"%PDF")
        return CompileResult(ok=True)


class FakePackager:
    def compile(self, file: Path) -> CompileResult:
        site = file.with_suffix(".site")
        site.mkdir(exist_ok=True)
        (site / "index.html").write_text(file.read_text(encoding="utf8"))
        return CompileResult(ok=True)


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.content = root / "content"
        self.content.mkdir()
        self.template = root / "main.typ"
        self.template.write_text("main", encoding="utf8")
        self.html_template = root / "main.html"
        self.html_template.write_text("<main>", encoding="utf8")
        self.renderer = FakeRenderer()
        self.converter = FakeConverter()
        self.html_converter = FakeConverter()
        self.compiler = FakeCompiler()
        self.packager = FakePackager()

    def write(self, name: str, text: str) -> None:
        (self.content / name).write_text(text, encoding="utf8")

    def file(self, name: str) -> File:
        return File(
            title=None,
            unresolved_path=UnresolvedPath(PurePath(name).with_suffix("")),
            resolved_path=ResolvedPath(self.content / name),
            parsing_error=None,
        )

    def builder(
        self,
        *files: File,
        handout: bool = True,
        html: bool = False,
        part_handouts: bool = True,
        variables: dict[str, Any] | None = None,
        links: dict[Path, str] | None = None,
    ) -> DeckBuilder:
        deck = Deck(name="deck", parts={PartName("p1"): Part(title=None, nodes=files)})
        return DeckBuilder(
            variables=variables or {},
            deck=deck,
            build_presentation=False,
            build_handout=handout,
            build_print=False,
            build_html=html,
            formats={
                Format.Typst: OutputFormat(
                    template=self.template,
                    fragment_suffix=".typ",
                    markdown_converter=self.converter,
                    compiler=self.compiler,
                    output_dir=self.root / "pdf",
                    artifact_suffix=".pdf",
                    output_suffix=".pdf",
                ),
                Format.Html: OutputFormat(
                    template=self.html_template,
                    fragment_suffix=".html",
                    markdown_converter=self.html_converter,
                    compiler=self.packager,
                    output_dir=self.root / "html",
                    artifact_suffix=".site",
                    output_suffix="",
                ),
            },
            build_dir=self.root / "build",
            dirs_to_link=(),
            basedirs=(self.content,),
            renderer=self.renderer,
            progress=NullProgress(),
            build_part_handouts=part_handouts,
            links=links,
            course_notes_pdf_dir=self.root / "pdf" / "course-notes",
        )


def _repo(tmp_path: Path) -> Repo:
    repo = Repo(tmp_path)
    repo.write("a.md", "A")
    repo.write("b.md", "B")
    return repo


def test_build_renders_converts_and_publishes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    assert repo.builder(repo.file("a.md"), repo.file("b.md")).build_deck()

    assert sorted(p.name for p in (tmp_path / "pdf").iterdir()) == [
        "deck-handout.pdf",
        "deck-p1-handout.pdf",
    ]
    # Two PDFs, each with its own build dir and so its own two fragments.
    assert len(repo.renderer.fragments) == 4
    assert len(repo.converter.converted) == 4


def test_build_without_part_handouts_only_publishes_the_whole_deck(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    builder = repo.builder(repo.file("a.md"), part_handouts=False)

    assert builder.output_paths() == [tmp_path / "pdf" / "deck-handout.pdf"]
    assert builder.build_deck()
    assert [p.name for p in (tmp_path / "pdf").iterdir()] == ["deck-handout.pdf"]


def test_failed_compile_publishes_nothing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    repo.compiler.ok = False

    assert not repo.builder(repo.file("a.md")).build_deck()

    assert not (tmp_path / "pdf").exists()


def test_rebuild_only_renders_changed_fragments(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files).build_deck()
    repo.renderer.fragments.clear()

    repo.write("a.md", "A, edited")
    builder = repo.builder(*files)
    planned = builder.plan()
    builder.build_deck()

    assert [(p.full_render, p.changed_fragments) for p in planned] == [
        (False, (repo.content / "a.md",))
    ] * 2
    # a.md re-rendered once per PDF, b.md not at all.
    assert len(repo.renderer.fragments) == 2
    assert all(p.name == "a.md.j2" for p in repo.renderer.fragments)


def test_converter_change_renders_everything(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files).build_deck()
    repo.renderer.fragments.clear()

    repo.converter.version = "2"
    builder = repo.builder(*files)
    planned = builder.plan()
    builder.build_deck()

    assert all(p.full_render for p in planned)
    assert len(repo.renderer.fragments) == 4


def test_variables_change_renders_everything(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files, variables={"company": "A"}).build_deck()
    repo.renderer.fragments.clear()

    builder = repo.builder(*files, variables={"company": "B"})
    planned = builder.plan()
    builder.build_deck()

    assert all(p.full_render for p in planned)
    assert len(repo.renderer.fragments) == 4
    rendered = tmp_path / "build" / "deck-handout" / "a.md"
    assert rendered.read_text(encoding="utf8") == "A{'company': 'B'}"


def test_main_template_gets_the_links_the_registry_has(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    pdf = tmp_path / "pdf"
    links = {
        pdf / "deck-handout.pdf": "handout-link",
        pdf / "course-notes" / "deck-course-notes.pdf": "notes-link",
    }

    assert repo.builder(repo.file("a.md"), links=links).build_deck()

    assert repo.renderer.links == {
        "deck-handout": {
            "self": "handout-link",
            "handout": "handout-link",
            "course_notes": "notes-link",
        },
        # No link of its own reserved.
        "deck-p1-handout": {"handout": "handout-link", "course_notes": "notes-link"},
    }


def test_a_links_change_is_planned_and_recorded(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = (repo.file("a.md"),)
    # Built before deckz recorded links, or without a registry: up to date.
    repo.builder(*files).build_deck()
    for record in (tmp_path / "build").glob("*/.links"):
        record.unlink()
    assert not any(p.links_changed for p in repo.builder(*files).plan())

    links = {tmp_path / "pdf" / "deck-p1-handout.pdf": "p1-link"}
    builder = repo.builder(*files, links=links)
    planned = builder.plan()
    builder.build_deck()

    assert [(p.name, p.links_changed) for p in planned] == [
        ("deck-handout", False),
        ("deck-p1-handout", True),
    ]
    assert not any(p.links_changed for p in repo.builder(*files, links=links).plan())


@mark.parametrize("failing", ["renderer", "converter"])
def test_a_failed_render_leaves_no_fragment_behind(
    tmp_path: Path, failing: str
) -> None:
    repo = _repo(tmp_path)
    repo.builder(repo.file("a.md"), part_handouts=False).build_deck()
    # Two fragments to render, an edited one and a new one: the first rendered
    # fails, whichever it is, before the second is.
    repo.write("a.md", "A, edited")
    repo.write("c.md", "C")
    files = (repo.file("a.md"), repo.file("c.md"))
    getattr(repo, failing).fail_next = True
    with raises((RenderError, DeckzError)):
        repo.builder(*files, part_handouts=False).build_deck()

    # Once the error is fixed, with no other change, the next build renders
    # and converts both: neither is taken as rendered.
    assert repo.builder(*files, part_handouts=False).build_deck()
    build_dir = tmp_path / "build" / "deck-handout"
    assert (build_dir / "a.typ").read_text(encoding="utf8") == "A, edited{}"
    assert (build_dir / "c.typ").read_text(encoding="utf8") == "C{}"


def test_a_missing_fragment_is_rendered_again(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files, part_handouts=False).build_deck()
    build_dir = tmp_path / "build" / "deck-handout"
    # E.g. a build killed between a fragment's copy and its conversion.
    (build_dir / "a.typ").unlink()
    repo.renderer.fragments.clear()

    builder = repo.builder(*files, part_handouts=False)
    [planned] = builder.plan()
    assert builder.build_deck()

    assert planned.changed_fragments == (repo.content / "a.md",)
    assert [p.name for p in repo.renderer.fragments] == ["a.md.j2"]
    assert (build_dir / "a.typ").read_text(encoding="utf8") == "A{}"


def test_a_changed_input_renders_the_fragments_reading_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    notebook = tmp_path / "notebook.ipynb"
    notebook.write_text("GPU", encoding="utf8")
    repo.renderer.reads["a"] = notebook
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files, part_handouts=False).build_deck()
    repo.renderer.fragments.clear()

    notebook.write_text("no GPU", encoding="utf8")
    builder = repo.builder(*files, part_handouts=False)
    [planned] = builder.plan()
    assert builder.build_deck()

    assert not planned.full_render
    assert planned.changed_fragments == (repo.content / "a.md",)
    assert [p.name for p in repo.renderer.fragments] == ["a.md.j2"]


def test_a_rebuild_with_no_change_renders_nothing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    notebook = tmp_path / "notebook.ipynb"
    notebook.write_text("GPU", encoding="utf8")
    repo.renderer.reads["a"] = notebook
    repo.renderer.reads["b"] = tmp_path / "no-such-file"
    repo.write("c.md", "C")
    files = (repo.file("a.md"), repo.file("b.md"), repo.file("c.md"))
    repo.builder(*files).build_deck()
    repo.renderer.fragments.clear()
    repo.converter.converted.clear()

    builder = repo.builder(*files)
    planned = builder.plan()
    assert builder.build_deck()

    assert not any(p.full_render or p.changed_fragments for p in planned)
    assert repo.renderer.fragments == []
    assert repo.converter.converted == []


def test_an_input_appearing_renders_the_fragment_again(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    translation = tmp_path / "notebook-en.ipynb"
    repo.renderer.reads["a"] = translation
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files, part_handouts=False).build_deck()
    repo.renderer.fragments.clear()

    translation.write_text("{}", encoding="utf8")
    assert repo.builder(*files, part_handouts=False).build_deck()

    assert [p.name for p in repo.renderer.fragments] == ["a.md.j2"]


def test_a_fragment_stops_depending_on_what_it_no_longer_reads(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    notebook = tmp_path / "notebook.ipynb"
    notebook.write_text("GPU", encoding="utf8")
    repo.renderer.reads["a"] = notebook
    file = repo.file("a.md")
    repo.builder(file, part_handouts=False).build_deck()

    del repo.renderer.reads["a"]
    repo.write("a.md", "A, edited")
    repo.builder(file, part_handouts=False).build_deck()
    repo.renderer.fragments.clear()
    notebook.write_text("no GPU", encoding="utf8")
    assert repo.builder(file, part_handouts=False).build_deck()

    assert repo.renderer.fragments == []


def test_a_build_dir_with_no_record_renders_every_fragment_once(
    tmp_path: Path,
) -> None:
    # A build dir from before the records: its fragments may be stale, and
    # nothing tells which.
    repo = _repo(tmp_path)
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files, part_handouts=False).build_deck()
    build_dir = tmp_path / "build" / "deck-handout"
    for record in build_dir.glob("*.inputs"):
        record.unlink()
    repo.renderer.fragments.clear()

    assert repo.builder(*files, part_handouts=False).build_deck()
    assert len(repo.renderer.fragments) == 2

    repo.renderer.fragments.clear()
    assert repo.builder(*files, part_handouts=False).build_deck()
    assert repo.renderer.fragments == []


def test_a_changed_fragment_killed_before_its_render_is_rendered_next(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    # The copy matches the source, the output is the old one, and no error
    # handler ran: only the missing record tells.
    repo = _repo(tmp_path)
    file = repo.file("a.md")
    repo.builder(file, part_handouts=False).build_deck()
    repo.write("a.md", "A, edited")

    def killed(*_: Any) -> None:
        raise SystemExit

    monkeypatch.setattr(deck_builder, "render_dependencies", killed)
    with raises(SystemExit):
        repo.builder(file, part_handouts=False).build_deck()
    monkeypatch.undo()

    assert repo.builder(file, part_handouts=False).build_deck()
    build_dir = tmp_path / "build" / "deck-handout"
    assert (build_dir / "a.typ").read_text(encoding="utf8") == "A, edited{}"


def test_a_failed_conversion_leaves_no_record(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    file = repo.file("a.md")
    repo.converter.fail_next = True

    with raises(DeckzError):
        repo.builder(file, part_handouts=False).build_deck()

    build_dir = tmp_path / "build" / "deck-handout"
    assert not list(build_dir.glob("*.inputs"))


def test_a_jinja_environment_change_renders_everything(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = (repo.file("a.md"), repo.file("b.md"))
    repo.builder(*files, part_handouts=False).build_deck()
    repo.renderer.fragments.clear()

    repo.renderer.environment_version = "2"
    builder = repo.builder(*files, part_handouts=False)
    [planned] = builder.plan()
    builder.build_deck()

    assert planned.full_render
    assert len(repo.renderer.fragments) == 2


def test_html_inlines_converted_fragments_and_publishes_a_directory(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)

    builder = repo.builder(
        repo.file("a.md"), repo.file("b.md"), handout=False, html=True
    )
    planned = builder.plan()
    assert builder.build_deck()

    assert [p.output_path for p in planned] == [tmp_path / "html" / "deck-html"]
    build_dir = tmp_path / "build" / "deck-html"
    assert len(list(build_dir.glob("*.html"))) == 3  # the page, two fragments
    assert not list(build_dir.glob("*.typ"))
    assert repo.html_converter.converted
    assert not repo.converter.converted
    index = (tmp_path / "html" / "deck-html" / "index.html").read_text(encoding="utf8")
    # The main template was rendered after the fragments it inlines.
    assert index.startswith("<main>")
    assert "A{}" in index
    assert "B{}" in index


def test_html_publishing_removes_stale_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    repo.builder(repo.file("a.md"), handout=False, html=True).build_deck()
    stale = tmp_path / "html" / "deck-html" / "img" / "old.png"
    stale.parent.mkdir()
    stale.write_bytes(b"")

    repo.builder(repo.file("a.md"), handout=False, html=True).build_deck()

    assert not stale.parent.exists()
    assert (tmp_path / "html" / "deck-html" / "index.html").is_file()


def test_html_without_its_format_is_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    deck = Deck(name="deck", parts={PartName("p1"): Part(title=None, nodes=())})

    with raises(ValueError, match="html"):
        DeckBuilder(
            variables={},
            deck=deck,
            build_presentation=False,
            build_handout=False,
            build_print=False,
            build_html=True,
            formats={},
            build_dir=tmp_path / "build",
            dirs_to_link=(),
            basedirs=(repo.content,),
            renderer=repo.renderer,
            progress=NullProgress(),
        )


def test_interrupt_does_not_wait_for_running_compilations(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    compiled: list[Path] = []
    threads: list[Thread] = []
    release = Event()
    finished = Event()

    def ctrl_c_during_compilation(file: Path) -> CompileResult:
        # Ctrl-C while this compilation still runs, the part's PDF still queued
        # behind it. Raised in this thread, it interrupts no wait of the main
        # one, as a signal that reaches the main thread just before its wait
        # blocks. Only once: should the queued one run, it must fail the test,
        # not interrupt the whole session.
        if not compiled:
            raise_signal(SIGINT)
        compiled.append(file)
        threads.append(current_thread())
        release.wait(timeout=30)
        finished.set()
        return CompileResult(ok=True)

    monkeypatch.setattr(repo.compiler, "compile", ctrl_c_during_compilation)
    # One thread, so that the part's PDF waits in the queue.
    monkeypatch.setattr(deck_builder, "cpu_count", lambda: 1)

    # A Ctrl-C landing while the main thread runs a finalizer (`__del__`) is
    # lost, Python can't raise from there: collect beforehand the garbage
    # earlier tests left, and start no collection meanwhile.
    gc.collect()
    gc.disable()
    try:
        with raises(KeyboardInterrupt):
            repo.builder(repo.file("a.md")).build_deck()
    finally:
        gc.enable()

    # Raised without waiting for the running compilation, which the CLI then
    # stops, and without starting the queued one.
    assert not finished.is_set()
    release.set()
    # The pool's thread ends once nothing is left in its queue.
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()
    assert len(compiled) == 1

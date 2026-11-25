import json
from pathlib import Path

from fastapi.testclient import TestClient
from pytest import raises
from studioz.sources import ChangedOnDiskError, material, read, save, source

ORIGIN = {"Origin": "http://localhost:8421"}
FILES = "/espaces/demo/fichiers"


def _content(workspace: Path) -> Path:
    path = workspace / "content" / "greeting" / "hello.md"
    path.parent.mkdir(parents=True)
    path.write_text("Intro\n# Hello\n\nText\n", encoding="utf8")
    return path


def test_only_the_material_is_editable(workspace: Path) -> None:
    hello = _content(workspace)
    (workspace / ".git-notes.md").write_text("x", encoding="utf8")
    (workspace / "dodo.py").write_text("x", encoding="utf8")

    assert source(workspace, "content/greeting/hello.md") == hello
    assert source(workspace, "client/abc/deck.yml") is not None
    for file in (
        "",
        "dodo.py",
        ".git-notes.md",
        ".git/HEAD",
        "content/missing.md",
        "../repo/client/abc/deck.yml",
        str(hello),
    ):
        assert source(workspace, file) is None, file


def test_python_only_in_the_videos_scenes(workspace: Path) -> None:
    scene = workspace / "figures" / "scenes" / "nn" / "demo.py"
    scene.parent.mkdir(parents=True)
    scene.write_text("class Demo: ...\n", encoding="utf8")
    (workspace / "dodo.py").write_text("x", encoding="utf8")
    scenes = Path("figures/scenes")

    assert source(workspace, "figures/scenes/nn/demo.py", scenes) == scene
    assert source(workspace, "figures/scenes/nn/demo.py") is None
    assert source(workspace, "dodo.py", scenes) is None
    assert source(workspace, "figures/scenes/../../dodo.py", scenes) is None


def test_a_save_names_the_version_it_replaces(workspace: Path) -> None:
    hello = _content(workspace)
    text, version = read(hello)

    new = save(hello, text + "More\n", version)

    assert hello.read_text(encoding="utf8").endswith("Text\nMore\n")
    assert read(hello)[1] == new != version
    with raises(ChangedOnDiskError) as error:
        save(hello, "stale", version)
    assert error.value.version == new
    assert hello.read_text(encoding="utf8").endswith("More\n")
    # The temporary file is gone.
    assert [p.name for p in hello.parent.iterdir()] == ["hello.md"]


def test_a_save_keeps_the_files_line_endings(workspace: Path) -> None:
    hello = _content(workspace)
    # As a browser posts the editor's text: with CRLF line endings.
    save(hello, "# Hello\r\n\r\nText\r\n", read(hello)[1])
    assert hello.read_bytes() == b"# Hello\n\nText\n"

    hello.write_bytes(b"# Hello\r\nText\r\n")
    save(hello, "# Hello\nMore\n", read(hello)[1])
    assert hello.read_bytes() == b"# Hello\r\nMore\r\n"


def test_open_then_save(client: TestClient, workspace: Path) -> None:
    hello = _content(workspace)

    opened = client.get(f"{FILES}/content/greeting/hello.md").json()
    assert opened["text"] == "Intro\n# Hello\n\nText\n"

    saved = client.post(
        f"{FILES}/content/greeting/hello.md",
        data={"text": "# Bonjour\n", "version": opened["version"]},
        headers=ORIGIN,
    )
    assert saved.status_code == 200
    assert hello.read_text(encoding="utf8") == "# Bonjour\n"

    conflict = client.post(
        f"{FILES}/content/greeting/hello.md",
        data={"text": "# Stale\n", "version": opened["version"]},
        headers=ORIGIN,
    )
    assert conflict.status_code == 409
    assert conflict.json() == {"version": saved.json()["version"]}
    assert hello.read_text(encoding="utf8") == "# Bonjour\n"

    emptied = client.post(
        f"{FILES}/content/greeting/hello.md",
        data={"text": "", "version": saved.json()["version"]},
        headers=ORIGIN,
    )
    assert emptied.status_code == 200
    assert hello.read_text(encoding="utf8") == ""


def test_refused_files(client: TestClient, workspace: Path) -> None:
    assert client.get(f"{FILES}/dodo.py").status_code == 404
    assert client.get(f"{FILES}/.git/HEAD").status_code == 404
    response = client.post(
        f"{FILES}/.gitignore", data={"text": "", "version": "x"}, headers=ORIGIN
    )
    assert response.status_code == 404
    # A change from another site is refused before anything else.
    response = client.post(
        f"{FILES}/client/abc/deck.yml", data={"text": "", "version": "x"}
    )
    assert response.status_code == 403


def test_frames_from_what_the_build_recorded(
    client: TestClient, workspace: Path
) -> None:
    _content(workspace)
    url = "/espaces/demo/formations/client/abc/cadres"
    assert client.get(url).json()["frames"] == []
    assert "build" in client.get(url).json()["error"]

    deck = workspace / "client" / "abc"
    build = deck / ".build" / "abc-handout"
    fragment = build / "greeting" / "hello.md"
    fragment.parent.mkdir(parents=True)
    fragment.write_text("Intro\n# Hello\n\nText\n", encoding="utf8")
    (build / "abc-handout.typ").write_text("", encoding="utf8")
    (build / "abc-handout.pdf").write_bytes(b"%PDF-1.4")
    (deck / "pdf").mkdir()
    (deck / "pdf" / "abc-handout.pdf").write_bytes(b"%PDF-1.4")
    markers = {"deckz-frame": [{"fragment": str(fragment), "index": 0, "page": 3}]}
    (build / "abc-handout.markers.json").write_text(json.dumps(markers), "utf8")

    hello = {"title": "Hello", "file": "content/greeting/hello.md", "line": 2}
    assert client.get(url).json() == {"frames": [{"page": 3, **hello}]}


def test_the_content_and_deck_files_are_listed(
    client: TestClient, workspace: Path
) -> None:
    _content(workspace)
    deck = workspace / "client" / "abc"
    for file in (
        "content/greeting/greeting.yml",
        "content/greeting/plot.py",
        "content/.draft/x.md",
        "content/greeting/.hello.md.swp.md",
        "client/abc/content/local.md",
        "client/abc/.build/x.md",
        "docs/guide.md",
    ):
        path = workspace / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf8")
    # A deck inside another's directory: each file once.
    (deck / "short").mkdir()
    (deck / "short" / "deck.yml").write_text("name: short\n", encoding="utf8")
    expected = [
        "client/abc/content/local.md",
        "client/abc/deck.yml",
        "client/abc/short/deck.yml",
        "content/greeting/greeting.yml",
        "content/greeting/hello.md",
    ]

    decks = ["client/abc", "client/abc/short"]
    assert material(workspace, Path("content"), decks) == expected
    assert client.get(FILES).json() == {"content": "content", "files": expected}
    # Each is one the editor opens.
    for file in expected:
        assert client.get(f"{FILES}/{file}").status_code == 200, file


def test_the_workspace_page_opens_a_file(client: TestClient, workspace: Path) -> None:
    _content(workspace)

    page = client.get(
        "/espaces/demo", params={"fichier": "content/greeting/hello.md"}
    ).text

    assert 'data-file="content/greeting/hello.md"' in page
    assert 'id="editor-pane"' in page
    assert 'data-file=""' in client.get("/espaces/demo").text

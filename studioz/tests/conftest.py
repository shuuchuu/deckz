import subprocess
from os import environ
from pathlib import Path
from typing import Any

import platformdirs
from fastapi.testclient import TestClient
from pytest import fixture
from studioz.app import create_app
from studioz.memory import Memory


@fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: Any, tmp_path_factory: Any) -> None:
    # As in deckz's tests: neither the developer's configuration nor a git
    # hook's GIT_* variables (deckz's pre-commit runs the tests) may reach
    # the test's repository.
    user_dir = tmp_path / "isolated-user-config"
    monkeypatch.setattr(platformdirs, "user_config_dir", lambda *_, **__: str(user_dir))
    for name in [n for n in environ if n.startswith(("DECKZ_", "GIT_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    # Nor the developer's own git configuration, and the code under test
    # commits (a rebase, a baseline): CI's container has no identity, and git
    # can't make one up from its hostname.
    config = tmp_path_factory.mktemp("git") / "config"
    config.write_text(
        "[user]\n\tname = test\n\temail = test@example.com\n\tuseConfigOnly = true\n",
        encoding="utf8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    # Nor the machine's memory: a loaded machine would hold the jobs back.
    plenty = Memory(64 << 30, 32 << 30)
    monkeypatch.setattr("studioz.memory.read", lambda *_: plenty)
    # Nor the machine's sandbox: CI's runner may lack bubblewrap.
    monkeypatch.setattr("studioz.agent.sandbox_problem", lambda: "")
    # Nor a page opening: it would fetch and fast-forward in the background
    # (`studioz.updates`), which its own tests do in the foreground.
    monkeypatch.setattr("studioz.app._fetch_soon", lambda _: None)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(cwd),
            "-c",
            "user.name=test",
            "-c",
            "user.email=t@e.com",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@fixture
def repository(tmp_path: Path) -> Path:
    main = tmp_path / "repo"
    _git(tmp_path, "init", "-b", "main", str(main))
    (main / ".gitignore").write_text("/.run/\n", encoding="utf8")
    (main / "deckz.yml").write_text("{}\n", encoding="utf8")
    deck = main / "client" / "abc"
    deck.mkdir(parents=True)
    (deck / "deck.yml").write_text("name: abc\n", encoding="utf8")
    _git(main, "add", "-A")
    _git(main, "commit", "-m", "Initial")
    return main


@fixture
def client(repository: Path) -> TestClient:
    return TestClient(create_app(repository), base_url="http://localhost:8421")


@fixture
def workspace(repository: Path, monkeypatch: Any) -> Path:
    """The workspace `demo`, created without `deckz setup`.

    Returns:
        Its path.
    """
    monkeypatch.setattr("studioz.workspaces.setup", lambda *_, **__: [])
    client = TestClient(create_app(repository), base_url="http://localhost:8421")
    client.post(
        "/espaces", data={"name": "demo"}, headers={"Origin": "http://localhost:8421"}
    )
    return repository.parent / "repo--demo"

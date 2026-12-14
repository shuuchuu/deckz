import json
import subprocess
from pathlib import Path
from typing import Any

from pytest import MonkeyPatch, raises

from deckz.exceptions import LabPublishRefusedError, RemoteError
from deckz.labs.publishing import _published_notebooks, publish

ID_PATTERN = r"[a-z0-9]+(-[a-z0-9]+)*"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(cwd),
            "-c",
            "user.name=test",
            "-c",
            "user.email=t@example.com",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _write_notebook(path: Path, lab_id: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {"shuuchuu": {"id": lab_id}} if lab_id else {}
    path.write_text(json.dumps({"cells": [], "metadata": metadata, "nbformat": 4}))


def _make_repos(tmp_path: Path) -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    _git(tmp_path, "init", "-b", "main", str(work))
    _write_notebook(
        work / "labs" / "notebooks" / "topic" / "demo-fr.ipynb", "topic-demo-fr"
    )
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "Add demo notebook")
    _git(work, "remote", "add", "labs", str(remote))
    return remote, work


def _publish(work: Path, *, break_published_links: bool = False) -> bool:
    return publish(
        work,
        work / "labs" / "notebooks",
        id_metadata_key="shuuchuu.id",
        id_pattern=ID_PATTERN,
        remote="labs",
        branch="main",
        break_published_links=break_published_links,
    )


def test_publish_first_time_pushes_a_parentless_commit(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)

    published = _publish(work)

    assert published is True
    log = _git(work, "log", "--oneline", "labs/main").strip()
    assert len(log.splitlines()) == 1
    names = _git(work, "ls-tree", "-r", "--name-only", "labs/main").split()
    assert names == ["topic-demo-fr.ipynb"]


def test_publish_again_without_changes_is_a_noop(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _publish(work)

    published = _publish(work)

    assert published is False


def test_publish_refuses_uncommitted_changes(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    (work / "labs" / "notebooks" / "topic" / "demo-fr.ipynb").write_text("{}")

    with raises(LabPublishRefusedError):
        _publish(work)


def test_publish_refuses_invalid_id(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _write_notebook(
        work / "labs" / "notebooks" / "topic" / "bad-fr.ipynb", "Not Valid!"
    )
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "Add invalid notebook")

    with raises(LabPublishRefusedError):
        _publish(work)


def test_publish_refuses_to_drop_published_links(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _publish(work)
    (work / "labs" / "notebooks" / "topic" / "demo-fr.ipynb").unlink()
    _write_notebook(
        work / "labs" / "notebooks" / "topic" / "other-fr.ipynb", "topic-other-fr"
    )
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "Rename notebook")

    with raises(LabPublishRefusedError):
        _publish(work)

    published = _publish(work, break_published_links=True)
    assert published is True
    names = _git(work, "ls-tree", "-r", "--name-only", "labs/main").split()
    assert names == ["topic-other-fr.ipynb"]


def test_publish_refuses_a_notebook_holding_a_token(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    notebook = work / "labs" / "notebooks" / "topic" / "demo-fr.ipynb"
    content = json.loads(notebook.read_text())
    token = "ghp_" + "A1b2" * 9
    content["cells"] = [{"cell_type": "code", "source": f'Github("{token}")'}]
    notebook.write_text(json.dumps(content))
    _git(work, "commit", "-am", "Leak a token")

    with raises(LabPublishRefusedError, match="looks like a credential"):
        _publish(work)


def _publish_with_files(work: Path, *, break_published_links: bool = False) -> bool:
    return publish(
        work,
        work / "labs" / "notebooks",
        published_dir=work / "labs" / "published",
        id_metadata_key="shuuchuu.id",
        id_pattern=ID_PATTERN,
        remote="labs",
        branch="main",
        break_published_links=break_published_links,
    )


def _commit_published_files(work: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = work / "labs" / "published" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "Add published files")


def test_publish_adds_the_published_files_at_their_paths(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _commit_published_files(
        work, {"README.md": "# Labs\n", ".devcontainer/devcontainer.json": "{}\n"}
    )

    assert _publish_with_files(work) is True

    names = _git(work, "ls-tree", "-r", "--name-only", "labs/main").split()
    assert names == [
        ".devcontainer/devcontainer.json",
        "README.md",
        "topic-demo-fr.ipynb",
    ]
    readme = _git(work, "show", "labs/main:README.md")
    assert readme == "# Labs\n"
    assert _publish_with_files(work) is False


def test_publish_drops_a_published_file_freely(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _commit_published_files(work, {"README.md": "# Labs\n"})
    _publish_with_files(work)
    _git(work, "rm", "-q", "labs/published/README.md")
    _git(work, "commit", "-m", "Drop the README")

    assert _publish_with_files(work) is True

    names = _git(work, "ls-tree", "-r", "--name-only", "labs/main").split()
    assert names == ["topic-demo-fr.ipynb"]


def test_publish_refuses_uncommitted_published_files(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _commit_published_files(work, {"README.md": "# Labs\n"})
    (work / "labs" / "published" / "README.md").write_text("# Changed\n")

    with raises(LabPublishRefusedError, match="labs/published"):
        _publish_with_files(work)


def test_publish_refuses_a_notebook_among_the_published_files(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _commit_published_files(work, {"stray.ipynb": "{}"})

    with raises(LabPublishRefusedError, match=r"stray\.ipynb"):
        _publish_with_files(work)


def test_publish_sends_the_files_to_their_own_remote(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    files_remote = tmp_path / "files.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(files_remote))
    _git(work, "remote", "add", "codespace", str(files_remote))
    _commit_published_files(work, {".devcontainer/devcontainer.json": "{}\n"})

    def publish_both() -> bool:
        return publish(
            work,
            work / "labs" / "notebooks",
            published_dir=work / "labs" / "published",
            id_metadata_key="shuuchuu.id",
            id_pattern=ID_PATTERN,
            remote="labs",
            branch="main",
            files_remote="codespace",
        )

    assert publish_both() is True

    notebooks = _git(work, "ls-tree", "-r", "--name-only", "labs/main").split()
    files = _git(work, "ls-tree", "-r", "--name-only", "codespace/main").split()
    assert notebooks == ["topic-demo-fr.ipynb"]
    assert files == [".devcontainer/devcontainer.json"]
    assert publish_both() is False


def test_publish_command_refuses_a_notebook_with_check_problems(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    import platformdirs

    from deckz.cli import main

    monkeypatch.setattr(platformdirs, "user_config_dir", lambda _: str(tmp_path))
    remote, work = _make_repos(tmp_path)

    with raises(SystemExit) as exc_info:
        main(("labs", "publish", "--workdir", str(work)))

    assert exc_info.value.code == 1
    assert "problems in HEAD's notebooks" in caplog.text
    assert "lab-pairs: labs/notebooks/topic/demo-en.ipynb: missing" in caplog.text
    assert not _git(remote, "branch", "--list")

    main(("labs", "publish", "--skip-checks", "--workdir", str(work)))

    assert _git(remote, "ls-tree", "--name-only", "main") == "topic-demo-fr.ipynb\n"


def test_publish_names_an_unreachable_remote(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _git(work, "remote", "set-url", "labs", str(tmp_path / "nowhere.git"))

    with raises(RemoteError, match=r"can't reach labs: .*nowhere\.git"):
        _publish(work)


def test_publish_gives_git_s_reason_for_a_refused_push(tmp_path: Path) -> None:
    remote, work = _make_repos(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'Permission denied to you' >&2\nexit 1\n")
    hook.chmod(0o755)

    with raises(RemoteError, match=r"can't push to labs: .*Permission denied to you"):
        _publish(work)


def test_publish_command_names_a_missing_remote_and_its_fix(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    import platformdirs

    from deckz.cli import main

    monkeypatch.setattr(platformdirs, "user_config_dir", lambda _: str(tmp_path))
    _remote, work = _make_repos(tmp_path)
    _git(work, "remote", "remove", "labs")
    (work / "deckz.yml").write_text(
        "setup:\n  remotes:\n    labs: git@example.com:owner/labs.git\n"
    )

    with raises(SystemExit) as exc_info:
        main(("labs", "publish", "--skip-checks", "--workdir", str(work)))

    assert exc_info.value.code == 1
    assert (
        "no `labs` remote in this clone: `deckz setup` adds it "
        "(`git remote add labs git@example.com:owner/labs.git`)"
    ) in caplog.text


def _with_origin(tmp_path: Path, work: Path) -> Path:
    # `work`'s main tracks an `origin`, as a clone's does.
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "--quiet", "-u", "origin", "main")
    return origin


def _commit_notebook(work: Path, text: str, message: str) -> None:
    notebook = work / "labs" / "notebooks" / "topic" / "demo-fr.ipynb"
    content = json.loads(notebook.read_text())
    content["cells"] = [{"cell_type": "markdown", "metadata": {}, "source": [text]}]
    notebook.write_text(json.dumps(content))
    _git(work, "commit", "-qam", message)


def _published_cell(work: Path) -> str:
    text = _git(work, "show", "labs/main:topic-demo-fr.ipynb")
    return json.loads(text)["cells"][0]["source"][0]


def test_publish_command_publishes_the_upstream_s_notebooks_from_a_stale_worktree(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import platformdirs

    from deckz.cli import main

    monkeypatch.setattr(platformdirs, "user_config_dir", lambda _: str(tmp_path))
    _remote, work = _make_repos(tmp_path)
    _with_origin(tmp_path, work)
    stale = tmp_path / "work--stale"
    _git(work, "worktree", "add", "-q", "-b", "ws/stale", str(stale))
    _commit_notebook(work, "newer", "Improve the demo")
    _git(work, "push", "--quiet", "origin", "main")

    main(("labs", "publish", "--skip-checks", "--workdir", str(stale)))

    assert _published_cell(work) == "newer"


def test_publish_command_refuses_lab_commits_not_pushed(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    import platformdirs

    from deckz.cli import main

    monkeypatch.setattr(platformdirs, "user_config_dir", lambda _: str(tmp_path))
    remote, work = _make_repos(tmp_path)
    _with_origin(tmp_path, work)
    _commit_notebook(work, "local", "Improve the demo, not pushed")

    with raises(SystemExit) as exc_info:
        main(("labs", "publish", "--skip-checks", "--workdir", str(work)))

    assert exc_info.value.code == 1
    assert "aren't on origin/main yet" in caplog.text
    assert "Improve the demo, not pushed" in caplog.text
    assert not _git(remote, "branch", "--list")


def test_publish_refuses_to_replace_a_version_the_source_s_history_lacks(
    tmp_path: Path,
) -> None:
    _remote, work = _make_repos(tmp_path)
    base = _git(work, "rev-parse", "HEAD").strip()
    # Someone publishes a commit that never reaches the source's history.
    _commit_notebook(work, "unpushed", "Improve the demo elsewhere")
    _publish(work)

    def publish_base(*, replace_unknown: bool = False) -> bool:
        return publish(
            work,
            work / "labs" / "notebooks",
            id_metadata_key="shuuchuu.id",
            id_pattern=ID_PATTERN,
            remote="labs",
            branch="main",
            replace_unknown=replace_unknown,
            source=base,
            source_name="origin/main",
        )

    _git(work, "reset", "-q", "--hard", base)
    _git(work, "reflog", "expire", "--expire=now", "--all")
    with raises(
        LabPublishRefusedError,
        match=r"published version of topic-demo-fr\.ipynb isn't in origin/main's",
    ):
        publish_base()

    assert publish_base(replace_unknown=True) is True


def test_publish_replaces_an_older_published_version(tmp_path: Path) -> None:
    _remote, work = _make_repos(tmp_path)
    _publish(work)
    _commit_notebook(work, "newer", "Improve the demo")

    assert _publish(work) is True
    assert _published_cell(work) == "newer"


def test_publish_command_checks_the_upstream_s_notebooks_when_they_differ(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    import platformdirs

    from deckz.cli import main

    monkeypatch.setattr(platformdirs, "user_config_dir", lambda _: str(tmp_path))
    remote, work = _make_repos(tmp_path)
    _with_origin(tmp_path, work)
    stale = tmp_path / "work--stale"
    _git(work, "worktree", "add", "-q", "-b", "ws/stale", str(stale))
    _commit_notebook(work, "newer", "Improve the demo")
    _git(work, "push", "--quiet", "origin", "main")

    with raises(SystemExit) as exc_info:
        main(("labs", "publish", "--workdir", str(stale)))

    assert exc_info.value.code == 1
    assert "problems in origin/main's notebooks" in caplog.text
    assert "lab-pairs: labs/notebooks/topic/demo-en.ipynb: missing" in caplog.text
    assert (stale / ".check" / "upstream" / "labs").is_dir()
    assert not _git(remote, "branch", "--list")


def test_the_notebooks_are_read_by_a_single_git_process(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _, work = _make_repos(tmp_path)
    for number in range(5):
        _write_notebook(
            work / "labs" / "notebooks" / "topic" / f"demo-{number}-fr.ipynb",
            f"topic-demo-{number}-fr",
        )
    # Two notebooks of the same content share a blob.
    copy = work / "labs" / "notebooks" / "topic" / "copy-fr.ipynb"
    _write_notebook(copy, "topic-demo-0-fr")
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "Add notebooks")
    commands = []
    real = subprocess.run

    def run(command: list[str], **kwargs: Any) -> Any:
        commands.append(command)
        return real(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)

    with raises(LabPublishRefusedError, match="ID topic-demo-0-fr also in"):
        _published_notebooks(
            work,
            work / "labs" / "notebooks",
            id_metadata_key="shuuchuu.id",
            id_pattern=ID_PATTERN,
        )

    assert len([c for c in commands if "cat-file" in c]) == 1


def test_publish_refuses_a_notebook_git_can_t_read(tmp_path: Path) -> None:
    _, work = _make_repos(tmp_path)
    sha = _git(work, "rev-parse", "HEAD:labs/notebooks/topic/demo-fr.ipynb").strip()
    (work / ".git" / "objects" / sha[:2] / sha[2:]).unlink()

    with raises(LabPublishRefusedError, match="git can't read it"):
        _published_notebooks(
            work,
            work / "labs" / "notebooks",
            id_metadata_key="shuuchuu.id",
            id_pattern=ID_PATTERN,
        )

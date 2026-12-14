from os.path import relpath
from pathlib import Path
from shutil import copytree
from subprocess import run
from typing import Any

from pygit2 import init_repository
from pytest import fixture, raises

from deckz.cli import main
from deckz.configuring.settings import GlobalSettings
from deckz.setting_up import Status, deckz_checkout, incomplete, setup

_SETUP = """
setup:
  requires:
    - command: git
      why: the tests
    - command: no-such-command-deckz
      why: a missing tool
      install: apt install no-such-package
  steps:
    - name: make the marker
      run: [python3, -c, "open('marker', 'w').close()"]
      creates: marker
  remotes:
    labs: git@example.com:owner/labs.git
"""


@fixture
def repo(tmp_path: Path, monkeypatch: Any) -> Path:
    root = tmp_path / "repo"
    copytree(Path(__file__).parent / "test_cli", root)
    (root / "user-variables.yml").unlink()
    with (root / "deckz.yml").open("a", encoding="utf8") as deckz_yml:
        deckz_yml.write(_SETUP)
    init_repository(str(root))
    monkeypatch.chdir(root)
    return root


def _by_name(repo: Path, **kwargs: Any) -> dict[str, Any]:
    return {item.name: item for item in setup(GlobalSettings.from_yaml(repo), **kwargs)}


def test_check_reports_and_changes_nothing(repo: Path) -> None:
    items = _by_name(repo, check=True)

    assert items["git"].status is Status.OK
    assert items["no-such-command-deckz"].status is Status.MISSING
    assert "apt install no-such-package" in items["no-such-command-deckz"].detail
    assert items["git hooks"].status is Status.MISSING
    assert items["make the marker"].status is Status.MISSING
    assert items["remote labs"].status is Status.MISSING
    assert "git remote add labs git@example.com:owner/labs.git" in (
        items["remote labs"].detail
    )
    assert items["videos"].status is Status.OK
    assert not (repo / "marker").exists()
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_setup_drops_the_builds_set_aside_for_too_long(repo: Path) -> None:
    from os import utime

    entry = repo / ".git" / "deckz" / "renders" / "s"
    (entry / "fig.svg.stamp").parent.mkdir(parents=True)
    (entry / "fig.svg").write_text("<svg/>", encoding="utf8")
    (entry / "fig.svg.stamp").write_text("s\n", encoding="utf8")

    assert _by_name(repo, check=True)["builds set aside"].status is Status.OK
    assert _by_name(repo)["builds set aside"].status is Status.OK
    utime(entry, (0, 0))
    assert _by_name(repo, check=True)["builds set aside"].status is Status.OK
    assert entry.exists()
    assert _by_name(repo)["builds set aside"].status is Status.DONE
    assert not entry.exists()


def test_setup_installs_the_hooks_and_runs_the_steps_once(repo: Path) -> None:
    first = _by_name(repo)

    assert first["git hooks"].status is Status.DONE
    assert first["make the marker"].status is Status.DONE
    assert (repo / "marker").exists()
    assert (repo / ".git" / "hooks" / "pre-commit").exists()

    second = _by_name(repo)

    assert second["git hooks"].status is Status.OK
    assert second["make the marker"].status is Status.OK
    # A tool a person must install stays missing, for every checkout alike.
    assert incomplete(second.values())
    assert not incomplete(second.values(), shared=False)


def test_setup_adds_a_missing_remote_and_keeps_one_there(repo: Path) -> None:
    first = _by_name(repo)

    assert first["remote labs"].status is Status.DONE
    assert _remote_url(repo, "labs") == "git@example.com:owner/labs.git"

    run(
        ["git", "-C", str(repo), "remote", "set-url", "labs", "https://x/labs.git"],
        check=True,
    )
    second = _by_name(repo)

    assert second["remote labs"].status is Status.OK
    assert _remote_url(repo, "labs") == "https://x/labs.git"


def _remote_url(repo: Path, name: str) -> str:
    return run(
        ["git", "-C", str(repo), "remote", "get-url", name],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_a_failing_step_reports_its_output(repo: Path) -> None:
    deckz_yml = repo / "deckz.yml"
    deckz_yml.write_text(
        deckz_yml.read_text(encoding="utf8").replace(
            "open('marker', 'w').close()", "raise SystemExit('broken step')"
        ),
        encoding="utf8",
    )

    item = _by_name(repo)["make the marker"]

    assert item.status is Status.FAILED
    assert "broken step" in item.detail


def test_setup_command_exits_1_while_something_is_missing(
    repo: Path, capsys: Any
) -> None:
    with raises(SystemExit) as exc_info:
        main(("setup",))

    assert exc_info.value.code == 1
    output = capsys.readouterr().out
    assert "missing no-such-command-deckz" in output
    assert "done    git hooks" in output


def _git(cwd: Path, *args: str) -> None:
    run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@fixture
def deckz_clone(tmp_path: Path) -> tuple[Path, Path]:
    # A clone of a deckz "upstream", and a second clone pushing to it.
    upstream = tmp_path / "upstream.git"
    _git(tmp_path, "init", "--bare", "--initial-branch=main", str(upstream))
    pusher = tmp_path / "pusher"
    _git(tmp_path, "clone", str(upstream), str(pusher))
    _git(pusher, "commit", "--allow-empty", "-m", "first")
    _git(pusher, "push", "origin", "HEAD:main")
    clone = tmp_path / "deckz"
    _git(tmp_path, "clone", str(upstream), str(clone))
    return clone, pusher


def test_an_up_to_date_deckz_checkout_is_ok(
    repo: Path, deckz_clone: tuple[Path, Path]
) -> None:
    clone, _ = deckz_clone

    item = deckz_checkout(GlobalSettings.from_yaml(repo), clone)

    assert item.status is Status.OK


def test_a_deckz_checkout_behind_its_upstream_is_missing(
    repo: Path, deckz_clone: tuple[Path, Path]
) -> None:
    clone, pusher = deckz_clone
    for message in ("fix", "another fix"):
        _git(pusher, "commit", "--allow-empty", "-m", message)
    _git(pusher, "push", "origin", "HEAD:main")

    item = deckz_checkout(GlobalSettings.from_yaml(repo), clone)

    # Seen through the fetch: the clone itself never fetched these commits.
    assert item.status is Status.MISSING
    assert "2 commits behind origin/main" in item.detail
    assert f"`git -C {relpath(clone, repo)} pull`" in item.detail


def test_a_deckz_branch_with_no_upstream_is_ok(
    repo: Path, deckz_clone: tuple[Path, Path]
) -> None:
    clone, _ = deckz_clone
    _git(clone, "switch", "--create", "topic")

    item = deckz_checkout(GlobalSettings.from_yaml(repo), clone)

    assert item.status is Status.OK


def _with_datasets(repo: Path, clone: Path) -> GlobalSettings:
    from deckz.configuring.settings import (
        CourseNotesCodeSettings,
        CourseNotesSettings,
        DatasetsSettings,
    )

    datasets = DatasetsSettings(url="https://example.com/datasets", path=str(clone))
    return GlobalSettings.from_yaml(repo).model_copy(
        update={
            "course_notes": CourseNotesSettings(
                code=CourseNotesCodeSettings(datasets=datasets)
            )
        }
    )


def test_a_missing_datasets_clone_says_how_to_clone_it(repo: Path) -> None:
    from deckz.setting_up import datasets_checkout

    item = datasets_checkout(_with_datasets(repo, repo.parent / "datasets"))

    assert item is not None
    assert item.status is Status.MISSING
    assert item.shared  # It doesn't stop a worktree being made.
    assert "`git clone https://example.com/datasets ../datasets`" in item.detail


def test_a_datasets_clone_behind_its_upstream_is_missing(
    repo: Path, deckz_clone: tuple[Path, Path]
) -> None:
    from deckz.setting_up import datasets_checkout

    clone, pusher = deckz_clone
    _git(pusher, "commit", "--allow-empty", "-m", "new data")
    _git(pusher, "push", "origin", "HEAD:main")

    item = datasets_checkout(_with_datasets(repo, clone))

    assert item is not None
    assert item.status is Status.MISSING
    assert "1 commit behind origin/main" in item.detail
    assert "may lack data sets the course notes link to" in item.detail


def test_no_datasets_item_without_datasets(repo: Path) -> None:
    assert "datasets" not in _by_name(repo, check=True)


def _steps(repo: Path, *entries: dict[str, Any], **kwargs: Any) -> list[Any]:
    from deckz.configuring.settings import SetupSettings, SetupStep
    from deckz.setting_up import steps

    settings = GlobalSettings.from_yaml(repo)
    settings = settings.model_copy(
        update={"setup": SetupSettings(steps=tuple(SetupStep(**e) for e in entries))}
    )
    return [item.status for item in steps(settings, **kwargs)]


_MARK = ("python3", "-c", "open('marker', 'w').close()")
_PASS = ("python3", "-c", "pass")
_FAIL = ("python3", "-c", "raise SystemExit(1)")


def test_a_step_s_check_tells_whether_it_is_done(repo: Path) -> None:
    done = {"name": "done", "run": _MARK, "check": _PASS}
    to_do = {"name": "to do", "run": _MARK, "check": _FAIL}

    assert _steps(repo, done, to_do, check=True, force=False) == [
        Status.OK,
        Status.MISSING,
    ]
    assert not (repo / "marker").exists()
    assert _steps(repo, done, check=False, force=False) == [Status.OK]
    assert not (repo / "marker").exists()
    assert _steps(repo, to_do, check=False, force=False) == [Status.DONE]
    assert (repo / "marker").exists()
    assert _steps(repo, done, check=False, force=True) == [Status.DONE]


def test_a_step_is_done_only_when_its_creates_and_check_both_hold(repo: Path) -> None:
    (repo / "made").mkdir()
    both = {"name": "both", "run": _MARK, "creates": "made", "check": _FAIL}
    absent = {"name": "absent", "run": _MARK, "check": ("no-such-command-deckz",)}

    assert _steps(repo, both, absent, check=True, force=False) == [
        Status.MISSING,
        Status.MISSING,
    ]


def test_check_says_a_step_without_creates_nor_check_can_t_tell(repo: Path) -> None:
    from deckz.configuring.settings import SetupSettings, SetupStep
    from deckz.setting_up import steps

    settings = GlobalSettings.from_yaml(repo).model_copy(
        update={"setup": SetupSettings(steps=(SetupStep(name="sync", run=_MARK),))}
    )

    (item,) = steps(settings, check=True, force=False)

    assert item.status is Status.MISSING
    assert "no `creates` nor `check`" in item.detail


def _expect_user_variables(repo: Path) -> None:
    with (repo / "deckz.yml").open("a", encoding="utf8") as deckz_yml:
        deckz_yml.write(
            "ci:\n  user_variables:\n    trainer_name: Formateur CI\n"
            "    trainer_email: ci@example.com\n"
        )


def test_no_variables_item_when_the_repository_expects_none(repo: Path) -> None:
    assert "your variables" not in _by_name(repo, check=True)


def test_setup_writes_the_missing_user_variables_as_an_example(repo: Path) -> None:
    from deckz.configuring.settings import default_user_config_dir

    _expect_user_variables(repo)
    user_dir = default_user_config_dir()
    user_dir.mkdir(parents=True)
    (user_dir / "variables.yml").write_text("trainer_name: Me\n", encoding="utf8")

    checked = _by_name(repo, check=True)["your variables"]
    assert checked.status is Status.MISSING
    assert "lacks trainer_email" in checked.detail
    example = user_dir / "variables.yml.example"
    assert not example.exists()

    item = _by_name(repo)["your variables"]
    assert item.status is Status.MISSING
    assert f"copy them from {example}" in item.detail
    text = example.read_text(encoding="utf8")
    assert "trainer_email: ci@example.com\n" in text
    # Only what's missing, never their own value replaced.
    assert "trainer_name" not in text
    assert (user_dir / "variables.yml").read_text(encoding="utf8") == (
        "trainer_name: Me\n"
    )

    (user_dir / "variables.yml").write_text(
        "trainer_name: Me\ntrainer_email: me@example.com\n", encoding="utf8"
    )
    assert _by_name(repo, check=True)["your variables"].status is Status.OK

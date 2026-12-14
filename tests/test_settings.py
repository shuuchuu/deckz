from pathlib import Path
from shutil import copytree
from typing import Any

import appdirs
from pydantic import ValidationError
from pygit2 import init_repository
from pytest import raises

from deckz.configuring.settings import DeckSettings
from deckz.exceptions import InvalidConfigurationError


def _deck_dir(tmp_path: Path) -> Path:
    git_dir = tmp_path / "data"
    copytree(Path(__file__).parent / "test_cli_typst", git_dir)
    init_repository(str(git_dir))
    return git_dir / "company" / "abc"


def test_loading_settings_does_not_create_the_user_config_dir(
    tmp_path: Path, monkeypatch: Any
) -> None:
    user_dir = tmp_path / "user"
    monkeypatch.setattr(appdirs, "user_config_dir", lambda _: str(user_dir))
    settings = DeckSettings.from_yaml(_deck_dir(tmp_path))
    assert settings.paths.user_config_dir == user_dir.resolve()
    assert not user_dir.exists()


def test_settings_are_frozen(tmp_path: Path) -> None:
    settings = DeckSettings.from_yaml(_deck_dir(tmp_path))
    with raises(ValidationError):
        settings.paths.pdf_dir = tmp_path  # pyrefly: ignore[read-only]
    with raises(ValidationError):
        settings.file_extensions = (".typ",)  # pyrefly: ignore[read-only]


def test_with_output_dirs_leaves_the_original_untouched(tmp_path: Path) -> None:
    settings = DeckSettings.from_yaml(_deck_dir(tmp_path))
    copy = settings.with_output_dirs(
        tmp_path / "build", tmp_path / "pdf", tmp_path / "html"
    )
    assert copy.paths.pdf_dir == tmp_path / "pdf"
    assert copy.paths.course_notes_pdf_dir == tmp_path / "pdf" / "course-notes"
    assert copy.paths.html_dir == tmp_path / "html"
    assert settings.paths.pdf_dir != tmp_path / "pdf"
    assert settings.paths.html_dir == settings.paths.current_dir / "html"


def test_unsupported_deckz_yml_schema_version_is_rejected(tmp_path: Path) -> None:
    deck_dir = _deck_dir(tmp_path)
    (deck_dir / "deckz.yml").write_text("schema_version: 2\n", encoding="utf8")
    with raises(InvalidConfigurationError, match="schema_version 2"):
        DeckSettings.from_yaml(deck_dir)


def test_a_studioz_section_is_left_to_studioz(tmp_path: Path) -> None:
    # studioz reads its workflows from `deckz.yml`'s `studioz` section, with
    # its own schema: deckz's settings must keep ignoring keys they don't know.
    deck_dir = _deck_dir(tmp_path)
    (deck_dir / "deckz.yml").write_text(
        "studioz:\n  workflows:\n    - {name: x, skill: y, prompt: z}\n",
        encoding="utf8",
    )
    settings = DeckSettings.from_yaml(deck_dir)
    assert "studioz" not in settings.model_dump()


def test_tests_never_see_a_git_hook_environment() -> None:
    from os import environ

    # See conftest's `_isolated_git`, which sets only its own global config.
    assert [name for name in environ if name.startswith("GIT_")] == [
        "GIT_CONFIG_GLOBAL"
    ]


def test_the_run_needs_moved_out_of_labs_gpu_name_their_new_place() -> None:
    from deckz.configuring.settings import LabsSettings

    with raises(ValidationError, match=r"labs\.gpu\.hooks moved to labs\.run"):
        LabsSettings.model_validate({"gpu": {"hooks": {"reset": "true"}}})
    labs = LabsSettings.model_validate({"run": {"hooks": {"reset": "true"}}})
    assert labs.run.hooks == {"reset": "true"}
    assert labs.run.metadata_key == "shuuchuu.run"


def test_deckz_config_dir_is_expanded(tmp_path: Path, monkeypatch: Any) -> None:
    from deckz.configuring.settings import default_user_config_dir

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DECKZ_CONFIG_DIR", "~/dotfiles/deckz")

    assert default_user_config_dir() == tmp_path / "dotfiles" / "deckz"

    # Empty: unset.
    monkeypatch.setenv("DECKZ_CONFIG_DIR", "")
    assert default_user_config_dir().name == "isolated-user-config"

from pathlib import Path
from shutil import copytree
from typing import Any

import platformdirs
from pydantic import ValidationError
from pygit2 import init_repository
from pytest import mark, raises

from deckz.configuring.settings import DeckSettings, GlobalSettings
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
    monkeypatch.setattr(platformdirs, "user_config_dir", lambda _: str(user_dir))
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
    # its own schema: deckz declares the key, and takes its value as is.
    deck_dir = _deck_dir(tmp_path)
    (deck_dir / "deckz.yml").write_text(
        "studioz:\n  workflows:\n    - {name: x, skill: y, prompt: [z]}\n",
        encoding="utf8",
    )
    settings = DeckSettings.from_yaml(deck_dir)
    assert settings.studioz == {
        "workflows": [{"name": "x", "skill": "y", "prompt": ["z"]}]
    }


def test_an_unknown_key_names_its_file_and_the_key_meant(tmp_path: Path) -> None:
    deck_dir = _deck_dir(tmp_path)
    root = deck_dir.parents[1] / "deckz.yml"
    root.write_text(
        root.read_text(encoding="utf8") + "typst_paralel_compilations: 2\n",
        encoding="utf8",
    )
    (deck_dir / "deckz.yml").write_text(
        "setup:\n  steps:\n    - {name: s, run: [x], creates: y, chek: [z]}\n",
        encoding="utf8",
    )

    with raises(InvalidConfigurationError) as caught:
        GlobalSettings.from_yaml(deck_dir)

    message = str(caught.value)
    assert (
        f"{root} is invalid:\n- unknown key typst_paralel_compilations: did you"
        " mean typst_parallel_compilations?"
    ) in message
    assert (
        f"{deck_dir / 'deckz.yml'} is invalid:\n- unknown key setup.steps.0.chek:"
        " did you mean setup.steps.0.check? (expected: name, run, creates, check)"
    ) in message
    # The repository may use a key of a newer deckz than the contributor's.
    assert "from a newer deckz than yours: update it (`git pull`" in message


def test_an_unknown_key_of_the_user_deckz_yml_names_it(
    tmp_path: Path, monkeypatch: Any
) -> None:
    deck_dir = _deck_dir(tmp_path)
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    (user_dir / "deckz.yml").write_text(
        "typst_machine_compilation: 2\n", encoding="utf8"
    )
    monkeypatch.setenv("DECKZ_CONFIG_DIR", str(user_dir))

    with raises(InvalidConfigurationError) as caught:
        DeckSettings.from_yaml(deck_dir)

    assert (
        f"{user_dir / 'deckz.yml'} is invalid:\n- unknown key"
        " typst_machine_compilation: did you mean typst_machine_compilations?"
    ) in str(caught.value)


def test_an_invalid_value_names_the_file_in_effect(tmp_path: Path) -> None:
    # The merge is shallow: a deck's `labs` replaces the root's whole.
    deck_dir = _deck_dir(tmp_path)
    root = deck_dir.parents[1] / "deckz.yml"
    root.write_text(
        root.read_text(encoding="utf8") + "labs: {gpu: {gpus: many}}\n",
        encoding="utf8",
    )
    (deck_dir / "deckz.yml").write_text("labs: {gpu: {gpus: none}}\n", encoding="utf8")

    with raises(InvalidConfigurationError) as caught:
        DeckSettings.from_yaml(deck_dir)

    message = str(caught.value)
    assert f"{deck_dir / 'deckz.yml'} is invalid:\n- labs.gpu.gpus:" in message
    assert f"{root} is invalid" not in message
    assert "newer deckz" not in message


@mark.parametrize(
    ("data", "line"),
    [
        (
            {"labs": {"outputs": {"hooks": {"strip": {"run": ["x"], "notebook": []}}}}},
            "- unknown key labs.outputs.hooks.strip.notebook: did you mean"
            " labs.outputs.hooks.strip.notebooks? (expected: run, notebooks)",
        ),
        (
            {"ci": {"labs": {"notebooks": ["x"], "timout": 1}}},
            "- unknown key ci.labs.timout: did you mean ci.labs.timeout?",
        ),
        (
            {"sessions": {"companies": {"acme": None}, "catalog_intra": []}},
            "- unknown key sessions.catalog_intra: did you mean"
            " sessions.catalog_intras?",
        ),
    ],
)
def test_an_unknown_key_is_found_through_mappings_and_options(
    tmp_path: Path, data: dict[str, Any], line: str
) -> None:
    from deckz.utils import invalid_file_message

    paths = {"current_dir": tmp_path, "git_dir": tmp_path}
    with raises(ValidationError) as caught:
        GlobalSettings.model_validate({**data, "paths": paths})

    assert line in invalid_file_message(tmp_path, GlobalSettings, caught.value)


def test_a_deck_path_is_valid_in_any_deckz_yml(tmp_path: Path) -> None:
    deck_dir = _deck_dir(tmp_path)
    root = deck_dir.parents[1] / "deckz.yml"
    root.write_text(
        root.read_text(encoding="utf8").replace(
            "paths:\n", 'paths:\n  pdf_dir: "{current_dir}/out"\n'
        ),
        encoding="utf8",
    )

    GlobalSettings.from_yaml(deck_dir.parents[1])
    assert DeckSettings.from_yaml(deck_dir).paths.pdf_dir == deck_dir / "out"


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

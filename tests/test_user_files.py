from pathlib import Path

from pytest import mark, raises

from deckz.exceptions import CalendarError, InvalidConfigurationError
from deckz.extras.calendar import load_settings
from deckz.extras.github_querying import IssuesConfig
from deckz.extras.mailing import MailsConfig


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf8")
    return path


def test_a_misspelled_issues_key_is_named_with_the_right_one(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "github-issues.yml",
        "api_key: k\nrepo: slides\nowner: acme\nproject_number: 3\n",
    )

    with raises(InvalidConfigurationError) as caught:
        IssuesConfig.from_yaml(path)

    message = str(caught.value)
    assert str(path) in message
    assert "unknown key project_number: did you mean project?" in message
    assert "(expected: api_key, repo, owner, project)" in message


def test_an_unknown_mails_key_is_reported(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "mails.yml",
        "api_key: k\nmail: me@example.com\nto: {A: a@example.com}\nfrom: x\n",
    )

    with raises(InvalidConfigurationError, match="unknown key from"):
        MailsConfig.from_yaml(path)


@mark.parametrize("model", [IssuesConfig, MailsConfig])
def test_a_missing_user_file_names_its_fix(
    tmp_path: Path, model: type[IssuesConfig | MailsConfig]
) -> None:
    with raises(InvalidConfigurationError, match=r"no .*: write it from its example"):
        model.from_yaml(tmp_path / "absent.yml")


def test_other_errors_name_their_key(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "github-issues.yml", "api_key: k\nowner: acme\nproject: x\n"
    )

    with raises(InvalidConfigurationError) as caught:
        IssuesConfig.from_yaml(path)

    message = str(caught.value)
    assert "- repo: Field required" in message
    assert "- project: Input should be a valid integer" in message


def test_an_unknown_calendar_key_is_named_where_it_is(tmp_path: Path) -> None:
    _write(
        tmp_path / "calendar.yml",
        "title_pattern: '(?P<continuation>)(?P<company>)(?P<training>)(?P<place>)'\n"
        "cache_hour: 2\n"
        "durations: {day_hour: [6, 9]}\n",
    )

    with raises(CalendarError) as caught:
        load_settings(tmp_path)

    message = str(caught.value)
    assert "unknown key cache_hour: did you mean cache_hours?" in message
    assert "unknown key durations.day_hour: did you mean durations.day_hours?" in (
        message
    )
    assert "(expected: half_day_hours, day_hours)" in message


# The examples of docs/guide/setup.md: each must still be what deckz reads.
_EXAMPLES = Path(__file__).parents[1] / "docs" / "guide" / "user-config"


def test_the_examples_are_each_user_file() -> None:
    assert {p.name for p in _EXAMPLES.iterdir()} == {
        ".env.example",
        "calendar.yml",
        "deckz.yml",
        "github-issues.yml",
        "mails.yml",
    }


def test_the_issues_and_mails_examples_validate() -> None:
    issues = IssuesConfig.from_yaml(_EXAMPLES / "github-issues.yml")
    assert issues.project is not None
    assert MailsConfig.from_yaml(_EXAMPLES / "mails.yml").to


def test_the_calendar_example_validates() -> None:
    settings = load_settings(_EXAMPLES)
    assert settings.calendar_id is not None


def test_the_deckz_yml_example_holds_settings(tmp_path: Path) -> None:
    from deckz.configuring.settings import GlobalSettings
    from deckz.utils import load_yaml

    data = load_yaml(_EXAMPLES / "deckz.yml")
    # GlobalSettings ignores an unknown key: check them here.
    assert set(data) <= set(GlobalSettings.model_fields)
    GlobalSettings.model_validate(
        {
            **data,
            "paths": {
                "current_dir": tmp_path,
                "git_dir": tmp_path,
                "user_config_dir": tmp_path,
            },
        }
    )


def test_the_dotenv_example_sets_what_deckz_reads() -> None:
    from dotenv import dotenv_values

    from deckz.cli._presentation import RUN_VARIABLES

    values = dotenv_values(_EXAMPLES / ".env.example")
    assert values
    assert set(values) <= set(RUN_VARIABLES)


def test_a_missing_drive_client_names_where_to_get_it(tmp_path: Path) -> None:
    from pygit2 import init_repository

    from deckz.configuring.settings import GlobalSettings
    from deckz.exceptions import DeckzError
    from deckz.extras.uploading import _build_service

    init_repository(str(tmp_path))

    with raises(DeckzError, match=r"gdrive-secrets\.json: download your Google"):
        _build_service(GlobalSettings.from_yaml(tmp_path))

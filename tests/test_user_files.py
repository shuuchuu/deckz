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

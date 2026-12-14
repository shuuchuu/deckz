from collections.abc import Iterable
from logging import DEBUG, INFO, WARNING, basicConfig, getLogger
from os import environ
from pathlib import Path
from typing import Annotated

from cyclopts import App, Group, Parameter
from rich.console import Console
from rich.logging import RichHandler

from .. import __version__
from ..exceptions import DeckParsingError, DeckzError

# Ctrl-C is handled by `_launch`, which needs the KeyboardInterrupt that
# cyclopts would otherwise turn into a bare `sys.exit(130)`. Commands are
# listed by task (see `_groups`), the help and version flags last (sub-apps
# inherit `group_commands`, hence its default name).
app = App(
    version=__version__,
    suppress_keyboard_interrupt=False,
    group_commands=Group("Commands", sort_key=10),
)
app.meta.suppress_keyboard_interrupt = False
app.register_install_completion_command()


def main(args: Iterable[str] | None = None) -> None:
    """Run the deckz CLI.

    Exit codes: 0 on success, 1 on a deckz error (a user error such as a
    missing flavor or a failed compile, reported without a traceback) or on
    `deckz check variables` findings, 2 on a command-line usage error. Pass
    `--debug` (or set `DECKZ_DEBUG=1`) to get the traceback of a deckz error
    instead.

    Environment variables (e.g. `DECKZ_LANG`, `DECKZ_RUN_PRINT`) are also
    read from the closest `.env` file, looked up from the current directory
    upwards, then from the `.env` of the user's deckz config directory (e.g.
    `~/.config/deckz/.env`), for what every checkout shares (credentials,
    one's own defaults). Variables already set in the environment take
    precedence, then the checkout's `.env`. `DECKZ_CONFIG_DIR`, which moves
    that directory, is only read from the environment: a `.env` setting it is
    ignored, with a warning.

    Args:
        args: Command-line arguments, defaults to `sys.argv[1:]`.

    Raises:
        SystemExit: With code 2 on a command-line usage error.
    """
    from shlex import split
    from sys import argv

    from cyclopts import CycloptsError
    from dotenv import dotenv_values, find_dotenv, load_dotenv

    from ..configuring.settings import CONFIG_DIR_VARIABLE, default_user_config_dir
    from ..utils import import_module_and_submodules

    from_dotenv: dict[str, str] = {}
    # `usecwd`: without it, the lookup starts from deckz's own installed code.
    user_dotenv = default_user_config_dir() / ".env"
    for dotenv, label in (
        (find_dotenv(usecwd=True), ".env"),
        (
            str(user_dotenv) if user_dotenv.is_file() else "",
            _home_relative(user_dotenv),
        ),
    ):
        if not dotenv:
            continue
        for name in dotenv_values(dotenv):
            if name not in environ:
                from_dotenv[name] = label
        # Doesn't override: the environment, then the first file, win.
        load_dotenv(dotenv)
    # The user's `.env` is in that directory, found before any `.env` was read:
    # one setting it would move the directory once deckz had already used it.
    config_dir_in_dotenv = from_dotenv.pop(CONFIG_DIR_VARIABLE, None)
    if config_dir_in_dotenv is not None:
        del environ[CONFIG_DIR_VARIABLE]
    # Reloads every `deckz.cli` module: `invocation` is only set after.
    import_module_and_submodules(__name__)
    from ._options import invocation

    invocation.from_dotenv = from_dotenv
    invocation.config_dir_in_dotenv = config_dir_in_dotenv
    invocation.tokens = tuple(
        argv[1:] if args is None else split(args) if isinstance(args, str) else args
    )
    try:
        app.meta(args, result_action="return_none", exit_on_error=False)
    except CycloptsError:
        # Already printed by cyclopts.
        raise SystemExit(2) from None


def _home_relative(path: Path) -> str:
    home = Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def _announce_config_dir() -> None:
    # Where the user's own files are read from, and `drive-links/` written to,
    # when it isn't the usual place: a value from the environment is announced.
    from ..configuring.settings import CONFIG_DIR_VARIABLE, default_user_config_dir
    from ._options import invocation

    logger = getLogger(__name__)
    if (dotenv := invocation.config_dir_in_dotenv) is not None:
        logger.warning(
            f"{CONFIG_DIR_VARIABLE} in {dotenv} is ignored: the user's .env is "
            "in that directory, so set it in the environment (your shell's "
            "profile) instead"
        )
    if CONFIG_DIR_VARIABLE in environ:
        logger.info(
            f"User config directory: {_home_relative(default_user_config_dir())} "
            f"({CONFIG_DIR_VARIABLE})"
        )


def _stop_child_processes() -> None:
    # Typst workers and multiprocessing pools, so that a Ctrl-C'd build stops
    # at once instead of waiting for the compilations already running.
    from multiprocessing import active_children
    from signal import SIG_IGN, SIGINT, signal

    from ..components import compiler

    # A repeated Ctrl-C (or one forwarded again by a wrapper such as `uv run`)
    # must not interrupt this cleanup, or the exit-time join of the build's
    # threads, with a traceback.
    signal(SIGINT, SIG_IGN)
    compiler.stop()

    for child in active_children():
        child.kill()
        child.join(timeout=5)


@app.meta.default
def _launch(
    *tokens: Annotated[str, Parameter(show=False, allow_leading_hyphen=True)],
    verbose: Annotated[bool, Parameter(name=["--verbose", "-v"], negative="")] = False,
    quiet: Annotated[bool, Parameter(name=["--quiet", "-q"], negative="")] = False,
    debug: Annotated[bool, Parameter(negative="")] = False,
) -> None:
    """Manage slide decks sharing sections, compiled with Typst.

    Args:
        tokens: The command and its arguments.
        verbose: Also log details, e.g. timings and why fragments are rebuilt
        quiet: Only log warnings and errors
        debug: Like --verbose, and show the traceback of a deckz error

    Raises:
        DeckzError: Only with `--debug` or when `DECKZ_DEBUG` is set.
        KeyboardInterrupt: On Ctrl-C, only with `--debug` or `DECKZ_DEBUG`.
        SystemExit: With code 1 on a deckz error, 130 on Ctrl-C.
    """
    # Diagnostics go to stderr, leaving stdout to results (e.g. --json).
    basicConfig(
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            RichHandler(
                console=Console(stderr=True),
                rich_tracebacks=True,
                tracebacks_show_locals=False,
            )
        ],
    )
    # Set apart from basicConfig, which is a no-op once the root logger has
    # handlers, e.g. on a second `main` call in the same process.
    getLogger().setLevel(DEBUG if verbose or debug else WARNING if quiet else INFO)
    _announce_config_dir()
    from ..stamps import adoptions

    try:
        with adoptions():
            app(tokens, result_action="return_none", exit_on_error=False)
    except KeyboardInterrupt:
        if debug or environ.get("DECKZ_DEBUG"):
            raise
        _stop_child_processes()
        getLogger(__name__).error("Interrupted")
        # 128 + SIGINT, what a shell reports for a process killed by Ctrl-C.
        raise SystemExit(130) from None
    except DeckzError as e:
        if debug or environ.get("DECKZ_DEBUG"):
            raise
        if isinstance(e, DeckParsingError):
            from ._presentation import render_parse_errors

            render_parse_errors(e.deck)
            getLogger(__name__).error("deck parsing failed, see the tree above")
        else:
            getLogger(__name__).error(str(e))
        raise SystemExit(1) from None

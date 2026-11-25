"""A whole GPU pass in one command: rent, run, follow, fetch, note, destroy.

`deckz labs gpu pass` does what `up`, `queue`, `run`, `status --watch`,
`fetch` and `down` do one by one, and always destroys the machine at the end:
on success, on failure, past its ceiling (`max_hours`, counted from the
rental, since the machine bills from then), and on Ctrl-C, SIGTERM (what
studioz and `timeout` send to stop a job) or SIGHUP (the terminal closing),
whenever it comes, renting included. The rental and the destruction can't be
interrupted (`gpu.uninterrupted`), and only the first signal stops the pass:
`timeout` sends SIGTERM to its whole process group and `uv run` passes on the
one it gets, so a pass run as `timeout 60 uv run deckz ...` gets two at once,
and the second one, raising again or killing the process once its handler is
restored, would skip the destruction. A machine left running bills until
someone notices.

A network cut doesn't end a pass: the queue goes on on the machine, so the pass
keeps polling through it (`_MAX_OUTAGE_SECONDS`), the ceiling still holding,
and `GpuRun.down` retries the destruction.

The price of a rental is the offer's when it's rented: the one estimated may be
taken meanwhile, and the next one dearer. `max_price` (off by default) refuses the
rental then, where the offers are picked (`GpuRun.up`), so for every offer tried.

Two passes can't share a machine name: the second one is refused while the
first runs (a lock in the machine's directory, `pass.lock`).

Its dry run (`plan`) says what it would cost: the offer it would rent now,
and each notebook's last successful run time, from the machines' `notes.md`
(this checkout's, and its main checkout's when it's a worktree: a workspace
starts with no notes of its own).
"""

import os
import re
import signal
import threading
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from logging import getLogger
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING

from ..exceptions import GpuRunError, LabOutputsHookError, WorktreeError
from .gpu import (
    STOP_SIGNALS,
    GpuRun,
    GpuStatus,
    Offer,
    RunReport,
    format_report,
    uninterrupted,
)

if TYPE_CHECKING:
    from ..configuring.settings import GlobalSettings

_logger = getLogger(__name__)

SETUP_MINUTES = 10
"""What an estimate adds for renting and booting the machine (pulling Colab's \
image, snapshotting its packages): a few minutes, up to ten."""

_MAX_HOOK_FAILURES = 3
"""Polls in a row a hook may fail before the pass gives up: a failure that has \
nothing to do with the network, and a hook can be heavy (it may reset a remote \
repository), so it isn't retried for long."""

_MAX_OUTAGE_SECONDS = 30 * 60
"""How long the machine may stay out of reach before the pass gives up. Its queue \
goes on meanwhile, and the next poll fetches all of it: on a phone's connection, \
a cut lasts minutes, and giving up would only lose a run already paid for."""

_MAX_STOPPED_SECONDS = 3 * 60
"""How long the backend may say the machine isn't running before the pass gives \
up: unlike a cut, that's the machine lost, unless it's a passing state."""

_NOTE = re.compile(r"^Noted (?P<stamp>.+):$")
_RUN = re.compile(r"^#### (?P<name>\S+): exit (?P<code>\S+), (?P<seconds>\S+) s,")


class GpuPassStoppedError(GpuRunError):
    """The pass was stopped (SIGTERM): its machine was destroyed."""


class _MachineStoppedError(GpuRunError):
    """The backend answered, and the machine isn't running."""


@dataclass(frozen=True)
class PlannedRun:
    notebook: Path
    name: str
    """Its name on the machine (`GpuRun.queued_name`)."""
    last_seconds: int | None
    """Its last successful run's time, None if it never ran (here)."""


@dataclass(frozen=True)
class PassPlan:
    machine: str
    offer: Offer | None
    """What would be rented now, None if nothing is on offer."""
    runs: tuple[PlannedRun, ...]
    max_hours: float
    max_price: float | None = None
    """Dollars per hour, None without a limit."""

    @property
    def over_max_price(self) -> bool:
        """Whether a pass would refuse the offer, for its price."""
        return self.offer is not None and self.offer.costs_more_than(self.max_price)

    @property
    def estimated_hours(self) -> float | None:
        """Renting and booting, then each run's last time.

        Returns:
            The hours, None if a notebook never ran.
        """
        if any(run.last_seconds is None for run in self.runs):
            return None
        seconds = sum(run.last_seconds or 0 for run in self.runs)
        return min(SETUP_MINUTES / 60 + seconds / 3600, self.max_hours)

    @property
    def estimated_cost(self) -> float | None:
        hours = self.estimated_hours
        if hours is None or self.offer is None:
            return None
        return hours * self.offer.price

    @property
    def ceiling_cost(self) -> float | None:
        return None if self.offer is None else self.max_hours * self.offer.price

    def as_json(self, git_dir: Path) -> dict[str, object]:
        """The plan, for `--dry-run --json`.

        Returns:
            Its fields, paths relative to `git_dir`, money in dollars.
        """
        offer = self.offer
        return {
            "machine": self.machine,
            "gpu": offer.gpu if offer else None,
            "price_per_hour": offer.price if offer else None,
            "location": offer.location if offer else None,
            "max_price": self.max_price,
            "over_max_price": self.over_max_price,
            "max_hours": self.max_hours,
            "ceiling_cost": self.ceiling_cost,
            "setup_minutes": SETUP_MINUTES,
            "estimated_hours": self.estimated_hours,
            "estimated_cost": self.estimated_cost,
            "notebooks": [
                {
                    "notebook": _relative(run.notebook, git_dir),
                    "name": run.name,
                    "last_seconds": run.last_seconds,
                }
                for run in self.runs
            ],
        }


@dataclass
class PassResult:
    instance: int | None = None
    """The instance destroyed."""
    reports: list[RunReport] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)
    """What the queue hadn't finished when the pass ended."""
    ceiling_reached: bool = False
    written: list[Path] = field(default_factory=list)
    """The notebooks whose outputs were written back."""
    hook_failures: list[str] = field(default_factory=list)
    """Why a `labs.outputs.hooks` command failed on a notebook written back."""

    @property
    def failed(self) -> list[RunReport]:
        """The runs that failed: never written back.

        Those that didn't exit 0, and those where a cell raised or a shell
        command failed: a notebook carries on past them, and exits 0.

        Returns:
            Their reports.
        """
        return [
            run
            for run in self.reports
            if run.exit_code != 0 or run.errors or run.shell_failures
        ]


def _relative(path: Path, root: Path) -> str:
    resolved = path.resolve()
    if resolved.is_relative_to(root.resolve()):
        return resolved.relative_to(root.resolve()).as_posix()
    return str(path)


def notes_dirs(settings: "GlobalSettings") -> list[Path]:
    """Where the machines' notes are: this checkout's, and its main checkout's.

    Returns:
        The directories holding one directory per machine.
    """
    from ..worktrees import main_checkout

    git_dir = settings.paths.git_dir
    found = [settings.paths.labs_gpu_dir]
    try:
        main = main_checkout(git_dir)
    except WorktreeError:  # Not a git checkout: its own notes only.
        return found
    if main.resolve() != git_dir.resolve():
        relative = settings.paths.labs_gpu_dir.resolve().relative_to(git_dir.resolve())
        found.append(main / relative)
    return found


def last_runs(directories: Sequence[Path]) -> dict[str, int]:
    """Each notebook's last successful run time, from the machines' notes.

    Returns:
        Seconds, by queued name (`<topic>__<lab>__<file>.<full|short>.ipynb`).
    """
    found: dict[str, tuple[str, int]] = {}
    for directory in directories:
        for notes in sorted(directory.glob("*/notes.md")) if directory.is_dir() else ():
            stamp = ""
            for line in notes.read_text(encoding="utf-8").splitlines():
                if note := _NOTE.match(line):
                    stamp = note["stamp"]
                elif (run := _RUN.match(line)) and run["code"] == "0":
                    seconds = run["seconds"]
                    if seconds.isdigit() and stamp >= found.get(run["name"], ("",))[0]:
                        found[run["name"]] = (stamp, int(seconds))
    return {name: seconds for name, (_, seconds) in found.items()}


def check(
    gpu_run: GpuRun,
    notebooks: Sequence[Path],
    *,
    short: bool,
    write_outputs: bool,
    max_price: float | None = None,
) -> None:
    """Refuse, before renting anything, what the pass would fail on.

    Raises:
        GpuRunError: If the machine is already rented (the pass would destroy \
            it), a notebook is missing, outputs are asked of a short run or \
            of a hands-on notebook, a notebook can't be queued as asked, or \
            `max_price` is no price (one too low for the offers is refused at \
            the rental, since they change).
    """
    if max_price is not None and not max_price > 0:
        msg = f"--max-price {max_price:g}: give dollars per hour, above 0"
        raise GpuRunError(msg)
    if gpu_run.state() is not None:
        msg = (
            f"machine {gpu_run.machine} is already rented, and a pass destroys its"
            f" machine at the end: name another one (--machine), or `deckz labs gpu"
            f" down --machine {gpu_run.machine}` once done with it"
        )
        raise GpuRunError(msg)
    if not notebooks:
        msg = "no notebook to run"
        raise GpuRunError(msg)
    if missing := [str(notebook) for notebook in notebooks if not notebook.is_file()]:
        msg = f"no such notebook: {', '.join(missing)}"
        raise GpuRunError(msg)
    if write_outputs and short:
        msg = (
            "--write-outputs keeps a full run's outputs only: drop --short, or"
            " --write-outputs"
        )
        raise GpuRunError(msg)
    if write_outputs:
        for notebook in notebooks:
            if notebook.stem.rpartition("-")[0] == "hands-on":
                msg = (
                    f"{notebook}: a hands-on notebook stores no outputs (lab-outputs):"
                    " leave it out, or drop --write-outputs"
                )
                raise GpuRunError(msg)
    gpu_run.check(notebooks, short=short)


def plan(
    gpu_run: GpuRun,
    settings: "GlobalSettings",
    notebooks: Sequence[Path],
    *,
    short: bool,
    max_hours: float,
    max_price: float | None = None,
    gpus: Sequence[str] = (),
) -> PassPlan:
    """What a pass would rent now, and how long its notebooks last took.

    Returns:
        The plan.
    """
    known = last_runs(notes_dirs(settings))
    runs = []
    for notebook in notebooks:
        name = gpu_run.queued_name(notebook, short=short)
        runs.append(PlannedRun(notebook, name, known.get(name)))
    offer = gpu_run.cheapest(gpus)
    return PassPlan(gpu_run.machine, offer, tuple(runs), max_hours, max_price)


@contextmanager
def _stopped_once() -> Generator[None]:
    # The first stop signal raises (KeyboardInterrupt for Ctrl-C), so that the
    # machine is destroyed; the next ones do nothing until the pass is over,
    # since one raising, or killing the process once the handler is gone, in
    # the instant before the destruction blocks the signals would skip it.
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    stopping = False

    def stop(signum: int, _: FrameType | None) -> None:
        nonlocal stopping
        if stopping:
            return
        stopping = True
        if signum == signal.SIGINT:
            raise KeyboardInterrupt
        msg = f"stopped ({signal.Signals(signum).name}): the machine was destroyed"
        raise GpuPassStoppedError(msg)

    previous = {
        signum: signal.signal(signum, stop)
        for signum in STOP_SIGNALS
        # Left alone when ignored: SIGHUP under `nohup`, Ctrl-C in a background job.
        if signal.getsignal(signum) is not signal.SIG_IGN
    }
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


@contextmanager
def _machine_lock(gpu_run: GpuRun) -> Generator[None]:
    # One pass per machine name at a time: the kernel releases the lock when
    # its process exits, however it exits.
    import fcntl

    path = gpu_run.directory / "pass.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            holder = lock.read().strip() or "another process"
            msg = (
                f"machine {gpu_run.machine} is in use by another pass ({holder}):"
                " name another one (--machine)"
            )
            raise GpuRunError(msg) from None
        lock.truncate(0)
        lock.write(f"pid {os.getpid()}")
        lock.flush()
        try:
            yield
        finally:
            lock.truncate(0)


def run(
    gpu_run: GpuRun,
    settings: "GlobalSettings",
    notebooks: Sequence[Path],
    *,
    short: bool = False,
    max_hours: float,
    max_price: float | None = None,
    write_outputs: bool = False,
    gpus: Sequence[str] = (),
    interval: float = 60,
    report: Callable[[str], None] = print,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> PassResult:
    """Run the notebooks on a machine rented for them, then destroy it.

    Args:
        gpu_run: The machine, not rented yet.
        settings: The repository's settings.
        notebooks: The notebooks to run.
        short: Run them short (`SHORT_RUN = True`).
        max_hours: The ceiling: past it, from the rental on, the machine is \
            destroyed, whatever still runs.
        max_price: Dollars per hour no machine is rented above: an offer \
            costing more than this when renting fails the pass.
        write_outputs: Write each run's outputs back into its notebook, \
            when it didn't fail (`PassResult.failed`: a cell raising fails
            it too; `deckz labs outputs`), once the machine is gone.
        gpus: GPUs to rent instead of `labs.gpu.gpus`.
        interval: Seconds between two polls of the queue.
        report: Prints each run's report as it's noted, and what's held, not \
            finished or written back (progress goes to the log).
        clock: `time.monotonic`, which tests replace.
        sleep: `time.sleep`, which tests replace.

    Returns:
        The runs' reports, what didn't finish, and what was written back.

    Raises:
        GpuRunError: If the machine couldn't be destroyed (it may still bill).
    """
    result = PassResult()
    names: dict[str, Path] = {}
    failure = None
    with _machine_lock(gpu_run), _stopped_once():
        check(
            gpu_run,
            notebooks,
            short=short,
            write_outputs=write_outputs,
            max_price=max_price,
        )
        deadline = clock() + max_hours * 3600
        try:
            _logger.info("Renting a machine, destroyed after %g h at most", max_hours)
            _logger.info("Machine up: %s", gpu_run.up(gpus, max_price))
            queued, held = gpu_run.queue(notebooks, short=short)
            names = {
                gpu_run.queued_name(notebook, short=short): notebook
                for notebook in notebooks
            }
            result.unfinished = list(names)
            for notebook in held:
                report(f"held {notebook} until its hook's current run is done")
            remaining = max(60, int(deadline - clock()))
            gpu_run.start(timeout=remaining)
            _logger.info("Running %s notebook(s)", len(queued))
            _follow(gpu_run, result, deadline, interval, report, clock, sleep)
        except GpuRunError as error:
            failure = error  # Raised once the runs already noted are written back.
        finally:
            try:
                _give_back(gpu_run, result)
            except GpuRunError:
                # A hook that failed the pass usually fails again at `down`.
                if failure is not None:
                    _logger.error("The pass had failed first: %s", failure)
                if write_outputs:
                    _write_back(settings, gpu_run, result, names, report)
                raise
    if write_outputs:
        _write_back(settings, gpu_run, result, names, report)
    if failure is not None:
        raise failure
    return result


def _give_back(gpu_run: GpuRun, result: PassResult) -> None:
    with uninterrupted():
        try:
            result.instance = gpu_run.down()
        except GpuRunError as error:
            if gpu_run.state() is None:  # Destroyed: its hook failed.
                _logger.info("Machine destroyed: nothing is billed")
                raise
            msg = (
                f"{error}\nThe machine may still bill: `deckz labs gpu down"
                f" --machine {gpu_run.machine}`, and check the backend's instances"
            )
            raise GpuRunError(msg) from error
        if result.instance is not None:
            _logger.info("Instance %s destroyed: nothing is billed", result.instance)


def _follow(
    gpu_run: GpuRun,
    result: PassResult,
    deadline: float,
    interval: float,
    report: Callable[[str], None],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    # Poll until the queue and its hooks are done, the ceiling is reached,
    # or the machine is lost. `info` can't tell a backend out of reach from an
    # instance gone: both count as a cut.
    failing: tuple[type[GpuRunError], float] | None = None
    hook_failures = 0
    while True:
        try:
            current = _reach(gpu_run)
        except GpuRunError as error:
            failing = _still_patient(error, failing, clock())
        else:
            failing = None
            for noted in gpu_run.note_finished():
                result.reports.append(noted)
                report(format_report(noted))
            result.unfinished = [e.name for e in current.queue if e.state != "done"]
            try:
                for line in gpu_run.finish_hooks():
                    report(line)
                hook_failures = 0
                if not result.unfinished and not gpu_run.hooks_pending():
                    return
            except GpuRunError as error:
                hook_failures += 1
                if hook_failures >= _MAX_HOOK_FAILURES:
                    raise
                _logger.warning("Hook failed (%s)", str(error).splitlines()[0])
        left = deadline - clock()
        if left <= 0:
            result.ceiling_reached = True
            report(f"ceiling reached: {', '.join(result.unfinished)} not finished")
            return
        sleep(min(interval, left))


def _still_patient(
    error: GpuRunError,
    failing: tuple[type[GpuRunError], float] | None,
    now: float,
) -> tuple[type[GpuRunError], float]:
    # Each kind of failure has its own patience, counted from its first poll.
    if failing is None or failing[0] is not type(error):
        failing = (type(error), now)
    stopped = isinstance(error, _MachineStoppedError)
    patience = _MAX_STOPPED_SECONDS if stopped else _MAX_OUTAGE_SECONDS
    if now - failing[1] >= patience:
        raise error
    _logger.warning("Machine unreachable (%s)", str(error).splitlines()[0])
    return failing


def _reach(gpu_run: GpuRun) -> GpuStatus:
    # What a network cut interrupts: everything else in a poll is local, or a hook.
    current = gpu_run.status()
    if current.instance is None:
        msg = "no answer about the machine"
        raise GpuRunError(msg)
    if current.instance.status != "running":
        msg = f"the machine stopped running ({current.instance.status})"
        raise _MachineStoppedError(msg)
    gpu_run.fetch()
    return current


def _write_back(
    settings: "GlobalSettings",
    gpu_run: GpuRun,
    result: PassResult,
    names: dict[str, Path],
    report: Callable[[str], None],
) -> None:
    from .outputs import write_outputs

    failed = result.failed
    for run_report in result.reports:
        notebook = names.get(run_report.path.name)
        if notebook is None:
            continue
        if run_report in failed:
            report(f"kept {notebook} as it was: its run failed")
            continue
        # A failing hook mustn't lose the other notebooks' paid-for outputs.
        try:
            hooks = write_outputs(
                gpu_run.directory / "out" / run_report.path.name,
                notebook,
                settings=settings,
            )
        except LabOutputsHookError as error:
            result.hook_failures.append(str(error))
            report(str(error))
            hooks = None
        result.written.append(notebook)
        report(f"wrote the outputs of {run_report.path.name} into {notebook}")
        for hook in hooks or ():
            report(f"ran outputs hook {hook} on {notebook}")

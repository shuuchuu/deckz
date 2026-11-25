"""The machine's memory: shown in the status bar, and what holds new jobs back.

Memory, not CPU, bounds what the machine does at once (plan, "Finding 4"): a
large deck's compilation takes about 2 GB, up to deckz's `typst_memory_max`,
a scene's render as much, and each workspace's watch and agent keep theirs.
deckz bounds its compilations machine-wide; studioz also holds a job back
while less than its threshold is available (`studioz.jobs`), so that a build
started in one workspace doesn't push the machine into swap while others
run. Linux only (`/proc/meminfo`, as deckz's `typst_memory_max`): elsewhere
nothing is shown nor held.

What studioz itself runs (`uses`) is what the item's dialog shows: the watches,
the baselines' builds, the running jobs and the agents, each with what it
starts.
"""

import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from deckz.processes import process_tree, tree_memory

GIB = 1 << 30

DEFAULT_MIN_FREE = 3 * GIB
"""A large compilation's 2 GB, and some room: studioz's `--min-free-memory`."""

_MEMINFO = Path("/proc/meminfo")


@dataclass(frozen=True)
class Memory:
    total: int
    """Bytes."""
    available: int
    """Bytes the kernel can give without swapping (`MemAvailable`)."""


def read(meminfo: Path = _MEMINFO) -> Memory | None:
    """The machine's memory now.

    Returns:
        Its total and what's available, None where Linux's `/proc` isn't.
    """
    try:
        lines = meminfo.read_text(encoding="ascii").splitlines()
    except OSError:
        return None
    found = {}
    for line in lines:
        name, _, value = line.partition(":")
        if name in {"MemTotal", "MemAvailable"}:
            found[name] = int(value.split()[0]) * 1024  # In kB.
    if len(found) < 2:
        return None
    return Memory(found["MemTotal"], found["MemAvailable"])


@dataclass(frozen=True)
class Use:
    """What something studioz runs takes."""

    workspace: Path
    what: str
    """In French: « construction en direct de orsys/drn (fr) »."""
    size: int
    """Bytes resident, its children's included. Pages several processes share \
    count once each: a little more than it takes."""


def agents(workspaces: Iterable[Path]) -> list[tuple[Path, int]]:
    """The agents' processes: Claude Code, as the Agent SDK starts it.

    The SDK doesn't give its process's id: it's the one of studioz's descendants
    named `claude` in the workspace.

    Returns:
        Each workspace with one, and its process's id.
    """
    directories = {path.resolve(): path for path in workspaces}
    found: list[tuple[Path, int]] = []
    inside: set[int] = set()
    for pid in process_tree(os.getpid()) if directories else ():
        if pid in inside:
            continue
        try:
            name = Path(f"/proc/{pid}/comm").read_text(encoding="utf8").strip()
            directory = Path(f"/proc/{pid}/cwd").readlink()
        except OSError:
            continue
        if name == "claude" and directory in directories:
            found.append((directories[directory], pid))
            inside.update(process_tree(pid))
    return found


def uses(running: Iterable[tuple[Path, str, int]]) -> list[Use]:
    """What each of studioz's processes takes.

    Args:
        running: Each one's workspace, what it does, and its process's id.

    Returns:
        Them, the largest first; none where `/proc` isn't.
    """
    found = [
        Use(workspace, what, size)
        for workspace, what, pid in running
        if (size := tree_memory(pid))
    ]
    return sorted(found, key=lambda use: use.size, reverse=True)


def rest(found: Iterable[Use]) -> int:
    """What studioz and its other commands (the checks, git) take besides `found`.

    Returns:
        Bytes, as `Use.size`; 0 where `/proc` isn't.
    """
    whole = tree_memory(os.getpid()) or 0
    return max(0, whole - sum(use.size for use in found))


def gib(size: int) -> str:
    """A size in GiB, as French writes it: `2,4 Go`.

    Returns:
        It.
    """
    return f"{size / GIB:.1f} Go".replace(".", ",")

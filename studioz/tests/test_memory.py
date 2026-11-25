import os
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

from fastapi.testclient import TestClient
from pytest import fixture
from studioz.app import create_app
from studioz.baselines import Baselines
from studioz.watches import Watches

from deckz.processes import kill_tree
from studioz import memory

ORIGIN = {"Origin": "http://localhost:8421"}
MIB = 1 << 20


def _holding(size: int) -> list[str]:
    code = f"import time; held = b'x' * {size * MIB}; print('held', flush=True)"
    return [sys.executable, "-c", f"{code}; time.sleep(60)"]


@fixture
def studio(repository: Path) -> TestClient:
    app = create_app(
        repository,
        watches=Watches(lambda _, __: _holding(60)),
        baselines=Baselines(lambda _, __: _holding(120)),
    )
    return TestClient(app, base_url="http://localhost:8421")


def _wait(predicate) -> None:
    deadline = monotonic() + 20
    while not predicate():
        assert monotonic() < deadline
        sleep(0.05)


def test_the_dialog_says_what_studioz_runs(studio: TestClient, workspace: Path) -> None:
    page = studio.post("/memoire/detail", headers=ORIGIN).text
    assert "Aucune construction, aucune tâche ni aucun agent en cours." in page
    assert "32,0 Go disponibles sur 64,0 Go" in page

    parts = studio.app.state.studio  # pyrefly: ignore[missing-attribute]
    deck = workspace / "client" / "abc"
    watch = parts.watches.watch(workspace, deck, "fr")
    job = parts.jobs.submit(workspace, "Construire abc (fr)", [_holding(180)])
    try:
        parts.baselines.get(workspace, deck, "fr")
        _wait(lambda: parts.baselines.running() and "held" in job.log and watch.log)
        [(*_, building)] = parts.baselines.running()
        _wait(lambda: memory.uses([(workspace, "", building)])[0].size > 120 * MIB)
        page = studio.post("/memoire/detail", headers=ORIGIN).text
    finally:
        parts.jobs.stop(workspace, job.id)
        parts.watches.stop_all()
        parts.baselines.stop_all()

    # The largest first, each in its workspace.
    rows = [
        "tâche : Construire abc (fr)",
        "version du dernier commit de client/abc (fr)",
        "construction en direct de client/abc (fr)",
        "studioz, et ses contrôles en cours",
    ]
    assert [page.index(row) for row in rows] == sorted(page.index(row) for row in rows)
    assert page.count('<a href="/espaces/demo">demo</a>') == 3
    _wait(lambda: not parts.baselines.running() and not parts.watches.running())
    assert not parts.jobs.running()


def test_the_item_opens_the_dialog(studio: TestClient) -> None:
    badge = studio.get("/memoire").text
    assert 'data-dialog="#action-dialog" data-url="/memoire/detail"' in badge


def test_an_agent_s_process_is_found_by_its_workspace(tmp_path: Path) -> None:
    script = tmp_path / "claude"
    script.write_text("#!/bin/sh\nsleep 60\ntrue\n", encoding="utf8")
    script.chmod(0o755)
    mine, other = tmp_path / "mine", tmp_path / "other"
    processes = []
    for directory in (mine, other):
        directory.mkdir()
        processes.append(subprocess.Popen([script], cwd=directory))
    try:
        _wait(lambda: memory.agents([mine]) and memory.agents([other]))
        assert memory.agents([mine]) == [(mine, processes[0].pid)]
        assert memory.agents([tmp_path]) == []
        assert memory.agents([]) == []
        [use] = memory.uses([(mine, "agent", processes[0].pid)])
        assert (use.workspace, use.what) == (mine, "agent")
    finally:
        for process in processes:
            kill_tree(process.pid)  # The shell's `sleep` too.
            process.wait()


def test_a_process_gone_takes_nothing(tmp_path: Path) -> None:
    process = subprocess.Popen(["true"])
    process.wait()

    assert memory.uses([(tmp_path, "agent", process.pid)]) == []
    assert memory.rest([memory.Use(tmp_path, "", 1 << 60)]) == 0
    assert memory.rest([]) >= memory.uses([(tmp_path, "", os.getpid())])[0].size // 2

import asyncio
import json
import shutil
import subprocess
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from threading import Event
from time import monotonic, sleep, time
from typing import Any, ClassVar

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    DeferredToolUse,
    PermissionResultAllow,
    PermissionResultDeny,
    ProcessError,
    RateLimitEvent,
    RateLimitInfo,
    ResultMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from fastapi.testclient import TestClient
from pytest import MonkeyPatch, fixture, mark, raises
from studioz.agent import (
    AGENT_DIR,
    OTHER,
    Agents,
    Choice,
    Conversation,
    Entry,
    asked,
    entries,
    refused_git,
    sandbox_problem,
)
from studioz.app import Login, create_app
from studioz.cli import login

from studioz import agent

ORIGIN = {"Origin": "http://localhost:8421"}
BASE = "/espaces/demo/agent"


@mark.parametrize(
    ("command", "refused"),
    [
        ("git status", None),
        ("git diff --stat && git log -3", None),
        ("git -C content show HEAD:a.md", None),
        ("git branch --show-current", None),
        ("git branch -a", None),
        ("git tag -l", None),
        ("git worktree list", None),
        ("uv run deckz check", None),
        ("git commit -m 'Ajoute un cadre'", "commit"),
        ("git add -A && git commit -m x", "commit"),
        ("git -C ../slides push origin main", "push"),
        ("git --no-pager reset --hard", "reset"),
        ("git checkout -- content/a.md", "checkout"),
        ("git switch main", "switch"),
        ("git stash", "stash"),
        ("git branch nouvelle", "branch"),
        ("git branch -D ws/demo", "branch"),
        ("git tag v1", "tag"),
        ("git worktree add ../x", "worktree"),
        ("ls; git rebase main", "rebase"),
    ],
)
def test_refused_git(command: str, refused: str | None) -> None:
    assert refused_git(command) == refused


def _assistant(
    *blocks: Any, parent: str | None = None, context: int = 0
) -> AssistantMessage:
    # As Claude Code splits a call's context: mostly read from the cache.
    usage = {
        "input_tokens": 2,
        "cache_read_input_tokens": context - 1002,
        "cache_creation_input_tokens": 1000,
        "output_tokens": 50,
    }
    return AssistantMessage(
        list(blocks),
        "claude",
        parent_tool_use_id=parent,
        usage=usage if context else None,
    )


def _result(
    session: str = "session-1", reason: str = "completed", **fields: Any
) -> ResultMessage:
    return ResultMessage(
        "success",
        2400,
        2000,
        fields.pop("is_error", False),
        1,
        session,
        terminal_reason=reason,
        **fields,
    )


def test_entries(tmp_path: Path) -> None:
    said = entries(
        tmp_path,
        _assistant(
            TextBlock("Je regarde la partie 2."),
            ToolUseBlock(
                "1",
                "Bash",
                {"command": f"ls {tmp_path}/content", "description": "Liste"},
            ),
            ToolUseBlock("2", "Edit", {"file_path": f"{tmp_path}/content/a.md"}),
            ToolUseBlock("3", "Grep", {"pattern": "Kafka"}),
            ToolUseBlock("4", "Mystery", {}),
        ),
    )
    assert [(e.kind, e.text, e.detail) for e in said] == [
        ("text", "Je regarde la partie 2.", ""),
        ("tool", "Liste", "ls content"),
        ("tool", "Modifie", "content/a.md"),
        ("tool", "Cherche", "Kafka"),
        ("tool", "Mystery", ""),
    ]
    assert (
        entries(tmp_path, _assistant(TextBlock("dans un sous-agent"), parent="1")) == []
    )

    failed = entries(
        tmp_path,
        UserMessage(
            [
                ToolResultBlock("1", "ok", is_error=False),
                ToolResultBlock("2", f"No such file: {tmp_path}/b.md", is_error=True),
            ]
        ),
    )
    assert entries(tmp_path, UserMessage([ToolResultBlock("2", "x", True)]), True) == []
    assert [(e.text, e.detail) for e in failed] == [
        ("Étape en échec", "No such file: b.md"),
    ]

    assert entries(tmp_path, _result())[0].text == "Terminé en 2 s"
    assert entries(tmp_path, _result(reason="aborted_tools"))[0].text == (
        "Arrêté au bout de 2 s"
    )
    error = entries(tmp_path, _result(is_error=True, errors=["API 500"]))[0]
    assert (error.kind, error.detail) == ("error", "API 500")
    stopped = entries(tmp_path, _result(is_error=True, errors=["x"]), stopped=True)
    assert stopped[0].text == "Arrêté au bout de 2 s"

    limit = RateLimitEvent(RateLimitInfo("rejected", resets_at=None), "u", "s")
    assert entries(tmp_path, limit)[0].text == (
        "Limite d'utilisation de votre abonnement atteinte"
    )
    warning = RateLimitEvent(RateLimitInfo("allowed_warning"), "u", "s")
    assert entries(tmp_path, warning) == []


@mark.parametrize(
    ("text", "kind", "what", "detail"),
    [
        ("Exit code 1", "failed", "Commande sans résultat (code 1)", ""),
        (
            "Exit code 2\ngrep: a.md: No such file",
            "failed",
            "Commande en échec (code 2)",
            "grep: a.md: No such file",
        ),
        (
            "<tool_use_error>String to replace not found in file.</tool_use_error>",
            "failed",
            "Étape en échec",
            "String to replace not found in file.",
        ),
        (
            "PreToolUse:Bash hook error: Never skip the git hooks",
            "error",
            "Refusé par une règle du dépôt",
            "Never skip the git hooks",
        ),
        (
            "Permission for this action was denied by the Claude Code auto mode "
            "classifier. Reason: x",
            "error",
            "Refusé par Claude Code",
            None,
        ),
        (
            "The server-side auto mode classifier gave no verdict (x), so auto mode "
            "cannot determine the safety of Bash.",
            "error",
            "Refusé par Claude Code",
            None,
        ),
        # A command's own words about permissions aren't a refusal.
        (
            "Exit code 1\nls: /root: Permission denied",
            "failed",
            "Commande en échec (code 1)",
            "ls: /root: Permission denied",
        ),
    ],
)
def test_a_failed_step_is_not_a_refusal(
    tmp_path: Path, text: str, kind: str, what: str, detail: str | None
) -> None:
    (entry,) = entries(tmp_path, UserMessage([ToolResultBlock("1", text, True)]))
    assert (entry.kind, entry.text) == (kind, what)
    assert entry.detail == (text if detail is None else detail)


def test_a_failed_command_shows_its_output_s_end(tmp_path: Path) -> None:
    text = "Exit code 1\nTraceback\n" + "  File x\n" * 100 + "AssertionError: fr"
    (entry,) = entries(tmp_path, UserMessage([ToolResultBlock("1", text, True)]))
    assert entry.detail.startswith("…")
    assert entry.detail.endswith("AssertionError: fr")
    assert len(entry.detail) == 400


def test_studioz_s_own_refusals(tmp_path: Path) -> None:
    def shown(text: str) -> list[Entry]:
        return entries(tmp_path, UserMessage([ToolResultBlock("1", text, True)]))

    for command in (
        "git commit -am x",
        "deckz labs gpu up",
        "deckz i18n mark-synced a.md --reason x",
        "deckz labs mark-current a.ipynb --reason x",
    ):
        hook_input: Any = {"tool_name": "Bash", "tool_input": {"command": command}}
        output: Any = asyncio.run(agent._refuse_git(hook_input, None, {"signal": None}))
        reason = output["hookSpecificOutput"]["permissionDecisionReason"]
        (entry,) = shown(f"PreToolUse:Bash hook error: {reason}")
        assert (entry.kind, entry.text) == ("error", "Refusé par studioz")
        assert entry.detail == agent._short(reason)

    context: Any = None
    denied: Any = asyncio.run(agent._deny("WebFetch", {}, context))
    assert [e.text for e in shown(denied.message)] == ["Refusé par studioz"]

    # A question left unanswered is the person's own doing, shown as theirs.
    for reason in agent._UNANSWERED:
        assert shown(reason) == []


def test_the_hook_refuses_commits() -> None:
    def decision(command: str) -> Any:
        hook_input: Any = {"tool_name": "Bash", "tool_input": {"command": command}}
        return asyncio.run(agent._refuse_git(hook_input, None, {"signal": None}))

    assert decision("git status") == {}
    output = decision("git commit -am x")["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    assert "`git commit` est refusé" in output["permissionDecisionReason"]
    for command in (
        "uv run deckz i18n mark-synced content/a.md --reason x",
        "cd .. && deckz --quiet i18n mark-synced a.md --reason 'casse'",
    ):
        output = decision(command)["hookSpecificOutput"]
        assert "« Rien à porter… »" in output["permissionDecisionReason"]
    assert decision("deckz i18n stale --plain") == {}
    output = decision("uv run deckz labs mark-current a/demo-fr.ipynb --reason x")
    assert "`deckz labs mark-current` committe" in str(output)
    assert decision("deckz labs stale --plain") == {}
    for command in (
        "deckz labs gpu up",
        "uv run deckz labs gpu run --timeout 600",
        ".venv/bin/deckz --verbose labs gpu pass labs/notebooks/a/demo-fr.ipynb",
        "deckz labs gpu pass a.ipynb --dry-run; deckz labs gpu pass a.ipynb",
    ):
        output = decision(command)["hookSpecificOutput"]
        assert "« Exécuter sur GPU… »" in output["permissionDecisionReason"]
    for command in (
        "deckz labs gpu pass a.ipynb --dry-run --json",
        "deckz labs gpu status --plain",
        "deckz labs gpu down",
        "deckz labs gpu report",
    ):
        assert decision(command) == {}


def test_other_permission_requests_are_denied() -> None:
    denied = asyncio.run(agent._deny("WebFetch", {}, ToolPermissionContext()))
    assert isinstance(denied, PermissionResultDeny)
    assert "studioz ne montre pas de demande" in denied.message


_QUESTIONS = {
    "questions": [
        {
            "question": "Quelle couleur ?",
            "header": "Couleur",
            "options": [
                {"label": "Rouge", "description": "La couleur rouge"},
                {"label": "Bleu", "description": "La couleur bleue"},
            ],
            "multiSelect": False,
        },
        {
            "question": "Quels fruits ?",
            "header": "Fruits",
            "options": [{"label": "Pomme"}, {"label": "Poire"}, {"label": "Kiwi"}],
            "multiSelect": True,
        },
    ]
}


def test_answers_as_claude_code_expects_them() -> None:
    color, fruits = asked(_QUESTIONS)
    assert color.choices[0] == Choice("Rouge", "La couleur rouge")
    assert color.answer(["Bleu"], "") == "Bleu"
    # A free answer counts once picked (typing it picks it, in the page).
    assert color.answer(["Bleu"], "Vert") == "Bleu"
    assert color.answer([OTHER], "Vert") == "Vert"
    assert color.answer([], "") == ""
    assert fruits.answer(["Kiwi", "Pomme"], "") == "Pomme, Kiwi"
    assert fruits.answer(["Poire"], " Mangue ") == "Poire, Mangue"
    assert asked({"questions": [{"header": "sans question"}, "?"]}) == []


def test_options(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-from-a-shell")
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    found = agent.options(tmp_path, "session-1")
    assert found.cwd == tmp_path
    assert found.resume == "session-1"
    assert found.setting_sources == ["project"]
    assert found.permission_mode == "auto"
    assert "ANTHROPIC_API_KEY" not in found.env
    assert found.env["PATH"].startswith(f"{tmp_path}/.venv/bin")
    assert found.env["UV_CACHE_DIR"] == f"{tmp_path}/.run/cache/uv"
    assert found.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert found.model == agent.DEFAULT_MODEL == "sonnet"
    assert agent.options(tmp_path, None, model="opus").model == "opus"
    # No skill at all rather than Claude Code's own.
    assert found.skills == []
    assert "ScheduleWakeup" in found.disallowed_tools
    assert "Agent" not in found.disallowed_tools
    assert agent.ASK not in found.disallowed_tools
    # No command leaves the sandbox, and no sandbox means no command.
    assert found.sandbox is None
    sandbox = json.loads(found.settings or "{}")["sandbox"]
    assert sandbox["enabled"]
    assert not sandbox["allowUnsandboxedCommands"]
    assert sandbox["failIfUnavailable"]


def test_options_list_the_workspace_skills_only(tmp_path: Path) -> None:
    claude = tmp_path / ".claude"
    for skill in ("qa-fix", "sync-langs", "notes-only"):
        (claude / "skills" / skill).mkdir(parents=True)
    (claude / "skills" / "qa-fix" / "SKILL.md").write_text("---\nname: qa-fix\n---\n")
    (claude / "skills" / "sync-langs" / "SKILL.md").write_text("")
    (claude / "commands").mkdir()
    (claude / "commands" / "deploy.md").write_text("")
    assert agent.options(tmp_path, None).skills == ["deploy", "qa-fix", "sync-langs"]


def test_model_label() -> None:
    assert agent.model_label("claude-sonnet-5-5") == "Sonnet 5.5"
    assert agent.model_label("claude-haiku-4-5-20251001") == "Haiku 4.5"
    assert agent.model_label("claude-sonnet-5") == "Sonnet 5"
    assert agent.model_label("claude-opus-5-20260901") == "Opus 5"
    assert agent.model_label("sonnet") == "Sonnet"
    assert agent.model_label("glm-4.6") == "glm-4.6"


def test_a_turn_names_its_model() -> None:
    usage = {
        "claude-haiku-4-5-20251001": {"costUSD": 0.001},
        "claude-sonnet-5-5": {"costUSD": 0.42},
    }
    [end] = agent.entries(
        Path(), _result(total_cost_usd=0.42, model_usage=usage), False, False
    )
    assert end.detail.startswith("Sonnet 5.5 · Usage estimé : 0,42 $")


def _fake_cli(tmp_path: Path, status: dict[str, Any]) -> str:
    cli = tmp_path / "claude"
    cli.write_text(f"#!/bin/sh\necho '{json.dumps(status)}'\n", encoding="utf8")
    cli.chmod(0o755)
    return str(cli)


def test_logged_in(tmp_path: Path) -> None:
    status = {"loggedIn": True, "authMethod": "claude.ai", "email": "a@b.fr"}
    assert agent.logged_in(_fake_cli(tmp_path, status)) == (True, "a@b.fr")
    ok, why = agent.logged_in(_fake_cli(tmp_path, {"loggedIn": False}))
    assert not ok
    assert "aucun compte" in why
    ok, why = agent.logged_in(
        _fake_cli(tmp_path, {"loggedIn": True, "authMethod": "apiKey"})
    )
    assert not ok
    assert "apiKey" in why
    assert agent.logged_in(str(tmp_path / "missing"))[0] is False


Replies = Callable[[str], list[Any]]


class FakeClient:
    """Stands for `ClaudeSDKClient`: answers each prompt with `replies(prompt)`.

    A prompt `attends` makes it work until interrupted.
    """

    def __init__(self, options: ClaudeAgentOptions, replies: Replies) -> None:
        self.options = options
        self._replies = replies
        self.prompts: list[str] = []
        self.interrupted = False
        self.disconnected = False
        self.models: list[str | None] = []

    async def connect(self) -> None:
        if self.options.cwd and "panne" in str(self.options.cwd):
            msg = "Claude Code introuvable"
            raise RuntimeError(msg)

    async def query(self, prompt: str) -> None:
        self.prompts.append(prompt)

    async def receive_response(self) -> AsyncIterator[Any]:
        if self.prompts[-1].endswith("écris"):
            cwd = Path(str(self.options.cwd))
            (cwd / "client" / "abc" / "deck.yml").write_text("name: x\n", "utf8")
            (cwd / "nouveau.md").write_text("nouveau\n", "utf8")
            yield _assistant(TextBlock("Écrit."))
            yield _result()
            return
        if self.prompts[-1] == "limite":
            yield RateLimitEvent(
                RateLimitInfo(
                    "rejected",
                    resets_at=int(time()) + 3600,
                    raw={"unifiedWindows": {"five_hour": {"utilization": 1.0}}},
                ),
                "u",
                "s",
            )
            yield _result(is_error=True, errors=["limit"])
            return
        if self.prompts[-1] == "demande":
            # As Claude Code asks: the tool use, then the permission request.
            yield _assistant(ToolUseBlock("q", agent.ASK, _QUESTIONS))
            assert self.options.can_use_tool is not None
            decision = await self.options.can_use_tool(
                agent.ASK, _QUESTIONS, ToolPermissionContext(tool_use_id="q")
            )
            if isinstance(decision, PermissionResultAllow):
                assert decision.updated_input is not None
                yield _assistant(
                    TextBlock(f"Reçu : {decision.updated_input['answers']}")
                )
            else:
                yield _assistant(TextBlock(f"Refusé : {decision.message}"))
            yield _result()
            return
        if self.prompts[-1] == "déconnecté":
            # As Claude Code answers once its login went (2.1.283).
            yield AssistantMessage(
                [TextBlock("Not logged in · Please run /login")],
                "<synthetic>",
                error="authentication_failed",
            )
            yield _result(is_error=True, result="Not logged in · Please run /login")
            return
        if self.prompts[-1] == "plantage":
            # As the SDK fails when Claude Code exits: its stderr says why.
            assert self.options.stderr is not None
            self.options.stderr('[claude-code:diagnostic] {"a": 1}')
            self.options.stderr("No conversation found with session ID: abc")
            msg = "Command failed with exit code 1"
            raise ProcessError(
                msg,
                exit_code=1,
                stderr="Check stderr output for details",
            )
        if self.prompts[-1] == "attends":
            while not self.interrupted:
                await asyncio.sleep(0.01)
            # As Claude Code ends an interrupted turn.
            yield _result(is_error=True, errors=["[ede_diagnostic] result_type=user"])
            return
        for message in self._replies(self.prompts[-1]):
            yield message

    async def set_model(self, model: str | None = None) -> None:
        self.models.append(model)

    async def interrupt(self) -> None:
        self.interrupted = True

    async def disconnect(self) -> None:
        self.disconnected = True


class FakeFactory:
    def __init__(self) -> None:
        self.clients: list[FakeClient] = []
        self.context = 70_000
        """The context's size each call reports."""

    def __call__(self, options: ClaudeAgentOptions) -> FakeClient:
        def replies(prompt: str) -> list[Any]:
            return [
                _assistant(
                    TextBlock(f"Fait : {prompt}"),
                    ToolUseBlock("1", "Edit", {"file_path": "content/a.md"}),
                    context=self.context,
                ),
                _result(session=f"session-{len(self.clients)}"),
            ]

        self.clients.append(FakeClient(options, replies))
        return self.clients[-1]


def _wait_idle(conversation: Conversation, timeout: float = 10) -> None:
    deadline = monotonic() + timeout
    while conversation.running:
        assert monotonic() < deadline, "the agent's turn never ended"
        sleep(0.02)


def _wait_asked(factory: FakeFactory, timeout: float = 10) -> None:
    deadline = monotonic() + timeout
    while not (factory.clients and factory.clients[-1].prompts):
        assert monotonic() < deadline, "the agent's turn never started"
        sleep(0.02)


@fixture
def factory() -> FakeFactory:
    return FakeFactory()


@fixture
def logged_in() -> Login:
    return Login(check=lambda: (True, "a@b.fr"))


@fixture
def agent_client(
    workspace: Path, repository: Path, factory: FakeFactory, logged_in: Login
) -> Iterator[TestClient]:
    # As a context manager: the agent's turn runs in the app's event loop,
    # which must outlive the request starting it.
    app = create_app(repository, agents=Agents(factory), login=logged_in)
    with TestClient(app, base_url="http://localhost:8421") as client:
        yield client


def _conversation(client: TestClient, workspace: Path) -> Conversation:
    return client.app.state.studio.agents.conversation(workspace)  # pyrefly: ignore[missing-attribute]


def test_the_pages_show_the_panel(agent_client: TestClient) -> None:
    page = agent_client.get("/espaces/demo").text
    assert 'id="agent"' in page
    assert f'data-events="{BASE}/evenements"' in page
    assert "/static/agent.js" in page


def test_a_turn_is_kept_and_resumed(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    agents = agent_client.app.state.studio.agents  # pyrefly: ignore[missing-attribute]
    assert agents.connected() == []
    response = agent_client.post(
        f"{BASE}/message", data={"message": "Relis\r\nla partie 2"}, headers=ORIGIN
    )
    assert response.status_code == 204
    conversation = _conversation(agent_client, workspace)
    _wait_idle(conversation)
    assert agents.connected() == [workspace]

    assert factory.clients[0].prompts == ["Relis\nla partie 2"]
    assert factory.clients[0].options.resume is None
    assert [(e.kind, e.text) for e in conversation.entries] == [
        ("person", "Relis\nla partie 2"),
        ("text", "Fait : Relis\nla partie 2"),
        ("tool", "Modifie"),
        ("end", "Terminé en 2 s"),
    ]
    assert conversation.session == "session-1"

    # studioz restarted: the transcript is back, the session resumed.
    again = Conversation(workspace, factory)
    assert again.entries == conversation.entries
    asyncio.run(_send_and_wait(again, "Et la partie 3"))
    assert factory.clients[1].options.resume == "session-1"
    assert again.entries[-1].text == "Terminé en 2 s"
    assert again.session == "session-2"


async def _send_and_wait(
    conversation: Conversation, prompt: str, model: str | None = None
) -> None:
    assert await conversation.send(prompt, model=model)
    assert conversation._task is not None
    await conversation._task


def test_a_turn_runs_on_its_model(workspace: Path, factory: FakeFactory) -> None:
    conversation = Agents(factory, model="haiku").conversation(workspace)

    async def turns() -> None:
        await _send_and_wait(conversation, "un")
        # A workflow's turn: the same Claude Code, on another model.
        await _send_and_wait(conversation, "deux", model="opus")
        await _send_and_wait(conversation, "trois")
        # Started again (idle, or a restart): on the conversation's model.
        await conversation._disconnect()
        await _send_and_wait(conversation, "quatre")

    asyncio.run(turns())
    assert [client.options.model for client in factory.clients] == ["haiku", "haiku"]
    assert factory.clients[0].models == ["opus", "haiku"]
    assert factory.clients[1].models == []


def test_each_turn_shows_its_own_cost(workspace: Path) -> None:
    # Claude Code reports what its session spent, the turns of the processes
    # before it included when resumed; a new session starts from zero.
    totals = iter([0.10, 0.25, 0.30, 0.05])
    clients: list[FakeClient] = []

    def factory(options: ClaudeAgentOptions) -> FakeClient:
        clients.append(
            FakeClient(options, lambda _: [_result(total_cost_usd=next(totals))])
        )
        return clients[-1]

    conversation = Conversation(workspace, factory)
    shown: list[str] = []

    def costs() -> None:
        shown.extend(
            e.detail.removeprefix("Usage estimé : ")[:6]
            for e in conversation.entries
            if e.kind == "end"
        )

    async def turns() -> None:
        await _send_and_wait(conversation, "un")
        await _send_and_wait(conversation, "deux")
        # Resumed by another process (idle, a restart, taken back).
        await conversation._disconnect()
        await _send_and_wait(conversation, "trois")
        costs()
        await conversation.reset()
        await _send_and_wait(conversation, "quatre")
        costs()

    asyncio.run(turns())
    assert shown == ["0,10 $", "0,15 $", "0,05 $", "0,05 $"]


def test_one_turn_at_a_time_and_stop(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    agent_client.post(f"{BASE}/message", data={"message": "attends"}, headers=ORIGIN)
    conversation = _conversation(agent_client, workspace)
    assert conversation.running

    busy = agent_client.post(
        f"{BASE}/message", data={"message": "autre chose"}, headers=ORIGIN
    )
    assert busy.status_code == 409
    assert busy.json() == {"error": "L'agent travaille encore"}

    _wait_asked(factory)
    stopped = agent_client.post(f"{BASE}/arreter", headers=ORIGIN)
    assert stopped.status_code == 204
    _wait_idle(conversation)
    assert conversation.entries[-1].text == "Arrêté au bout de 2 s"
    assert factory.clients[0].prompts == ["attends"]


def test_stopping_while_claude_code_starts(
    agent_client: TestClient,
    workspace: Path,
    factory: FakeFactory,
    monkeypatch: MonkeyPatch,
) -> None:
    started = Event()

    async def connect(_: FakeClient) -> None:
        while not started.is_set():
            await asyncio.sleep(0.01)

    monkeypatch.setattr(FakeClient, "connect", connect)
    conversation = _conversation(agent_client, workspace)
    conversation._note = "(Note.)"
    agent_client.post(f"{BASE}/message", data={"message": "attends"}, headers=ORIGIN)

    assert agent_client.post(f"{BASE}/arreter", headers=ORIGIN).status_code == 204
    started.set()
    _wait_idle(conversation)
    assert conversation.entries[-1].text == (
        "Arrêté avant de commencer : l'agent n'a pas reçu le message"
    )
    assert factory.clients[0].prompts == []

    # The next message starts a turn, with what the agent hasn't been told yet.
    agent_client.post(f"{BASE}/message", data={"message": "Bonjour"}, headers=ORIGIN)
    _wait_idle(conversation)
    assert factory.clients[0].prompts == ["(Note.)\n\nBonjour"]
    assert conversation.entries[-1].text == "Terminé en 2 s"


def test_not_logged_in(workspace: Path, repository: Path, factory: FakeFactory) -> None:
    login = Login(check=lambda: (False, "Claude Code n'est connecté à aucun compte"))
    app = create_app(repository, agents=Agents(factory), login=login)
    with TestClient(app, base_url="http://localhost:8421") as client:
        response = client.post(
            f"{BASE}/message", data={"message": "Bonjour"}, headers=ORIGIN
        )
    assert response.status_code == 409
    assert "aucun compte" in response.json()["error"]
    assert not factory.clients


def test_no_turn_without_the_sandbox(
    workspace: Path,
    repository: Path,
    factory: FakeFactory,
    logged_in: Login,
    monkeypatch: Any,
) -> None:
    problem = "Le bac à sable de l'agent ne démarre pas"
    monkeypatch.setattr("studioz.agent.sandbox_problem", lambda: problem)
    app = create_app(repository, agents=Agents(factory), login=logged_in)
    with TestClient(app, base_url="http://localhost:8421") as client:
        response = client.post(
            f"{BASE}/message", data={"message": "Bonjour"}, headers=ORIGIN
        )
    assert response.status_code == 409
    assert response.json()["error"] == problem
    assert not factory.clients


def _bwrap(code: int, stderr: str = "") -> Callable[..., Any]:
    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert command[0] == "bwrap"
        assert "--unshare-net" in command
        return subprocess.CompletedProcess(command, code, "", stderr)

    return run


def test_sandbox_problem() -> None:
    def found(command: str) -> str:
        return f"/usr/bin/{command}"

    assert sandbox_problem(_bwrap(0), found) == ""
    loopback = "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted"
    refused = sandbox_problem(_bwrap(1, loopback), found)
    assert loopback in refused
    assert "AppArmor" in refused
    assert "README" in refused
    assert "code 1" in sandbox_problem(_bwrap(1), found)

    def no_socat(command: str) -> str | None:
        return None if command == "socat" else found(command)

    assert "apt install bubblewrap socat" in sandbox_problem(_bwrap(0), no_socat)

    def broken(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, 10)

    assert "timed out" in sandbox_problem(broken, found)


def test_messages_refused_from_another_site(
    agent_client: TestClient, factory: FakeFactory
) -> None:
    response = agent_client.post(
        f"{BASE}/message",
        data={"message": "git push"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert not factory.clients


def test_a_new_conversation_forgets_the_old_one(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    agent_client.post(f"{BASE}/message", data={"message": "Bonjour"}, headers=ORIGIN)
    conversation = _conversation(agent_client, workspace)
    _wait_idle(conversation)
    assert (workspace / AGENT_DIR / "transcript.jsonl").is_file()

    response = agent_client.post(f"{BASE}/nouvelle", headers=ORIGIN)

    assert response.status_code == 204
    assert conversation.entries == []
    assert conversation.session is None
    assert not (workspace / AGENT_DIR / "transcript.jsonl").exists()
    assert factory.clients[0].disconnected


def test_a_message_about_another_file_starts_afresh(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    def say(message: str, about: str = "") -> None:
        response = agent_client.post(
            f"{BASE}/message", data={"message": message, "about": about}, headers=ORIGIN
        )
        assert response.status_code == 204
        _wait_idle(conversation)

    conversation = _conversation(agent_client, workspace)
    say("Aligne les T", "content/a.md")
    say("merci")
    # The same file, then a follow-up: the same conversation.
    say("Et la ligne 3", "content/a.md")
    assert len(factory.clients) == 1
    assert conversation.about == "content/a.md"
    assert not conversation.aside

    say("Le schéma est moche", "content/b.md")

    assert factory.clients[0].disconnected
    assert factory.clients[1].options.resume is None
    assert conversation.about == "content/b.md"
    assert conversation.aside
    assert [(e.kind, e.text) for e in conversation.entries[:2]] == [
        ("aside", "Nouvelle conversation : autre fichier (content/b.md)"),
        ("person", "Le schéma est moche"),
    ]
    assert "content/a.md" in conversation.entries[0].detail

    taken = agent_client.post(f"{BASE}/precedente", headers=ORIGIN)

    assert taken.status_code == 204
    assert conversation.about == "content/a.md"
    assert conversation.session == "session-1"
    assert conversation.entries[0] == Entry(
        "person", "Aligne les T", at=conversation.entries[0].at
    )
    taken_back = conversation.entries[-1]
    assert taken_back.text == "Conversation précédente reprise (content/a.md)"
    assert taken_back.detail == "Celle sur content/b.md est mise de côté."
    say("Encore", "content/a.md")
    assert factory.clients[2].options.resume == "session-1"
    # And back again: the conversation about b.md was kept aside.
    assert agent_client.post(f"{BASE}/precedente", headers=ORIGIN).status_code == 204
    assert conversation.about == "content/b.md"
    assert conversation.session == "session-2"


def _slide(page: int, file: str | None = "content/a.md", line: int = 3) -> str:
    title = f"Cadre {page}"
    return json.dumps({"page": page, "title": title, "file": file, "line": line})


def test_a_message_names_the_slide_in_view(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    def say(message: str, slide: str = "", about: str = "") -> None:
        response = agent_client.post(
            f"{BASE}/message",
            data={"message": message, "slide": slide, "about": about},
            headers=ORIGIN,
        )
        assert response.status_code == 204
        _wait_idle(conversation)

    conversation = _conversation(agent_client, workspace)
    # Short: another file's message follows it, setting nothing aside.
    factory.context = agent.ASIDE_FROM - 1
    say("Cette diapositive est moche", _slide(10))

    assert factory.clients[0].prompts == [
        "(La personne regarde, dans studioz, le cadre « Cadre 10 » : content/a.md, "
        "ligne 3, page 10 du PDF.)\n\nCette diapositive est moche"
    ]
    person = conversation.entries[0]
    assert (person.text, person.detail) == (
        "Cette diapositive est moche",
        "Diapositive en vue : p. 10, « Cadre 10 »",
    )
    assert conversation.about == "content/a.md"

    # Another slide of the same file, or the same one again: a follow-up.
    say("Aligne les T", _slide(11, line=9))
    say("merci", _slide(11, line=9))
    assert len(factory.clients) == 1
    assert factory.clients[0].prompts[-1].endswith("ligne 9, page 11 du PDF.)\n\nmerci")

    # The editor's file wins, and the slide stays the one seen last.
    say("Et ce passage", _slide(11, line=9), about="content/c.md")
    assert conversation.about == "content/c.md"
    assert not conversation.aside
    factory.context = agent.ASIDE_FROM
    say("Encore", _slide(11, line=9))
    assert conversation.about == "content/c.md"

    # Another file's slide, the conversation past `ASIDE_FROM`: a new one.
    say("Et celle-ci ?", _slide(20, "content/b.md"))
    assert conversation.about == "content/b.md"
    assert conversation.aside
    assert [e.kind for e in conversation.entries[:2]] == ["aside", "person"]

    # Taken back, the conversation remembers its own last slide.
    assert agent_client.post(f"{BASE}/precedente", headers=ORIGIN).status_code == 204
    assert conversation.about == "content/c.md"
    say("Revenons-y", _slide(11, line=9))
    assert conversation.about == "content/c.md"

    # And it is kept for the file it was set aside for: still on b.md's slide,
    # the person goes on with it.
    clients = len(factory.clients)
    assert conversation.stays == ("content/c.md", "content/b.md")
    say("Et celle-ci, finalement", _slide(20, "content/b.md"))
    assert len(factory.clients) == clients
    assert conversation.about == "content/b.md"
    # Not for a third file (the slide on a.md).
    say("Et ce cadre", _slide(11, line=9))
    assert len(factory.clients) == clients + 1
    assert conversation.about == "content/a.md"


def test_the_person_stays_in_the_conversation(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    def say(message: str, about: str = "") -> None:
        response = agent_client.post(
            f"{BASE}/message", data={"message": message, "about": about}, headers=ORIGIN
        )
        assert response.status_code == 204
        _wait_idle(conversation)

    conversation = _conversation(agent_client, workspace)
    assert not conversation.afresh_from
    say("Aligne les T", "content/a.md")
    assert conversation.afresh_from
    assert conversation.afresh_for("content/b.md")
    assert not conversation.afresh_for("content/a.md")
    assert not conversation.afresh_for(None)

    stayed = agent_client.post(
        f"{BASE}/rester", data={"file": "content/b.md"}, headers=ORIGIN
    )

    assert stayed.status_code == 204
    assert conversation.stays == ("content/a.md", "content/b.md")
    assert not conversation.afresh_for("content/b.md")
    say("Le schéma de b est moche", "content/b.md")
    # Back to a.md: the task goes on in the same conversation.
    say("Et sa référence dans a", "content/a.md")
    assert len(factory.clients) == 1
    assert not conversation.aside

    # A third file: a new conversation, which forgets the files kept.
    say("Autre chose", "content/c.md")
    assert len(factory.clients) == 2
    assert conversation.stays == ()
    assert conversation.aside


def test_staying_needs_a_file(agent_client: TestClient) -> None:
    response = agent_client.post(f"{BASE}/rester", data={"file": " "}, headers=ORIGIN)
    assert response.status_code == 422


def test_a_new_conversation_forgets_the_files_kept(
    workspace: Path, factory: FakeFactory
) -> None:
    conversation = Conversation(workspace, factory)

    async def turns() -> None:
        await _send_about(conversation, "Un", "content/a.md")
        await conversation.stay("content/b.md")
        assert conversation.stays == ("content/a.md", "content/b.md")
        await conversation.reset()

    asyncio.run(turns())
    assert conversation.stays == ()


def test_a_workflow_conversation_keeps_no_file(
    workspace: Path, factory: FakeFactory
) -> None:
    conversation = Conversation(workspace, factory)

    async def turns() -> None:
        await _send_about(conversation, "/qa-formation", agent.MANY)
        await conversation.stay("content/b.md")

    asyncio.run(turns())
    assert conversation.stays == ()
    assert not conversation.afresh_from


def test_the_panel_says_a_message_would_start_afresh(
    agent_client: TestClient,
) -> None:
    page = agent_client.get("/espaces/demo").text
    assert 'id="agent-afresh" hidden' in page
    assert "data-agent-stay" in page


def test_a_slide_without_a_source(workspace: Path, factory: FakeFactory) -> None:
    conversation = Conversation(workspace, factory)
    slide = agent.Slide.parse(_slide(4, file=None))
    assert slide == agent.Slide(4, "Cadre 4")

    async def turn() -> None:
        assert await conversation.send("Pourquoi ?", slide=slide)
        assert conversation._task is not None
        await conversation._task

    asyncio.run(turn())
    told = factory.clients[0].prompts[0]
    assert told.startswith(
        "(La personne regarde, dans studioz, la page 4 du PDF : "
        "le cadre « Cadre 4 », dont la source est introuvable.)"
    )
    assert conversation.about is None


@mark.parametrize(
    "raw",
    [
        "",
        "pas du json",
        "[]",
        '{"page": 0, "title": "T"}',
        '{"page": 2}',
        '{"page": 2, "title": "T", "file": 3}',
        '{"page": 2, "title": "T", "file": "a.md", "line": "3"}',
    ],
)
def test_no_slide_from_what_a_page_posts(raw: str) -> None:
    assert agent.Slide.parse(raw) is None


def test_the_panel_shows_the_slide_in_view(agent_client: TestClient) -> None:
    page = agent_client.get("/espaces/demo").text
    assert 'id="agent-slide" hidden' in page
    assert "data-agent-slide-toggle" in page  # It can be dropped from a message.


def test_a_short_conversation_follows_the_file(
    workspace: Path, factory: FakeFactory
) -> None:
    # A new conversation would cost more than it saves.
    factory.context = agent.ASIDE_FROM - 1
    conversation = Conversation(workspace, factory)

    async def turns() -> None:
        await _send_about(conversation, "Un", "content/a.md")
        await _send_about(conversation, "Deux", "content/b.md")
        assert len(factory.clients) == 1
        assert not conversation.aside
        assert conversation.about == "content/b.md"
        # Grown past it: about another file, a new one.
        factory.context = agent.ASIDE_FROM
        await _send_about(conversation, "Trois", "content/b.md")
        await _send_about(conversation, "Quatre", "content/a.md")

    asyncio.run(turns())
    assert len(factory.clients) == 2
    assert conversation.aside
    assert conversation.entries[0].kind == "aside"


def test_the_context_size_is_kept(workspace: Path) -> None:
    sizes = iter([45_000, 120_000])

    def factory(options: ClaudeAgentOptions) -> FakeClient:
        return FakeClient(
            options,
            lambda _: [
                _assistant(TextBlock("Je lis"), context=next(sizes)),
                # A subagent's calls read its own context.
                _assistant(TextBlock("Sous-agent"), parent="t", context=5_000),
                _assistant(TextBlock("Fait"), context=next(sizes)),
                _result(),
            ],
        )

    conversation = Conversation(workspace, factory)
    assert conversation.context is None

    async def turns() -> None:
        await _send_and_wait(conversation, "Relis")
        assert conversation.context == 120_000
        assert Conversation(workspace, factory).context == 120_000
        await conversation.reset()

    asyncio.run(turns())
    assert conversation.context is None


def test_context_summary() -> None:
    assert agent.context_summary(None) == {"text": "", "title": "", "long": False}
    short = agent.context_summary(45_400)
    assert short["text"] == "Contexte : 45 k"
    assert "relit les 45\u202f400 jetons" in str(short["title"])
    assert short["long"] is False
    assert agent.context_summary(agent.LONG)["long"] is True


def test_the_panel_suggests_a_new_conversation(agent_client: TestClient) -> None:
    page = agent_client.get("/espaces/demo").text
    assert 'id="agent-context"' in page
    assert 'id="agent-long" hidden' in page


def test_nothing_to_take_back(agent_client: TestClient) -> None:
    response = agent_client.post(f"{BASE}/precedente", headers=ORIGIN)
    assert response.status_code == 409
    assert response.json() == {"error": "Aucune conversation mise de côté"}


def test_a_workflow_conversation_is_kept(workspace: Path, factory: FakeFactory) -> None:
    conversation = Conversation(workspace, factory)

    async def turns() -> None:
        assert await conversation.send("/qa-formation", about=agent.MANY)
        assert conversation._task is not None
        await conversation._task
        assert await conversation.send("Corrige", about="content/a.md")
        await conversation._task
        assert await conversation.send("Et celui-ci", about="content/b.md")
        await conversation._task

    asyncio.run(turns())
    assert len(factory.clients) == 1
    assert conversation.about == agent.MANY
    assert not conversation.aside


def test_a_new_conversation_forgets_its_file(
    workspace: Path, factory: FakeFactory
) -> None:
    conversation = Conversation(workspace, factory)

    async def turns() -> None:
        await _send_about(conversation, "Un", "content/a.md")
        await conversation.reset()
        assert conversation.about is None
        # Nothing to set aside: the conversation adopts the file.
        await _send_about(conversation, "Deux", "content/b.md")

    asyncio.run(turns())
    assert conversation.about == "content/b.md"
    assert not conversation.aside
    assert conversation.entries[0].kind == "person"


async def _send_about(conversation: Conversation, prompt: str, about: str) -> None:
    assert await conversation.send(prompt, about=about)
    assert conversation._task is not None
    await conversation._task


def test_a_question_set_aside_with_its_conversation(
    deferring: Callable[[], TestClient], workspace: Path
) -> None:
    client = deferring()
    conversation = _ask_later(client, workspace)
    (workspace / AGENT_DIR / "about").write_text("content/a.md", "utf8")
    (workspace / AGENT_DIR / "context").write_text("80000", "utf8")
    client.post(
        f"{BASE}/message",
        data={"message": "Autre chose", "about": "content/b.md"},
        headers=ORIGIN,
    )
    _wait_idle(conversation)
    assert conversation.question is None
    aside = workspace / AGENT_DIR / "precedente" / "question.json"
    assert "La personne a écrit un message" in aside.read_text("utf8")


def test_a_failing_agent_ends_its_turn(tmp_path: Path, factory: FakeFactory) -> None:
    failures: list[None] = []
    conversation = Conversation(
        tmp_path / "panne", factory, failed=lambda: failures.append(None)
    )
    asyncio.run(_send_and_wait(conversation, "Bonjour"))
    assert not conversation.running
    last = conversation.entries[-1]
    assert (last.kind, last.text, last.detail) == (
        "error",
        "L'agent s'est arrêté : renvoyez votre message, il redémarre.",
        "Claude Code introuvable",
    )
    assert failures


def test_claude_code_stopping_shows_its_stderr(
    tmp_path: Path, factory: FakeFactory
) -> None:
    conversation = Conversation(tmp_path, factory)
    asyncio.run(_send_and_wait(conversation, "plantage"))
    last = conversation.entries[-1]
    assert last.kind == "error"
    assert "Nouvelle conversation" in last.text
    # Its meaningful line, not the SDK's constant nor a diagnostic.
    assert last.detail == "No conversation found with session ID: abc"
    assert factory.clients[0].disconnected


def test_an_api_error_names_its_fix(tmp_path: Path, factory: FakeFactory) -> None:
    failures: list[None] = []
    conversation = Conversation(tmp_path, factory, failed=lambda: failures.append(None))
    asyncio.run(_send_and_wait(conversation, "déconnecté"))
    # One entry, the fix in French, Claude Code's words under it.
    [error] = [e for e in conversation.entries if e.kind != "person"]
    assert error.kind == "error"
    assert "uv run studioz login" in error.text
    assert error.detail == "Not logged in · Please run /login"
    assert failures
    # Unknown errors still say what to do; a limit isn't one.
    unknown = AssistantMessage([TextBlock("Bad")], "m", error="invalid_request")
    [entry] = agent.entries(tmp_path, unknown)
    assert (entry.kind, entry.detail) == ("error", "Bad")
    assert "nouvelle conversation" in entry.text
    limit = AssistantMessage([TextBlock("Limit")], "m", error="rate_limit")
    assert [(e.kind, e.text) for e in agent.entries(tmp_path, limit)] == [
        ("text", "Limit")
    ]


def test_a_lost_login_is_checked_again(
    workspace: Path, repository: Path, factory: FakeFactory
) -> None:
    checks: list[bool] = []

    def check() -> tuple[bool, str]:
        # Logged in until a turn finds it went.
        checks.append(not checks)
        return checks[-1], "a@b.fr" if checks[
            -1
        ] else "Claude Code n'est connecté à aucun compte"

    app = create_app(repository, agents=Agents(factory), login=Login(check=check))
    with TestClient(app, base_url="http://localhost:8421") as client:
        sent = client.post(
            f"{BASE}/message", data={"message": "déconnecté"}, headers=ORIGIN
        )
        assert sent.status_code == 204
        _wait_idle(_conversation(client, workspace))
        again = client.post(
            f"{BASE}/message", data={"message": "Bonjour"}, headers=ORIGIN
        )
    assert again.status_code == 409
    assert "aucun compte" in again.json()["error"]
    assert len(factory.clients[0].prompts) == 1


def test_an_idle_agent_is_stopped(
    tmp_path: Path, factory: FakeFactory, monkeypatch: Any
) -> None:
    conversation = Conversation(tmp_path, factory)

    async def scenario() -> None:
        await _send_and_wait(conversation, "Bonjour")
        await conversation.stop_if_idle()
        assert not factory.clients[0].disconnected
        monkeypatch.setattr(agent, "_IDLE_AFTER", -1)
        await conversation.stop_if_idle()

    asyncio.run(scenario())
    assert factory.clients[0].disconnected


def test_the_transcript_skips_damaged_lines(tmp_path: Path) -> None:
    directory = tmp_path / AGENT_DIR
    directory.mkdir(parents=True)
    kept = {"kind": "text", "text": "Bonjour", "detail": "", "at": "now"}
    (directory / "transcript.jsonl").write_text(
        f'{json.dumps(kept)}\n{{"kind": "text"\n{{"other": 1}}\n', encoding="utf8"
    )
    assert Conversation(tmp_path).entries == [Entry(**kept)]


@mark.parametrize("logged", [True, False])
def test_login_runs_claude_code(
    tmp_path: Path, monkeypatch: Any, capsys: Any, logged: bool
) -> None:
    called = tmp_path / "called"
    status = json.dumps(
        {"loggedIn": logged, "authMethod": "claude.ai", "email": "a@b.fr"}
    )
    cli = tmp_path / "claude"
    # Says it succeeded whatever happened, as after a wrong code.
    cli.write_text(
        f'#!/bin/sh\necho "$@" >> {called}\n'
        f"[ \"$2\" = status ] && echo '{status}' || echo 'Login successful'\n",
        encoding="utf8",
    )
    cli.chmod(0o755)
    monkeypatch.setattr(agent, "claude_cli", lambda: str(cli))

    if logged:
        login()
        assert "votre compte Claude (a@b.fr)" in capsys.readouterr().out
    else:
        with raises(SystemExit) as exited:
            login()
        assert exited.value.code == 1
        out = capsys.readouterr().out
        assert "aucun compte" in out
        assert "relancez « uv run studioz login »" in out
    assert called.read_text(encoding="utf8").splitlines() == [
        "auth login --claudeai",
        "auth status --json",
    ]


def _wait_question(conversation: Conversation, timeout: float = 10) -> int:
    # Its entry comes just after, the transcript written in between: the app's
    # loop sees both at once, this thread may not.
    deadline = monotonic() + timeout
    while (question := conversation.question) is None or not any(
        entry.kind == "question" for entry in conversation.entries
    ):
        assert monotonic() < deadline, "the agent never asked"
        sleep(0.02)
    return question.id


def test_the_agent_asks_and_waits_for_the_answer(
    agent_client: TestClient, workspace: Path
) -> None:
    agent_client.post(f"{BASE}/message", data={"message": "demande"}, headers=ORIGIN)
    conversation = _conversation(agent_client, workspace)
    question = _wait_question(conversation)
    assert conversation.running
    assert [e.kind for e in conversation.entries] == ["person", "question"]
    assert conversation.entries[-1].text == "Quelle couleur ?\nQuels fruits ?"

    def reply(**fields: Any) -> Any:
        return agent_client.post(f"{BASE}/reponse", data=fields, headers=ORIGIN)

    unanswered = reply(question=str(question), q0="Rouge")
    assert unanswered.status_code == 422
    assert unanswered.json() == {"error": "Pas de réponse à « Quels fruits ? »"}
    assert reply(question="999", q0="Rouge", q1="Kiwi").status_code == 409

    answered = reply(question=str(question), q0="Rouge", q1=["Kiwi", "Pomme"])
    assert answered.status_code == 204
    _wait_idle(conversation)

    answers = {"Quelle couleur ?": "Rouge", "Quels fruits ?": "Pomme, Kiwi"}
    assert [(e.kind, e.text) for e in conversation.entries][1:] == [
        ("question", "Quelle couleur ?\nQuels fruits ?"),
        ("person", "Quelle couleur ? → Rouge\nQuels fruits ? → Pomme, Kiwi"),
        ("text", f"Reçu : {answers}"),
        ("end", "Terminé en 2 s"),
    ]
    assert conversation.question is None
    assert reply(question=str(question), q0="Bleu", q1="Kiwi").status_code == 409


def test_stopping_drops_the_question(agent_client: TestClient, workspace: Path) -> None:
    agent_client.post(f"{BASE}/message", data={"message": "demande"}, headers=ORIGIN)
    conversation = _conversation(agent_client, workspace)
    _wait_question(conversation)

    agent_client.post(f"{BASE}/arreter", headers=ORIGIN)
    _wait_idle(conversation)

    assert conversation.question is None
    assert [e.text for e in conversation.entries][-2:] == [
        "Refusé : La personne a arrêté sans répondre.",
        "Arrêté au bout de 2 s",
    ]


def test_the_question_form(agent_client: TestClient, workspace: Path) -> None:
    from studioz.app import _agent_question

    agent_client.post(f"{BASE}/message", data={"message": "demande"}, headers=ORIGIN)
    conversation = _conversation(agent_client, workspace)
    _wait_question(conversation)
    form = _agent_question(conversation.question)
    assert f'name="question" value="{conversation.question.id}"' in form  # pyrefly: ignore[missing-attribute]
    assert '<input type="radio" name="q0" value="Rouge">' in form
    assert '<input type="checkbox" name="q1" value="Kiwi">' in form
    assert f'<input type="radio" name="q0" value="{OTHER}">' in form
    assert 'name="q1-autre"' in form
    assert "La couleur rouge" in form
    agent_client.post(f"{BASE}/arreter", headers=ORIGIN)
    _wait_idle(conversation)


def test_the_agent_text_is_markdown_without_html() -> None:
    from studioz.app import _agent_entry

    html = _agent_entry(
        Entry(
            "text",
            "Tu veux **eni/ml5**.\n\n"
            "<script>alert(1)</script> [x](javascript:alert(1))",
        )
    )
    assert "<strong>eni/ml5</strong>" in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert 'href="javascript' not in html
    # Only the agent's text: the person's stays as typed.
    assert "**a**" in _agent_entry(Entry("person", "**a**"))


def test_the_agent_links_open_a_new_tab() -> None:
    from studioz.app import _agent_entry

    html = _agent_entry(
        Entry(
            "text", "Voir [la doc](https://example.org/a) ou <https://example.org/b>."
        )
    )
    for url in ("https://example.org/a", "https://example.org/b"):
        assert f'href="{url}" target="_blank" rel="noopener noreferrer"' in html


def test_static_files_are_checked_again(agent_client: TestClient) -> None:
    response = agent_client.get("/static/agent.js")
    assert response.headers["Cache-Control"] == "no-cache"
    again = agent_client.get(
        "/static/agent.js", headers={"If-None-Match": response.headers["ETag"]}
    )
    assert again.status_code == 304


def test_undo_the_last_turn(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    agent_client.post(f"{BASE}/message", data={"message": "écris"}, headers=ORIGIN)
    conversation = _conversation(agent_client, workspace)
    _wait_idle(conversation)
    assert [(e.kind, e.text, e.detail) for e in conversation.entries][-3:] == [
        ("text", "Écrit.", ""),
        (
            "changes",
            "2 fichiers modifiés par ce tour",
            "client/abc/deck.yml\nnouveau.md",
        ),
        ("end", "Terminé en 2 s", ""),
    ]

    response = agent_client.post(f"{BASE}/annuler", headers=ORIGIN)

    assert response.status_code == 204
    deck = workspace / "client" / "abc" / "deck.yml"
    assert deck.read_text(encoding="utf8") == "name: abc\n"
    assert not (workspace / "nouveau.md").exists()
    assert conversation.entries[-1].text == "Tour annulé : 2 fichier(s) remis"
    assert conversation.undoable is None
    again = agent_client.post(f"{BASE}/annuler", headers=ORIGIN)
    assert again.status_code == 409
    assert again.json() == {"error": "Aucun tour à annuler"}

    # The agent hears of it with the next message; the transcript shows
    # the person's own words.
    agent_client.post(f"{BASE}/message", data={"message": "Et ?"}, headers=ORIGIN)
    _wait_idle(conversation)
    told = factory.clients[0].prompts[-1]
    assert told.startswith("(La personne a annulé ton dernier tour")
    assert "client/abc/deck.yml, nouveau.md" in told
    assert told.endswith("\n\nEt ?")
    said = [e.text for e in conversation.entries if e.kind == "person"]
    assert said[-1] == "Et ?"


def test_the_last_turn_survives_a_restart(
    agent_client: TestClient, workspace: Path, factory: FakeFactory
) -> None:
    agent_client.post(f"{BASE}/message", data={"message": "écris"}, headers=ORIGIN)
    _wait_idle(_conversation(agent_client, workspace))
    again = Conversation(workspace, factory)
    assert again.undoable is not None
    assert asyncio.run(again.undo()) is None
    assert not (workspace / "nouveau.md").exists()


def test_usage_windows() -> None:
    info = RateLimitInfo(
        "allowed_warning",
        raw={
            "unifiedWindows": {
                "five_hour": {"utilization": 0.11, "resetsAt": time() + 600},
                "seven_day": {"utilization": 0.77, "resetsAt": time() + 3 * 86400},
            }
        },
    )
    found = agent.windows(info)
    assert [(w.name, w.used) for w in found] == [
        ("five_hour", 0.11),
        ("seven_day", 0.77),
    ]
    summary = agent.usage_summary(found)
    assert summary["text"] == "5 h : 11 % · 7 j : 77 %"
    assert summary["warn"] is True
    assert "77 % de la fenêtre de la semaine, renouvelée le " in str(summary["title"])
    assert agent.usage_summary(()) == {"text": "", "title": "", "warn": False}
    single = RateLimitInfo("allowed", rate_limit_type="five_hour", utilization=0.2)
    assert [(w.name, w.used) for w in agent.windows(single)] == [("five_hour", 0.2)]


def test_a_turn_says_its_usage(tmp_path: Path) -> None:
    end = entries(tmp_path, _result(total_cost_usd=0.094))[0]
    assert end.detail == (
        "Usage estimé : 0,09 $ au tarif de l'API, décompté de votre abonnement"
    )


def test_a_limit_pauses_then_resumes(tmp_path: Path, factory: FakeFactory) -> None:
    agents = Agents(factory)
    conversation = agents.conversation(tmp_path)

    async def scenario() -> None:
        await _send_and_wait(conversation, "limite")
        assert conversation.paused_until is not None
        assert agents.account.windows[0].used >= 1
        texts = [e.text for e in conversation.entries]
        assert texts[-3] == "Limite d'utilisation de votre abonnement atteinte"
        assert texts[-2] == "Interrompu par la limite au bout de 2 s"
        assert texts[-1].startswith("En pause : l'agent reprendra seul ")

        await agents.stop_idle()  # not due yet
        assert factory.clients[0].prompts == ["limite"]

        conversation.paused_until = time() - 1
        await agents.stop_idle()
        assert conversation._task is not None
        await conversation._task
        assert factory.clients[0].prompts[-1] == agent.RESUME
        assert conversation.paused_until is None
        assert "Reprise après la limite d'utilisation" in [
            e.text for e in conversation.entries
        ]

    asyncio.run(scenario())


def test_a_pause_is_cancelled(tmp_path: Path, factory: FakeFactory) -> None:
    conversation = Conversation(tmp_path, factory)

    async def scenario() -> None:
        await _send_and_wait(conversation, "limite")
        await conversation.interrupt()
        assert conversation.paused_until is None
        assert conversation.entries[-1].text == "Reprise annulée"
        await _send_and_wait(conversation, "limite")
        assert conversation.paused_until is not None
        # A message from the person takes over.
        await _send_and_wait(conversation, "Bonjour")
        assert conversation.paused_until is None

    asyncio.run(scenario())


def _restarted(
    workspace: Path, factory: FakeFactory, until: float | None = None
) -> Agents:
    """Another studioz on `workspace`, the pause it finds ending `until`.

    Returns:
        Its agents.
    """
    pause = workspace / AGENT_DIR / "pause.json"
    if until is not None:
        kept = json.loads(pause.read_text("utf8"))
        pause.write_text(json.dumps({**kept, "until": until}), "utf8")
    agents = Agents(factory)
    agents.load_paused([workspace, workspace / "jamais-ouvert"])
    return agents


def test_a_pause_survives_a_restart(tmp_path: Path, factory: FakeFactory) -> None:
    async def scenario() -> None:
        first = Conversation(tmp_path, factory)
        assert await first.send("limite", model="opus")
        assert first._task is not None
        await first._task
        await first.close()
        assert first.paused_until is not None

        # No page opened: the agent still resumes by itself, on time.
        agents = _restarted(tmp_path, factory)
        assert len(agents._conversations) == 1
        conversation = agents.conversation(tmp_path)
        assert conversation.paused_until == first.paused_until
        assert not conversation.offered
        await agents.stop_idle()  # not due yet
        assert not conversation.running

        conversation.paused_until = time() - 1
        await agents.stop_idle()
        assert conversation._task is not None
        await conversation._task
        assert factory.clients[-1].prompts == [agent.RESUME]
        # Where it stopped: its session, on its workflow's model.
        assert factory.clients[-1].options.resume == "session-1"
        assert factory.clients[-1].options.model == "opus"
        assert not (tmp_path / AGENT_DIR / "pause.json").exists()
        assert _restarted(tmp_path, factory)._conversations == {}

    asyncio.run(scenario())


def test_a_pause_over_while_studioz_was_closed_is_offered(
    tmp_path: Path, factory: FakeFactory
) -> None:
    async def scenario() -> None:
        await _send_and_wait(Conversation(tmp_path, factory), "limite")
        agents = _restarted(tmp_path, factory, until=time() - 60)
        conversation = agents.conversation(tmp_path)
        assert conversation.offered
        await agents.stop_idle()
        assert not conversation.running
        # It stays offered at the next start, until the person says.
        assert _restarted(tmp_path, factory).conversation(tmp_path).offered
        assert await conversation.resume()
        assert conversation._task is not None
        await conversation._task
        assert factory.clients[-1].prompts == [agent.RESUME]
        assert not conversation.offered
        assert not await conversation.resume()
        assert len(factory.clients) == 2

    asyncio.run(scenario())


def test_a_pause_dropped_stays_so_after_a_restart(
    tmp_path: Path, factory: FakeFactory
) -> None:
    async def scenario() -> None:
        conversation = Conversation(tmp_path, factory)
        for drop in (
            conversation.interrupt,
            conversation.reset,
            lambda: _send_and_wait(conversation, "Bonjour"),
        ):
            await _send_and_wait(conversation, "limite")
            assert Conversation(tmp_path, factory).paused_until is not None
            await drop()
            assert Conversation(tmp_path, factory).paused_until is None
        (tmp_path / AGENT_DIR / "pause.json").write_text("{", "utf8")
        assert Conversation(tmp_path, factory).paused_until is None

    asyncio.run(scenario())


def test_a_closed_workspace_is_not_resumed(
    tmp_path: Path, factory: FakeFactory
) -> None:
    workspace = tmp_path / "espace"
    workspace.mkdir()
    agents = Agents(factory)
    conversation = agents.conversation(workspace)

    async def scenario() -> None:
        await _send_and_wait(conversation, "limite")
        conversation.paused_until = time() - 1
        shutil.rmtree(workspace)
        await agents.stop_idle()
        assert not conversation.running
        assert not workspace.exists()

    asyncio.run(scenario())


def test_the_panel_resumes_an_offered_pause(
    repository: Path, workspace: Path, factory: FakeFactory, logged_in: Login
) -> None:
    directory = workspace / AGENT_DIR
    directory.mkdir(parents=True)
    pause = {"until": time() - 60, "model": "sonnet"}
    (directory / "pause.json").write_text(json.dumps(pause), "utf8")
    app = create_app(repository, agents=Agents(factory), login=logged_in)
    with TestClient(app, base_url="http://localhost:8421") as client:
        assert "data-agent-resume" in client.get("/espaces/demo").text
        response = client.post(f"{BASE}/reprendre", headers=ORIGIN)
        assert response.status_code == 204
        _wait_idle(_conversation(client, workspace))
        assert factory.clients[-1].prompts == [agent.RESUME]
        again = client.post(f"{BASE}/reprendre", headers=ORIGIN)
        assert again.status_code == 409
        assert again.json()["error"] == "L'agent n'est plus en pause"
        logged_in.check = lambda: (False, "Claude Code n'est connecté à aucun compte")
        logged_in.forget()
        refused = client.post(f"{BASE}/reprendre", headers=ORIGIN)
        assert "aucun compte" in refused.json()["error"]


def test_studioz_starts_with_the_pauses_left(
    repository: Path, workspace: Path, factory: FakeFactory, logged_in: Login
) -> None:
    directory = workspace / AGENT_DIR
    directory.mkdir(parents=True)
    pause = {"until": time() + 600, "model": "sonnet"}
    (directory / "pause.json").write_text(json.dumps(pause), "utf8")
    agents = Agents(factory)
    app = create_app(repository, agents=agents, login=logged_in)
    with TestClient(app, base_url="http://localhost:8421"):
        deadline = monotonic() + 10
        while workspace not in agents._conversations:
            assert monotonic() < deadline, "the pause was never taken up"
            sleep(0.02)
    assert agents.conversation(workspace).paused_until == pause["until"]


def _five_hours(used: float, resets_at: float | None = None) -> tuple[Any, ...]:
    return (
        agent.Window("five_hour", used, resets_at or time() + 600),
        agent.Window("seven_day", 0.99, time() + 86400),
    )


def test_a_long_task_warns_when_the_window_is_nearly_full() -> None:
    account = agent.Account()
    assert agent.long_task_warning(account) == ""
    # The week's window isn't the one a task empties.
    account.saw(_five_hours(0.74))
    assert agent.long_task_warning(account) == ""
    account.saw(_five_hours(0.82))
    warning = agent.long_task_warning(account)
    assert "est utilisée à 82 % (renouvelée " in warning
    assert "un travail long peut l'épuiser" in warning
    account.saw(_five_hours(1.0))
    assert "est épuisée (renouvelée " in agent.long_task_warning(account)
    account.saw(())  # an event naming no window
    assert "est épuisée" in agent.long_task_warning(account)
    # Renewed since Claude Code reported it: what's left isn't known.
    account.saw(_five_hours(1.0, time() - 1))
    assert agent.long_task_warning(account) == ""
    assert [w.name for w in account.windows] == ["seven_day"]


def test_the_windows_are_kept_across_restarts(tmp_path: Path) -> None:
    path = tmp_path / ".run" / "studioz" / "usage.json"
    account = agent.Account()
    account.keep_in(path)
    assert account.windows == ()
    found = _five_hours(0.8)
    account.saw(found)
    again = agent.Account()
    again.keep_in(path)
    assert again.windows == found
    summary = agent.usage_summary(again.windows, again.seen)
    assert "Vu au dernier tour de l'agent (à " in str(summary["title"])
    # A window with no reset time is over once its length went by.
    bare = [{"name": "five_hour", "used": 0.9, "resets_at": None}]
    for age, left in ((4 * 3600, 1), (6 * 3600, 0)):
        kept = {"seen": time() - age, "windows": bare}
        path.write_text(json.dumps(kept), "utf8")
        account.keep_in(path)
        assert len(account.windows) == left
    path.write_text("{", "utf8")
    agent.Account().keep_in(path)


class DeferringClient:
    """Stands for Claude Code with studioz's hook deferring questions.

    `demande plus tard` ends the turn on a deferred question. A client resuming
    the session runs that call again as it starts, unasked, and ends that turn
    (as Claude Code 2.1.283 and 2.1.332 do): through studioz's hook again first
    (as 2.1.332 sometimes does), then `can_use_tool`. Only then does it read a
    prompt, which it answers in a turn of its own.
    """

    pending: dict[str, Any] | None = None
    prompts: ClassVar[list[str]] = []
    """Every prompt sent, by any client."""
    refused: ClassVar[list[PermissionResultDeny]] = []
    """The resumed calls `can_use_tool` refused."""

    def __init__(self, options: ClaudeAgentOptions) -> None:
        self.options = options
        self.resuming = DeferringClient.pending if options.resume else None

    async def connect(self) -> None:
        pass

    async def query(self, prompt: str) -> None:
        DeferringClient.prompts.append(prompt)

    async def set_model(self, model: str | None = None) -> None:
        pass

    async def receive_response(self) -> AsyncIterator[Any]:
        if self.resuming is not None:
            pending, self.resuming = self.resuming, None
            async for message in self._run_again(pending["id"]):
                yield message
            return
        if DeferringClient.prompts[-1] == "demande plus tard":
            yield _assistant(ToolUseBlock("d1", agent.ASK, _QUESTIONS))
            DeferringClient.pending = {"id": "d1"}
            yield _deferred()
            return
        yield _assistant(TextBlock(f"Lu : {DeferringClient.prompts[-1]}"))
        yield _result()

    async def _run_again(self, call: str) -> AsyncIterator[Any]:
        [*_, asks, _] = (self.options.hooks or {})["PreToolUse"]
        assert asks.matcher == agent.ASK
        hook_input: Any = {"tool_name": agent.ASK, "tool_input": _QUESTIONS}
        if await asks.hooks[0](hook_input, call, {"signal": None}):
            yield _deferred()
            return
        DeferringClient.pending = None
        assert self.options.can_use_tool is not None
        decision = await self.options.can_use_tool(
            agent.ASK, _QUESTIONS, ToolPermissionContext(tool_use_id=call)
        )
        if isinstance(decision, PermissionResultAllow):
            assert decision.updated_input is not None
            yield _assistant(TextBlock(f"Reçu : {decision.updated_input['answers']}"))
            yield _result()
            return
        assert isinstance(decision, PermissionResultDeny)
        assert decision.interrupt
        DeferringClient.refused.append(decision)
        yield UserMessage([ToolResultBlock(call, decision.message, is_error=True)])
        yield _result(reason="aborted_streaming", is_error=True)

    async def interrupt(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass


def _deferred() -> ResultMessage:
    return _result(
        stop_reason="tool_deferred",
        deferred_tool_use=DeferredToolUse("d1", agent.ASK, _QUESTIONS),
    )


@fixture
def deferring(
    workspace: Path, repository: Path, logged_in: Login
) -> Iterator[Callable[[], TestClient]]:
    """Starts studioz with `DeferringClient`s, as often as asked (restarts).

    Yields:
        What starts it again, stopping the last one.
    """
    DeferringClient.pending = None
    DeferringClient.prompts = []
    DeferringClient.refused = []
    started: list[Any] = []

    def start() -> TestClient:
        if started:
            started.pop().__exit__(None, None, None)
        app = create_app(repository, agents=Agents(DeferringClient), login=logged_in)
        client = TestClient(app, base_url="http://localhost:8421")
        client.__enter__()
        started.append(client)
        return client

    yield start
    for client in started:
        client.__exit__(None, None, None)


def _ask_later(client: TestClient, workspace: Path) -> Conversation:
    client.post(
        f"{BASE}/message", data={"message": "demande plus tard"}, headers=ORIGIN
    )
    conversation = _conversation(client, workspace)
    _wait_question(conversation)
    _wait_idle(conversation)
    return conversation


def test_a_deferred_question_survives_a_restart(
    deferring: Callable[[], TestClient], workspace: Path
) -> None:
    conversation = _ask_later(deferring(), workspace)
    assert conversation.question is not None
    assert conversation.question.deferred == "d1"
    assert not conversation.running
    assert [e.kind for e in conversation.entries] == ["person", "question"]

    # studioz restarted: the question is back, and answering resumes the session.
    client = deferring()
    again = _conversation(client, workspace)
    assert again.question is not None
    from studioz.app import _agent_question

    assert "même plus tard ou après un redémarrage" in _agent_question(again.question)
    assert [a.question for a in again.question.asked] == [
        "Quelle couleur ?",
        "Quels fruits ?",
    ]
    answered = client.post(
        f"{BASE}/reponse",
        data={"question": str(again.question.id), "q0": "Rouge", "q1": "Kiwi"},
        headers=ORIGIN,
    )
    assert answered.status_code == 204
    _wait_idle(again)
    answers = {"Quelle couleur ?": "Rouge", "Quels fruits ?": "Kiwi"}
    assert [(e.kind, e.text) for e in again.entries][2:] == [
        ("person", "Quelle couleur ? → Rouge\nQuels fruits ? → Kiwi"),
        ("text", f"Reçu : {answers}"),
        ("end", "Terminé en 2 s"),
    ]
    assert again.question is None
    assert not (workspace / AGENT_DIR / "question.json").exists()
    # The answers went through `can_use_tool`, with no message: a message would
    # have been answered in a turn of its own, which the next one read as its own.
    assert DeferringClient.prompts == ["demande plus tard"]
    client.post(f"{BASE}/message", data={"message": "Suite"}, headers=ORIGIN)
    _wait_idle(again)
    assert [e.text for e in again.entries][-2:] == ["Lu : Suite", "Terminé en 2 s"]


def test_a_message_instead_of_an_answer(
    deferring: Callable[[], TestClient], workspace: Path
) -> None:
    client = deferring()
    conversation = _ask_later(client, workspace)
    client.post(f"{BASE}/message", data={"message": "Autre chose"}, headers=ORIGIN)
    _wait_idle(conversation)
    # The refusal ended the question's turn at once: only the message's shows.
    [refused] = DeferringClient.refused
    assert refused.message == "La personne a écrit un message au lieu de répondre."
    assert [e.text for e in conversation.entries][2:] == [
        "Autre chose",
        "Lu : Autre chose",
        "Terminé en 2 s",
    ]


def test_a_deferred_question_set_aside(
    deferring: Callable[[], TestClient], workspace: Path
) -> None:
    client = deferring()
    conversation = _ask_later(client, workspace)
    client.post(f"{BASE}/arreter", headers=ORIGIN)
    assert conversation.question is None
    assert conversation.entries[-1].text == "Question écartée"
    # Gone after a restart too, and refused when the session resumes.
    client = deferring()
    again = _conversation(client, workspace)
    assert again.question is None
    client.post(f"{BASE}/message", data={"message": "Suite"}, headers=ORIGIN)
    _wait_idle(again)
    [refused] = DeferringClient.refused
    assert refused.message == "La personne a écarté la question."
    assert [e.text for e in again.entries][-2:] == ["Lu : Suite", "Terminé en 2 s"]


def test_a_new_conversation_forgets_the_question(
    deferring: Callable[[], TestClient], workspace: Path
) -> None:
    client = deferring()
    conversation = _ask_later(client, workspace)
    client.post(f"{BASE}/nouvelle", headers=ORIGIN)
    assert conversation.question is None
    assert not (workspace / AGENT_DIR / "question.json").exists()

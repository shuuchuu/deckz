"""The agent of a workspace: one Claude Code conversation, through the Agent SDK.

Each workspace has one conversation at a time (two agents would edit the
same files), run by the Agent SDK's own, unmodified Claude Code binary,
logged in as the person (`claude auth status`): studioz never handles
credentials, and removes `ANTHROPIC_API_KEY` from its environment at start
(see `studioz.cli`), so that a key left in a shell can't take over billing.

The agent works in the workspace (`cwd`), with the repository's project
settings only (its `CLAUDE.md`, skills and hooks; not the person's own
`~/.claude` setup, nor auto memory), none of Claude Code's own skills nor its
tools of no use here (`UNUSED_TOOLS`), `auto` permissions inside Claude Code's
command sandbox, which no command may leave (`SANDBOX`), and the workspace's own
deckz and caches (plan, "Finding 2"). Where the sandbox can't run, the agent
takes no turn: `sandbox_problem` says why and how to fix it.
It never commits, pushes nor moves the branch: a `PreToolUse` hook refuses
it, the person commits from studioz; nor rents a GPU machine (`deckz labs gpu
up|run|pass`): the person starts a pass from its modal, which gives the cost.
A tool call the permission rules would ask about is refused with a message,
never shown to the person. A question the agent asks (`AskUserQuestion`, as
slides' skills do) is shown as a form, and the turn waits for the answer
(`can_use_tool`).

The agent works on `DEFAULT_MODEL` unless studioz is told otherwise (`studioz
--model`), or a workflow declares its own for its turns: on a long conversation
Opus spent a five-hour window in an afternoon (plan, "Phase 6").

Claude's usage limits are the account's (the person's other uses of Claude
count too): the panel shows the five-hour and seven-day windows as Claude Code
reports them (kept across restarts, `Account.keep_in`), each turn's estimated
usage, and a workflow's dialog warns when the five-hour window is nearly full
(`long_task_warning`). A turn stopped by a limit is a pause: the conversation
resumes by itself once the limit resets. The pause outlives studioz too; where the
limit reset while studioz was closed, the panel offers to resume instead
(`Conversation.offered`): it spends the person's usage, maybe days later.

The conversation outlives a page and studioz itself: its session id and the
transcript shown are kept under the workspace's `.run/studioz/agent/`, and
the next message resumes the session (`resume=`). The Claude Code process
(about 0.5 GB) is stopped once the conversation has been idle a while.

Each message reads the whole conversation again, so a long one costs more at
every message (plan, "Phase 6"): the panel shows the context's size, and
suggests a new conversation past `LONG`. A conversation is about the file of
its last message from the editor; once past `ASIDE_FROM`, a message from the
editor about another file starts a new one, setting the previous one aside,
which the person may take back. A message written on a deck's page tells the
agent the slide in view (`Slide`), and is about its file once the person moved
to another file's slide since their last message: "cette diapositive est
moche" needs no more, and "merci" stays a follow-up. A message written
elsewhere is a follow-up, and a workflow's conversation is about several
files: neither starts a new one. The person may keep a conversation for another
file (`stay`: the panel offers it before a message would start a new one), and
taking one back keeps it for the file of the one set aside in its place: a task
spanning several files goes on in one conversation (`stays`).
"""

import asyncio
import json
import re
import shutil
import subprocess
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from time import monotonic, time
from typing import Any, Protocol

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    DeferredToolUse,
    HookContext,
    HookInput,
    HookJSONOutput,
    HookMatcher,
    PermissionResult,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    RateLimitInfo,
    ResultMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from . import checkpoints
from .watches import workspace_environment
from .workspaces import STATE_DIR

AGENT_DIR = STATE_DIR / "agent"
"""The conversation's state, relative to a workspace."""

_SESSION = "session"
_TRANSCRIPT = "transcript.jsonl"
_QUESTION = "question.json"
"""The question a turn ended on (deferred), until the session resumes with it."""
_PAUSE = "pause.json"
"""When the limit that paused the conversation resets, and its turn's model."""
_ABOUT = "about"
"""The file the conversation is about, or `MANY`."""
_CONTEXT = "context"
"""The context's size at the conversation's last call, in tokens."""
_SPENT = "spent"
"""What Claude Code reported its session spent, until the last turn: resuming a
session, it counts from there."""
_SLIDE = "slide"
"""The file of the slide in view at the last message sent from a deck's page."""
_STAYS = "stays"
"""The files the person kept the conversation for, one a line (`Conversation.stay`)."""
_ASIDE = "precedente"
"""The conversation set aside for a new one about another file (the last one)."""
_KEPT = (_SESSION, _TRANSCRIPT, _QUESTION, _ABOUT, _CONTEXT, _SPENT, _SLIDE, _STAYS)
"""What a conversation set aside takes along. The last turn's checkpoints stay:
they are the workspace's files, whichever conversation changed them."""
MANY = "*"
"""What a workflow's conversation is about: never set aside for a file."""
ASIDE_FROM = 60_000
"""The context from which a message about another file starts a new conversation.

A new one writes about 23 k tokens to the cache at its first call (0.10 $ on
Sonnet, against 0.01 $ for a call reading 45 k), then saves each call what the
old context had beyond its own 45 k: about 5.6 calls a message pay that back
within three messages from 65 k (plan, "Phase 6", increment 2)."""
LONG = 100_000
"""The context from which the panel suggests a new conversation."""
DEFAULT_MODEL = "sonnet"
"""The agent's model, as Claude Code names it (an alias, or a model's id)."""
UNUSED_TOOLS = (
    "ScheduleWakeup",
    "CronCreate",
    "CronDelete",
    "CronList",
    "RemoteTrigger",
    "PushNotification",
    "ReportFindings",
    "ListAgents",
    "EnterWorktree",
    "ExitWorktree",
    "DesignSync",
    "Workflow",
)
"""Claude Code's tools kept from the agent: each call reads every tool's definition
again (ScheduleWakeup's alone is 2 k tokens), and these serve no one here. The
workspace is already a worktree, its own sessions aren't the agent's to message,
and a `Workflow` spends the person's usage on many agents at once."""
_IDLE_AFTER = 15 * 60.0
_DETAIL = 400
LOGIN = "uv run studioz login"
"""What logs Claude Code in as the person, run from the repository."""

_API_ERRORS = {
    "authentication_failed": (
        "Claude Code n'est pas connecté à votre compte : dans un terminal, depuis "
        f"le dépôt, lancez « {LOGIN} », puis renvoyez votre message."
    ),
    "billing_error": (
        "Votre compte Claude refuse la dépense : voyez votre abonnement sur "
        "claude.ai (Paramètres, Facturation), puis renvoyez votre message."
    ),
    "model_not_found": (
        "Ce modèle n'existe pas, ou votre compte n'y a pas accès : relancez studioz "
        "sans --model (Sonnet), ou corrigez le « model » du workflow dans deckz.yml."
    ),
    "server_error": (
        "L'API de Claude a une panne : renvoyez votre message dans quelques minutes "
        "(status.claude.com dit si un incident est en cours)."
    ),
}
"""What to do about a turn ending on an API error (`AssistantMessage.error`).

Claude Code doesn't stop on one: it sends its own words in English as the
message's text ("Not logged in · Please run /login", from the SDK's client,
seen with 2.1.283), which the entry keeps as its detail. A limit (`rate_limit`)
isn't one: it pauses the conversation (`Conversation._limited`)."""
_API_ERROR = (
    "Claude Code signale une erreur (ci-dessous) : renvoyez votre message ; si "
    "elle revient, commencez une nouvelle conversation."
)
_STDERR_LINES = 20
"""Claude Code's last lines on its stderr kept, to say why it stopped."""
_DIAGNOSTIC = re.compile(r"^\[[\w:-]+\] [{\[]")
"""A diagnostic line on Claude Code's stderr (`[claude-code:tag] {json}`)."""

APPEND = """\
Tu travailles dans un espace de travail studioz : une copie du dépôt (un \
worktree git) consacrée à une ligne de travail, que la personne fait évoluer \
avec toi et à la main, en voyant les formations construites en direct.

- La personne connaît le contenu des formations, pas l'outillage : réponds en \
français, simplement, sans jargon git ni détails de commandes, et dis ce que \
tu as changé, fichier par fichier.
- La personne voit la description de chaque commande que tu lances, et de \
chaque sous-agent : n'en omets aucune, et écris-la toujours en français, même \
si tes instructions sont en anglais (« Chercher Kafka dans le contenu », pas \
« Search content for Kafka »).
- Ne committe jamais, ne pousse jamais, ne change pas de branche : la personne \
committe elle-même depuis studioz quand elle le décide, en voyant les \
modifications.
- Quand la personne doit choisir (une option, une façon de faire), \
demande-le avec AskUserQuestion : elle voit un formulaire, et ton tour \
attend sa réponse. Pour une question ouverte, pose-la dans ta réponse et \
arrête-toi : elle te répondra dans la conversation.
"""
"""Appended to Claude Code's system prompt."""

# Commands that commit, push, move or rewrite the branch, or discard changes:
# the person does that from studioz. Matched anywhere in a command line,
# after `git` and its options (`git -C x commit`), up to the next `;`, `&`,
# `|` or newline.
_GIT = re.compile(
    r"\bgit(?:\s+-[Cc]\s+\S+|\s+--?[\w-]+(?:=\S+)?)*\s+"
    r"(?P<verb>[\w-]+)(?P<rest>[^;&|\n]*)"
)
_ALWAYS = frozenset(
    {
        "commit",
        "push",
        "pull",
        "rebase",
        "reset",
        "checkout",
        "switch",
        "restore",
        "stash",
        "merge",
        "cherry-pick",
        "revert",
        "am",
        "update-ref",
    }
)
# These only read, unless given one of these options or subcommands.
_CHANGING = {
    "branch": re.compile(r"\s(?:-[dDmMcCf]\b|--(?:delete|move|copy|force)\b|[^-\s])"),
    "tag": re.compile(r"\s(?:-[dfas]\b|--(?:delete|force)\b|[^-\s])"),
    "worktree": re.compile(r"\s(?!list\b)\w"),
}


# deckz's own command making a commit (an empty one): the person makes it from
# the "À traduire" panel.
_MARK_SYNCED = re.compile(r"\bdeckz\b[^;&|\n]*\si18n\s+mark-synced\b")
# Its twin for a demo's outputs, which studioz has no panel for yet: the person
# runs it in a terminal.
_MARK_CURRENT = re.compile(r"\bdeckz\b[^;&|\n]*\slabs\s+mark-current\b")

# deckz's commands renting a GPU machine, or running on one: it bills, so the
# person starts a pass from studioz's modal, which gives the cost first. A
# dry run rents nothing. (studioz's rule, not deckz's: in a terminal, sessions
# run passes on purpose.)
_GPU = re.compile(
    r"\bdeckz\b[^;&|\n]*\slabs\s+gpu\s+(?P<verb>up|run|pass)\b(?P<rest>[^;&|\n]*)"
)


def refused_gpu(command: str) -> str | None:
    """Whether `command` rents a GPU machine or runs on one.

    Returns:
        The `deckz labs gpu` subcommand refused, None if it may run.
    """
    for found in _GPU.finditer(command):
        if not (found["verb"] == "pass" and "--dry-run" in found["rest"].split()):
            return found["verb"]
    return None


def refused_git(command: str) -> str | None:
    """Why the agent may not run `command`: it commits or moves the branch.

    Returns:
        The git subcommand refused, None if the command may run.
    """
    for found in _GIT.finditer(command):
        verb = found["verb"]
        changing = _CHANGING.get(verb)
        if verb in _ALWAYS or (changing and changing.search(found["rest"])):
            return verb
    return None


@dataclass(frozen=True)
class Entry:
    """A line of the transcript a page shows."""

    kind: str
    """`person`, `text`, `tool`, `failed` (a step the agent goes on from), \
    `error`, `end`, `notice` or `aside` (a conversation set aside for this one, \
    which the person may take back)."""
    text: str
    detail: str = ""
    at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass(frozen=True)
class Slide:
    """The slide in view on a deck's page when the person wrote (`/cadres`)."""

    page: int
    title: str
    file: str | None = None
    """Its content file, None if the build found none."""
    line: int | None = None

    @classmethod
    def parse(cls, raw: str) -> "Slide | None":
        """Read the slide a deck's page posts.

        Args:
            raw: Its JSON (`deck.js`), empty on a page with no slide in view.

        Returns:
            The slide, None if there is none or it isn't one.
        """
        try:
            found = json.loads(raw) if raw.strip() else None
        except ValueError:
            return None
        if not isinstance(found, dict):
            return None
        page, title = found.get("page"), found.get("title")
        file, line = found.get("file") or None, found.get("line") or None
        if (
            not isinstance(page, int)
            or page < 1
            or not isinstance(title, str)
            or not isinstance(file, str | None)
            or not isinstance(line, int | None)
        ):
            return None
        return cls(page, title.strip(), file, line if file else None)

    @property
    def told(self) -> str:
        """The line the agent reads before the person's message."""
        if self.file is None:
            return (
                f"(La personne regarde, dans studioz, la page {self.page} du PDF : "
                f"le cadre « {self.title} », dont la source est introuvable.)"
            )
        return (
            f"(La personne regarde, dans studioz, le cadre « {self.title} » : "
            f"{self.file}, ligne {self.line}, page {self.page} du PDF.)"
        )

    @property
    def shown(self) -> str:
        """What the transcript shows under the person's words."""
        return f"Diapositive en vue : p. {self.page}, « {self.title} »"


ASK = "AskUserQuestion"
_WROTE = "La personne a écrit un message au lieu de répondre."
_DISMISSED = "La personne a écarté la question."
_STOPPED = "La personne a arrêté sans répondre."
_NO_ANSWER = "La personne n'a pas répondu."
_UNANSWERED = (_WROTE, _DISMISSED, _STOPPED, _NO_ANSWER)
"""What the agent is told of a question left unanswered."""
OTHER = "__autre__"
"""A radio button's value for a free answer."""


@dataclass(frozen=True)
class Choice:
    label: str
    description: str = ""


@dataclass(frozen=True)
class Asked:
    """One of the questions in an `AskUserQuestion` call."""

    question: str
    header: str
    choices: tuple[Choice, ...]
    multiple: bool

    def answer(self, chosen: list[str], other: str) -> str:
        """The answer Claude Code expects, from a form's fields.

        Args:
            chosen: The labels ticked (or `OTHER`).
            other: The free answer, if any.

        Returns:
            The labels chosen, in the question's order, then the free answer,
            joined by ", " (a single choice: the free answer replaces it); empty
            if nothing was answered.
        """
        labels = [c.label for c in self.choices if c.label in chosen]
        free = other.strip() if OTHER in chosen or self.multiple else ""
        if not self.multiple:
            return free or (labels[0] if labels else "")
        return ", ".join([*labels, *([free] if free else [])])


def asked(data: dict[str, Any]) -> list[Asked]:
    """The questions of an `AskUserQuestion` call's input.

    Returns:
        Them, maybe none if the input isn't what Claude Code sends.
    """
    found = []
    for item in data.get("questions") or []:
        if not isinstance(item, dict) or not item.get("question"):
            continue
        choices = tuple(
            Choice(str(o.get("label", "")), str(o.get("description", "")))
            for o in item.get("options") or []
            if isinstance(o, dict) and o.get("label")
        )
        found.append(
            Asked(
                str(item["question"]),
                str(item.get("header", "")),
                choices,
                bool(item.get("multiSelect")),
            )
        )
    return found


@dataclass
class Question:
    """A question the agent waits on."""

    id: int
    asked: list[Asked]
    answers: "asyncio.Future[dict[str, str] | None] | None" = None
    """Where the answers go while the turn waits for them (a live question)."""
    deferred: str | None = None
    """The tool call a deferred question's turn ended on: its answers wait in
    `_QUESTION` for the session to resume."""


def _short(text: str, limit: int = _DETAIL) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _relative(workspace: Path, value: object) -> str:
    return str(value or "").replace(f"{workspace}/", "")


def _tail(text: str, limit: int = _DETAIL) -> str:
    text = text.strip()
    return text if len(text) <= limit else "…" + text[1 - limit :]


def tool_entry(workspace: Path, block: ToolUseBlock) -> Entry:
    """What a tool use says on one line, in French.

    Returns:
        Its entry, the command or file in `detail`.
    """
    data = block.input
    name = block.name
    if name == "Bash":
        what = data.get("description") or "Commande"
        return Entry("tool", str(what), _relative(workspace, data.get("command")))
    if name in {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit"}:
        verb = "Lit" if name == "Read" else "Modifie"
        path = data.get("file_path") or data.get("notebook_path")
        return Entry("tool", verb, _relative(workspace, path))
    if name in {"Grep", "Glob"}:
        return Entry("tool", "Cherche", _relative(workspace, data.get("pattern")))
    if name == "Skill":
        return Entry("tool", "Suit la procédure", str(data.get("skill", "")))
    if name in {"Task", "Agent"}:
        return Entry(
            "tool", "Délègue à un sous-agent", str(data.get("description", ""))
        )
    if name == "TodoWrite":
        items = [
            f"{'✓' if todo.get('status') == 'completed' else '·'} {todo.get('content')}"
            for todo in data.get("todos", [])
        ]
        return Entry("tool", "Liste de tâches", "\n".join(items))
    if name in {"WebFetch", "WebSearch"}:
        what = data.get("url") or data.get("query")
        return Entry("tool", "Consulte le web", str(what or ""))
    return Entry("tool", name)


def _result_text(block: ToolResultBlock) -> str:
    content = block.content
    if isinstance(content, list):
        content = "\n".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )
    return str(content or "")


def _failed(message: AssistantMessage) -> bool:
    """Whether `message` is Claude Code's word on an API error ending the turn.

    Returns:
        Whether it is: not for a limit, which pauses the conversation.
    """
    return message.error is not None and message.error != "rate_limit"


def _assistant(workspace: Path, message: AssistantMessage) -> list[Entry]:
    if _failed(message):
        said = "\n".join(b.text for b in message.content if isinstance(b, TextBlock))
        what = _API_ERRORS.get(str(message.error), _API_ERROR)
        return [Entry("error", what, _short(said))]
    found = []
    for block in message.content:
        if isinstance(block, TextBlock) and block.text.strip():
            found.append(Entry("text", block.text.strip()))
        elif isinstance(block, ToolUseBlock) and block.name != ASK:
            # A question shows as its own entry, once asked (`Conversation`).
            found.append(tool_entry(workspace, block))
    return found


# How Claude Code (2.1.283, still 2.1.332) words a hook's refusal (studioz's own,
# `_refuse_git`, or the repository's), and its own.
_HOOK_REFUSAL = re.compile(r"^PreToolUse:\w+ hook error:\s*")
_REFUSAL = re.compile(
    r"^(?:Permission (?:for this|to) |Claude requested permissions"
    r"|The user doesn't want to |.*cannot determine the safety of )"
)
_OURS = ("refusé dans studioz", "et studioz ne montre pas de demande")
"""What each of studioz's own refusals says (`_refuse_git`, `_deny`)."""
_EXIT = re.compile(r"^Exit code (\d+)\s*")
_TOOL_ERROR = re.compile(r"</?tool_use_error>")


def _failed_tool(text: str) -> Entry | None:
    """What a tool's error result says in the panel.

    Only a refusal is an error for the person: the agent reads an ordinary
    failure (a `grep` finding nothing, an edit whose text moved) and goes on.

    Args:
        text: What the agent was told.

    Returns:
        Its entry; None for a question left unanswered, which the transcript
        already says.
    """
    if text.startswith(_UNANSWERED):
        return None
    reason, hook = _HOOK_REFUSAL.subn("", text)
    if any(words in reason for words in _OURS):
        return Entry("error", "Refusé par studioz", _short(reason))
    if hook:
        return Entry("error", "Refusé par une règle du dépôt", _short(reason))
    if _REFUSAL.match(text):
        return Entry("error", "Refusé par Claude Code", _short(text))
    if found := _EXIT.match(text):
        # A command's reason is at its output's end (a traceback).
        output = _tail(text[found.end() :])
        what = "Commande en échec" if output else "Commande sans résultat"
        return Entry("failed", f"{what} (code {found[1]})", output)
    return Entry("failed", "Étape en échec", _short(_TOOL_ERROR.sub("", text)))


def _failed_tools(workspace: Path, message: UserMessage) -> list[Entry]:
    if not isinstance(message.content, list):
        return []
    found = [
        _failed_tool(_relative(workspace, _result_text(block)).strip())
        for block in message.content
        if isinstance(block, ToolResultBlock) and block.is_error
    ]
    return [entry for entry in found if entry is not None]


def _result(
    message: ResultMessage, stopped: bool, limited: bool, failed: bool
) -> list[Entry]:
    if message.stop_reason == "tool_deferred":
        # The question it ended on says it (`Conversation._defer`).
        return []
    seconds = round(message.duration_ms / 1000)
    if limited and message.is_error:
        return [Entry("end", f"Interrompu par la limite au bout de {seconds} s")]
    # An interrupted turn may end on an error result (`ede_diagnostic`).
    if stopped or message.terminal_reason in {"aborted_streaming", "aborted_tools"}:
        return [Entry("end", f"Arrêté au bout de {seconds} s")]
    if message.is_error and failed:
        # The API error said it, and what to do (`_assistant`).
        return []
    if message.is_error:
        errors = "\n".join(message.errors or []) or message.result or ""
        return [Entry("error", "Le tour s'est arrêté sur une erreur", _short(errors))]
    cost = message.total_cost_usd
    usage = (
        f"Usage estimé : {cost:.2f} $ au tarif de l'API, décompté de votre "
        "abonnement".replace(".", ",", 1)
        if cost
        else ""
    )
    models = message.model_usage or {}
    # Claude Code also calls a small model on the side: the turn's model is
    # the one that cost the most.
    if main := max(models, key=lambda m: models[m].get("costUSD", 0), default=""):
        usage = f"{model_label(main)} · {usage}" if usage else model_label(main)
    return [Entry("end", f"Terminé en {seconds} s", usage)]


def _stopped(error: Exception, stderr: list[str]) -> Entry:
    """What a turn ending on an exception (Claude Code gone) says.

    The SDK's own text names no cause when Claude Code exits ("Check stderr
    output for details" is a constant): its stderr's last lines do.

    Returns:
        The error's entry, its fix first.
    """
    said = [line.strip() for line in stderr if line.strip()]
    lines = [line for line in said if not _DIAGNOSTIC.match(line)] or said
    detail = "\n".join(lines[-3:]) or str(error)
    if "No conversation found with session ID" in detail:
        # Its session is gone (another machine's, a cleared `~/.claude`):
        # resuming it fails again at every message.
        what = (
            "Claude Code ne retrouve plus cette conversation : « Nouvelle "
            "conversation », en haut du panneau, en commence une autre."
        )
    else:
        what = "L'agent s'est arrêté : renvoyez votre message, il redémarre."
    return Entry("error", what, _short(detail))


def model_label(model: str) -> str:
    """A model's name for the person: `claude-sonnet-5-5` is "Sonnet 5.5".

    Returns:
        The name, or `model` itself when it isn't one of Claude's ids.
    """
    pattern = r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?"
    if found := re.fullmatch(pattern, model):
        family, major, minor = found.groups()
        return f"{family.capitalize()} {major}" + (f".{minor}" if minor else "")
    return model.capitalize() if model.isalpha() else model


def context_summary(size: int | None) -> dict[str, object]:
    """What the panel shows of a conversation's context.

    Returns:
        `text` (« Contexte : 45 k »), `title`, and `long` (past `LONG`); empty
        before the conversation's first call.
    """
    if not size:
        return {"text": "", "title": "", "long": False}
    tokens = f"{size:,}".replace(",", "\u202f")
    title = (
        f"L'agent relit les {tokens} jetons de la conversation à chaque appel "
        "(plusieurs par message) : plus elle est longue, plus chaque message "
        "coûte. À partir de "
        f"{ASIDE_FROM // 1000} k, un message sur un autre fichier en commence "
        "une nouvelle, sauf si vous choisissez d'y rester."
    )
    return {
        "text": f"Contexte : {round(size / 1000)} k",
        "title": title,
        "long": size >= LONG,
    }


def when(timestamp: float) -> str:
    """A reset time, in French.

    Returns:
        « à 18:30 » today, else « le 13/10 à 08:00 ».
    """
    moment = datetime.fromtimestamp(timestamp)
    if moment.date() == datetime.now().date():
        return moment.strftime("à %H:%M")
    return moment.strftime("le %d/%m à %H:%M")


def _rate_limit(message: RateLimitEvent) -> list[Entry]:
    info = message.rate_limit_info
    if info.status != "rejected":
        return []
    reset = f"elle se renouvelle {when(info.resets_at)}" if info.resets_at else ""
    return [Entry("error", "Limite d'utilisation de votre abonnement atteinte", reset)]


@dataclass(frozen=True)
class Window:
    """One of the account's usage windows."""

    name: str
    """`five_hour`, `seven_day`…"""
    used: float
    """The share used, from 0 to 1."""
    resets_at: float | None

    def over(self, seen: float) -> bool:
        """Whether it was renewed since it was `seen` (a time).

        Returns:
            Whether it did: its share used then says nothing anymore.
        """
        resets = self.resets_at or seen + _DURATIONS.get(self.name, 7 * 86400)
        return time() >= resets


_WINDOWS = {"five_hour": ("5 h", "des 5 heures"), "seven_day": ("7 j", "de la semaine")}
_FIVE_HOURS = "five_hour"
_DURATIONS = {_FIVE_HOURS: 5 * 3600}
"""How long a window lasts, in seconds; a week if not given."""
_WARN = 0.75


def windows(info: RateLimitInfo) -> tuple[Window, ...]:
    """The usage windows a `RateLimitEvent` reports.

    Returns:
        Them, from `unifiedWindows` (seen with Claude Code 2.1.283 and 2.1.332),
        else the one the event is about.
    """
    unified = (info.raw or {}).get("unifiedWindows") or {}
    found = tuple(
        Window(name, float(data.get("utilization") or 0), data.get("resetsAt"))
        for name, data in unified.items()
        if isinstance(data, dict)
    )
    if found or info.utilization is None:
        return found
    return (Window(info.rate_limit_type or "?", info.utilization, info.resets_at),)


def usage_summary(
    found: tuple[Window, ...], seen: float | None = None
) -> dict[str, object]:
    """What the panel shows of the account's usage.

    Args:
        found: The account's windows.
        seen: When Claude Code reported them, if known.

    Returns:
        `text` (« 5 h : 11 % · 7 j : 77 % »), `title` (with the reset times),
        `warn` (a window at 75 % or more); empty before Claude Code reported any.
    """
    if not found:
        return {"text": "", "title": "", "warn": False}
    text = " · ".join(
        f"{_WINDOWS.get(w.name, (w.name, ''))[0]} : {round(w.used * 100)} %"
        for w in found
    )
    details = [
        f"{round(w.used * 100)} % de la fenêtre {_WINDOWS.get(w.name, ('', w.name))[1]}"
        + (f", renouvelée {when(w.resets_at)}" if w.resets_at else "")
        for w in found
    ]
    title = (
        "Votre abonnement Claude (tout ce que vous faites avec Claude compte) : "
        + " ; ".join(details)
        + (f". Vu au dernier tour de l'agent ({when(seen)})." if seen else "")
    )
    return {"text": text, "title": title, "warn": any(w.used >= _WARN for w in found)}


ANSWERED = "(La personne a répondu à ta question depuis studioz.)"
"""The turn the answers to a deferred question resume: Claude Code goes on with
them as the session resumes, so this is sent only to a session that doesn't
(`Conversation._replies`)."""

RESUME = (
    "La limite d'utilisation de l'abonnement est passée : reprends là où tu "
    "t'étais arrêté."
)
"""Sent when a conversation paused by a limit resumes by itself."""


class Account:
    """What every conversation shares: the account's usage windows."""

    def __init__(self) -> None:
        self._windows: tuple[Window, ...] = ()
        self.seen: float | None = None
        """When Claude Code reported the windows."""
        self._path: Path | None = None

    @property
    def windows(self) -> tuple[Window, ...]:
        """The windows as last reported, but those renewed since."""
        return tuple(w for w in self._windows if not w.over(self.seen or 0))

    def keep_in(self, path: Path) -> None:
        """Keep the windows in the file `path`, starting from those it holds.

        A studioz just started then knows how full they were at the last turn.
        """
        self._path = path
        try:
            kept = json.loads(path.read_text(encoding="utf8"))
            seen = float(kept["seen"])
            found = tuple(Window(**window) for window in kept["windows"])
        except (OSError, ValueError, TypeError, KeyError):
            return
        self.seen, self._windows = seen, found

    def saw(self, found: tuple[Window, ...]) -> None:
        """Take in the windows Claude Code reports, if it reports any."""
        if not found:
            return
        self.seen, self._windows = time(), found
        if self._path is not None:
            kept = {"seen": self.seen, "windows": [asdict(w) for w in found]}
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(kept), encoding="utf8")


def long_task_warning(account: Account) -> str:
    """What to say before a long task when the five-hour window is nearly full.

    Returns:
        It, in French; nothing when the window has room, or isn't known.
    """
    window = next((w for w in account.windows if w.name == _FIVE_HOURS), None)
    if window is None or window.used < _WARN:
        return ""
    resets = f" (renouvelée {when(window.resets_at)})" if window.resets_at else ""
    if window.used >= 1:
        return (
            "La fenêtre des 5 heures de votre abonnement Claude est épuisée"
            f"{resets} : l'agent se mettra sans doute en pause dès le début, "
            "jusqu'à ce qu'elle se renouvelle."
        )
    return (
        "La fenêtre des 5 heures de votre abonnement Claude est utilisée à "
        f"{round(window.used * 100)} %{resets} : un travail long peut l'épuiser "
        "avant sa fin. L'agent se mettrait alors en pause jusqu'à ce qu'elle se "
        "renouvelle."
    )


def entries(
    workspace: Path,
    message: object,
    stopped: bool = False,
    limited: bool = False,
    failed: bool = False,
) -> list[Entry]:
    """What a message adds to the transcript.

    A subagent's own messages aren't shown: the tool use that started it is.

    Args:
        workspace: The workspace, which paths are shown relative to.
        message: The Agent SDK's message.
        stopped: Whether the person stopped the turn it ends.
        limited: Whether a usage limit stopped it.
        failed: Whether an API error ended it, already shown.

    Returns:
        Its entries, maybe none.
    """
    if isinstance(message, AssistantMessage) and not message.parent_tool_use_id:
        return _assistant(workspace, message)
    if isinstance(message, UserMessage) and not message.parent_tool_use_id:
        # Once stopped, the tools interrupted fail: "Arrêté" says it.
        return [] if stopped else _failed_tools(workspace, message)
    if isinstance(message, ResultMessage):
        return _result(message, stopped, limited, failed)
    if isinstance(message, RateLimitEvent):
        return _rate_limit(message)
    return []


class Client(Protocol):
    """What studioz uses of `ClaudeSDKClient` (tests replace it)."""

    async def connect(self) -> None: ...

    async def query(self, prompt: str) -> None: ...

    async def set_model(self, model: str | None = None) -> None: ...

    def receive_response(self) -> AsyncIterator[Any]: ...

    async def interrupt(self) -> None: ...

    async def disconnect(self) -> None: ...


def _sdk_client(options: ClaudeAgentOptions) -> Client:
    return ClaudeSDKClient(options)


# The SDK awaits its hooks and `can_use_tool`: they are coroutines with
# nothing to await.
async def _refuse_git(  # ruff: ignore[unused-async]
    hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
) -> HookJSONOutput:
    tool_input = hook_input.get("tool_input")
    command = str(tool_input.get("command", "")) if isinstance(tool_input, dict) else ""
    verb = refused_git(command)
    if verb is not None:
        reason = (
            f"`git {verb}` est refusé dans studioz : la personne committe, "
            "synchronise et change de branche elle-même. Laisse les "
            "modifications dans l'espace et dis-lui ce que tu as fait."
        )
    elif (gpu_verb := refused_gpu(command)) is not None:
        reason = (
            f"`deckz labs gpu {gpu_verb}` est refusé dans studioz : une machine GPU "
            "est facturée. Dis à la personne quels notebooks exécuter, et "
            "pourquoi : elle lance l'exécution depuis la page du notebook ou la "
            "vue TP (« Exécuter sur GPU… »), qui en donne le coût. `deckz labs "
            "gpu pass … --dry-run` l'estime sans rien louer."
        )
    elif _MARK_SYNCED.search(command):
        reason = (
            "`deckz i18n mark-synced` committe : refusé dans studioz. Dis à la "
            "personne qu'il n'y a rien à porter, et pourquoi : elle le note "
            "depuis le panneau « À traduire » (« Rien à porter… »)."
        )
    elif _MARK_CURRENT.search(command):
        reason = (
            "`deckz labs mark-current` committe : refusé dans studioz. Dis à la "
            "personne quelles démos n'ont pas besoin d'être réexécutées, et "
            "pourquoi : elle le note avec `deckz labs mark-current <notebook> "
            '--reason "<pourquoi>"` dans un terminal.'
        )
    else:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _defer_questions(
    resumed: str | None,
) -> Callable[[HookInput, str | None, HookContext], Awaitable[HookJSONOutput]]:
    """The hook deferring the agent's questions, but the one `resumed` holds.

    The turn ends on the question, which then waits without a process, across
    studioz's restarts; the answers resume the session, where Claude Code runs
    the call again through `can_use_tool`. It only works for a call alone in its
    turn: otherwise Claude Code asks `can_use_tool` at once, which waits live.

    Claude Code 2.1.283 didn't run the hook again on the resumed call; 2.1.332
    sometimes does (4 trials out of 7 on slides, never when the question came in
    the session's first turn): deferred again, the turn would end at once, the
    answers lost.

    Args:
        resumed: The deferred call the session resumes with, if any: let
            through to `can_use_tool`, which has its answers.

    Returns:
        The hook.
    """

    async def defer(  # ruff: ignore[unused-async]
        _input: HookInput, tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        if resumed is not None and tool_use_id == resumed:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "defer",
            }
        }

    return defer


async def _no_op(  # ruff: ignore[unused-async]
    _input: HookInput, _tool_use_id: str | None, _context: HookContext
) -> HookJSONOutput:
    # The Python SDK calls `can_use_tool` only with a `PreToolUse` hook set.
    return {}


async def _deny(  # ruff: ignore[unused-async]
    tool: str, _input: dict[str, Any], _context: ToolPermissionContext
) -> PermissionResult:
    return PermissionResultDeny(
        message=(
            f"{tool} n'est pas autorisé ici, et studioz ne montre pas de demande "
            "d'autorisation à la personne : fais autrement, ou explique-lui ce "
            "qu'il faudrait faire."
        )
    )


SANDBOX = {
    "enabled": True,
    "autoAllowBashIfSandboxed": True,
    "allowUnsandboxedCommands": False,
    "failIfUnavailable": True,
}
"""Claude Code's sandbox for the agent's commands, with no way around it.

Without the last two, a command the sandbox fails runs again outside it at the
model's request (`dangerouslyDisableSandbox`), which `auto` lets through, and a
machine without bubblewrap runs every command unconfined: both happened on a
colleague's Ubuntu (plan, "Phase 6", increment 7)."""


def sandbox_problem(
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> str:
    """Why Claude Code's sandbox can't run the agent's commands here, if it can't.

    On Linux, it runs each command in bubblewrap, in a network namespace of its
    own that socat bridges to its proxy; this starts bubblewrap the same way.

    Args:
        run: What runs bubblewrap.
        which: What finds a command.

    Returns:
        The problem and its fix, in French, or nothing.
    """
    if any(which(command) is None for command in ("bwrap", "socat")):
        return (
            "Le bac à sable de l'agent demande bubblewrap et socat : installez-les "
            "(« sudo apt install bubblewrap socat ») ; ce panneau le verra tout seul."
        )
    try:
        result = run(
            ["bwrap", "--ro-bind", "/", "/", "--unshare-net", "true"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = str(error)
    else:
        if result.returncode == 0:
            return ""
        failure = result.stderr.strip() or f"code {result.returncode}"
    return (
        f"Le bac à sable de l'agent ne démarre pas (« {failure[:200]} »). Sur "
        "Ubuntu, AppArmor l'en empêche : autorisez bubblewrap comme le dit le README "
        "de studioz (« The agent's sandbox ») ; ce panneau le verra tout seul."
    )


def own_skills(workspace: Path) -> list[str]:
    """The skills and commands of the workspace's project settings.

    The agent sees only these: Claude Code's built-in skills (charts, the Claude
    API, code review…) would cost each call about 2 k tokens of their listing.

    Returns:
        Their names, sorted.
    """
    claude = workspace / ".claude"
    skills = [path.parent.name for path in claude.glob("skills/*/SKILL.md")]
    commands = [path.stem for path in claude.glob("commands/*.md")]
    return sorted({*skills, *commands})


def options(
    workspace: Path,
    resume: str | None,
    can_use_tool: Callable[
        [str, dict[str, Any], ToolPermissionContext], Awaitable[PermissionResult]
    ] = _deny,
    model: str = DEFAULT_MODEL,
    stderr: Callable[[str], None] | None = None,
    resumed: str | None = None,
) -> ClaudeAgentOptions:
    """The agent's options in a workspace (see the module docstring).

    Args:
        workspace: The workspace.
        resume: The session to resume.
        can_use_tool: What decides the tool calls the permission rules would
            ask about, and answers the agent's questions; all denied by default.
        model: The model.
        stderr: What gets Claude Code's stderr, a line at a time.
        resumed: The deferred question the session resumes with, if any.

    Returns:
        The options, resuming `resume` if given.
    """
    cache = workspace / ".run" / "cache"
    env = workspace_environment(
        workspace,
        VIRTUAL_ENV=str(workspace / ".venv"),
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        # Under the sandbox, `~/.cache` is read-only (plan, "Finding 2").
        UV_CACHE_DIR=str(cache / "uv"),
        XDG_CACHE_HOME=str(cache),
        MPLCONFIGDIR=str(cache / "matplotlib"),
        CLAUDE_AGENT_SDK_CLIENT_APP="studioz",
    )
    env.pop("ANTHROPIC_API_KEY", None)
    return ClaudeAgentOptions(
        cwd=workspace,
        resume=resume,
        model=model,
        setting_sources=["project"],
        skills=own_skills(workspace),
        disallowed_tools=list(UNUSED_TOOLS),
        system_prompt={"type": "preset", "preset": "claude_code", "append": APPEND},
        permission_mode="auto",
        # As settings: the SDK's `sandbox` type lacks `failIfUnavailable`.
        settings=json.dumps({"sandbox": SANDBOX}),
        env=env,
        hooks={
            "PreToolUse": [
                HookMatcher(matcher="Bash", hooks=[_refuse_git]),
                HookMatcher(matcher=ASK, hooks=[_defer_questions(resumed)]),
                HookMatcher(matcher=None, hooks=[_no_op]),
            ]
        },
        can_use_tool=can_use_tool,
        stderr=stderr,
    )


def logged_in(cli: str | None = None) -> tuple[bool, str]:
    """Whether Claude Code is logged in on this machine, as the person.

    Args:
        cli: The `claude` executable; the Agent SDK's own by default.

    Returns:
        Whether it is, and the account (or why not), to show.
    """
    command = cli or claude_cli()
    try:
        result = subprocess.run(
            [command, "auth", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        status = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False, "Claude Code ne répond pas"
    if not status.get("loggedIn"):
        return False, "Claude Code n'est connecté à aucun compte"
    if status.get("authMethod") not in {"claude.ai", None}:
        return (
            False,
            f"Claude Code est connecté par {status.get('authMethod')}, "
            "pas par un compte Claude",
        )
    return True, str(status.get("email") or "")


def claude_cli() -> str:
    """The Claude Code the agent runs: the Agent SDK's own, else the `PATH`'s.

    Returns:
        Its path, or `claude`.
    """
    import claude_agent_sdk

    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    return str(bundled) if bundled.is_file() else "claude"


class Conversation:
    """A workspace's conversation with its agent."""

    def __init__(
        self,
        workspace: Path,
        client_factory: Callable[[ClaudeAgentOptions], Client] = _sdk_client,
        account: Account | None = None,
        model: str = DEFAULT_MODEL,
        failed: Callable[[], None] | None = None,
    ) -> None:
        self.workspace = workspace
        self.model = model
        self._failed = failed or (lambda: None)
        """Called when a turn fails on an API error or Claude Code stopping: \
        studioz checks the login again (`app.Login`)."""
        self._stderr: deque[str] = deque(maxlen=_STDERR_LINES)
        """The model of the person's messages."""
        self._turn_model = model
        """The model of the turn running, or of the last one (which a question's \
        answers and a resumption after a limit continue)."""
        self._client_model: str | None = None
        self.account = account or Account()
        self.paused_until: float | None = None
        """When a limit stopped the agent: it resumes by itself then."""
        self.offered = False
        """Whether the pause ended while studioz was closed: the agent then \
        resumes only when the person says so (`resume`)."""
        self._limited_until: float | None = None
        self._api_failed = False
        """Whether an API error ended the turn running (`_API_ERRORS`)."""
        self._factory = client_factory
        self._directory = workspace / AGENT_DIR
        self._load_pause()
        self.entries: list[Entry] = self._load()
        self.running = False
        self._stopped = False
        self.version = 0
        """Grows at each change, which the pages follow."""
        self.epoch = 0
        """Grows when the transcript is replaced (a new conversation, one taken \
        back): the pages show it again from the start."""
        self._questions = count(1)
        self.question: Question | None = self._waiting()
        """The question the agent waits on, if any."""
        self.undoable: checkpoints.Turn | None = checkpoints.last(self._directory)
        """The last turn, if it changed files: "Annuler ce tour" puts them back."""
        self._note: str | None = None
        """What the agent is told with the next message (an undone turn)."""
        self._client: Client | None = None
        self._task: asyncio.Task[None] | None = None
        self._changed = asyncio.Condition()
        self.last_activity = monotonic()

    @property
    def busy(self) -> bool:
        """Whether a turn runs (or waits for the person's answer)."""
        return self._task is not None and not self._task.done()

    @property
    def session(self) -> str | None:
        return self._read(_SESSION)

    @property
    def about(self) -> str | None:
        """The file the conversation is about (`MANY`: several), if known."""
        return self._read(_ABOUT)

    @property
    def context(self) -> int | None:
        """The context's size at the last call, in tokens, if known."""
        try:
            return int(self._read(_CONTEXT) or "") or None
        except ValueError:
            return None

    @property
    def stays(self) -> tuple[str, ...]:
        """The files the person kept the conversation for, whatever its context."""
        return tuple((self._read(_STAYS) or "").splitlines())

    @property
    def seen(self) -> str | None:
        """The file of the slide in view at the last message from a deck's page."""
        return self._read(_SLIDE)

    @property
    def afresh_from(self) -> bool:
        """Whether a message about another file would start a new conversation.

        Another file, that is: not the conversation's, nor one of its `stays`.
        """
        about = self.about
        return (
            bool(self.entries)
            and about not in {None, MANY}
            and (self.context or 0) >= ASIDE_FROM
        )

    def target(self, about: str | None, slide: "Slide | None") -> str | None:
        """The file a message is about.

        Args:
            about: The editor's file, if the message started from it.
            slide: The slide in view on the deck's page it was written on.

        Returns:
            `about`, else the slide's file when the last message from a deck's \
            page had another file's slide (`agent.js`'s `upcoming` follows \
            the same rule), else None: a follow-up.
        """
        if about is None and slide and slide.file and slide.file != self.seen:
            return slide.file
        return about

    def afresh_for(self, about: str | None) -> bool:
        """Whether a message about a file starts a new conversation.

        Args:
            about: The file it is about (`target`), None for a follow-up.

        Returns:
            Whether it is another file than the conversation's and its \
            `stays`, the conversation past `ASIDE_FROM`.
        """
        return (
            self.afresh_from
            and about not in {None, MANY, self.about}
            and about not in self.stays
        )

    async def stay(self, file: str) -> None:
        """Keep the conversation for `file`, as well as for its own file.

        A message about either then stays in it, however long it grew; a new
        conversation, or "Nouvelle conversation", forgets it.
        """
        current = self.about
        if current == MANY or not file.strip():
            return
        files = [*self.stays]
        for kept in (current, file.strip()):
            if kept and kept not in files:
                files.append(kept)
        self._directory.mkdir(parents=True, exist_ok=True)
        (self._directory / _STAYS).write_text("\n".join(files), encoding="utf8")
        await self._notify()

    @property
    def aside(self) -> bool:
        """Whether a conversation was set aside, which the person may take back."""
        return (self._directory / _ASIDE / _TRANSCRIPT).is_file()

    def _read(self, name: str) -> str | None:
        path = self._directory / name
        return (
            path.read_text(encoding="utf8").strip() or None if path.is_file() else None
        )

    def _waiting(self) -> Question | None:
        """The deferred question the conversation's last turn ended on.

        Returns:
            It, None if the turn didn't end on one, or it was answered or declined.
        """
        pending = self._pending()
        if not pending or "answers" in pending or pending.get("declined"):
            return None
        found = asked(pending.get("input") or {})
        if not found:
            return None
        return Question(next(self._questions), found, deferred=pending.get("id"))

    def _load(self) -> list[Entry]:
        path = self._directory / _TRANSCRIPT
        if not path.is_file():
            return []
        found = []
        for line in path.read_text(encoding="utf8").splitlines():
            try:
                found.append(Entry(**json.loads(line)))
            except (ValueError, TypeError):
                continue
        return found

    async def _add(self, *new: Entry) -> None:
        if not new:
            return
        self._directory.mkdir(parents=True, exist_ok=True)
        with (self._directory / _TRANSCRIPT).open("a", encoding="utf8") as file:
            for entry in new:
                file.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
        self.entries.extend(new)
        await self._notify()

    async def _notify(self) -> None:
        self.last_activity = monotonic()
        async with self._changed:
            self.version += 1
            self._changed.notify_all()

    async def wait(self, version: int, timeout: float) -> None:
        """Return once the conversation changed since `version`, or after `timeout`."""
        async with self._changed:
            if self.version != version:
                return
            with suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), timeout)

    async def send(
        self,
        prompt: str,
        shown: str | None = None,
        model: str | None = None,
        about: str | None = None,
        slide: Slide | None = None,
    ) -> bool:
        """Give the agent a message, starting its turn.

        Args:
            prompt: The message.
            shown: What the transcript shows instead, if not the message (a \
                workflow's, whose message names its skill).
            model: The turn's model, if not the conversation's (a workflow's).
            about: The file the message is about (the editor's), `MANY` for a \
                workflow's; None for a follow-up. A file other than the \
                conversation's starts a new one, the previous one set aside.
            slide: The slide in view on the deck's page the message was \
                written on, which the agent is told. With no `about`, the \
                message is about its file if the slide of the last message \
                written on a deck's page was another file's (`target`).

        Returns:
            Whether it was sent: not while the agent is still at work.
        """
        if self.running or not prompt.strip():
            return False
        # The person takes over from a pause, or from a question.
        self._unpause()
        self._decline(_WROTE)
        about = self.target(about, slide)
        current = self.about
        if self.afresh_for(about):
            await self._exchange(fresh=True)
            await self._add(
                Entry(
                    "aside",
                    f"Nouvelle conversation : autre fichier ({about})",
                    f"La précédente, sur {current}, est mise de côté : chaque message "
                    "relit toute la conversation, une nouvelle coûte moins.",
                )
            )
            current = None
        if about and current != MANY:
            self._directory.mkdir(parents=True, exist_ok=True)
            (self._directory / _ABOUT).write_text(about, encoding="utf8")
        if slide and slide.file:
            self._directory.mkdir(parents=True, exist_ok=True)
            (self._directory / _SLIDE).write_text(slide.file, encoding="utf8")
        await self._add(
            Entry("person", (shown or prompt).strip(), slide.shown if slide else "")
        )
        self._turn_model = model or self.model
        self._start(f"{slide.told}\n\n{prompt.strip()}" if slide else prompt.strip())
        return True

    def _start(self, prompt: str) -> None:
        self.running = True
        self._stopped = False
        self._limited_until = None
        self._api_failed = False
        self._stderr.clear()
        note, self._note = self._note, None
        self._task = asyncio.create_task(self._turn(prompt, note))

    async def resume_if_due(self) -> None:
        """Resume a conversation a limit paused, once the limit reset."""
        if (
            self.paused_until is None
            or self.offered
            or self.running
            or time() < self.paused_until
        ):
            return
        if not self.workspace.is_dir():
            # Closed since: its conversation went with it.
            self.paused_until = None
            return
        await self.resume()

    async def resume(self) -> bool:
        """Resume a conversation a limit paused.

        Returns:
            Whether it does: not without a pause.
        """
        if self.paused_until is None or self.running:
            return False
        self._unpause()
        await self._add(Entry("notice", "Reprise après la limite d'utilisation"))
        self._start(RESUME)
        return True

    def _pause(self, until: float) -> None:
        self.paused_until = until
        self._directory.mkdir(parents=True, exist_ok=True)
        (self._directory / _PAUSE).write_text(
            json.dumps({"until": until, "model": self._turn_model}), encoding="utf8"
        )

    def _unpause(self) -> None:
        self.paused_until = None
        self.offered = False
        (self._directory / _PAUSE).unlink(missing_ok=True)

    def _load_pause(self) -> None:
        """Take up the pause a previous studioz left.

        One whose limit reset since is only offered.
        """
        try:
            kept = json.loads((self._directory / _PAUSE).read_text(encoding="utf8"))
            until, model = float(kept["until"]), str(kept["model"])
        except (OSError, ValueError, TypeError, KeyError):
            return
        self.paused_until = until
        self.offered = until <= time()
        self._turn_model = model

    async def _turn(self, prompt: str, note: str | None) -> None:
        index = self._directory / "index"
        before = await asyncio.to_thread(checkpoints.snapshot, self.workspace, index)
        checked = False
        deferred: DeferredToolUse | None = None
        try:
            async for message in self._replies(prompt, note):
                if isinstance(message, AssistantMessage):
                    self._called(message)
                if isinstance(message, RateLimitEvent):
                    self._limited(message.rate_limit_info)
                if isinstance(message, ResultMessage):
                    message = self._turn_cost(message)
                    deferred = message.deferred_tool_use
                    self._keep_session(message.session_id)
                    if not checked:
                        # Before "Terminé": the files changed belong to the turn.
                        checked = True
                        await self._checkpoint(index, before)
                await self._add(
                    *entries(
                        self.workspace,
                        message,
                        self._stopped,
                        self._limited_until is not None,
                        self._api_failed,
                    )
                )
            if deferred is not None:
                await self._defer(deferred)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # The SDK's errors (no CLI, a crashed process) end the turn, shown.
            await self._add(_stopped(error, list(self._stderr)))
            await self._disconnect()
            self._failed()
        finally:
            # Even a failed turn may have changed files.
            if not checked:
                await self._checkpoint(index, before)
            self.running = False
            await self._pause_if_limited()
            await self._notify()

    async def _replies(self, prompt: str, note: str | None) -> AsyncIterator[Any]:
        """Ask the agent, and yield what it answers.

        Nothing, unasked, when the person stopped the turn while Claude Code
        was starting: there was no turn to interrupt yet.

        A session resumed on a deferred question first ends the turn the
        question stopped: Claude Code runs the call again as it starts, unasked,
        and the agent goes on (seen with 2.1.283 and 2.1.332). Answers need no
        message then; asked anyway, the agent answered it as a second turn, which
        the next one read as its own. A person's message instead of answers goes
        once that turn is over, which the refusal ends at once (`_can_use_tool`).

        Yields:
            The SDK's messages, to the end of the turn.
        """
        resumed = self._pending() if self._client is None and self.session else None
        client = await self._connected(resumed)
        if self._stopped:
            self._note = self._note or note
            if resumed is not None:
                # Nothing of the turn Claude Code started may be read as the next's.
                await self._disconnect()
            stopped = "Arrêté avant de commencer : l'agent n'a pas reçu le message"
            await self._add(Entry("end", stopped))
            return
        if resumed is not None:
            answered = "answers" in resumed
            async for message in client.receive_response():
                if answered or not isinstance(message, ResultMessage):
                    yield message
            if answered:
                self._note = self._note or note
                return
        await client.query(f"{note}\n\n{prompt}" if note else prompt)
        async for message in client.receive_response():
            yield message

    async def _connected(self, resumed: dict[str, Any] | None = None) -> Client:
        """Start Claude Code if needed, and put it on the turn's model.

        Args:
            resumed: The deferred question the session resumes with, if any.

        Returns:
            Its client.
        """
        if self._client is None:
            client = self._factory(
                options(
                    self.workspace,
                    self.session,
                    self._can_use_tool,
                    self._turn_model,
                    self._stderr.append,
                    resumed=(resumed or {}).get("id"),
                )
            )
            await client.connect()
            self._client = client
        elif self._client_model != self._turn_model:
            await self._client.set_model(self._turn_model)
        self._client_model = self._turn_model
        return self._client

    def _turn_cost(self, message: ResultMessage) -> ResultMessage:
        """`message`, with the turn's cost: Claude Code's counts the session's.

        Claude Code adds each turn to what the session spent, the turns of the
        processes before it included when it resumes the session (seen with
        2.1.283: a turn reading 45 k tokens from the cache reported 0.20 $, its
        session's 0.19 $ before it plus its own; still so with 2.1.332).

        Returns:
            The message, its `total_cost_usd` the turn's own.
        """
        total = message.total_cost_usd
        if total is None:
            return message
        try:
            spent = float(self._read(_SPENT) or 0)
        except ValueError:
            spent = 0.0
        self._directory.mkdir(parents=True, exist_ok=True)
        (self._directory / _SPENT).write_text(str(total), encoding="utf8")
        # Less than before: a new session.
        return replace(
            message, total_cost_usd=total - spent if total >= spent else total
        )

    async def _pause_if_limited(self) -> None:
        """Pause the conversation until the limit that stopped its turn resets."""
        if self._limited_until is None or self._stopped:
            return
        self._pause(self._limited_until)
        await self._add(
            Entry(
                "notice",
                f"En pause : l'agent reprendra seul {when(self._limited_until)}",
                "« Annuler la reprise » l'en empêche ; un message de votre part la "
                "remplace. Si studioz est fermé à ce moment-là, il vous la proposera "
                "à sa réouverture.",
            )
        )

    def _called(self, message: AssistantMessage) -> None:
        """Keep what a call's message says of the context, and of an API error."""
        self._keep_context(message)
        if _failed(message):
            self._api_failed = True
            self._failed()

    def _keep_context(self, message: AssistantMessage) -> None:
        """Keep the context's size the call read (a subagent's has its own)."""
        usage = message.usage or {}
        size = sum(
            int(usage.get(name) or 0)
            for name in (
                "input_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
            )
        )
        if message.parent_tool_use_id or not size:
            return
        self._directory.mkdir(parents=True, exist_ok=True)
        (self._directory / _CONTEXT).write_text(str(size), encoding="utf8")

    def _keep_session(self, session: str) -> None:
        if session:
            self._directory.mkdir(parents=True, exist_ok=True)
            (self._directory / _SESSION).write_text(session, encoding="utf8")

    def _limited(self, info: RateLimitInfo) -> None:
        self.account.saw(windows(info))
        if info.status == "rejected":
            # Unknown reset: try again in an hour.
            self._limited_until = info.resets_at or time() + 3600

    async def _checkpoint(self, index: Path, before: str | None) -> None:
        after = await asyncio.to_thread(checkpoints.snapshot, self.workspace, index)
        if before is None or after is None:
            return
        turn = await asyncio.to_thread(
            checkpoints.record, self.workspace, self._directory, before, after
        )
        if turn is None:
            return
        self.undoable = turn
        count = len(turn.files)
        await self._add(
            Entry(
                "changes",
                f"{count} fichier{'s' if count > 1 else ''} modifié"
                f"{'s' if count > 1 else ''} par ce tour",
                "\n".join(turn.files),
            )
        )

    async def undo(self) -> str | None:
        """Put back the files the last turn changed (see `checkpoints.undo`).

        Returns:
            None once done, else why it wasn't, in French.
        """
        turn = self.undoable
        if self.running or turn is None:
            return "Aucun tour à annuler"
        index = self._directory / "index"
        try:
            undone = await asyncio.to_thread(
                checkpoints.undo, self.workspace, index, turn
            )
        except checkpoints.UndoRefusedError as error:
            return str(error)
        self.undoable = None
        await asyncio.to_thread(checkpoints.forget, self.workspace, self._directory)
        detail = "\n".join(undone.restored)
        if undone.kept:
            detail += "\nLaissés tels quels (modifiés depuis) :\n" + "\n".join(
                undone.kept
            )
        await self._add(
            Entry(
                "notice",
                f"Tour annulé : {len(undone.restored)} fichier(s) remis",
                detail,
            )
        )
        self._note = (
            "(La personne a annulé ton dernier tour depuis studioz : ces fichiers "
            f"sont revenus à leur état d'avant : {', '.join(undone.restored) or '—'}"
            + (
                f" ; ceux-ci, modifiés depuis par la personne, n'ont pas été touchés : "
                f"{', '.join(undone.kept)}"
                if undone.kept
                else ""
            )
            + ".)"
        )
        return None

    def _pending(self) -> dict[str, Any] | None:
        path = self._directory / _QUESTION
        try:
            return json.loads(path.read_text(encoding="utf8"))
        except (OSError, ValueError):
            return None

    def _write_pending(self, pending: dict[str, Any]) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        (self._directory / _QUESTION).write_text(
            json.dumps(pending, ensure_ascii=False), encoding="utf8"
        )

    async def _defer(self, deferred: DeferredToolUse) -> None:
        """Keep the question the turn ended on, for the person to answer later.

        The process stops: answering resumes the session in a new one, where
        the call runs again.
        """
        pending: dict[str, Any] = {"id": deferred.id, "input": deferred.input}
        found = asked(deferred.input) if deferred.name == ASK else []
        if not found:
            pending["declined"] = "Question illisible pour studioz."
        self._write_pending(pending)
        await self._disconnect()
        if found:
            self.question = Question(next(self._questions), found, deferred=deferred.id)
            await self._add(Entry("question", "\n".join(a.question for a in found)))

    def _decline(self, reason: str) -> bool:
        """Drop a deferred question: its call is refused when the session resumes.

        Returns:
            Whether there was one.
        """
        question = self.question
        if question is None or question.deferred is None:
            return False
        self.question = None
        pending = self._pending() or {"id": question.deferred}
        self._write_pending({**pending, "declined": reason})
        return True

    async def _can_use_tool(
        self, tool: str, data: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResult:
        found = asked(data) if tool == ASK else []
        if not found:
            return await _deny(tool, data, context)
        pending = self._pending()
        if pending and pending.get("id") == context.tool_use_id:
            # The deferred question's call, run again as the session resumed.
            (self._directory / _QUESTION).unlink(missing_ok=True)
            if "answers" in pending:
                return PermissionResultAllow(
                    updated_input={**data, "answers": pending["answers"]}
                )
            # Ends the turn: the person's message comes next (`_replies`).
            return PermissionResultDeny(
                message=pending.get("declined") or _NO_ANSWER, interrupt=True
            )
        answers: asyncio.Future[dict[str, str] | None] = (
            asyncio.get_running_loop().create_future()
        )
        self.question = Question(next(self._questions), found, answers=answers)
        await self._add(Entry("question", "\n".join(a.question for a in found)))
        try:
            given = await answers
        finally:
            self.question = None
            await self._notify()
        if given is None:
            return PermissionResultDeny(message=_STOPPED)
        await self._add(Entry("person", "\n".join(f"{q} → {given[q]}" for q in given)))
        return PermissionResultAllow(updated_input={**data, "answers": given})

    async def answer(self, question_id: int, answers: dict[str, str]) -> bool:
        """Answer the question the agent waits on.

        A deferred question's answers resume its turn.

        Args:
            question_id: The question answered, which must still be waiting.
            answers: Each question's answer (`Asked.answer`), by its text.

        Returns:
            Whether the agent got the answers.
        """
        question = self.question
        if (
            question is None
            or question.id != question_id
            or (question.answers is not None and question.answers.done())
            or set(answers) != {a.question for a in question.asked}
        ):
            return False
        if question.answers is not None:
            question.answers.set_result(answers)
            return True
        if self.running:
            return False
        self.question = None
        pending = self._pending() or {"id": question.deferred}
        self._write_pending({**pending, "answers": answers})
        await self._add(
            Entry("person", "\n".join(f"{q} → {answers[q]}" for q in answers))
        )
        self._unpause()
        self._start(ANSWERED)
        return True

    def _drop_question(self) -> None:
        question = self.question
        if question is not None and question.answers and not question.answers.done():
            question.answers.set_result(None)

    async def interrupt(self) -> None:
        """Stop the agent's turn, or cancel a pause, or drop a deferred question.

        What the agent changed stays.
        """
        if not self.running and self._decline(_DISMISSED):
            await self._add(Entry("notice", "Question écartée"))
            return
        if self.paused_until is not None and not self.running:
            self._unpause()
            await self._add(Entry("notice", "Reprise annulée"))
            return
        if self.running:
            # A turn still starting sees it before its query (`_replies`).
            self._stopped = True
            self._drop_question()
            if self._client is not None:
                await self._client.interrupt()

    async def reset(self) -> None:
        """Start afresh: a new conversation, the old one's transcript dropped."""
        await self.interrupt()
        if self._task is not None:
            await asyncio.wait({self._task}, timeout=10)
        await self._disconnect()
        for name in _KEPT:
            (self._directory / name).unlink(missing_ok=True)
        self._unpause()
        self.entries = []
        self.question = None
        self._note = None
        self.epoch += 1
        await self._notify()

    async def take_back(self) -> str | None:
        """Take back the conversation set aside, setting this one aside instead.

        The person chose it over the one about the file they had moved to: it
        is kept for that file too (`stay`), else their next message about it
        would set it aside again.

        Returns:
            None once done, else why it wasn't, in French.
        """
        if self.running:
            return "L'agent travaille encore : attendez la fin de son tour."
        if not self.aside:
            return "Aucune conversation mise de côté"
        left = self.about
        self._unpause()
        await self._exchange()
        if left and left != MANY:
            await self.stay(left)
        about = self.about
        await self._add(
            Entry(
                "aside",
                "Conversation précédente reprise"
                + (f" ({about})" if about and about != MANY else ""),
                f"Celle sur {left} est mise de côté."
                if left and left != MANY
                else "L'autre est mise de côté.",
            )
        )
        return None

    async def _exchange(self, fresh: bool = False) -> None:
        """Exchange the conversation with the one set aside.

        Args:
            fresh: Whether to start a new one instead (the one set aside \
                before is forgotten).
        """
        await self._disconnect()
        aside = self._directory / _ASIDE
        if fresh:
            shutil.rmtree(aside, ignore_errors=True)
        aside.mkdir(parents=True, exist_ok=True)
        for name in _KEPT:
            here, there = self._directory / name, aside / name
            moving = self._directory / f"{name}.aside"
            if here.exists():
                here.replace(moving)
            if there.exists():
                there.replace(here)
            if moving.exists():
                moving.replace(there)
        self.entries = self._load()
        self.question = self._waiting()
        self.epoch += 1
        await self._notify()

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
        self._client_model = None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                # Already gone: nothing to stop.
                return

    async def close(self) -> None:
        self._drop_question()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.wait({self._task}, timeout=10)
        await self._disconnect()

    @property
    def connected(self) -> bool:
        return self._client is not None

    async def stop_if_idle(self) -> None:
        if (
            self._client is not None
            and not self.running
            and monotonic() - self.last_activity > _IDLE_AFTER
        ):
            await self._disconnect()


class Agents:
    """Each workspace's conversation."""

    def __init__(
        self,
        client_factory: Callable[[ClaudeAgentOptions], Client] = _sdk_client,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._factory = client_factory
        self.model = model
        """The model of the person's messages (`studioz --model`)."""
        self._conversations: dict[Path, Conversation] = {}
        self.account = Account()
        self.on_failure: Callable[[], None] = lambda: None
        """Called when a turn fails on an API error or Claude Code stopping."""

    def conversation(self, workspace: Path) -> Conversation:
        if workspace not in self._conversations:
            self._conversations[workspace] = Conversation(
                workspace, self._factory, self.account, self.model, self._failed
            )
        return self._conversations[workspace]

    def _failed(self) -> None:
        self.on_failure()

    def connected(self) -> list[Path]:
        """The workspaces whose agent's process runs, in a turn or idle.

        Returns:
            Them.
        """
        return [
            path
            for path, conversation in self._conversations.items()
            if conversation.connected
        ]

    def busy(self, workspace: Path) -> bool:
        """Whether the workspace's agent is in a turn.

        Returns:
            False too when it has no conversation yet.
        """
        found = self._conversations.get(workspace)
        return found is not None and found.busy

    def load_paused(self, workspaces: Iterable[Path]) -> None:
        """Take up the pauses a previous studioz left in `workspaces`.

        A conversation is otherwise loaded by the first page showing it, and
        the agent is to resume on time whether a page is open or not.
        """
        for workspace in workspaces:
            if (workspace / AGENT_DIR / _PAUSE).is_file():
                self.conversation(workspace)

    async def stop_idle(self) -> None:
        """Stop the idle agents' processes, and resume the paused ones due."""
        for conversation in list(self._conversations.values()):
            await conversation.stop_if_idle()
            await conversation.resume_if_due()

    async def close_all(self) -> None:
        for conversation in list(self._conversations.values()):
            await conversation.close()

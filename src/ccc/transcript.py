from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ccc import profiles
from ccc.i18n import _

# Overridable in tests via monkeypatch. None (the real default) is Claude
# Code's own transcript root of the account ccc was started with —
# <CLAUDE_CONFIG_DIR or ~/.claude>/projects, as Claude Code itself uses it
# (#375) —, one subdirectory per project (directory name is an encoded
# project path we deliberately do NOT try to reconstruct — see
# find_transcript_path).
PROJECTS_ROOT: Path | None = None


def default_root() -> Path:
    return PROJECTS_ROOT if PROJECTS_ROOT is not None else profiles.default_config_dir() / "projects"


def project_roots(profile: str = "") -> list[Path]:
    """Where transcripts of a profile live. For the default profile that is
    default_root(); a named profile has its own folder. `None`-like "all" is
    `every_project_root`."""
    named = profiles.get(profile)
    return [named.config_dir / "projects"] if named else [default_root()]


def every_project_root() -> list[Path]:
    """The transcript folders of the default profile and of every named one
    (a session id is a UUID, so searching all of them finds the one)."""
    roots = [default_root()]
    for profile in profiles.list_profiles():
        root = profile.config_dir / "projects"
        if root not in roots:
            roots.append(root)
    return roots


@dataclass
class TranscriptEvent:
    # "human" | "assistant_text" | "tool_call" | "tool_result" | "compact" | "command" (a slash command the person
    # ran: "/model opus") | "command_output" (what it printed), ccc_android#132.
    kind: str
    text: str
    timestamp: datetime
    # tool_call / tool_result: pairs a result with its call.
    tool_use_id: str | None = None
    # tool_call: the full input as pretty JSON (text is a short preview).
    detail: str | None = None
    # The pictures in it, as (media type, base64) — a pasted image, a screenshot Claude read (ccc_android#113).
    images: tuple[tuple[str, str], ...] = ()


def find_transcript_path(session_id: str) -> Path | None:
    """Locate a Claude Code session's JSONL transcript by session_id alone
    (a UUID, effectively globally unique) — robust against Claude Code's
    project-path encoding scheme (replaces every non-alphanumeric
    character with "-", confirmed live on this machine; e.g. both "/" and
    "_" in a real path both became "-"), which would be fragile to
    reconstruct by hand. Returns None if no matching file exists.

    A conversation moved to another account (#416) has a copy in each: the
    live one is the one Claude Code writes to, the newest."""
    matches = [path for root in every_project_root() for path in root.glob(f"*/{session_id}.jsonl")]
    return newest(matches)


def newest(paths: list[Path]) -> Path | None:
    """The most recently changed of the files (one gone meanwhile counts as oldest); None for none."""
    def changed(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return float("-inf")

    return max(paths, key=changed, default=None)


TOOL_PREVIEW_MAX_CHARS = 80
TOOL_RESULT_MAX_CHARS = 4000


# The input field that says what a call does, by tool (a command, a file, a pattern…): the line shows
# it as written, not the input's JSON with its quotes and escaped newlines (#401).
_TOOL_MAIN_FIELDS = ("command", "file_path", "notebook_path", "pattern", "url", "query", "description", "prompt",
                     "skill", "path")


def tool_preview(tool_input) -> str:
    """One line about a tool call: its main input (Bash's command, Read's file, Grep's pattern), its first
    line only, at most TOOL_PREVIEW_MAX_CHARS; an input without one as compact JSON."""
    if isinstance(tool_input, dict):
        main = next((tool_input[f] for f in _TOOL_MAIN_FIELDS
                     if isinstance(tool_input.get(f), str) and tool_input[f].strip()), None)
    else:
        main = None
    if main is None:
        text = json.dumps(tool_input, ensure_ascii=False)
    else:
        lines = main.strip().splitlines()
        text = lines[0] + (" …" if len(lines) > 1 else "")
    if len(text) > TOOL_PREVIEW_MAX_CHARS:
        text = text[:TOOL_PREVIEW_MAX_CHARS] + "…"
    return text


def _images_of(content) -> tuple[tuple[str, str], ...]:
    """The base64 images among a message's or a tool result's blocks."""
    if not isinstance(content, list):
        return ()
    found = []
    for block in content:
        source = block.get("source") if isinstance(block, dict) and block.get("type") == "image" else None
        if isinstance(source, dict) and source.get("type") == "base64" and isinstance(source.get("data"), str):
            found.append((str(source.get("media_type") or "image/png"), source["data"]))
    return tuple(found)


def _tool_result_text(content) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    else:
        text = ""
    if len(text) > TOOL_RESULT_MAX_CHARS:
        text = text[:TOOL_RESULT_MAX_CHARS] + "\n" + _("… (truncated, {n} chars total)").format(n=len(text))
    return text


def parse_timestamp(raw: str) -> datetime:
    """A time as Claude Code and Anthropic's API write it (ISO 8601, UTC as a trailing "Z"); ValueError when
    it is none. The one place that reads them: transcripts, subagent runs, usage limits."""
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


# How Claude Code writes a slash command into the transcript: tags around the command, its arguments and what it
# printed. Any command reads the same — a built-in one, the person's own, a skill — so no name is known here.
_COMMAND_RE = re.compile(r"\s*(?:<(command-(?:name|message|args))>(.*?)</\1>\s*)+", re.DOTALL)
_COMMAND_PART_RE = re.compile(r"<(command-(?:name|args))>(.*?)</\1>", re.DOTALL)
_LOCAL_RE = re.compile(r"\s*<(local-command-(?:stdout|stderr|caveat))>(.*?)</\1>\s*", re.DOTALL)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _person_events(text: str, timestamp: datetime, pictures: tuple = ()) -> list[TranscriptEvent]:
    """A user line's text: what the person wrote ("human"), or the slash commands they ran and what those printed,
    which come first. Claude Code writes a command run just before a message into that message's line —
    "/remote-control" and "OK, now…" are two things, and the message must not be lost behind the command.
    The caveat Claude Code adds for the model ("run directly in Claude Code…") and an empty output are left out."""
    events: list[TranscriptEvent] = []
    position = 0
    while position < len(text):
        command = _COMMAND_RE.match(text, position)
        if command and command.group(0).strip():
            parts = {tag: value.strip() for tag, value in _COMMAND_PART_RE.findall(command.group(0))}
            name = parts.get("command-name", "")
            if name:
                line = ("/" + name.lstrip("/") + " " + parts.get("command-args", "")).strip()
                events.append(TranscriptEvent(kind="command", text=line, timestamp=timestamp))
            position = command.end()
            continue
        local = _LOCAL_RE.match(text, position)
        if local:
            printed = _ANSI_RE.sub("", local.group(2)).strip()
            if printed and local.group(1) != "local-command-caveat":
                events.append(TranscriptEvent(kind="command_output", text=printed, timestamp=timestamp))
            position = local.end()
            continue
        break
    rest = text[position:]
    if position == 0:
        rest = text  # a message as written, its spaces kept
    if rest.strip() or pictures:
        events.append(TranscriptEvent(kind="human", text=rest, timestamp=timestamp, images=pictures))
    return events


def _events_from_line(data: dict) -> list[TranscriptEvent]:
    line_type = data.get("type")
    message = data.get("message") or {}
    raw_timestamp = data.get("timestamp")
    if not raw_timestamp:
        return []
    timestamp = parse_timestamp(raw_timestamp)

    if line_type == "user":
        if data.get("isMeta"):
            return []  # written by Claude Code itself (a caveat, a skill's text), not by the person
        if data.get("isCompactSummary"):
            # Claude Code's own summary after compacting the context ("This session is being continued…"): a user
            # line, but nobody wrote it. Only a mark that the context was compacted is shown (ccc_android#126).
            return [TranscriptEvent(kind="compact", text="", timestamp=timestamp)]
        content = message.get("content")
        if isinstance(content, str):
            return _person_events(content, timestamp)
        if isinstance(content, list):
            events = []
            # A prompt sent with an attachment (an image, a file) is a list too: its text blocks are what the
            # person wrote. Tool results come the same way, as Claude's own feedback to the model.
            text = "\n".join(
                block.get("text", "") for block in content
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
            )
            pictures = _images_of(content)
            if text or pictures:
                events.extend(_person_events(text, timestamp, pictures))
            events.extend(
                TranscriptEvent(
                    kind="tool_result",
                    text=_tool_result_text(block.get("content")),
                    timestamp=timestamp,
                    tool_use_id=block.get("tool_use_id"),
                    images=_images_of(block.get("content")),
                )
                for block in content
                if isinstance(block, dict) and block.get("type") == "tool_result"
            )
            return events
        return []

    if line_type == "assistant":
        content = message.get("content")
        if not isinstance(content, list):
            return []
        events = []
        for block in content:
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type == "text":
                text = block.get("text", "")
                if text:
                    events.append(TranscriptEvent(kind="assistant_text", text=text, timestamp=timestamp))
            elif block_type == "tool_use":
                name = block.get("name", "?")
                input_preview = tool_preview(block.get("input", {}))
                events.append(
                    TranscriptEvent(
                        kind="tool_call",
                        text=f"{name}: {input_preview}",
                        timestamp=timestamp,
                        tool_use_id=block.get("id"),
                        detail=json.dumps(block.get("input", {}), indent=2, ensure_ascii=False),
                    )
                )
            # "thinking" and any other block type: skipped
        return events

    return []  # system, cost-state, bridge-session, mode, etc.: skipped


def _events_from_raw_line(raw_line: bytes) -> list[TranscriptEvent]:
    """The events of one complete line; none for a line that can't be read — broken JSON, JSON that is no
    object, a timestamp that is no time. One such line must not make the whole transcript unreadable (the
    conversation would show nothing, and the offset would never get past it)."""
    try:
        data = json.loads(raw_line)
        if not isinstance(data, dict):
            return []
        return _events_from_line(data)
    except (ValueError, TypeError, AttributeError):  # JSONDecodeError and a bad encoding are ValueErrors
        return []


def parse_transcript_events(path: Path, since_byte_offset: int = 0) -> tuple[list[TranscriptEvent], int]:
    """Incrementally parse a JSONL transcript from a byte offset. Returns
    new events plus the offset to pass next time. The offset only ever
    advances past complete, successfully-parsed lines — a trailing
    incomplete line (the file may be actively written by a live Claude
    Code process) is left for the next call to pick up once it's whole."""
    events: list[TranscriptEvent] = []
    with open(path, "rb") as f:
        f.seek(since_byte_offset)
        consumed = since_byte_offset
        for raw_line in f:
            if not raw_line.endswith(b"\n"):
                break  # incomplete trailing line — do not consume
            events.extend(_events_from_raw_line(raw_line))
            consumed += len(raw_line)
    return events, consumed


@dataclass
class SessionSummary:
    session_id: str
    modified: datetime
    first_prompt: str
    message_count: int


def encode_project_dir(path: str) -> str:
    """Claude Code's transcript directory name for a cwd: every
    non-alphanumeric character becomes "-" (confirmed on this machine)."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def list_sessions_for_directory(path: str, limit: int = 50, profile: str = "") -> list[SessionSummary]:
    """Claude Code sessions recorded for a directory, newest first. Tries
    the path as given AND its realpath — a project folder may be a symlink, and sessions
    started from either spelling land in different directories."""
    files: dict[str, Path] = {}
    for root in project_roots(profile):
        for candidate in {path.rstrip("/") or "/", os.path.realpath(path)}:
            project_dir = root / encode_project_dir(candidate)
            if project_dir.is_dir():
                for f in project_dir.glob("*.jsonl"):
                    files.setdefault(f.stem, f)
    newest = sorted(files.values(), key=lambda f: f.stat().st_mtime, reverse=True)[:limit]
    summaries = []
    for f in newest:
        first_prompt, count = _summarize(f)
        if first_prompt is None:
            continue
        summaries.append(SessionSummary(f.stem, datetime.fromtimestamp(f.stat().st_mtime), first_prompt, count))
    return summaries


def session_recorded_in(session_id: str, path: str, profile: str = "") -> bool:
    """Was this session really recorded in `path`? The transcript folder's name is a lossy encoding of the
    path (every / and . becomes "-"), so two folders can share it: the `cwd` the transcript itself records
    must be this folder too (#160)."""
    wanted = os.path.realpath(path)
    candidates = [
        root / encode_project_dir(candidate) / f"{session_id}.jsonl"
        for root in project_roots(profile)
        for candidate in {path.rstrip("/") or "/", wanted}
    ]
    for transcript in candidates:
        if not transcript.is_file():
            continue
        try:
            with open(transcript, "rb") as fh:
                for number, raw in enumerate(fh):
                    if number >= 200:
                        break
                    if b'"cwd"' not in raw:
                        continue
                    try:
                        cwd = json.loads(raw).get("cwd")
                    except (json.JSONDecodeError, AttributeError):
                        continue
                    if isinstance(cwd, str):
                        return os.path.realpath(cwd) == wanted
        except OSError:
            continue
    return False


_MESSAGE_LINE_RE = re.compile(rb'"type":\s*"(?:user|assistant)"')


def _summarize(path: Path) -> tuple[str | None, int]:
    first_prompt = None
    count = 0
    with open(path, "rb") as fh:
        for raw in fh:
            # Cheap pre-filter: most lines (tool results, hooks, metadata)
            # aren't messages, and transcripts can be many MB.
            if not _MESSAGE_LINE_RE.search(raw):
                continue
            for event in _events_from_raw_line(raw):
                if event.kind not in ("human", "assistant_text"):
                    continue
                count += 1
                # Skip harness-injected lines like <command-name>…</command-name>.
                if first_prompt is None and event.kind == "human" and not event.text.lstrip().startswith("<"):
                    first_prompt = event.text.strip().splitlines()[0][:120]
    return first_prompt, count


def last_human_text(session_id: str) -> str | None:
    """The last human message recorded in a session's transcript — used
    after a usage-limit hit to tell whether the prompt actually reached
    the conversation. None if there's no transcript or no human message."""
    path = find_transcript_path(session_id)
    if path is None:
        return None
    events, _offset = parse_transcript_events(path)
    humans = [e for e in events if e.kind == "human"]
    return humans[-1].text if humans else None

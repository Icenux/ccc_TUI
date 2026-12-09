"""Workflows shared in a git repository (#415): `ccc workflow install <git URL>[#ref] [--path FOLDER]` and
`ccc workflow update NAME` (and the same in the Workflow tab, Install from git…).

A repository of workflows is a README and the workflows as JSON files in their usual format (what `ccc workflow
export` writes, NAME.ccc-workflow.json): in its top folder or in workflows/, or in the folder given by --path.

The repository is cloned into ccc's cache (git runs no hook and no filter of it: a fresh clone has no config
of its own) and nothing is saved before you have seen what it would do: every node's command, address and
prompt (pipelines.details), and the secrets it needs. A workflow is installed OFF — it starts nothing until you
turn it on — and secrets are never part of it: only their names, for `ccc workflow secrets set NAME`. Where it
came from (URL, ref, folder, file and commit) is kept (pipeline_origins), for `update` and `list`."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ccc import pipeline_secrets, pipelines
from ccc.i18n import _

GIT_TIMEOUT = 120
SEARCHED = ("", "workflows")  # where a repository's workflows are, without --path
FILES_MAX = 50
_SECRET = re.compile(r"\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


@dataclass
class Found:
    """One workflow file of the repository: its definition, or why it can't be one."""
    file: str  # relative to the repository
    definition: dict | None = None
    error: str = ""


@dataclass
class Source:
    url: str
    ref: str
    path: str
    commit: str
    folder: Path  # the checkout
    found: list[Found] = field(default_factory=list)


def split_source(text: str) -> tuple[str, str]:
    """"URL#ref" → (URL, ref); ValueError for what can't be a git repository's address."""
    url, _sep, ref = text.strip().partition("#")
    url = url.strip()
    if not url:
        raise ValueError(_("Give the git repository's address: ccc workflow install URL[#ref]."))
    if url.startswith("-") or not re.match(r"^(https?://|ssh://|git@|file://|/|~)", url):
        raise ValueError(_("{url} isn't a git repository's address (https://…, ssh://…, git@…, file://… or a "
                           "folder).").format(url=url))
    if ref and not _REF.match(ref):
        raise ValueError(_("“{ref}” isn't a branch, tag or commit.").format(ref=ref))
    if url.startswith("~"):
        url = str(Path(url).expanduser())
    elif url.startswith("file://~"):
        url = "file://" + str(Path(url[len("file://"):]).expanduser())
    return url, ref.strip()


def secrets_needed(definition: dict) -> list[str]:
    """The secrets a workflow uses ({{secrets.NAME}} and token_secret), sorted."""
    names: set[str] = set()

    def walk(value) -> None:
        if isinstance(value, str):
            names.update(_SECRET.findall(value))
        elif isinstance(value, dict):
            for key, inner in value.items():
                if key == "token_secret" and isinstance(inner, str) and inner:
                    names.add(inner)
                else:
                    walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    walk(definition)
    return sorted(names)


def missing_secrets(definition: dict) -> list[str]:
    have = set(pipeline_secrets.names())
    return [name for name in secrets_needed(definition) if name not in have]


def _cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "ccc" / "workflow-repos"


def _git(*args: str, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file:git:http:https:ssh",
           "GIT_CONFIG_NOSYSTEM": "1"}
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=GIT_TIMEOUT)
    except FileNotFoundError:
        raise ValueError(_("git isn't installed.")) from None
    except subprocess.TimeoutExpired:
        raise ValueError(_("git took longer than {n} s.").format(n=GIT_TIMEOUT)) from None
    if done.returncode != 0:
        raise ValueError((done.stderr or done.stdout).strip()[-500:] or _("git failed."))
    return done.stdout.strip()


def fetch(url: str, ref: str = "", path: str = "") -> Source:
    """Clone the repository (at `ref`, else its default branch) into the cache and read its workflows."""
    cache = _cache_dir()
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = cache / hashlib.sha256(f"{url}#{ref}".encode()).hexdigest()[:16]
    shutil.rmtree(target, ignore_errors=True)
    work = Path(tempfile.mkdtemp(dir=cache, prefix=".clone-"))
    try:
        _git("clone", "--quiet", "--no-checkout", "--", url, str(work))
        _git("-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", ref or "HEAD", cwd=work)
        commit = _git("rev-parse", "HEAD", cwd=work)
        work.rename(target)
    except ValueError as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise ValueError(_("Can't get {url}: {error}").format(url=url + (f"#{ref}" if ref else ""), error=exc)) \
            from None
    source = Source(url, ref, path.strip().strip("/"), commit, target)
    source.found = read_folder(target, source.path)
    return source


def _inside(folder: Path, top: Path) -> bool:
    try:
        folder.resolve().relative_to(top.resolve())
    except ValueError:
        return False
    return True


def read_folder(top: Path, path: str = "") -> list[Found]:
    """The workflow files of a checkout: in `path`, else in its top folder and workflows/."""
    folders = [top / path] if path else [top / p for p in SEARCHED]
    if path and (not _inside(folders[0], top) or not folders[0].is_dir()):
        raise ValueError(_("The repository has no folder {path}.").format(path=path))
    found = []
    for folder in folders:
        if not folder.is_dir() or not _inside(folder, top):
            continue
        for file in sorted(folder.glob("*.json")):
            if not file.is_file() or file.is_symlink() or not _inside(file, top):
                continue
            relative = file.relative_to(top).as_posix()
            try:
                found.append(Found(relative, pipelines.read_definition(file)))
            except ValueError as exc:
                found.append(Found(relative, error=str(exc)))
            if len(found) >= FILES_MAX:
                return found
    return found


def describe_source(source: Source) -> str:
    """What an install would bring, for the user to read before anything is saved."""
    where = origin_text({"url": source.url, "ref": source.ref, "commit": ""}).removesuffix(" @ ") + (
        f" ({source.path})" if source.path else "")
    lines = [_("From {where}, commit {commit}:").format(where=where, commit=source.commit[:12]), ""]
    for one in source.found:
        if one.definition is None:
            lines.append(_("✗ {file}: not a workflow — {error}").format(file=one.file, error=one.error))
            lines.append("")
            continue
        lines.append(f"── {one.file}")
        lines.append(pipelines.details(one.definition))
        needed = secrets_needed(one.definition)
        if needed:
            missing = set(missing_secrets(one.definition))
            lines.append(_("Secrets it needs: {names}").format(names=", ".join(
                name + (" " + _("(not set)") if name in missing else "") for name in needed)))
        lines.append("")
    return "\n".join(lines).rstrip()


def workflows(source: Source) -> list[Found]:
    return [one for one in source.found if one.definition is not None]


def conflicts(storage, source: Source) -> list[str]:
    """Names of the user's workflows an install would replace (not installed from this same repository)."""
    names = []
    for one in workflows(source):
        name = one.definition["name"]
        if storage.find_pipeline(name) is None:
            continue
        origin = storage.pipeline_origin(name)
        if origin is None or origin["url"] != source.url:
            names.append(name)
    return names


def install(storage, source: Source) -> list[str]:
    """Save the source's workflows and where they came from; their names. A new one is OFF; one installed from
    this same repository before stays on or off as it was."""
    saved = []
    for one in workflows(source):
        before = storage.find_pipeline(one.definition["name"])
        origin = storage.pipeline_origin(one.definition["name"]) if before else None
        keep = before is not None and origin is not None and origin["url"] == source.url and before.enabled
        clean = pipelines.save(storage, one.definition)
        pipelines.set_enabled(storage, clean["name"], keep)
        storage.set_pipeline_origin(clean["name"], source.url, source.ref, source.path, one.file, source.commit)
        saved.append(clean["name"])
    return saved


@dataclass
class Update:
    name: str
    origin: dict
    source: Source
    definition: dict | None  # None: the file is gone or isn't a workflow any more
    diff: str
    error: str = ""
    file: str = ""


def check_update(storage, name: str) -> Update:
    """Fetch a workflow's repository again; what would change (a unified diff of its JSON)."""
    pipeline = storage.find_pipeline(name)
    if pipeline is None:
        raise ValueError(_("No workflow “{name}”.").format(name=name))
    origin = storage.pipeline_origin(name)
    if origin is None:
        raise ValueError(_("“{name}” wasn't installed from git (ccc workflow install).").format(name=name))
    source = fetch(origin["url"], origin["ref"], origin["path"])
    one = next((f for f in source.found if f.file == origin["file"]), None)
    if one is None:
        one = next((f for f in workflows(source) if f.definition["name"] == name), None)
    if one is None or one.definition is None:
        return Update(name, origin, source, None, "", one.error if one else _("The repository has no {file} any "
                                                                               "more.").format(file=origin["file"]))
    new = {**one.definition, "name": name}
    before = json.dumps(pipeline.definition, ensure_ascii=False, indent=2).splitlines()
    after = json.dumps(pipelines.validate(new), ensure_ascii=False, indent=2).splitlines()
    diff = "\n".join(difflib.unified_diff(before, after, f"{name} ({origin['commit'][:12]})",
                                          f"{name} ({source.commit[:12]})", lineterm=""))
    return Update(name, origin, source, new, diff, file=one.file)


def apply_update(storage, update: Update) -> None:
    """Save the new definition (whether it is on stays as it was) and the new commit."""
    if update.definition is None:
        raise ValueError(update.error)
    pipelines.save(storage, update.definition)
    storage.set_pipeline_origin(update.name, update.origin["url"], update.origin["ref"], update.origin["path"],
                                update.file or update.origin["file"], update.source.commit)


def origin_text(origin: dict | None) -> str:
    """"https://…#ref @ 1a2b3c4" — or "" for a workflow made here."""
    if not origin:
        return ""
    from ccc.folder_browse import short

    url = origin["url"]
    if url.startswith("file://"):
        url = "file://" + short(url[len("file://"):])
    elif url.startswith("/"):
        url = short(url)
    where = url + (f"#{origin['ref']}" if origin["ref"] else "")
    return f"{where} @ {origin['commit'][:7]}"

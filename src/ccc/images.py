"""Images in a conversation (Icenux/ccc_android#113): a photo or screenshot sent from the app is kept here, on
the computer, and the message says where (a line "[Image: /path]"); Claude Code reads it as any image file.
ccc hands Claude Code this folder as a working directory of its own (`--add-dir`), so reading an image is no
question to approve. The images of a conversation go with it when it is deleted.

Only PNG, JPEG, GIF and WebP — what Claude reads as an image — told by their first bytes, never by a name or a
type someone sent."""
from __future__ import annotations

import base64
import binascii
import os
import re
import secrets
import shutil
from pathlib import Path

from ccc.i18n import _

# At most this much per image (Anthropic's own limit for one image) and this many in one message.
MAX_BYTES = 5 * 1024 * 1024
MAX_PER_MESSAGE = 4

# How a message names an image; the app shows each such line as the picture.
LINE = "[Image: {path}]"
_LINE = re.compile(r"^\[Image: (/.+)\]$")
_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|gif|webp)$")

TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}


class ImageRefused(ValueError):
    """Not an image ccc keeps: the message says why."""


def folder() -> Path:
    """Where the images are: one folder per conversation inside."""
    return Path(os.environ.get("CCC_IMAGES_DIR") or Path.home() / ".local" / "share" / "ccc" / "images")


def kind_of(data: bytes) -> str | None:
    """The file ending of an image by its first bytes; None for anything else."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def decode(encoded: object) -> bytes:
    """One image as the app sends it (base64); ImageRefused when it is none or too big."""
    if not isinstance(encoded, str) or not encoded:
        raise ImageRefused(_("An image is empty."))
    if len(encoded) > (MAX_BYTES * 4) // 3 + 4:
        raise ImageRefused(_("An image is bigger than 5 MB."))
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageRefused(_("An image isn't valid base64.")) from exc
    if len(data) > MAX_BYTES:
        raise ImageRefused(_("An image is bigger than 5 MB."))
    if kind_of(data) is None:
        raise ImageRefused(_("Only PNG, JPEG, GIF or WebP images can be sent."))
    return data


def save(queue_id: int, data: bytes) -> Path:
    """Keep one image of a conversation (readable by this user alone); its path."""
    ending = kind_of(data)
    if ending is None:
        raise ImageRefused(_("Only PNG, JPEG, GIF or WebP images can be sent."))
    home = folder()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    own = home / str(queue_id)
    own.mkdir(mode=0o700, exist_ok=True)
    path = own / (secrets.token_hex(16) + ending)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


def with_images(text: str, paths: list[Path]) -> str:
    """The message as Claude gets it: the text, then a line for each image."""
    lines = [LINE.format(path=p) for p in paths]
    return "\n\n".join(part for part in (text.strip(), "\n".join(lines)) if part)


def file_of(queue_id: int, name: str) -> Path | None:
    """A conversation's own image by its file name, or None: no other file is ever handed out."""
    if not _NAME.match(name):
        return None
    path = folder() / str(queue_id) / name
    return path if path.is_file() else None


def names_in(text: str) -> list[str]:
    """The file names of the images a message names (the lines LINE wrote)."""
    found = []
    for line in text.splitlines():
        match = _LINE.match(line.strip())
        if match:
            found.append(Path(match.group(1)).name)
    return found


def delete_for(queue_id: int) -> None:
    """A deleted conversation's images go with it."""
    shutil.rmtree(folder() / str(queue_id), ignore_errors=True)


def launch_flags() -> list[str]:
    """What a Claude Code started by ccc gets so it reads the images without asking: their folder as a working
    directory of its own. Nothing until the first image arrives (Claude Code refuses a folder that isn't)."""
    home = folder()
    # One word: --add-dir takes several folders, so a separate value would take a prompt after it for one too.
    return [f"--add-dir={home}"] if home.is_dir() else []

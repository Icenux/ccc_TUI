"""ccc doesn't delete what you wrote for good: a removed note or agent
file moves into a folder of ccc's own (0700), from where it can be taken
back by hand."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def move_into(path: Path, folder: Path, name: str) -> Path:
    """Move the file into `folder` (made if needed) as `name`; its new
    path. OSError when it can't be done."""
    target = folder / name
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    shutil.move(os.fspath(path), os.fspath(target))
    return target

"""Shared helpers for the workflow tools and review scripts.

The module runs on Python 3.9 or later using only the standard library, on POSIX platforms
(Linux and macOS).
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

CONFIG_FILE = 'agent-workflow.json'
# Isolate system and global Git configuration: Git 2.56 runs hook.<name>.command despite core.hooksPath.
NO_GLOBAL_CONFIG: dict[str, str] = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}


def run_git(
    directory: Path,
    *arguments: str,
    data: bytes | None = None,
    no_global: bool = False,
    no_prompt: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run ``git -C directory *arguments`` and return the completed process with raw byte streams.

    Args:
        directory: Directory passed to ``git -C``.
        *arguments: Git arguments.
        data: Optional standard input bytes; without it, standard input is closed.
        no_global: When true, disable system and global Git configuration.
        no_prompt: When true, set ``GIT_TERMINAL_PROMPT=0``.
        check: Forwarded to ``subprocess.run``.
    """
    env: dict[str, str] | None = None
    if no_global or no_prompt:
        env = dict(os.environ)
        if no_global:
            env.update(NO_GLOBAL_CONFIG)
        if no_prompt:
            env['GIT_TERMINAL_PROMPT'] = '0'
    command = ['git', '-C', str(directory), *arguments]
    if data is None:
        return subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, env=env, check=check)
    return subprocess.run(command, capture_output=True, input=data, env=env, check=check)


def load_json_object(path: Path, *, missing_ok: bool = False, refuse_symlink: bool = False) -> dict[str, object]:
    """Read a JSON object from ``path`` as UTF-8.

    Args:
        path: File to read.
        missing_ok: Return an empty dict when ``path`` does not exist.
        refuse_symlink: Reject a symlink or non-regular file before reading.

    Raises:
        ValueError: If the file is missing (unless ``missing_ok``), is a disallowed symlink or
            non-regular file, cannot be decoded as UTF-8 JSON, or is not a JSON object.
    """
    if refuse_symlink and (path.is_symlink() or (path.exists() and not path.is_file())):
        raise ValueError(f"{path.name} is a symlink or not a regular file; it must be the project's own file")
    if not path.exists():
        if missing_ok:
            return {}
        raise ValueError(f'{path.name} is missing')
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError(f'{path.name}: {error}') from None
    if not isinstance(document, dict):
        raise ValueError(f'{path.name} is not a JSON object')
    return document


def has_symlink_parent(root: Path, relative: str) -> bool:
    """Return whether any parent directory of ``relative`` below ``root`` is a symlink."""
    return any((root / parent).is_symlink() for parent in list(PurePosixPath(relative).parents)[:-1])


def umask() -> int:
    """Return the process's current umask without changing it."""
    mask = os.umask(0)
    os.umask(mask)
    return mask


def checkout_permissions(mode: str) -> int:
    """Return the permission bits that a Git checkout gives a file of mode ``644`` or ``755``."""
    return (0o777 if mode == '755' else 0o666) & ~umask()


def write_atomic(path: Path, content: bytes, mode: int, *, prefix: str = '.tmp-') -> None:
    """Replace ``path`` atomically with ``content`` and permission bits ``mode``.

    A failed write leaves the existing file untouched and removes the temporary file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

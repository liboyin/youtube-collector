"""The scratch directory: container-local storage where media is downloaded and merged (DESIGN 5.4, C54).

yt-dlp and ffmpeg write only here, and the worker copies each finished file to the share. Only the worker
uses this directory, so it may empty it at startup. That is the collector's only deletion of files it did not
create in the same run, so the checks before it refuse any directory that could be, or reach, the staging area
(DESIGN section 13: nothing in staging is ever deleted).
"""

import os
import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from youtube_collector import staging

__all__ = ['CHUNK_BYTES', 'FLUSH_BYTES', 'UnsafeScratch', 'copy_file', 'empty', 'item_directory', 'overlap']

# The copy's chunk, after each of which the caller checks the share (C55).
CHUNK_BYTES = 8 * 1024 * 1024
# A completed write to a network share may only have reached the page cache. Flushing at this interval shows a
# stalled share during the copy, and leaves little for the final close to flush.
FLUSH_BYTES = 64 * 1024 * 1024


class UnsafeScratch(Exception):
    """Raised when the scratch directory could be, contain or lie inside the staging area; nothing was deleted."""


def overlap(scratch: Path, staging_root: Path) -> str | None:
    """Describe how two paths overlap: equal, or one inside the other; None when they are apart.

    The comparison is lexical, so callers pass absolute paths, resolved when the filesystem may be consulted.
    """
    if scratch == staging_root:
        return 'is the staging directory'
    if scratch.is_relative_to(staging_root):
        return 'lies inside the staging directory'
    if staging_root.is_relative_to(scratch):
        return 'contains the staging directory'
    return None


def empty(scratch: Path, staging_root: Path, protected: Sequence[Path] = ()) -> None:
    """Remove every entry of the scratch directory, after checking that it is not the staging area.

    The checks compare the resolved paths. They also refuse a scratch directory that holds the staging marker,
    or that holds any ``protected`` path, such as the database with its queued jobs and failure records. An
    entry that is a symlink is removed as a link, and a directory's contents are removed without following any
    symlink inside them, so nothing outside ``scratch`` is deleted. A missing directory is created, though not
    its parents.

    Raises:
        UnsafeScratch: If a check refuses the directory; nothing is deleted then.
        OSError: If the directory cannot be listed or an entry cannot be removed.
    """
    resolved = scratch.resolve()
    relation = overlap(resolved, staging_root.resolve())
    if relation is not None:
        raise UnsafeScratch(f'The scratch directory {scratch} {relation}; refusing to empty it')
    if os.path.lexists(resolved / staging.MARKER_NAME):
        raise UnsafeScratch(f'The scratch directory {scratch} holds the staging marker; refusing to empty it')
    for path in protected:
        if any(reached.is_relative_to(resolved) for reached in _reached(path)):
            raise UnsafeScratch(f'The scratch directory {scratch} holds {path}; refusing to empty it')
    resolved.mkdir(exist_ok=True)
    for entry in resolved.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


# Linux's own limit on symlinks followed while resolving one path.
_MAX_LINKS = 40


def _reached(path: Path) -> list[Path]:
    """Return every directory entry that resolving ``path`` visits, each where it actually is.

    The walk follows the path as the kernel does: component by component, expanding each symlink where it is
    met, so ``..`` after a link climbs from the link's target. Every link on the way, intermediate ones
    included, is an entry that the wipe could remove, even when the file it leads to lies elsewhere.

    Raises:
        UnsafeScratch: If the path holds a symlink loop, so that its entries cannot all be known.
    """
    current = Path(os.getcwd() if not path.is_absolute() else '/')
    pending = list(path.parts[1:] if path.is_absolute() else path.parts)
    reached = []
    links = 0
    while pending:
        # pathlib drops empty and '.' components, so only names and '..' remain.
        part = pending.pop(0)
        if part == '..':
            current = current.parent
            continue
        candidate = current / part
        reached.append(candidate)
        if not candidate.is_symlink():
            current = candidate
            continue
        links += 1
        if links > _MAX_LINKS:
            raise UnsafeScratch(f'{path} holds a symlink loop; refusing to empty the scratch directory')
        target = Path(os.readlink(candidate))
        if target.is_absolute():
            current = Path('/')
            pending[:0] = target.parts[1:]
        else:
            pending[:0] = target.parts
    return reached


def item_directory(scratch: Path) -> tempfile.TemporaryDirectory[str]:
    """Return a fresh private directory in the scratch directory, removed when its context ends."""
    # A failed removal is left to the next startup's wipe rather than failing a finished item.
    return tempfile.TemporaryDirectory(prefix='item-', dir=scratch, ignore_cleanup_errors=True)


def copy_file(source: Path, target: Path, on_chunk: Callable[[], None]) -> None:
    """Copy ``source`` to the new file ``target`` in chunks, flushing to storage as it goes.

    ``on_chunk`` runs after each chunk is written; an exception from it stops the copy. The data is flushed with
    ``os.fsync`` every ``FLUSH_BYTES`` and before the file is closed.

    Raises:
        OSError: If reading, writing or flushing fails, or ``target`` already exists.
        Exception: Whatever ``on_chunk`` raises.
    """
    with source.open('rb') as reader, target.open('xb') as writer:
        unflushed = 0
        while chunk := reader.read(CHUNK_BYTES):
            writer.write(chunk)
            unflushed += len(chunk)
            if unflushed >= FLUSH_BYTES:
                writer.flush()
                os.fsync(writer.fileno())
                unflushed = 0
            on_chunk()
        writer.flush()
        os.fsync(writer.fileno())

"""Tests for the scratch directory (DESIGN 5.4, C54): its refusals, its startup wipe and the chunked copy."""

import os
from pathlib import Path

import pytest

import youtube_collector.scratch as testee
from youtube_collector import staging


@pytest.fixture
def layout(tmp_path):
    """Provide a staging root with its marker, a scratch directory apart from it, and an unrelated directory."""
    root = tmp_path / 'staging'
    root.mkdir()
    (root / staging.MARKER_NAME).touch()
    (root / 'kept.mp4').write_bytes(b'published')
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'precious').write_bytes(b'not ours')
    return root, scratch, outside


def snapshot(*directories):
    """Return every path under the directories with its bytes, or None for a directory."""
    return {
        path: None if path.is_dir() else path.read_bytes()
        for directory in directories for path in sorted(directory.rglob('*'))
    }


@pytest.mark.parametrize(('scratch', 'root', 'relation'), [
    ('/data', '/data', 'is the staging directory'),
    ('/data/scratch', '/data', 'lies inside the staging directory'),
    ('/data', '/data/staging', 'contains the staging directory'),
    ('/data/scratch', '/data/staging', None),
    ('/data2', '/data', None),
])
def test_overlap_names_each_relation(scratch, root, relation):
    """Equal, inside and containing paths overlap; siblings, even with a shared prefix, do not."""
    assert testee.overlap(Path(scratch), Path(root)) == relation


def test_empty_removes_every_entry_and_nothing_outside(layout):
    """Files, directories and symlinks in scratch go; a symlink's target, even one inside a subdirectory, stays."""
    root, scratch, outside = layout
    (scratch / 'item-1').mkdir()
    (scratch / 'item-1' / 'media.mp4').write_bytes(b'partial')
    (scratch / 'item-1' / 'link-to-outside').symlink_to(outside)
    (scratch / 'stray.part').write_bytes(b'stray')
    (scratch / 'link-to-root').symlink_to(root)
    (scratch / 'link-to-file').symlink_to(outside / 'precious')
    before = snapshot(root, outside)
    testee.empty(scratch, root)
    assert list(scratch.iterdir()) == []
    assert snapshot(root, outside) == before


def test_empty_creates_a_missing_directory_but_not_its_parents(tmp_path):
    """A first start on a new volume finds no directory; a missing parent is a configuration error."""
    root = tmp_path / 'staging'
    root.mkdir()
    testee.empty(tmp_path / 'scratch', root)
    assert (tmp_path / 'scratch').is_dir()
    with pytest.raises(FileNotFoundError):
        testee.empty(tmp_path / 'missing' / 'scratch', root)


def refuse_same(root, scratch, outside):
    """Name the staging root itself as scratch."""
    return root


def refuse_inside(root, scratch, outside):
    """Name a directory inside the staging root as scratch."""
    inside = root / 'scratch'
    inside.mkdir()
    (inside / 'kept.part').write_bytes(b'on the share')
    return inside


def refuse_containing(root, scratch, outside):
    """Name the directory that holds the staging root as scratch."""
    return root.parent


def refuse_symlink_to_root(root, scratch, outside):
    """Name a symlink that resolves to the staging root as scratch."""
    link = outside / 'scratch-link'
    link.symlink_to(root)
    return link


def refuse_marker(root, scratch, outside):
    """Put the staging marker into scratch, as if the share were mounted there."""
    (scratch / staging.MARKER_NAME).touch()
    (scratch / 'kept.mp4').write_bytes(b'on the share')
    return scratch


@pytest.mark.parametrize(('arrange', 'message'), [
    (refuse_same, 'is the staging directory'),
    (refuse_inside, 'lies inside the staging directory'),
    (refuse_containing, 'contains the staging directory'),
    (refuse_symlink_to_root, 'is the staging directory'),
    (refuse_marker, 'holds the staging marker'),
])
def test_empty_refuses_scratch_that_could_reach_staging_and_deletes_nothing(layout, arrange, message):
    """Each refusal happens before the first deletion, so the share and everything else keep every file."""
    root, scratch, outside = layout
    candidate = arrange(root, scratch, outside)
    before = snapshot(root.parent)
    with pytest.raises(testee.UnsafeScratch, match=message):
        testee.empty(candidate, root)
    assert snapshot(root.parent) == before


@pytest.mark.parametrize('alias', [False, True])
def test_empty_refuses_scratch_that_holds_a_protected_path_and_deletes_nothing(tmp_path, alias):
    """The database's directory is never wiped, named directly or through a symlink (review of T40, finding 1)."""
    root = tmp_path / 'staging'
    root.mkdir()
    data = tmp_path / 'data'
    data.mkdir()
    database = data / 'collector.sqlite3'
    database.write_bytes(b'queued jobs')
    scratch = tmp_path / 'scratch-link' if alias else data
    if alias:
        scratch.symlink_to(data)
    with pytest.raises(testee.UnsafeScratch, match='holds .*collector.sqlite3'):
        testee.empty(scratch, root, (database,))
    assert database.read_bytes() == b'queued jobs'


def test_empty_refuses_scratch_that_holds_a_link_to_a_protected_path(tmp_path):
    """A database named by a symlink inside scratch keeps its link: the wipe would remove the entry itself."""
    root = tmp_path / 'staging'
    root.mkdir()
    real = tmp_path / 'real'
    real.mkdir()
    (real / 'collector.sqlite3').write_bytes(b'queued jobs')
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (scratch / 'collector.sqlite3').symlink_to(real / 'collector.sqlite3')
    alias = tmp_path / 'scratch-link'
    alias.symlink_to(scratch)
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(alias, root, (alias / 'collector.sqlite3',))
    assert (scratch / 'collector.sqlite3').is_symlink()


def test_empty_refuses_scratch_that_holds_the_target_of_a_protected_link(tmp_path):
    """A database path outside scratch whose symlink leads into scratch keeps the file it leads to."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (scratch / 'collector.sqlite3').write_bytes(b'queued jobs')
    link = tmp_path / 'collector.sqlite3'
    link.symlink_to(scratch / 'collector.sqlite3')
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(scratch, root, (link,))
    assert (scratch / 'collector.sqlite3').read_bytes() == b'queued jobs'


def test_empty_refuses_scratch_that_holds_a_directory_link_on_a_protected_path(tmp_path):
    """A directory symlink in scratch that the database path passes through is kept, whatever scratch is called."""
    root = tmp_path / 'staging'
    root.mkdir()
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'collector.sqlite3').write_bytes(b'queued jobs')
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (scratch / 'db').symlink_to(data)
    alias = tmp_path / 'scratch-link'
    alias.symlink_to(scratch)
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(alias, root, (scratch / 'db' / 'collector.sqlite3',))
    assert (scratch / 'db').is_symlink()


def test_empty_follows_a_link_before_a_parent_step_on_a_protected_path(tmp_path):
    """``..`` after a symlink climbs from the link's target, as SQLite's open does (review of T40, round 4)."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'cache'
    (scratch / 'nested').mkdir(parents=True)
    (scratch / 'db.sqlite3').write_bytes(b'queued jobs')
    (tmp_path / 'local-state').symlink_to(Path('cache') / 'nested')  # relative, as links often are
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(scratch, root, (tmp_path / 'local-state' / '..' / 'db.sqlite3',))
    assert (scratch / 'db.sqlite3').read_bytes() == b'queued jobs'


def test_empty_refuses_scratch_that_holds_an_intermediate_link_of_a_protected_path(tmp_path):
    """A chain of links that passes through scratch keeps every link, not only the first and the file."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (tmp_path / 'db.sqlite3').write_bytes(b'queued jobs')
    (scratch / 'hop').symlink_to(tmp_path / 'db.sqlite3')
    (tmp_path / 'configured').symlink_to(scratch / 'hop')
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(scratch, root, (tmp_path / 'configured',))
    assert (scratch / 'hop').is_symlink()


def test_empty_refuses_a_protected_path_with_a_symlink_loop(tmp_path):
    """A path whose entries cannot all be known is treated as unsafe."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (tmp_path / 'loop').symlink_to(tmp_path / 'loop')
    with pytest.raises(testee.UnsafeScratch, match='symlink loop'):
        testee.empty(scratch, root, (tmp_path / 'loop' / 'db.sqlite3',))


def test_empty_resolves_a_relative_protected_path_from_the_working_directory(tmp_path, monkeypatch):
    """A relative database path is checked where the process would open it."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (scratch / 'db.sqlite3').write_bytes(b'queued jobs')
    monkeypatch.chdir(tmp_path)
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(scratch, root, (Path('.') / 'scratch' / 'db.sqlite3',))
    assert (scratch / 'db.sqlite3').read_bytes() == b'queued jobs'


def test_empty_refuses_a_relative_link_in_scratch_as_the_working_directory(tmp_path, monkeypatch):
    """Run from inside scratch, a relative database link is itself an entry the wipe would remove."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (tmp_path / 'db.sqlite3').write_bytes(b'queued jobs')
    (scratch / 'db.sqlite3').symlink_to(tmp_path / 'db.sqlite3')
    monkeypatch.chdir(scratch)
    with pytest.raises(testee.UnsafeScratch, match='holds'):
        testee.empty(scratch, root, (Path('db.sqlite3'),))
    assert (scratch / 'db.sqlite3').is_symlink()


def test_empty_allows_protected_paths_elsewhere(tmp_path):
    """A protected path outside the scratch directory does not stop the wipe."""
    root = tmp_path / 'staging'
    root.mkdir()
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    (scratch / 'leftover').write_bytes(b'x')
    testee.empty(scratch, root, (tmp_path / 'db' / 'collector.sqlite3',))
    assert list(scratch.iterdir()) == []


def test_item_directory_is_private_and_removed(tmp_path):
    """Each item works in a fresh directory inside scratch, which is gone when its context ends."""
    with testee.item_directory(tmp_path) as first, testee.item_directory(tmp_path) as second:
        assert first != second
        assert Path(first).parent == tmp_path
        (Path(first) / 'media.mp4').write_bytes(b'x')
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def small_chunks(monkeypatch):
    """Copy in 4-byte chunks and flush every 8 bytes, recording each flush."""
    monkeypatch.setattr(testee, 'CHUNK_BYTES', 4)
    monkeypatch.setattr(testee, 'FLUSH_BYTES', 8)
    flushed = []
    real_fsync = os.fsync

    def fsync(descriptor):
        flushed.append(os.fstat(descriptor).st_size)
        real_fsync(descriptor)

    monkeypatch.setattr(testee.os, 'fsync', fsync)
    return flushed


def test_copy_file_copies_in_chunks_and_flushes_as_it_goes(tmp_path, small_chunks):
    """The bytes match, the callback runs after every chunk, and data is flushed periodically and at the end."""
    source = tmp_path / 'source'
    source.write_bytes(b'0123456789abcdefXY')
    target = tmp_path / 'target'
    chunks = []
    testee.copy_file(source, target, lambda: chunks.append(len(small_chunks)))
    assert target.read_bytes() == b'0123456789abcdefXY'
    # Five chunks; the flushes after the second and fourth come before their callbacks.
    assert chunks == [0, 1, 1, 2, 2]
    assert small_chunks == [8, 16, 18]


def test_copy_file_stops_when_the_callback_raises(tmp_path, small_chunks):
    """A callback that finds the share gone ends the copy at once."""
    source = tmp_path / 'source'
    source.write_bytes(b'0123456789')
    target = tmp_path / 'target'

    def stop():
        raise OSError('share gone')

    with pytest.raises(OSError, match='share gone'):
        testee.copy_file(source, target, stop)
    assert target.read_bytes() == b'0123'
    assert small_chunks == []


def test_copy_file_never_replaces_an_existing_file(tmp_path):
    """The target is created exclusively, so nothing already there is overwritten."""
    source = tmp_path / 'source'
    source.write_bytes(b'new')
    target = tmp_path / 'target'
    target.write_bytes(b'old')
    with pytest.raises(FileExistsError):
        testee.copy_file(source, target, lambda: None)
    assert target.read_bytes() == b'old'

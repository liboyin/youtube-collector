"""Tests for the YouTube worker (DESIGN 5.3, 5.4, 5.7, 5.9, 5.12-5.14); no test contacts YouTube."""

import contextlib
import errno
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass
from unittest.mock import patch

import pytest
import requests
import youtube_transcript_api as yta

import youtube_collector.worker as testee
from youtube_collector import staging, store
from youtube_collector.captions import FetchedCaptions
from youtube_collector.youtube import LiveStreamError, Pacing, Playlist, PlaylistVideo, VideoInfo, YoutubeClient

VIDEO = 'abcdefghijk'
OTHER = 'bbbbbbbbbbb'
PLAYLIST = 'PLlist'
RETENTION = 7 * 86400.0


@dataclass(frozen=True)
class Track:
    """A listed caption track."""

    language_code: str
    is_generated: bool = False


class FakeMedia:
    """Stands in for the yt-dlp adapter, recording every call."""

    def __init__(self):
        """Start with one known video and no playlist."""
        self.titles = {VIDEO: 'A video', OTHER: 'Other video'}
        self.playlist = Playlist('A list', (PlaylistVideo(VIDEO, 'Listed A'), PlaylistVideo(OTHER, None)))
        self.expand_error = None
        self.info_error = None
        self.download_error = None
        self.during_download = None
        self.calls = []

    def expand_playlist(self, url):
        """Return the canned playlist or raise."""
        self.calls.append(('expand', url))
        if self.expand_error is not None:
            raise self.expand_error
        return self.playlist

    def video_info(self, url):
        """Return metadata for the video in the URL, or raise."""
        self.calls.append(('info', url))
        if self.info_error is not None:
            raise self.info_error
        video_id = url.rsplit('=', 1)[1]
        return VideoInfo(video_id, self.titles[video_id], {'id': video_id})

    def download_media(self, video, path):
        """Write fake media at the scratch path, or raise."""
        self.calls.append(('download', video.video_id, path))
        if self.during_download is not None:
            self.during_download(path)
        if self.download_error is not None:
            raise self.download_error
        path.write_bytes(b'media ' + video.video_id.encode())


class FakeCaptions:
    """Stands in for the caption adapter."""

    def __init__(self):
        """Choose one manual English track for every video."""
        self.track = Track('en-US')
        self.error = None
        self.calls = []

    def fetch_captions(self, video_id, languages):
        """Return the canned track's captions, None when no track is set, or raise."""
        self.calls.append(('fetch', video_id, tuple(languages)))
        if self.error is not None:
            raise self.error
        if self.track is None:
            return None
        srt = f'1\n00:00:00,000 --> 00:00:01,000\n{self.track.language_code}\n'
        return FetchedCaptions(srt, self.track.language_code, self.track.is_generated)


class Monotonic:
    """A manually advanced monotonic clock."""

    def __init__(self):
        """Start at zero."""
        self.now = 0.0

    def __call__(self):
        """Return the current time."""
        return self.now


@pytest.fixture
def root(tmp_path):
    """Provide a staging root with its marker."""
    path = tmp_path / 'staging'
    path.mkdir()
    (path / staging.MARKER_NAME).touch()
    return path


@pytest.fixture
def scratch_root(tmp_path):
    """Provide the worker's container-local scratch directory, apart from the staging root."""
    path = tmp_path / 'scratch'
    path.mkdir()
    return path


@pytest.fixture
def db_path(tmp_path):
    """Provide an initialized database file owned by the test."""
    path = tmp_path / 'db.sqlite3'
    store.initialize(path)
    return path


@pytest.fixture
def db(db_path):
    """Provide the test thread's store."""
    with store.Store(db_path, lambda: 1_000_000.0) as opened:
        yield opened


@pytest.fixture
def media():
    """Provide the fake yt-dlp adapter."""
    return FakeMedia()


@pytest.fixture
def captions():
    """Provide the fake caption adapter."""
    return FakeCaptions()


@pytest.fixture
def clock():
    """Provide the fake monotonic clock."""
    return Monotonic()


@pytest.fixture
def fatal():
    """Record the errors a worker reports as fatal; teardown fails if any is left unclaimed."""
    errors = []
    yield errors
    assert errors == [], f'unexpected fatal worker errors: {errors}'


@pytest.fixture
def worker(db_path, root, scratch_root, media, captions, clock, fatal):
    """Provide a worker on the test's store, staging root and fakes."""
    return testee.Worker(
        open_store=lambda: store.Store(db_path, lambda: 1_000_000.0), staging_root=root, scratch_root=scratch_root,
        media=media,
        captions=captions, monotonic=clock, on_fatal=fatal.append, idle_wait=60, pause_wait=60,
    )


def submit(db, kind=store.JobKind.VIDEOS_WITH_CAPTIONS, video_id=VIDEO, languages=('en',)):
    """Submit a single-video job and return it."""
    return db.submit(
        kind=kind, url=f'https://youtu.be/{video_id}', target_type=store.TargetType.VIDEO, target_id=video_id,
        languages=None if kind is store.JobKind.VIDEOS else list(languages), retention_seconds=RETENTION,
    )


def submit_playlist(db, kind=store.JobKind.VIDEOS):
    """Submit a playlist job and return it."""
    return db.submit(
        kind=kind, url=f'https://www.youtube.com/playlist?list={PLAYLIST}', target_type=store.TargetType.PLAYLIST,
        target_id=PLAYLIST, languages=None if kind is store.JobKind.VIDEOS else ['en'], retention_seconds=RETENTION,
    )


def item_of(db, job, position=0):
    """Return a job's live item."""
    return db.get_job(job['id'])['items'][position]


def files(root):
    """Return every non-marker path under the staging root, relative and sorted."""
    return sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.name != staging.MARKER_NAME)


def test_step_pauses_without_the_marker_and_changes_nothing(worker, db, root, media, caplog):
    """A missing marker pauses work with no record change, and the pause and resume are logged (DESIGN 5.13)."""
    job = submit(db)
    (root / staging.MARKER_NAME).unlink()
    before = db.get_job(job['id'])
    with caplog.at_level(logging.WARNING, logger=testee.__name__):
        assert worker.step(db) is testee.Step.PAUSED
        assert worker.step(db) is testee.Step.PAUSED
        assert not worker.staging_check().marker_present
        assert db.get_job(job['id']) == before
        assert media.calls == []
        (root / staging.MARKER_NAME).touch()
        assert worker.step(db) is testee.Step.PROCESSED
        assert worker.staging_check().marker_present
        # A later healthy step logs no second resume, and a later loss of the marker pauses and logs again.
        worker.step(db)
        (root / staging.MARKER_NAME).unlink()
        assert worker.step(db) is testee.Step.PAUSED
    pauses = [record.message.split(';')[1].strip() for record in caplog.records if ';' in record.message]
    assert pauses == ['pausing work', 'resuming work', 'pausing work']


def test_step_is_idle_without_work(worker, db):
    """No work leaves the worker idle."""
    assert worker.step(db) is testee.Step.IDLE


def test_step_expands_a_playlist_into_items(worker, db, media):
    """Expansion persists the entries as items with listed titles (DESIGN 5.3)."""
    job = submit_playlist(db)
    assert worker.step(db) is testee.Step.EXPANDED
    expanded = db.get_job(job['id'])
    assert (expanded['state'], expanded['playlist_title']) == ('running', 'A list')
    assert [(i['video_id'], i['title']) for i in expanded['items']] == [(VIDEO, 'Listed A'), (OTHER, None)]
    assert media.calls == [('expand', f'https://www.youtube.com/playlist?list={PLAYLIST}')]


def test_step_finishes_a_playlist_whose_expansion_fails(worker, db, media):
    """A failed expansion finishes the job with a categorized failure (DESIGN 5.7, 5.9)."""
    media.expand_error = RuntimeError('ERROR: The playlist does not exist.')
    job = submit_playlist(db)
    worker.step(db)
    assert db.get_job(job['id'])['state'] == 'finished'
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category'], failure['message']) == (
        'expanding', 'unavailable', 'ERROR: The playlist does not exist.',
    )


def test_videos_item_downloads_media_to_the_root(worker, db, root, media, captions):
    """A videos item downloads and publishes id - Title.mp4 at the staging root."""
    job = submit(db, kind=store.JobKind.VIDEOS)
    assert worker.step(db) is testee.Step.PROCESSED
    item = item_of(db, job)
    assert item['state'] == 'done'
    assert item['title'] == 'A video'
    assert item['media'] == {'outcome': 'downloaded', 'path': f'{VIDEO} - A video.mp4'}
    assert 'captions' not in item
    assert (root / f'{VIDEO} - A video.mp4').read_bytes() == f'media {VIDEO}'.encode()
    assert files(root) == [f'{VIDEO} - A video.mp4']
    assert db.get_job(job['id'])['state'] == 'finished'
    assert [call[0] for call in media.calls] == ['info', 'download']
    assert media.calls[0] == ('info', f'https://www.youtube.com/watch?v={VIDEO}')
    assert captions.calls == []


def test_existing_media_is_not_downloaded_again(worker, db, root, media):
    """An MP4 with the video's ID, whatever its title, counts as existing and costs no request (C23)."""
    (root / f'{VIDEO} - Old title.mp4').write_bytes(b'old')
    job = submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    item = item_of(db, job)
    assert item['media'] == {'outcome': 'existing', 'path': f'{VIDEO} - Old title.mp4'}
    assert media.calls == []
    assert (root / f'{VIDEO} - Old title.mp4').read_bytes() == b'old'


def test_videos_with_captions_item_writes_a_pair(worker, db, root, captions):
    """Both artifacts are written, the SRT beside its MP4, and the track is recorded (DESIGN 5.6)."""
    job = submit(db, languages=('en', 'zh'))
    worker.step(db)
    item = item_of(db, job)
    assert item['state'] == 'done'
    assert item['captions'] == {
        'outcome': 'downloaded', 'path': f'{VIDEO} - A video.srt', 'track': {'code': 'en-US', 'kind': 'manual'},
    }
    assert files(root) == [f'{VIDEO} - A video.mp4', f'{VIDEO} - A video.srt']
    assert (root / f'{VIDEO} - A video.srt').read_text(encoding='utf-8').endswith('en-US\n')
    assert captions.calls[0] == ('fetch', VIDEO, ('en', 'zh'))
    assert db.list_failures() == []


def test_generated_tracks_are_recorded_as_generated(worker, db, captions):
    """The track kind follows the listed track."""
    captions.track = Track('en', True)
    job = submit(db)
    worker.step(db)
    assert item_of(db, job)['captions']['track'] == {'code': 'en', 'kind': 'generated'}


def test_new_captions_keep_the_existing_mp4_stem(worker, db, root, media):
    """New captions pair with the single existing MP4, even after a title change (C33)."""
    (root / f'{VIDEO} - Old title.mp4').touch()
    job = submit(db)
    worker.step(db)
    assert item_of(db, job)['captions']['path'] == f'{VIDEO} - Old title.srt'
    assert media.calls == []


def test_captions_job_pairs_with_an_existing_mp4_without_metadata(worker, db, root, media):
    """A captions job also pairs with an existing MP4, and needs no metadata request for its name."""
    (root / f'{VIDEO} - Old title.mp4').touch()
    job = submit(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    item = item_of(db, job)
    assert item['captions']['path'] == f'{VIDEO} - Old title.srt'
    assert 'media' not in item
    assert media.calls == []


def test_captions_job_uses_the_listed_title_without_metadata(worker, db, root, media):
    """A playlist entry's listed title names the SRT without a metadata request."""
    job = submit_playlist(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    worker.step(db)
    assert item_of(db, job)['captions']['path'] == f'{PLAYLIST} - A list/{VIDEO} - Listed A.srt'
    assert media.calls[1:] == []


def test_captions_job_requests_metadata_when_no_title_is_known(worker, db, root, media):
    """Without a listed title or a single MP4, the title comes from a metadata request."""
    job = submit(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    assert item_of(db, job)['captions']['path'] == f'{VIDEO} - A video.srt'
    assert [call[0] for call in media.calls] == ['info']


def test_existing_captions_are_not_fetched_again(worker, db, root, captions):
    """An existing SRT is judged on its own; the missing MP4 is still downloaded (DESIGN 5.4)."""
    (root / f'{VIDEO} - Old.srt').touch()
    job = submit(db)
    worker.step(db)
    item = item_of(db, job)
    assert item['captions'] == {'outcome': 'existing', 'path': f'{VIDEO} - Old.srt', 'track': None}
    assert item['media']['outcome'] == 'downloaded'
    assert captions.calls == []


def test_unavailable_captions_are_a_successful_outcome(worker, db, root, captions):
    """No matching track or disabled captions give unavailable, without a failure."""
    captions.track = None
    job = submit(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['captions']['outcome'], item['captions']['path']) == ('done', 'unavailable', None)
    assert db.list_failures() == []
    assert files(root) == []


def test_media_failure_fails_the_item_and_skips_captions(worker, db, root, media, captions):
    """If media fails, captions are not attempted and the item fails (DESIGN 5.7)."""
    media.download_error = RuntimeError("ERROR: Sign in to confirm you're not a bot")
    job = submit(db)
    worker.step(db)
    item = item_of(db, job)
    assert item['state'] == 'failed'
    assert item['media'] == {'outcome': 'failed', 'path': None}
    assert item['captions']['outcome'] is None
    assert captions.calls == []
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category'], failure['item_id']) == ('media', 'blocked', item['id'])
    assert files(root) == []


@pytest.mark.parametrize('error', [
    yta.IpBlocked(VIDEO), requests.ReadTimeout('slow'), yta.YouTubeDataUnparsable(VIDEO),
])
def test_caption_service_error_after_media_leaves_the_item_done(worker, db, root, captions, error):
    """A caption-service error after media gives error with a failure, and the item stays done (DESIGN 5.7)."""
    captions.error = error
    job = submit(db)
    worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['media']['outcome'], item['captions']['outcome']) == ('done', 'downloaded', 'error')
    [failure] = db.list_failures()
    assert failure['phase'] == 'captions'
    assert files(root) == [f'{VIDEO} - A video.mp4']


def test_caption_service_error_fails_a_captions_item(worker, db, captions):
    """In a captions job the captions are the purpose, so a service error fails the item."""
    captions.error = requests.ConnectionError('reset')
    job = submit(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['captions']['outcome']) == ('failed', 'failed')
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category']) == ('captions', 'network')


@pytest.mark.parametrize('kind', [store.JobKind.VIDEOS_WITH_CAPTIONS, store.JobKind.CAPTIONS])
def test_other_caption_errors_fail_the_item(worker, db, captions, kind):
    """A malformed caption payload fails the item in either kind (DESIGN 5.7)."""
    captions.error = ValueError('malformed caption payload')
    job = submit(db, kind=kind)
    worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['captions']['outcome']) == ('failed', 'failed')
    assert db.list_failures()[0]['message'] == 'malformed caption payload'


def test_the_srt_is_on_the_share_before_the_mp4_is_published(worker, db, root):
    """The MP4 is the last file of an item to appear, so its presence means the item is complete (C57)."""
    real_publish = staging.publish
    seen = []

    def publish(target, write):
        seen.append((target.name, files(root)))
        return real_publish(target, write)

    job = submit(db)
    with patch.object(testee.staging, 'publish', publish):
        worker.step(db)
    assert seen == [
        (f'{VIDEO} - A video.srt', []),
        (f'{VIDEO} - A video.mp4', [f'{VIDEO} - A video.srt']),
    ]
    assert item_of(db, job)['state'] == 'done'


@pytest.mark.parametrize(('error', 'message'), [
    (ValueError('malformed caption payload'), 'malformed caption payload'),
    (OSError(errno.EACCES, 'SRT publication refused'), '[Errno 13] SRT publication refused'),
])
def test_a_caption_failure_still_publishes_the_downloaded_mp4(worker, db, root, captions, error, message):
    """A caption error that fails the item keeps today's result: the MP4 is published and recorded (DESIGN 5.7)."""
    if isinstance(error, OSError):
        real_publish = staging.publish

        def publish(target, write):
            if target.suffix == staging.CAPTIONS_SUFFIX:
                raise error
            return real_publish(target, write)

        patcher = patch.object(testee.staging, 'publish', publish)
    else:
        captions.error = error
        patcher = contextlib.nullcontext()
    job = submit(db)
    with patcher:
        worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['media'], item['captions']['outcome']) == (
        'failed', {'outcome': 'downloaded', 'path': f'{VIDEO} - A video.mp4'}, 'failed',
    )
    [failure] = db.list_failures()
    assert (failure['phase'], failure['message']) == ('captions', message)
    assert files(root) == [f'{VIDEO} - A video.mp4']


def test_unavailable_captions_still_publish_the_mp4(worker, db, root, captions):
    """No matching track is a successful outcome, and the MP4 follows as usual."""
    captions.track = None
    job = submit(db)
    worker.step(db)
    item = item_of(db, job)
    outcomes = (item['state'], item['media']['outcome'], item['captions']['outcome'])
    assert outcomes == ('done', 'downloaded', 'unavailable')
    assert files(root) == [f'{VIDEO} - A video.mp4']


def fail_mp4_copy(source, target, on_chunk):
    """Fail the copy of the MP4 to the share."""
    raise OSError(errno.ENOSPC, 'No space left on device')


def test_a_failed_mp4_publication_keeps_the_published_srt(worker, db, root, scratch_root):
    """The SRT already on the share stays recorded as downloaded; the item fails in the media phase."""
    job = submit(db)
    with patch.object(testee.scratch, 'copy_file', fail_mp4_copy):
        worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['media']['outcome']) == ('failed', 'failed')
    assert item['captions'] == {
        'outcome': 'downloaded', 'path': f'{VIDEO} - A video.srt', 'track': {'code': 'en-US', 'kind': 'manual'},
    }
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category']) == ('media', 'filesystem')
    assert files(root) == [f'{VIDEO} - A video.srt']
    assert list(scratch_root.iterdir()) == []


def test_a_failed_mp4_after_a_failed_caption_records_both(worker, db, root, captions):
    """Neither failure is lost: the caption failure is recorded, and the media failure ends the item."""
    captions.error = ValueError('malformed caption payload')
    job = submit(db)
    with patch.object(testee.scratch, 'copy_file', fail_mp4_copy):
        worker.step(db)
    item = item_of(db, job)
    assert (item['state'], item['media']['outcome'], item['captions']['outcome']) == ('failed', 'failed', 'failed')
    assert sorted(failure['phase'] for failure in db.list_failures()) == ['captions', 'media']
    assert files(root) == []


def test_an_srt_left_alone_is_existing_and_the_mp4_is_downloaded(worker, db, root, media, captions):
    """A kill between the two publications leaves the SRT alone; the next attempt completes the pair (C57)."""
    (root / f'{VIDEO} - A video.srt').write_text('kept', encoding='utf-8')
    job = submit(db)
    worker.step(db)
    item = item_of(db, job)
    outcomes = (item['state'], item['media']['outcome'], item['captions']['outcome'])
    assert outcomes == ('done', 'downloaded', 'existing')
    assert captions.calls == []
    assert (root / f'{VIDEO} - A video.srt').read_text(encoding='utf-8') == 'kept'
    assert files(root) == [f'{VIDEO} - A video.mp4', f'{VIDEO} - A video.srt']


def test_metadata_failure_fails_the_item(worker, db, media):
    """A failed metadata request fails the item in the metadata phase."""
    media.info_error = RuntimeError('ERROR: Video unavailable')
    job = submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    assert item_of(db, job)['state'] == 'failed'
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category']) == ('metadata', 'unavailable')


@pytest.mark.parametrize('kind', list(store.JobKind))
def test_a_running_live_stream_fails_the_item_and_writes_nothing(worker, db, root, media, captions, kind):
    """A stream that is still running gives an unavailable failure, no file and no caption request (C63)."""
    media.info_error = LiveStreamError('still running')
    job = submit(db, kind=kind)
    worker.step(db)
    assert item_of(db, job)['state'] == 'failed'
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category']) == ('metadata', 'unavailable')
    assert captions.calls == []
    assert 'download' not in [call[0] for call in media.calls]
    assert files(root) == []


class ListedLive:
    """A yt-dlp downloader whose playlist lists one titled live entry, which is still running."""

    def __init__(self, options):
        """Take the options as ``yt_dlp.YoutubeDL`` does."""

    def __enter__(self):
        """Return the fake."""
        return self

    def __exit__(self, *exc_info):
        """Hold nothing open."""

    def extract_info(self, url, download=True, process=True):
        """Return the playlist, or the running stream's metadata."""
        entry = {'id': VIDEO, 'title': 'Live now', 'live_status': 'is_live'}
        return {'id': PLAYLIST, 'title': 'A list', 'entries': [entry]} if 'playlist' in url else entry


def test_captions_of_a_listed_live_stream_are_refused_too(worker, db, root, captions):
    """The listed title of a live entry must not let a captions item skip the metadata request (C63)."""
    worker._media = YoutubeClient(cookies=False, pacing=Pacing(), factory=ListedLive)
    job = submit_playlist(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    worker.step(db)
    assert item_of(db, job)['state'] == 'failed'
    assert db.list_failures()[0]['category'] == 'unavailable'
    assert captions.calls == []
    assert files(root) == []


def test_an_existing_mp4_does_not_hide_a_listed_live_stream(worker, db, root, captions):
    """A listed live entry asks for metadata even when one MP4 could name its captions (C33, C63)."""
    worker._media = YoutubeClient(cookies=False, pacing=Pacing(), factory=ListedLive)
    job = submit_playlist(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    folder = root / f'{PLAYLIST} - A list'
    folder.mkdir()
    (folder / f'{VIDEO} - Live now.mp4').touch()
    worker.step(db)
    assert item_of(db, job)['state'] == 'failed'
    assert db.list_failures()[0]['phase'] == 'metadata'
    assert captions.calls == []
    assert list(folder.glob('*.srt')) == []


def test_a_title_that_cannot_be_named_fails_the_media(worker, db, media, root):
    """A title with nothing left to keep fails the item (DESIGN 5.4)."""
    media.titles[VIDEO] = ''
    job = submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    assert item_of(db, job)['media']['outcome'] == 'failed'
    assert db.list_failures()[0]['phase'] == 'media'
    assert files(root) == []


def test_unreadable_destination_fails_the_item_with_a_filesystem_failure(worker, db, root):
    """A destination that cannot be listed fails the item instead of counting as empty."""
    job = submit_playlist(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    (root / f'{PLAYLIST} - A list').write_text('not a directory')
    worker.step(db)
    assert item_of(db, job)['state'] == 'failed'
    failure = db.list_failures()[0]
    assert (failure['phase'], failure['category']) == ('captions', 'filesystem')


def test_playlist_items_go_into_a_recreated_playlist_folder(worker, db, root):
    """Playlist items are written into playlistID - Title/, recreated if the user moved it away (DESIGN 5.4)."""
    job = submit_playlist(db)
    worker.step(db)
    worker.step(db)
    folder = root / f'{PLAYLIST} - A list'
    # Media takes the title from the metadata request, which is the current title.
    assert os.listdir(folder) == [f'{VIDEO} - A video.mp4']
    (folder / f'{VIDEO} - A video.mp4').unlink()
    folder.rmdir()
    worker.step(db)
    assert os.listdir(folder) == [f'{OTHER} - Other video.mp4']
    assert [item['media']['path'] for item in db.get_job(job['id'])['items']] == [
        f'{PLAYLIST} - A list/{VIDEO} - A video.mp4', f'{PLAYLIST} - A list/{OTHER} - Other video.mp4',
    ]


def test_failure_of_one_item_does_not_stop_the_rest(worker, db, media):
    """A failed item leaves the remaining items of its job to run (decision D17)."""
    job = submit_playlist(db)
    worker.step(db)
    media.download_error = RuntimeError('boom')
    worker.step(db)
    media.download_error = None
    worker.step(db)
    assert [item['state'] for item in db.get_job(job['id'])['items']] == ['failed', 'done']
    assert db.get_job(job['id'])['state'] == 'finished'


def test_a_later_success_supersedes_the_earlier_failure(worker, db, media):
    """A later definitive result for the same video and artifact clears the failure (DESIGN 5.9)."""
    media.download_error = RuntimeError('boom')
    submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    assert len(db.list_failures()) == 1
    media.download_error = None
    submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    assert db.list_failures() == []


def test_a_competing_file_during_download_counts_as_existing(worker, db, root, media):
    """A file that appears at the target during the download is kept and reported as existing."""
    media.during_download = lambda path: (root / f'{VIDEO} - A video.mp4').write_bytes(b'competing')
    job = submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    assert item_of(db, job)['media']['outcome'] == 'existing'
    assert (root / f'{VIDEO} - A video.mp4').read_bytes() == b'competing'


def test_a_marker_lost_during_download_publishes_nothing(worker, db, root, media):
    """If the share disappears mid-item, nothing is published and the item fails as filesystem (DESIGN 5.13)."""
    media.during_download = lambda path: (root / staging.MARKER_NAME).unlink()
    job = submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    assert item_of(db, job)['state'] == 'failed'
    assert db.list_failures()[0]['category'] == 'filesystem'
    assert files(root) == []


def test_media_is_downloaded_in_scratch_and_only_copied_to_the_share(worker, db, root, scratch_root, media):
    """yt-dlp never receives a path on the share; the published bytes are the downloaded ones (C54)."""
    job = submit(db, kind=store.JobKind.VIDEOS)
    worker.step(db)
    [(_, _, path)] = [call for call in media.calls if call[0] == 'download']
    assert path.is_relative_to(scratch_root)
    assert not path.is_relative_to(root)
    assert item_of(db, job)['media']['outcome'] == 'downloaded'
    assert (root / f'{VIDEO} - A video.mp4').read_bytes() == f'media {VIDEO}'.encode()
    assert list(scratch_root.iterdir()) == []


def fail_download(media, root):
    """Make the download itself fail."""
    media.download_error = RuntimeError('ERROR: download failed')
    return 'internal'


def fill_scratch(media, root):
    """Make the download fail as a full scratch volume does."""
    media.download_error = OSError(errno.ENOSPC, 'No space left on device')
    return 'filesystem'


def lose_marker(media, root):
    """Make the share disappear during the download."""
    media.during_download = lambda path: (root / staging.MARKER_NAME).unlink()
    return 'filesystem'


def fail_copy(media, root):
    """Make the copy to the share fail part-way, as a full share does."""
    def copy(source, target, on_chunk):
        target.write_bytes(b'part')
        raise OSError(errno.ENOSPC, 'No space left on device')

    return copy


def time_out_copy(media, root):
    """Make the copy to the share time out, as a stalled SMB write can."""
    def copy(source, target, on_chunk):
        raise OSError(errno.ETIMEDOUT, 'Connection timed out', '/share/part.mp4')

    return copy


@pytest.mark.parametrize('arrange', [fail_download, fill_scratch, lose_marker, fail_copy, time_out_copy])
def test_a_failed_media_item_leaves_scratch_and_the_share_clean(worker, db, root, scratch_root, media, arrange):
    """Every media failure removes the item's scratch files and publishes nothing; file errors are filesystem."""
    arranged = arrange(media, root)
    job = submit(db, kind=store.JobKind.VIDEOS)
    if callable(arranged):
        with patch.object(testee.scratch, 'copy_file', arranged):
            worker.step(db)
        category = 'filesystem'
    else:
        worker.step(db)
        category = arranged
    item = item_of(db, job)
    assert (item['state'], item['media']['outcome']) == ('failed', 'failed')
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category']) == ('media', category)
    if arrange is time_out_copy:
        # The raw text, file name included (DESIGN 5.9).
        assert failure['message'] == f"[Errno {errno.ETIMEDOUT}] Connection timed out: '/share/part.mp4'"
    assert files(root) == []
    assert list(scratch_root.iterdir()) == []


def test_an_unusable_scratch_directory_fails_the_item_not_the_worker(worker, db, root, scratch_root, media, captions):
    """A scratch volume that cannot hold the item's directory fails the item in the media phase (C54)."""
    scratch_root.rmdir()
    job = submit(db)
    assert worker.step(db) is testee.Step.PROCESSED
    item = item_of(db, job)
    assert (item['state'], item['media']['outcome'], item['captions']['outcome']) == ('failed', 'failed', None)
    [failure] = db.list_failures()
    assert (failure['phase'], failure['category']) == ('media', 'filesystem')
    assert media.calls == [('info', f'https://www.youtube.com/watch?v={VIDEO}')]
    assert captions.calls == []
    assert files(root) == []


def test_a_share_write_error_without_an_errno_keeps_its_text():
    """An OSError built from a message alone is copied as it is."""
    assert str(testee.ShareWriteError.wrapping(OSError('share gone'))) == 'share gone'


def test_a_competing_file_during_the_copy_is_kept(worker, db, root, scratch_root, media):
    """NEVER still holds after the copy: a file that appears at the target meanwhile is never replaced."""
    real_copy = testee.scratch.copy_file

    def copy_and_compete(source, target, on_chunk):
        real_copy(source, target, on_chunk)
        (root / f'{VIDEO} - A video.mp4').write_bytes(b'competing')

    job = submit(db, kind=store.JobKind.VIDEOS)
    with patch.object(testee.scratch, 'copy_file', copy_and_compete):
        worker.step(db)
    assert item_of(db, job)['media']['outcome'] == 'existing'
    assert (root / f'{VIDEO} - A video.mp4').read_bytes() == b'competing'
    assert files(root) == [f'{VIDEO} - A video.mp4']
    assert list(scratch_root.iterdir()) == []


def test_run_empties_scratch_before_it_takes_work(worker, db, root, scratch_root, media):
    """Leftovers of a killed process are removed when the next run starts (C54)."""
    (scratch_root / 'item-old').mkdir()
    (scratch_root / 'item-old' / 'partial.mp4').write_bytes(b'partial')
    worker.stop()
    worker.run()
    assert list(scratch_root.iterdir()) == []


def test_run_refuses_a_scratch_directory_with_the_marker_and_deletes_nothing(db_path, root, scratch_root, media,
                                                                             captions, clock):
    """A scratch directory that looks like the share ends the run as fatal before anything is removed."""
    (scratch_root / staging.MARKER_NAME).touch()
    (scratch_root / 'kept.mp4').write_bytes(b'kept')
    events = []
    worker = stoppable_worker(db_path, root, scratch_root, media, captions, clock, events)
    worker.run()
    [(kind, error)] = [event for event in events if event[0] == 'fatal']
    assert isinstance(error, testee.scratch.UnsafeScratch)
    assert (scratch_root / 'kept.mp4').read_bytes() == b'kept'


def test_a_marker_lost_before_captions_publishes_nothing(worker, db, root, captions):
    """The marker is checked again before the captions are published."""
    original = captions.fetch_captions

    def fetch_and_unmount(video_id, languages):
        (root / staging.MARKER_NAME).unlink()
        return original(video_id, languages)

    captions.fetch_captions = fetch_and_unmount
    job = submit(db, kind=store.JobKind.CAPTIONS)
    worker.step(db)
    assert item_of(db, job)['captions']['outcome'] == 'failed'
    assert db.list_failures()[0]['category'] == 'filesystem'
    assert files(root) == []


def test_a_repeat_submission_finds_the_files_and_makes_no_request(worker, db, media, captions):
    """Resubmitting after a crash creates a job that reports existing without contacting YouTube (C46)."""
    first = submit(db)
    worker.step(db)
    media.calls.clear()
    captions.calls.clear()
    second = submit(db)
    worker.step(db)
    assert second['id'] != first['id']
    item = item_of(db, second)
    assert (item['media']['outcome'], item['captions']['outcome']) == ('existing', 'existing')
    assert item['media']['path'] == item_of(db, first)['media']['path']
    assert (media.calls, captions.calls) == ([], [])


def test_staging_check_is_empty_before_the_first_check(worker):
    """Nothing has been checked before the worker's first step."""
    assert worker.staging_check() is None


def test_step_records_the_staging_check(worker, db, root, clock):
    """Each step's marker check is recorded with its time, present or not, for /health (C43)."""
    clock.now = 7.0
    worker.step(db)
    assert worker.staging_check() == testee.StagingCheck(True, 7.0)
    (root / staging.MARKER_NAME).unlink()
    clock.now = 9.0
    worker.step(db)
    assert worker.staging_check() == testee.StagingCheck(False, 9.0)


def test_activity_follows_the_worker_through_an_item(worker, db, media, captions, clock):
    """Each step names itself and whether it can touch the share; only share steps judge the check's age (C55)."""
    seen = []

    def record():
        activity = worker.activity()
        seen.append((activity.step, activity.uses_share))

    def wrap(owner, name):
        original = getattr(owner, name)

        def recorded(*args):
            record()
            return original(*args)

        return recorded

    assert worker.activity() is None
    media.video_info = wrap(media, 'video_info')
    media.download_media = wrap(media, 'download_media')
    captions.fetch_captions = wrap(captions, 'fetch_captions')
    submit(db)
    with patch.object(testee.staging, 'find_artifacts', wrap(staging, 'find_artifacts')), \
            patch.object(testee.staging, 'publish', wrap(staging, 'publish')):
        clock.now = 5.0
        worker.step(db)
    assert seen == [
        ('listing', True), ('listing', True), ('metadata', False), ('downloading', False), ('captions', False),
        ('publishing', True), ('copying', True),
    ]
    assert worker.step(db) is testee.Step.IDLE
    assert worker.activity() == testee.Activity('idle', True, 5.0)


def test_the_copy_checks_the_marker_after_each_chunk(worker, db, root, media, clock, monkeypatch):
    """A slow copy keeps the staging check fresh, chunk by chunk, instead of a download heartbeat (C55)."""
    monkeypatch.setattr(testee.scratch, 'CHUNK_BYTES', 4)
    checks = []
    real_present = staging.marker_present

    def present(path):
        clock.now += 1
        checks.append((worker.activity().step, clock.now))
        return real_present(path)

    submit(db, kind=store.JobKind.VIDEOS)
    with patch.object(testee.staging, 'marker_present', present):
        worker.step(db)
    copying = [now for step, now in checks if step == 'copying']
    # 'media abcdefghijk' is 17 bytes: five chunks, then the check before publication.
    assert len(copying) == 6
    assert worker.staging_check().checked_at == copying[-1]


def test_a_marker_lost_during_the_copy_stops_it_at_once(worker, db, root, scratch_root, media, monkeypatch):
    """The first chunk check that misses the marker ends the copy; nothing is published (DESIGN 5.13)."""
    monkeypatch.setattr(testee.scratch, 'CHUNK_BYTES', 4)
    written = []
    real_copy = testee.scratch.copy_file

    def copy(source, target, on_chunk):
        def chunk():
            written.append(target.stat().st_size)
            (root / staging.MARKER_NAME).unlink(missing_ok=True)
            on_chunk()

        real_copy(source, target, chunk)

    job = submit(db, kind=store.JobKind.VIDEOS)
    with patch.object(testee.scratch, 'copy_file', copy):
        worker.step(db)
    assert len(written) == 1
    assert item_of(db, job)['state'] == 'failed'
    assert db.list_failures()[0]['category'] == 'filesystem'
    assert files(root) == []
    assert list(scratch_root.iterdir()) == []


def test_round_robin_alternates_between_jobs(worker, db, media):
    """After a unit of one job, the next job goes next; an expansion counts as a unit (decision C9)."""
    submit_playlist(db)
    submit(db, kind=store.JobKind.VIDEOS, video_id=OTHER)
    steps = [worker.step(db) for _ in range(5)]
    downloads = [call[1] for call in media.calls if call[0] == 'download']
    assert downloads == [OTHER, VIDEO, OTHER]
    assert steps == [testee.Step.EXPANDED, *[testee.Step.PROCESSED] * 3, testee.Step.IDLE]


def test_run_recovers_processes_and_stops(worker, db, media, owned_threads):
    """The run loop recovers interrupted work, processes it, and stops after the current unit (DESIGN 5.12, C36)."""
    job = submit(db, kind=store.JobKind.VIDEOS)
    db.start_item(job['items'][0]['id'])  # interrupted by a restart
    downloaded = threading.Event()
    original = media.download_media

    def download(video, path):
        original(video, path)
        downloaded.set()
        worker.stop()

    media.download_media = download
    thread = owned_threads.start(worker.run, stop=worker.stop)
    assert downloaded.wait(10)
    thread.join(10)
    assert not thread.is_alive()
    assert item_of(db, job)['state'] == 'done'


def stoppable_worker(db_path, root, scratch_root, media, captions, clock, events, open_store=None):
    """Return a worker that records in ``events`` when it releases its adapters and when it reports a fatal error."""
    return testee.Worker(
        open_store=open_store or (lambda: store.Store(db_path, lambda: 1_000_000.0)), staging_root=root,
        scratch_root=scratch_root, media=media,
        captions=captions, monotonic=clock, idle_wait=60, pause_wait=60,
        on_stopped=lambda: events.append(('stopped', threading.current_thread())),
        on_fatal=lambda error: events.append(('fatal', error)),
    )


def test_on_stopped_runs_once_on_the_worker_thread_after_the_loop_ends(db_path, root, scratch_root, media, captions,
                                                                       clock):
    """The release happens on the thread that used the adapters, after its last step; a stop is not fatal."""
    events = []
    worker = stoppable_worker(db_path, root, scratch_root, media, captions, clock, events)
    worker.stop()
    worker.run()
    assert events == [('stopped', threading.current_thread())]
    assert not worker.failed


class Fatal(BaseException):
    """An error that is not an ``Exception``, as a ``KeyboardInterrupt`` is not."""


def broken_open():
    """Fail to open the worker's store."""
    raise sqlite3.OperationalError('unable to open database file')


def broken_recover(db_path):
    """Return a store opener whose recovery fails."""

    def open_store():
        opened = store.Store(db_path, lambda: 1_000_000.0)
        opened.recover = lambda: (_ for _ in ()).throw(sqlite3.OperationalError('disk I/O error'))
        return opened

    return open_store


@pytest.mark.parametrize('cause', ['open', 'recover'])
def test_a_worker_that_cannot_start_reports_one_fatal_error_after_releasing(db_path, root, scratch_root, media,
                                                                            captions, clock, cause, caplog):
    """A failure to open the store or to recover ends the run before any step, and is fatal exactly once (C53)."""
    events = []
    open_store = broken_open if cause == 'open' else broken_recover(db_path)
    worker = stoppable_worker(db_path, root, scratch_root, media, captions, clock, events, open_store=open_store)
    worker.step = lambda store_: pytest.fail('no step may run')
    with caplog.at_level(logging.CRITICAL, logger=testee.__name__):
        worker.run()
    [stopped, (kind, error)] = events
    assert stopped == ('stopped', threading.current_thread())
    assert kind == 'fatal' and isinstance(error, sqlite3.OperationalError)
    assert worker.failed
    assert 'The worker cannot continue' in caplog.text


@pytest.mark.parametrize('error', [sqlite3.OperationalError('database is locked'), Fatal('interrupted')])
def test_an_error_escaping_a_step_ends_the_run_and_is_fatal_once(db_path, root, scratch_root, media, captions, clock,
                                                                 error):
    """The loop never retries after an escaped error, which would leave its unit running while it serves (C53)."""
    events = []
    calls = []
    worker = stoppable_worker(db_path, root, scratch_root, media, captions, clock, events)

    def step(store_):
        calls.append(1)
        raise error

    worker.step = step
    worker.run()
    assert calls == [1]
    assert [event[0] for event in events] == ['stopped', 'fatal']
    assert events[1][1] is error
    assert worker.failed


def test_a_failing_release_is_fatal(db_path, root, scratch_root, media, captions, clock):
    """An error from ``on_stopped`` also ends the thread, so it is reported like any other."""
    fatal = []

    def release():
        raise RuntimeError('close failed')

    worker = testee.Worker(
        open_store=lambda: store.Store(db_path, lambda: 1_000_000.0), staging_root=root, scratch_root=scratch_root,
        media=media,
        captions=captions, monotonic=clock, on_fatal=fatal.append, on_stopped=release,
    )
    worker.stop()
    worker.run()
    assert [str(error) for error in fatal] == ['close failed']
    assert worker.failed


def test_a_store_failure_after_publication_leaves_the_item_for_recovery(worker, db, db_path, media, captions, clock,
                                                                         root, scratch_root, fatal):
    """The reproduction of review F1: the save fails after the MP4 is published, and the run ends fatally (C53).

    Recovery then requeues the item, and the next run finds the file instead of downloading it again.
    """
    job = submit(db, kind=store.JobKind.VIDEOS)

    def failing_finish(self, item_id, result):
        raise sqlite3.OperationalError('disk I/O error')

    with patch.object(store.Store, 'finish_item', failing_finish):
        worker.run()
    [error] = fatal
    fatal.clear()
    assert isinstance(error, sqlite3.OperationalError)
    assert item_of(db, job)['state'] == 'running'
    assert len(files(root)) == 1

    restarted = testee.Worker(
        open_store=lambda: pytest.fail('the test drives this worker by step'), staging_root=root,
        scratch_root=scratch_root, media=media, captions=captions, monotonic=clock, on_fatal=fatal.append,
    )
    with store.Store(db_path, lambda: 1_000_000.0) as own:
        own.recover()
        assert restarted.step(own) is testee.Step.PROCESSED
    item = item_of(db, job)
    assert (item['state'], item['media']['outcome']) == ('done', 'existing')
    assert [call[0] for call in media.calls].count('download') == 1


def test_run_waits_while_paused_until_stopped(worker, root, owned_threads):
    """A paused worker waits for the pause interval, and stop ends that wait at once."""
    (root / staging.MARKER_NAME).unlink()
    steps = []
    original = worker.step

    def step(store_):
        steps.append(original(store_))
        worker.stop()  # stopping during the step, so the loop's pause wait is reached and cut short
        return steps[-1]

    worker.step = step
    thread = owned_threads.start(worker.run, stop=worker.stop)
    thread.join(10)
    assert not thread.is_alive()
    assert steps == [testee.Step.PAUSED]


def test_wake_ends_a_wait_early(worker):
    """A wake-up set before the wait ends it immediately and is consumed."""
    worker.wake()
    worker._wait(60)
    assert not worker._wakeup.is_set()

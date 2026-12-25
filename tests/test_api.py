"""Tests for the HTTP API and the service's composition (DESIGN 5.1, 5.8-5.10, 5.14, section 6).

The real lifespan runs, with the worker thread, against a test-owned staging directory and database
and fake adapters, so nothing reaches YouTube.
"""

import logging
import os
import sqlite3
import threading
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import youtube_collector.api as testee
import youtube_collector.worker as worker_module
from youtube_collector import staging
from youtube_collector.captions import FetchedCaptions
from youtube_collector.config import Settings
from youtube_collector.responses import Health
from youtube_collector.youtube import Playlist, PlaylistVideo, VideoInfo

VIDEO = 'abcdefghijk'
OTHER = 'bbbbbbbbbbb'
VIDEO_URL = f'https://youtu.be/{VIDEO}'
PLAYLIST_URL = 'https://www.youtube.com/playlist?list=PLlist'
# Read at import, before any test's guard replaces it.
REAL_EXIT = os._exit


class FakeMedia:
    """A yt-dlp adapter that writes small files and can be told to fail."""

    def __init__(self):
        """Know two videos and a two-entry playlist."""
        self.download_error = None
        self.titles = {VIDEO: 'A video', OTHER: 'Other'}

    def expand_playlist(self, url):
        """Return a two-entry playlist."""
        return Playlist('A list', (PlaylistVideo(VIDEO, None), PlaylistVideo(OTHER, None)))

    def video_info(self, url):
        """Return metadata for the video in the URL."""
        video_id = url.rsplit('=', 1)[1]
        return VideoInfo(video_id, self.titles[video_id], {'id': video_id})

    def download_media(self, video, path):
        """Write fake media, or raise the configured error."""
        if self.download_error is not None:
            raise self.download_error
        path.write_bytes(b'media')


class FakeCaptions:
    """A caption adapter with one English track."""

    def fetch_captions(self, video_id, languages):
        """Return an English track's captions."""
        return FetchedCaptions('1\n00:00:00,000 --> 00:00:01,000\nhi\n', 'en', False)


class Monotonic:
    """A monotonic clock the test can advance; it starts from the real one's scale."""

    def __init__(self):
        """Start at zero."""
        self.now = 0.0

    def __call__(self):
        """Return the current time."""
        return self.now


@pytest.fixture
def staging_root(tmp_path):
    """Provide a staging root with its marker."""
    root = tmp_path / 'staging'
    root.mkdir()
    (root / staging.MARKER_NAME).touch()
    return root


@pytest.fixture
def media():
    """Provide the fake yt-dlp adapter."""
    return FakeMedia()


@pytest.fixture
def monotonic():
    """Provide the injected monotonic clock."""
    return Monotonic()


@pytest.fixture
def settings(tmp_path, staging_root):
    """Provide settings whose every path is test-owned."""
    return Settings(
        staging_dir=staging_root, scratch_dir=tmp_path / 'scratch', database=tmp_path / 'db.sqlite3',
        job_retention=3600, staging_health_max_age=60, shutdown_grace=10,
    )


def fake_components(media, monotonic, **fields):
    """Return fake components whose fatal pause returns at once; the suite's guard refuses the real exit."""
    return testee.Components(**{
        'media': media, 'captions': FakeCaptions(), 'monotonic': monotonic, 'sleep': lambda seconds: None, **fields,
    })


def make_client(settings, media, monotonic, **fields):
    """Return a TestClient for an app with fake components; entering it runs the lifespan."""
    components = fake_components(media, monotonic, **fields)
    return TestClient(testee.create_app(settings, lambda _settings: components))


@pytest.fixture
def client(settings, media, monotonic):
    """Provide a running service; leaving the fixture stops its threads."""
    with make_client(settings, media, monotonic) as running:
        yield running


def wait_for(condition):
    """Wait for a condition set by the worker thread, failing the test after a bound."""
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, 'condition was not reached'
        time.sleep(0.005)


def wait_until_finished(client, job):
    """Poll a job until it is finished, and return it."""
    seen = {}

    def finished():
        response = client.get(f'/jobs/{job["id"]}')
        assert response.status_code == 200
        seen.update(response.json())
        return seen['state'] == 'finished'

    wait_for(finished)
    return seen


def wait_for_staging_check(client):
    """Wait for the worker's first marker check."""
    wait_for(lambda: client.app.state.runtime.worker.staging_check() is not None)


def schema_fields(document, name):
    """Return the field names a schema in the OpenAPI document declares."""
    return set(document['components']['schemas'][name]['properties'])


def test_openapi_publishes_every_response_field(client):
    """/docs lists each field of a job, item, failure and health body (DESIGN section 6)."""
    document = client.get('/openapi.json').json()
    assert schema_fields(document, 'JobResponse') == {
        'id', 'kind', 'url', 'target', 'languages', 'state', 'playlist_title', 'created_at', 'updated_at', 'items',
        'failures',
    }
    assert schema_fields(document, '_Item') == {
        'id', 'job_id', 'position', 'video_id', 'title', 'state', 'media', 'captions', 'created_at', 'updated_at',
    }
    assert schema_fields(document, 'FailureResponse') == {
        'id', 'created_at', 'job_id', 'job_kind', 'item_id', 'url', 'video_id', 'playlist_id', 'playlist_title',
        'phase', 'category', 'message',
    }
    assert schema_fields(document, 'Health') == {
        'healthy', 'database', 'staging', 'activity', 'threads', 'yt_dlp_version',
    }
    assert schema_fields(document, '_Activity') == {'step', 'uses_share', 'seconds'}


@pytest.mark.parametrize(('method', 'path', 'status_code', 'schema'), [
    ('post', '/jobs/videos', '202', 'JobResponse'),
    ('post', '/jobs/captions', '202', 'JobResponse'),
    ('post', '/jobs/videos-with-captions', '202', 'JobResponse'),
    ('get', '/jobs', '200', 'JobList'),
    ('get', '/jobs/{job_id}', '200', 'JobResponse'),
    ('get', '/failures', '200', 'FailureList'),
    ('delete', '/failures', '200', 'FailureList'),
    ('delete', '/failures/{failure_id}', '200', 'FailureResponse'),
    ('get', '/health', '200', 'Health'),
    ('get', '/health', '503', 'Health'),
])
def test_every_endpoint_declares_its_response_schema(client, method, path, status_code, schema):
    """Each endpoint names its model, so no response shows up as a generic object."""
    operation = client.get('/openapi.json').json()['paths'][path][method]
    assert operation['responses'][status_code]['content']['application/json']['schema'] == {
        '$ref': f'#/components/schemas/{schema}',
    }


def test_responses_keep_absent_artifacts_absent_and_unknown_ones_null(client):
    """The models change nothing on the wire: a videos job has no captions key, and an unknown outcome is null."""
    videos = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
    captions = client.post('/jobs/captions', json={'url': f'https://youtu.be/{OTHER}', 'languages': ['en']}).json()
    assert 'captions' not in videos['items'][0]
    assert videos['items'][0]['media'] == {'outcome': None, 'path': None}
    assert 'media' not in captions['items'][0]
    assert captions['items'][0]['captions'] == {'outcome': None, 'path': None, 'track': None}
    assert videos['languages'] is None
    for read in (client.get('/jobs').json()['jobs'], [client.get(f'/jobs/{videos["id"]}').json()]):
        assert 'captions' not in next(job for job in read if job['id'] == videos['id'])['items'][0]


def test_a_failure_keeps_its_null_context_fields(client, media):
    """A failure of a single video reports its absent playlist as null rather than dropping the key."""
    media.download_error = RuntimeError('boom')
    wait_until_finished(client, client.post('/jobs/videos', json={'url': VIDEO_URL}).json())
    [failure] = client.get('/failures').json()['failures']
    assert (failure['playlist_id'], failure['playlist_title']) == (None, None)


def test_default_components_detect_cookies_once_and_build_the_real_adapters(settings):
    """The default factory builds the real adapters with the cookie detection result (DESIGN 5.11)."""
    with patch.object(testee, 'firefox_cookies_present', return_value=False) as detect, \
            patch.object(testee, 'firefox_profile_roots', return_value=()):
        components = testee.default_components(settings)
    detect.assert_called_once_with(())
    assert isinstance(components.media, testee.YoutubeClient)
    assert isinstance(components.captions, testee.CaptionClient)


def test_submit_videos_returns_202_and_wakes_the_worker(settings, media, monotonic, staging_root):
    """A submission is accepted at once and wakes the idle worker, which then publishes the file (DESIGN 5.1)."""
    idle = threading.Event()
    real_wait = testee.Worker._wait

    def wait(worker, timeout):
        idle.set()
        real_wait(worker, timeout)

    with patch.object(testee.Worker, '_wait', wait), make_client(settings, media, monotonic) as client:
        assert idle.wait(10)  # the worker now waits up to 30 s for work, far longer than wait_for's bound
        response = client.post('/jobs/videos', json={'url': VIDEO_URL})
        assert response.status_code == 202
        job = response.json()
        assert (job['kind'], job['state'], job['target']) == ('videos', 'queued', {'type': 'video', 'id': VIDEO})
        finished = wait_until_finished(client, job)
    assert finished['items'][0]['media'] == {'outcome': 'downloaded', 'path': f'{VIDEO} - A video.mp4'}
    assert (staging_root / f'{VIDEO} - A video.mp4').read_bytes() == b'media'


def test_submit_videos_with_captions_writes_both(client, staging_root):
    """A combined job writes the MP4 and its SRT."""
    job = client.post('/jobs/videos-with-captions', json={'url': VIDEO_URL, 'languages': ['en']}).json()
    finished = wait_until_finished(client, job)
    assert finished['items'][0]['captions']['outcome'] == 'downloaded'
    assert (staging_root / f'{VIDEO} - A video.srt').exists()


def test_submit_captions_expands_playlists(client, staging_root):
    """A captions job on a playlist writes into its playlist folder."""
    job = client.post('/jobs/captions', json={'url': PLAYLIST_URL, 'languages': ['en-US', 'en']}).json()
    finished = wait_until_finished(client, job)
    assert [item['captions']['path'] for item in finished['items']] == [
        f'PLlist - A list/{VIDEO} - A video.srt', f'PLlist - A list/{OTHER} - Other.srt',
    ]


@pytest.mark.parametrize(('path', 'body', 'message'), [
    ('/jobs/videos', {'url': 'https://www.youtube.com/@someone'}, 'Channel'),
    ('/jobs/videos', {'url': 'https://www.youtube.com/playlist?list=RDabc'}, 'Mix'),
    ('/jobs/videos', {'url': f'https://www.youtube.com/live/{VIDEO}'}, 'Live stream'),
    ('/jobs/videos', {'url': VIDEO_URL, 'languages': ['en']}, 'Extra inputs'),
    ('/jobs/videos', {}, 'Field required'),
    ('/jobs/captions', {'url': VIDEO_URL}, 'Field required'),
    ('/jobs/captions', {'url': VIDEO_URL, 'languages': []}, 'at least 1'),
    ('/jobs/videos-with-captions', {'url': VIDEO_URL, 'languages': ['en', 'en_US']}, 'BCP 47'),
    ('/jobs/videos', {'url': VIDEO_URL, 'idempotency_key': 'k'}, 'Extra inputs'),
])
def test_invalid_submissions_return_422(client, path, body, message):
    """Malformed bodies, unsupported URLs, channels and bad language tags are rejected (DESIGN 5.1)."""
    response = client.post(path, json=body)
    assert response.status_code == 422
    assert message in response.text
    assert client.get('/jobs').json()['jobs'] == []


def test_a_repeated_submission_is_a_new_job_that_finds_the_files(client):
    """Without idempotency keys a repeat is a second 202, and its job reports the file as existing (C46)."""
    body = {'url': VIDEO_URL}
    first = client.post('/jobs/videos', json=body)
    wait_until_finished(client, first.json())
    second = client.post('/jobs/videos', json=body)
    assert (first.status_code, second.status_code) == (202, 202)
    assert second.json()['id'] != first.json()['id']
    assert wait_until_finished(client, second.json())['items'][0]['media']['outcome'] == 'existing'


def test_list_jobs_returns_every_retained_job(client):
    """GET /jobs is the status table and nothing else (DESIGN 5.8)."""
    job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
    finished = wait_until_finished(client, job)
    assert client.get('/jobs').json() == {'jobs': [finished]}


def test_a_finished_job_stays_readable_after_its_file_is_moved(client, staging_root):
    """Records do not follow the files: moving a file changes nothing (C40)."""
    job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
    finished = wait_until_finished(client, job)
    (staging_root / f'{VIDEO} - A video.mp4').unlink()
    assert client.get(f'/jobs/{job["id"]}').json() == finished
    assert [listed['id'] for listed in client.get('/jobs').json()['jobs']] == [job['id']]


def test_a_new_submission_deletes_jobs_past_the_retention(settings, media, monotonic):
    """The configured retention reaches the store: an expired job is 404 after the next submission (C42)."""
    settings = Settings(**{**settings.__dict__, 'job_retention': 0})
    with make_client(settings, media, monotonic) as client:
        job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
        wait_until_finished(client, job)
        assert client.get(f'/jobs/{job["id"]}').status_code == 200
        client.post('/jobs/videos', json={'url': f'https://youtu.be/{OTHER}'})
        assert client.get(f'/jobs/{job["id"]}').status_code == 404


def test_a_job_within_the_retention_survives_a_new_submission(client):
    """The configured retention is honored in the other direction too."""
    job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
    wait_until_finished(client, job)
    client.post('/jobs/videos', json={'url': f'https://youtu.be/{OTHER}'})
    assert client.get(f'/jobs/{job["id"]}').status_code == 200


def test_get_job_returns_404_for_unknown_jobs(client):
    """An unknown job is 404."""
    assert client.get('/jobs/missing').status_code == 404


def test_the_change_feed_route_is_gone(client):
    """/jobs/changes is no longer a route: it reads as a job with that ID (C39)."""
    response = client.get('/jobs/changes', params={'since': 0, 'wait': 0})
    assert response.status_code == 404
    assert response.json()['detail'] == 'Unknown job changes'


def test_get_job_ignores_long_poll_parameters_and_returns_at_once(client):
    """There is no long polling: the old parameters change nothing (C41)."""
    job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
    finished = wait_until_finished(client, job)
    assert client.get(f'/jobs/{job["id"]}', params={'since': 10 ** 9, 'wait': 60}).json() == finished


def test_failures_are_listed_embedded_and_cleared(client, media):
    """Failures appear with their reason, in their job too, and clear one by one or at once (DESIGN 5.9)."""
    media.download_error = RuntimeError("ERROR: Sign in to confirm you're not a bot")
    jobs = [client.post('/jobs/videos', json={'url': url}).json() for url in (VIDEO_URL, f'https://youtu.be/{OTHER}')]
    finished = [wait_until_finished(client, job) for job in jobs]
    listed = client.get('/failures').json()
    assert set(listed) == {'failures'}
    assert [f['category'] for f in listed['failures']] == ['blocked', 'blocked']
    assert [job['failures'] for job in finished] == [[listed['failures'][0]], [listed['failures'][1]]]
    first = listed['failures'][0]['id']
    cleared = client.delete(f'/failures/{first}')
    assert (cleared.status_code, cleared.json()) == (200, listed['failures'][0])
    assert client.delete(f'/failures/{first}').status_code == 404
    assert client.get(f'/jobs/{jobs[0]["id"]}').json()['failures'] == []
    assert client.delete('/failures').json() == {'failures': [listed['failures'][1]]}
    assert client.delete('/failures').json() == {'failures': []}
    assert client.get('/failures').json() == {'failures': []}


def test_health_is_200_when_everything_is_healthy(client):
    """A healthy service reports 200 with every component and the yt-dlp version (DESIGN 5.14)."""
    wait_for_staging_check(client)
    response = client.get('/health')
    body = response.json()
    assert response.status_code == 200
    assert body['healthy'] is True
    assert body['database'] == {'ok': True, 'error': None}
    assert (body['staging']['ok'], body['staging']['marker_present'], body['staging']['paused']) == (True, True, False)
    assert body['threads'] == {'worker': True}
    assert body['yt_dlp_version'] == testee.yt_dlp.version.__version__
    Health.model_validate(body)  # /health returns its body directly, so the route does not validate it


def test_health_is_503_while_the_marker_is_missing(client, staging_root):
    """A missing marker makes the service unhealthy and reports work as paused (5.13, 5.14)."""
    wait_for_staging_check(client)
    (staging_root / staging.MARKER_NAME).unlink()
    worker = client.app.state.runtime.worker
    worker.wake()
    wait_for(lambda: not worker.staging_check().marker_present)
    response = client.get('/health')
    assert response.status_code == 503
    assert response.json()['staging'] == {'ok': False, 'marker_present': False,
                                          'checked_seconds_ago': 0.0, 'paused': True}
    Health.model_validate(response.json())


def test_health_is_503_when_the_staging_check_is_stale(client, monotonic):
    """A cached staging check older than the limit counts as unhealthy (C35)."""
    wait_for_staging_check(client)
    monotonic.now += 60
    assert client.get('/health').status_code == 200  # exactly at the limit is still fresh
    monotonic.now += 1
    response = client.get('/health')
    assert response.status_code == 503
    assert response.json()['staging']['checked_seconds_ago'] == 61.0


def test_health_stays_200_while_a_download_outlasts_the_limit(settings, media, monotonic):
    """A download into scratch cannot touch the share, so its long silence is not a stale check (C55)."""
    started = threading.Event()
    release = threading.Event()

    def slow_download(video, path):
        started.set()
        release.wait(30)
        path.write_bytes(b'media')

    media.download_media = slow_download
    with make_client(settings, media, monotonic) as client:
        try:
            client.post('/jobs/videos', json={'url': VIDEO_URL})
            assert started.wait(10)
            monotonic.now += 600
            response = client.get('/health')
        finally:
            release.set()
    assert response.status_code == 200
    body = response.json()
    assert (body['staging']['ok'], body['staging']['checked_seconds_ago']) == (True, 600.0)
    assert body['activity'] == {'step': 'downloading', 'uses_share': False, 'seconds': 600.0}
    Health.model_validate(body)


def test_health_stays_200_while_an_expansion_outlasts_the_limit(settings, media, monotonic):
    """A paced playlist expansion talks only to YouTube, so it reports its age without calling it stale."""
    started = threading.Event()
    release = threading.Event()
    original = media.expand_playlist

    def slow_expansion(url):
        started.set()
        release.wait(30)
        return original(url)

    media.expand_playlist = slow_expansion
    with make_client(settings, media, monotonic) as client:
        try:
            client.post('/jobs/videos', json={'url': PLAYLIST_URL})
            assert started.wait(10)
            monotonic.now += 600
            response = client.get('/health')
        finally:
            release.set()
    assert response.status_code == 200
    assert response.json()['activity']['step'] == 'expanding'


def test_health_is_503_when_the_copy_to_the_share_stalls(settings, media, monotonic):
    """A copy can touch the share, so a copy that outlasts the limit is reported as a stalled share (C55)."""
    started = threading.Event()
    release = threading.Event()

    def stalled_copy(source, target, on_chunk):
        started.set()
        release.wait(30)
        target.write_bytes(source.read_bytes())

    with patch.object(worker_module.scratch, 'copy_file', stalled_copy), \
            make_client(settings, media, monotonic) as client:
        try:
            client.post('/jobs/videos', json={'url': VIDEO_URL})
            assert started.wait(10)
            monotonic.now += 61
            response = client.get('/health')
        finally:
            release.set()
    assert response.status_code == 503
    body = response.json()
    assert body['staging'] == {'ok': False, 'marker_present': True, 'checked_seconds_ago': 61.0, 'paused': False}
    assert body['activity'] == {'step': 'copying', 'uses_share': True, 'seconds': 61.0}


def test_a_copy_after_a_long_download_is_not_stale_at_its_start(settings, media, monotonic):
    """A share step's silence counts from its own start, so only a copy that itself stalls is reported."""
    downloading = threading.Event()
    finish_download = threading.Event()
    copying = threading.Event()
    finish_copy = threading.Event()

    def slow_download(video, path):
        downloading.set()
        finish_download.wait(30)
        path.write_bytes(b'media')

    def stalled_copy(source, target, on_chunk):
        copying.set()
        finish_copy.wait(30)
        target.write_bytes(source.read_bytes())

    media.download_media = slow_download
    with patch.object(worker_module.scratch, 'copy_file', stalled_copy), \
            make_client(settings, media, monotonic) as client:
        try:
            client.post('/jobs/videos', json={'url': VIDEO_URL})
            assert downloading.wait(10)
            monotonic.now += 600
            finish_download.set()
            assert copying.wait(10)
            at_start = client.get('/health')
            monotonic.now += 61
            stalled = client.get('/health')
        finally:
            finish_download.set()
            finish_copy.set()
    assert at_start.status_code == 200
    assert at_start.json()['staging']['checked_seconds_ago'] == 600.0
    assert at_start.json()['activity'] == {'step': 'copying', 'uses_share': True, 'seconds': 0.0}
    assert stalled.status_code == 503


def test_health_reads_its_clock_after_the_worker_snapshots(client, monotonic):
    """A step that starts between the reads cannot make an elapsed time negative (review of T40, finding 3)."""
    wait_for_staging_check(client)
    worker = client.app.state.runtime.worker

    def later_activity():
        monotonic.now += 1
        return worker_module.Activity('copying', True, monotonic.now)

    with patch.object(worker, 'activity', later_activity):
        body = client.get('/health').json()
    assert body['activity']['seconds'] == 0.0
    assert body['staging']['checked_seconds_ago'] >= 0


def test_health_reports_the_idle_worker_as_a_share_step(client, monotonic):
    """An idle worker checks the marker on each wake-up, so an idle silence beyond the limit is stale."""
    wait_for_staging_check(client)
    wait_for(lambda: client.app.state.runtime.worker.activity().step == 'idle')
    body = client.get('/health').json()
    assert body['activity'] == {'step': 'idle', 'uses_share': True, 'seconds': 0.0}


def test_the_service_never_wipes_its_database_directory(settings, media, monotonic, tmp_path):
    """Even with settings that bypass the startup check, the worker refuses to empty the database's directory."""
    exits = []
    data = tmp_path / 'data'
    data.mkdir()
    # Apart from the staging root, so that only the database refusal can stop the wipe.
    settings = Settings(**{**settings.__dict__, 'scratch_dir': data, 'database': data / 'db.sqlite3'})
    with make_client(settings, media, monotonic, exit_process=exits.append) as client:
        job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
        wait_for(lambda: exits == [1])
        assert client.get(f'/jobs/{job["id"]}').json()['state'] == 'queued'
    assert settings.database.stat().st_size > 0


def test_health_is_503_when_the_database_fails(client):
    """A database that cannot be locked for writing is unhealthy."""
    wait_for_staging_check(client)
    with patch.object(testee.Store, 'check', side_effect=sqlite3.OperationalError('database is locked')):
        response = client.get('/health')
    assert response.status_code == 503
    assert response.json()['database'] == {'ok': False, 'error': 'database is locked'}


def test_health_is_503_while_the_api_cannot_open_the_database_and_recovers(settings, media, monotonic):
    """A failure to open the API's own connection is a 503 with the normal body, retried on the next call."""
    real_store = testee.Store
    failing = threading.Event()
    failing.set()

    def open_store(*arguments, **keywords):
        if failing.is_set() and threading.current_thread().name.startswith('api-db'):
            raise sqlite3.OperationalError('unable to open database file')
        return real_store(*arguments, **keywords)

    with patch.object(testee, 'Store', side_effect=open_store):
        with make_client(settings, media, monotonic) as client:
            # A request needing the database fails (a generic 500 in production; TestClient re-raises it),
            # and the failure must not break later calls.
            with pytest.raises(sqlite3.OperationalError):
                client.get('/jobs')
            response = client.get('/health')
            assert response.status_code == 503
            assert response.json()['database'] == {'ok': False, 'error': 'unable to open database file'}
            failing.clear()
            assert client.get('/jobs').status_code == 200
            wait_for_staging_check(client)
            assert client.get('/health').status_code == 200
        runtime = client.app.state.runtime
    assert not runtime.worker_thread.is_alive()
    assert runtime._executor._shutdown


def test_shutdown_closes_cleanly_when_the_api_never_opened_its_connection(settings, media, monotonic):
    """Stopping a service whose API thread never touched the database closes nothing and still shuts down."""
    with make_client(settings, media, monotonic) as client:
        runtime = client.app.state.runtime
    assert runtime._executor._shutdown
    assert not runtime.worker_thread.is_alive()


def test_health_is_503_when_a_thread_has_died(client):
    """A stopped worker thread is reported as not alive."""
    wait_for_staging_check(client)
    runtime = client.app.state.runtime
    runtime.worker.stop()
    runtime.worker_thread.join(10)
    response = client.get('/health')
    assert response.status_code == 503
    assert response.json()['threads'] == {'worker': False}


class Fatal(BaseException):
    """An error that escapes the worker's handling of an item, as only a non-``Exception`` can from an adapter."""


def test_a_failed_worker_pauses_then_ends_the_process_with_status_1(settings, media, monotonic, caplog):
    """The worker's failure is logged, then the pause runs, then the exit; meanwhile /health reports it (C53, C59)."""
    events = []
    paused = threading.Event()
    resume = threading.Event()

    def video_info(url):
        raise Fatal('the worker cannot continue')

    def sleep(seconds):
        events.append(('sleep', seconds, 'exiting with status 1 in 60.0 seconds' in caplog.text))
        paused.set()
        resume.wait(30)

    media.video_info = video_info
    try:
        with caplog.at_level(logging.CRITICAL), make_client(
            settings, media, monotonic, sleep=sleep, exit_process=lambda status: events.append(('exit', status)),
        ) as client:
            runtime = client.app.state.runtime
            try:
                job = client.post('/jobs/videos', json={'url': VIDEO_URL}).json()
                assert paused.wait(10)
                assert events == [('sleep', 60.0, True)]
                health = client.get('/health')
                assert health.status_code == 503
                assert health.json()['threads'] == {'worker': False}
                assert health.json()['database']['ok'] is True
                assert client.get(f'/jobs/{job["id"]}').json()['items'][0]['state'] == 'running'
                assert client.post('/jobs/videos', json={'url': VIDEO_URL}).status_code == 202
            finally:
                resume.set()  # before the lifespan joins the worker, which would otherwise wait out the grace
            runtime.worker_thread.join(10)
            assert not runtime.worker_thread.is_alive()
    finally:
        resume.set()
    assert events == [('sleep', 60.0, True), ('exit', 1)]
    assert 'The worker cannot continue' in caplog.text


class BrokenFlush:
    """A stream or log handler whose flush fails, as a closed pipe's does."""

    def __init__(self, error):
        """Remember the error that every flush raises."""
        self.error = error
        self.level = logging.NOTSET

    def flush(self):
        """Fail."""
        raise self.error

    def write(self, text):
        """Accept and drop text."""
        return len(text)

    def handle(self, record):
        """Drop the record, as a handler would after failing to emit it."""


@pytest.mark.parametrize('broken', ['handler', 'stdout', 'stderr', 'sleep'])
def test_the_fatal_exit_happens_even_if_its_diagnostics_fail(settings, media, monotonic, broken, monkeypatch):
    """A failing pause or flush must not skip the exit, which would leave the API alive without a worker (C53)."""
    exits = []

    def sleep(seconds):
        if broken == 'sleep':
            raise OSError('interrupted pause')

    runtime = testee._Runtime(settings, fake_components(media, monotonic, sleep=sleep, exit_process=exits.append))
    failing = BrokenFlush(BrokenPipeError('closed pipe') if broken != 'handler' else OSError('disk full'))
    if broken == 'handler':
        monkeypatch.setattr(logging.getLogger(), 'handlers', [*logging.getLogger().handlers, failing])
    elif broken in ('stdout', 'stderr'):
        monkeypatch.setattr(testee.sys, broken, failing)
    if broken == 'sleep':
        with pytest.raises(OSError, match='interrupted pause'):  # it surfaces, but only after the exit
            runtime._fatal(RuntimeError('database is locked'))
    else:
        runtime._fatal(RuntimeError('database is locked'))
    assert exits == [1]


def test_default_components_pause_and_exit_for_real(settings, process_exits):
    """Unless a test substitutes them, the fatal pause sleeps and the exit goes through ``os._exit`` at call time."""
    components = testee.Components(media=FakeMedia(), captions=FakeCaptions())
    assert components.sleep is time.sleep
    # Checked before the call: an exit bound at import would bypass the guard and end this test run.
    assert components.exit_process is not REAL_EXIT
    with pytest.raises(AssertionError, match='status 3'):
        components.exit_process(3)
    assert process_exits.take() == [3]
    assert Settings(staging_dir=settings.staging_dir).fatal_pause == 60.0


def test_api_stays_responsive_while_the_worker_is_stalled_on_the_share(settings, media, monotonic):
    """With the worker stuck in a marker check, as on a stalled SMB share, the API still answers (C25)."""
    entered = threading.Event()
    release = threading.Event()
    real_marker_present = staging.marker_present

    def stalled(root):
        entered.set()
        release.wait(30)
        return real_marker_present(root)

    try:
        with patch.object(staging, 'marker_present', stalled), make_client(settings, media, monotonic) as client:
            try:
                assert entered.wait(10)
                assert client.get('/jobs').status_code == 200
                assert client.post('/jobs/videos', json={'url': VIDEO_URL}).status_code == 202
                health = client.get('/health')
                assert health.status_code == 503
                assert health.json()['staging']['marker_present'] is None
            finally:
                release.set()  # before the lifespan joins the worker
    finally:
        release.set()


def test_lifespan_stops_the_worker(settings, media, monotonic):
    """Leaving the lifespan stops the worker thread (decision C36)."""
    with make_client(settings, media, monotonic) as client:
        runtime = client.app.state.runtime
        assert runtime.worker_thread.is_alive()
    assert not runtime.worker_thread.is_alive()


def test_shutdown_abandons_a_thread_that_outlasts_the_grace(settings, media, monotonic, caplog):
    """A download that outlasts the grace is abandoned, for restart recovery to requeue (decision C36)."""
    started = threading.Event()
    release = threading.Event()

    def slow_download(video, path):
        started.set()
        release.wait(30)
        path.write_bytes(b'late')

    media.download_media = slow_download
    settings = Settings(**{**settings.__dict__, 'shutdown_grace': 0.1})
    try:
        with make_client(settings, media, monotonic) as client:
            runtime = client.app.state.runtime
            client.post('/jobs/videos', json={'url': VIDEO_URL})
            assert started.wait(10)
        assert runtime.worker_thread.is_alive()
        assert 'did not stop within the shutdown grace' in caplog.text
    finally:
        release.set()
        runtime.worker_thread.join(10)
    assert not runtime.worker_thread.is_alive()


def test_default_components_release_closes_the_caption_session(settings):
    """The real composition wires the release hook to the session the caption client created."""
    with patch.object(testee, 'firefox_cookies_present', return_value=False), \
            patch.object(testee, 'firefox_profile_roots', return_value=()), \
            patch('youtube_collector.captions.timeout_session') as make_session:
        components = testee.default_components(settings)
    make_session.return_value.close.assert_not_called()
    components.release()
    make_session.return_value.close.assert_called_once_with()


def client_with_release(settings, media, monotonic, release, captions=None):
    """Return a TestClient whose components report their release."""
    components = fake_components(media, monotonic, captions=captions or FakeCaptions(), release=release)
    return TestClient(testee.create_app(settings, lambda _settings: components))


def test_repeated_lifespans_each_release_once(settings, media, monotonic):
    """Each lifespan builds its own components and frees them when its worker has stopped."""
    releases = []
    for count in (1, 2):
        with client_with_release(settings, media, monotonic, lambda: releases.append(1)) as client:
            runtime = client.app.state.runtime
        assert not runtime.worker_thread.is_alive()
        assert len(releases) == count


def test_startup_failure_releases_when_the_runtime_cannot_be_built(settings, media, monotonic, tmp_path):
    """No worker exists to free the components, so the lifespan does."""
    settings = Settings(**{**settings.__dict__, 'database': tmp_path / 'missing' / 'db.sqlite3'})
    releases = []
    with pytest.raises(sqlite3.OperationalError), \
            client_with_release(settings, media, monotonic, lambda: releases.append(1)):
        pass
    assert releases == [1]


def runtime_with_release(settings, media, monotonic, release):
    """Return a runtime that is built but not started."""
    return testee._Runtime(
        settings, fake_components(media, monotonic, release=release),
    )


def test_a_worker_thread_that_cannot_be_created_releases_at_once(settings, media, monotonic):
    """With no thread to free the components, starting does so itself."""
    releases = []
    runtime = runtime_with_release(settings, media, monotonic, lambda: releases.append(1))
    with patch.object(runtime.worker_thread, 'start', side_effect=RuntimeError('cannot start')), \
            pytest.raises(RuntimeError):
        runtime.start()
    assert releases == [1]


def test_an_interrupted_start_leaves_the_release_to_the_running_worker(settings, media, monotonic):
    """An interrupt after the thread began must not free what it may use; the worker stops and frees it itself."""
    threads = []
    runtime = runtime_with_release(
        settings, media, monotonic, lambda: threads.append(threading.current_thread().name),
    )
    begin = runtime.worker_thread.start

    def interrupted():
        begin()
        raise KeyboardInterrupt

    try:
        with patch.object(runtime.worker_thread, 'start', interrupted), pytest.raises(KeyboardInterrupt):
            runtime.start()
        runtime.worker_thread.join(10)
        stopped_by_start = not runtime.worker_thread.is_alive()
    finally:
        runtime.worker.stop()
        runtime.worker_thread.join(10)
    assert not runtime.worker_thread.is_alive()
    assert stopped_by_start  # checked after the cleanup above, which would otherwise hide a missing stop
    assert threads == [runtime.worker_thread.name]


def test_an_abandoned_worker_releases_only_after_its_last_caption_use(settings, media, monotonic):
    """Shutdown returning does not free what a still-running worker is about to use."""
    started = threading.Event()
    release_download = threading.Event()
    events = []

    def slow_download(video, path):
        started.set()
        release_download.wait(30)
        path.write_bytes(b'media')

    class RecordingCaptions(FakeCaptions):
        """Records each use, so its order against the release can be checked."""

        def fetch_captions(self, video_id, languages):
            """Record the use and return the English captions."""
            events.append('fetch_captions')
            return super().fetch_captions(video_id, languages)

    media.download_media = slow_download
    settings = Settings(**{**settings.__dict__, 'shutdown_grace': 0.1})
    try:
        with client_with_release(
            settings, media, monotonic, lambda: events.append('released'), RecordingCaptions(),
        ) as client:
            runtime = client.app.state.runtime
            client.post('/jobs/videos-with-captions', json={'url': VIDEO_URL, 'languages': ['en']})
            assert started.wait(10)
        assert runtime.worker_thread.is_alive()
        assert events == []
    finally:
        release_download.set()
        runtime.worker_thread.join(10)
    assert not runtime.worker_thread.is_alive()
    assert events == ['fetch_captions', 'released']

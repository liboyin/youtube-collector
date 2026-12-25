"""The YouTube worker thread: round-robin scheduling and item processing (DESIGN 5.3, 5.4, 5.7, 5.12-5.14).

All YouTube traffic runs on this one thread, one request at a time. The worker takes the next unit
of work in round-robin order (decision C9), expands playlists, checks each artifact with the
``NEVER`` policy before any network work, downloads media into its container-local scratch
directory, copies it to the share through a stage directory, and records the item's outcome with
its failures in one store write. It empties the scratch directory when its run starts (C54). It
pauses without changing any record while the staging marker is missing. It is the only thread
that touches the staging share. ``/health`` reads the latest marker check it made, and its current
activity, which says whether that step can touch the share (decisions C25 and C55).

An error that escapes the handling of a unit is an infrastructure fault or a bug, not an item's
failure, so it ends the worker's run and goes to the fatal callback, which ends the process for
Docker to restart it (decision C53).
"""

import enum
import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Self

import requests
from youtube_transcript_api import YouTubeTranscriptApiException

from youtube_collector import scratch, staging
from youtube_collector.captions import FetchedCaptions
from youtube_collector.categories import categorize, failure_message
from youtube_collector.store import (
    CaptionsOutcome,
    ItemResult,
    ItemState,
    MediaOutcome,
    NewFailure,
    Phase,
    PlaylistEntry,
    Store,
    TargetType,
    TrackKind,
    WorkItem,
    WorkUnit,
)
from youtube_collector.urls import PlaylistTarget, VideoTarget
from youtube_collector.youtube import Playlist, VideoInfo

__all__ = [
    'Activity', 'CaptionSource', 'MediaSource', 'ShareWriteError', 'StagingCheck', 'StagingUnavailable', 'Step',
    'Worker',
]

logger = logging.getLogger(__name__)

# Caption-service errors (DESIGN 5.7): any youtube-transcript-api exception, or any requests
# exception, including timeouts. Other caption errors fail the item.
_CAPTION_SERVICE_ERRORS = (YouTubeTranscriptApiException, requests.RequestException)


class MediaSource(Protocol):
    """The yt-dlp adapter's interface (``youtube.YoutubeClient``)."""

    def expand_playlist(self, url: str) -> Playlist:
        """List a playlist's entries."""
        ...

    def video_info(self, url: str) -> VideoInfo:
        """Extract a video's metadata."""
        ...

    def download_media(self, video: VideoInfo, path: Path) -> None:
        """Download a video as MP4 to ``path``."""
        ...


class CaptionSource(Protocol):
    """The caption adapter's interface (``captions.CaptionClient``)."""

    def fetch_captions(self, video_id: str, languages: Sequence[str]) -> FetchedCaptions | None:
        """Return the chosen track's captions, or None when captions are disabled or no track matches."""
        ...


@dataclass(frozen=True)
class StagingCheck:
    """The most recent check of the staging marker, for ``/health`` (DESIGN 5.14).

    Attributes:
        marker_present: Whether the marker was present, and so whether work may proceed.
        checked_at: When the check finished, on the worker's monotonic clock.
    """

    marker_present: bool
    checked_at: float


@dataclass(frozen=True)
class Activity:
    """What the worker is doing, for ``/health`` (DESIGN 5.14, decision C55).

    Attributes:
        step: The step's name, such as ``downloading`` or ``copying``.
        uses_share: Whether the step can touch the staging share. Only then can a silent worker mean a
            stalled share, so only then does ``/health`` judge the staging check's age.
        started_at: When the step started, on the worker's monotonic clock.
    """

    step: str
    uses_share: bool
    started_at: float


class StagingUnavailable(OSError):
    """Raised when the staging marker disappears before a publication."""


class ShareWriteError(OSError):
    """Raised when the copy to the share fails; it keeps the original error's arguments and text.

    A write to an SMB share can fail with a timeout, which ``categorize`` would call a network error. The copy
    is a filesystem operation, so its failures are reported as ``filesystem`` (DESIGN 5.9, C54).
    """

    @classmethod
    def wrapping(cls, error: OSError) -> Self:
        """Return a copy of ``error`` whose text, file names included, is unchanged."""
        if error.errno is None:
            return cls(*error.args)
        return cls(error.errno, error.strerror, error.filename, None, error.filename2)


class Step(enum.Enum):
    """What one worker step did."""

    PAUSED = 'paused'
    IDLE = 'idle'
    EXPANDED = 'expanded'
    PROCESSED = 'processed'


class _ItemFailed(Exception):
    """Ends an item early with a failure for the given phase; carries the error as its cause."""

    def __init__(self, phase: Phase, error: BaseException) -> None:
        """Remember the phase and the error."""
        super().__init__(phase, error)
        self.failure = NewFailure(phase, categorize(error), failure_message(error))


@dataclass
class _Outcome:
    """The item's result as it is assembled."""

    title: str | None
    media_outcome: MediaOutcome | None = None
    media_path: str | None = None
    captions_outcome: CaptionsOutcome | None = None
    captions_path: str | None = None
    track_code: str | None = None
    track_kind: TrackKind | None = None
    failures: list[NewFailure] = field(default_factory=list)

    def result(self, state: ItemState) -> ItemResult:
        """Freeze the outcome as the store's item result."""
        return ItemResult(
            state=state, title=self.title, media_outcome=self.media_outcome, media_path=self.media_path,
            captions_outcome=self.captions_outcome, captions_path=self.captions_path, track_code=self.track_code,
            track_kind=self.track_kind, failures=tuple(self.failures),
        )


class Worker:
    """The single thread that talks to YouTube.

    Args:
        open_store: Opens the worker's own store; called on the worker thread.
        staging_root: The staging area's root directory.
        scratch_root: The container-local scratch directory, which the worker empties when its run starts.
        protected: Paths that the scratch directory must not hold, such as the database; the wipe refuses
            to run if it does.
        media: The yt-dlp adapter.
        captions: The caption adapter.
        monotonic: A monotonic clock in seconds, for the age of the staging check.
        idle_wait: How long to wait for a wake-up when there is no work.
        pause_wait: How long to wait before checking the staging marker again while paused.
        on_fatal: Called once on the worker thread with the error that ended ``run``, after
            ``on_stopped``. The service's callback ends the process (decision C53); a test's records.
        on_stopped: Called on the worker thread when ``run`` ends, however it ends, to release what the
            adapters hold. An abandoned worker calls it only when it finally finishes, so nothing it
            still uses can be released under it.
    """

    def __init__(
        self, *, open_store: Callable[[], Store], staging_root: Path, scratch_root: Path, media: MediaSource,
        captions: CaptionSource,
        monotonic: Callable[[], float], on_fatal: Callable[[BaseException], None],
        idle_wait: float = 30.0, pause_wait: float = 5.0,
        on_stopped: Callable[[], None] = lambda: None, protected: Sequence[Path] = (),
    ) -> None:
        """Store the collaborators; nothing runs until ``run``."""
        self._open_store = open_store
        self._root = staging_root
        self._scratch = scratch_root
        self._protected = tuple(protected)
        self._media = media
        self._captions = captions
        self._monotonic = monotonic
        self._idle_wait = idle_wait
        self._pause_wait = pause_wait
        self._on_fatal = on_fatal
        self._on_stopped = on_stopped
        self._failed = False
        self._cursor = 0
        self._paused = False
        self._staging_check: StagingCheck | None = None
        self._activity: Activity | None = None
        self._stopping = threading.Event()
        self._wakeup = threading.Event()

    @property
    def failed(self) -> bool:
        """Whether ``run`` ended on an error; set before the fatal callback runs, and never cleared."""
        return self._failed

    def staging_check(self) -> StagingCheck | None:
        """Return the latest marker check, or None before the first; safe from any thread (decision C43)."""
        return self._staging_check

    def activity(self) -> Activity | None:
        """Return the current step, or None before the run starts; safe from any thread (decision C55)."""
        return self._activity

    def wake(self) -> None:
        """Wake the worker early, for example after a submission; safe from any thread."""
        self._wakeup.set()

    def stop(self) -> None:
        """Ask the worker to stop taking units; the current one finishes first (decision C36)."""
        self._stopping.set()
        self._wakeup.set()

    def run(self) -> None:
        """Run the worker loop until ``stop``: recover interrupted work, then take units one by one.

        Item failures are recorded by ``step`` and never reach here. Anything else that escapes,
        from opening the store, recovery, a step or ``on_stopped``, ends the loop, which would
        otherwise leave its unit ``running`` or ``expanding`` while the process looks healthy. The
        worker then marks itself failed and passes the error to ``on_fatal`` exactly once, after
        ``on_stopped`` has run (decision C53).
        """
        try:
            try:
                self._loop()
            finally:
                self._on_stopped()
        except BaseException as error:
            self._failed = True
            logger.critical('The worker cannot continue', exc_info=error)
            self._on_fatal(error)

    def _loop(self) -> None:
        """Empty the scratch directory, recover interrupted work, then take units until ``stop``.

        Raises:
            scratch.UnsafeScratch: If the scratch directory could reach the staging area, or holds a protected
                path; nothing is deleted.
        """
        self._set_activity('starting', uses_share=True)
        scratch.empty(self._scratch, self._root, self._protected)
        with self._open_store() as store:
            store.recover()
            while not self._stopping.is_set():
                step = self.step(store)
                if step is Step.PAUSED:
                    self._wait(self._pause_wait)
                elif step is Step.IDLE:
                    self._wait(self._idle_wait)

    def _wait(self, timeout: float) -> None:
        """Wait for a wake-up, a stop or the timeout."""
        self._wakeup.wait(timeout)
        self._wakeup.clear()

    def step(self, store: Store) -> Step:
        """Take and process at most one unit of work.

        Nothing starts while the staging marker is missing, and no record changes (DESIGN 5.13).
        """
        self._set_activity('checking', uses_share=True)
        if not self._check_marker():
            if not self._paused:
                logger.warning('Staging marker %s is missing; pausing work', self._root / staging.MARKER_NAME)
                self._paused = True
            self._set_activity('paused', uses_share=True)
            return Step.PAUSED
        if self._paused:
            logger.warning('Staging marker is present again; resuming work')
            self._paused = False
        unit = store.next_work(self._cursor)
        if unit is None:
            self._set_activity('idle', uses_share=True)
            return Step.IDLE
        self._cursor = unit.job_seq
        if unit.item is None:
            self._expand(store, unit)
            return Step.EXPANDED
        self._process(store, unit, unit.item)
        return Step.PROCESSED

    def _expand(self, store: Store, unit: WorkUnit) -> None:
        """Expand a playlist job into items, or finish it with a failure (DESIGN 5.3, 5.7)."""
        store.start_expansion(unit.job_id)
        self._set_activity('expanding', uses_share=False)
        try:
            playlist = self._media.expand_playlist(PlaylistTarget(unit.target_id).url)
        except Exception as error:
            logger.warning('Expanding playlist %s failed: %s', unit.target_id, error)
            store.fail_expansion(unit.job_id, NewFailure(Phase.EXPANDING, categorize(error), failure_message(error)))
        else:
            entries = [PlaylistEntry(video.video_id, video.title) for video in playlist.entries]
            store.complete_expansion(unit.job_id, playlist.title, entries)

    def _process(self, store: Store, unit: WorkUnit, item: WorkItem) -> None:
        """Process one item and record its result with its failures in one write."""
        store.start_item(item.id)
        outcome = _Outcome(title=item.title)
        try:
            self._run_item(unit, item, outcome)
        except _ItemFailed as failed:
            logger.warning('Item %s (%s) failed: %s', item.id, item.video_id, failed.failure.message)
            outcome.failures.append(failed.failure)
            state = ItemState.FAILED
        else:
            state = ItemState.DONE
        store.finish_item(item.id, outcome.result(state))

    def _run_item(self, unit: WorkUnit, item: WorkItem, outcome: _Outcome) -> None:
        """Produce an item's artifacts into ``outcome``, raising ``_ItemFailed`` when the item fails.

        Each artifact is checked with ``NEVER`` before any network work (DESIGN 5.4). Media is
        downloaded first; if that fails, captions are not attempted (DESIGN 5.7). The SRT is then
        published before the MP4, so an MP4 on the share means the item's publication is complete
        (C57). A downloaded MP4 is published whatever happens to its captions, and a caption failure
        that fails the item is raised only after that publication.
        """
        primary = Phase.MEDIA if unit.kind.wants_media else Phase.CAPTIONS
        self._set_activity('listing', uses_share=True)
        try:
            directory = self._directory(unit)
            # MP4s are looked up for every kind: new captions pair with a single existing MP4 (C33).
            media = staging.find_artifacts(directory, item.video_id, staging.MEDIA_SUFFIX)
            captions = (
                staging.find_artifacts(directory, item.video_id, staging.CAPTIONS_SUFFIX)
                if unit.kind.wants_captions else []
            )
        except (OSError, ValueError) as error:
            raise _ItemFailed(primary, error) from error
        need_media = unit.kind.wants_media and not media
        need_captions = unit.kind.wants_captions and not captions
        if unit.kind.wants_media and media:
            outcome.media_outcome = MediaOutcome.EXISTING
            outcome.media_path = staging.relative_to_root(self._root, media[0])
        if captions:
            outcome.captions_outcome = CaptionsOutcome.EXISTING
            outcome.captions_path = staging.relative_to_root(self._root, captions[0])
        video = None
        # Media needs the extraction to download; captions need a title only when no single MP4
        # supplies their name (decision C33) and the playlist listing gave none. A playlist entry without
        # a title may be listed as live, so it needs the extraction even beside an MP4 (decision C63).
        needs_title = item.title is None and (len(media) != 1 or unit.target_type is TargetType.PLAYLIST)
        if need_media or (need_captions and needs_title):
            self._set_activity('metadata', uses_share=False)
            try:
                video = self._media.video_info(VideoTarget(item.video_id).url)
            except Exception as error:
                raise _ItemFailed(Phase.METADATA, error) from error
            outcome.title = video.title
        if not need_media:
            if need_captions:
                self._fetch_captions(unit, item, directory, media, outcome)
            return
        assert video is not None  # extracted above whenever media is needed
        caption_failure = None
        try:
            holder = scratch.item_directory(self._scratch)
        except OSError as error:
            # A full or missing scratch volume fails the item, as a failed download does; it is no fatal fault.
            outcome.media_outcome = MediaOutcome.FAILED
            raise _ItemFailed(Phase.MEDIA, error) from error
        with holder as work:
            target, downloaded = self._download_media(item, directory, Path(work), video, outcome)
            if need_captions:
                try:
                    # No MP4 exists yet, so the captions take the current title, as the MP4 will.
                    self._fetch_captions(unit, item, directory, media, outcome)
                except _ItemFailed as failed:
                    caption_failure = failed
            try:
                self._publish_media(target, downloaded, outcome)
            except _ItemFailed:
                if caption_failure is not None:
                    outcome.failures.append(caption_failure.failure)
                raise
        if caption_failure is not None:
            raise caption_failure

    def _directory(self, unit: WorkUnit) -> Path:
        """Return the job's destination: the staging root, or its playlist folder (DESIGN 5.4).

        Raises:
            ValueError: If the playlist title leaves no room in the folder name.
        """
        if unit.target_type is TargetType.VIDEO:
            return self._root
        return self._root / staging.playlist_dir_name(unit.playlist_title or unit.target_id, unit.target_id)

    def _download_media(
        self, item: WorkItem, directory: Path, work: Path, video: VideoInfo, outcome: _Outcome,
    ) -> tuple[Path, Path]:
        """Name the MP4 and download it into the item's scratch directory ``work``.

        Returns:
            The MP4's target on the share, and the downloaded file in scratch.

        Raises:
            _ItemFailed: If the name or the download fails; the media outcome is then ``failed``.
        """
        try:
            target = directory / staging.media_name(outcome.title or '', item.video_id)
            downloaded = work / f'{item.video_id}{staging.MEDIA_SUFFIX}'
            self._set_activity('downloading', uses_share=False)
            self._media.download_media(video, downloaded)
        except Exception as error:
            outcome.media_outcome = MediaOutcome.FAILED
            raise _ItemFailed(Phase.MEDIA, error) from error
        return target, downloaded

    def _publish_media(self, target: Path, downloaded: Path, outcome: _Outcome) -> None:
        """Copy the downloaded MP4 to the share, publish it under ``NEVER`` and record its outcome.

        Raises:
            _ItemFailed: If the copy or the publication fails; the media outcome is then ``failed``.
        """

        def write(path: Path) -> None:
            # Each chunk checks the marker again, so a slow copy stays fresh in /health, a stalled one goes
            # stale, and a share that disappears stops the copy at once (C55).
            try:
                scratch.copy_file(downloaded, path, self._require_marker)
            except StagingUnavailable:
                raise
            except OSError as error:
                raise ShareWriteError.wrapping(error) from error
            self._require_marker()

        self._set_activity('copying', uses_share=True)
        try:
            published = staging.publish(target, write)
        except Exception as error:
            outcome.media_outcome = MediaOutcome.FAILED
            raise _ItemFailed(Phase.MEDIA, error) from error
        outcome.media_outcome = MediaOutcome.DOWNLOADED if published is not None else MediaOutcome.EXISTING
        outcome.media_path = staging.relative_to_root(self._root, target)

    def _fetch_captions(
        self, unit: WorkUnit, item: WorkItem, directory: Path, media: list[Path], outcome: _Outcome,
    ) -> None:
        """Fetch and publish captions, recording their outcome (DESIGN 5.6, 5.7).

        A caption-service error in a ``videos-with-captions`` item gives ``error`` with a failure
        record and leaves the item done, because its media succeeded; in a ``captions`` item it
        fails the item. Any other error fails the item.
        """
        try:
            self._set_activity('captions', uses_share=False)
            captions = self._captions.fetch_captions(item.video_id, unit.languages or ())
            if captions is None:
                outcome.captions_outcome = CaptionsOutcome.UNAVAILABLE
                return
            target = directory / staging.captions_name_for(outcome.title or '', item.video_id, media)

            def write(path: Path) -> None:
                path.write_text(captions.srt, encoding='utf-8')
                self._require_marker()

            self._set_activity('publishing', uses_share=True)
            published = staging.publish(target, write)
        except _CAPTION_SERVICE_ERRORS as error:
            if unit.kind.wants_media:
                outcome.captions_outcome = CaptionsOutcome.ERROR
                outcome.failures.append(NewFailure(Phase.CAPTIONS, categorize(error), failure_message(error)))
                logger.warning('Captions for %s failed: %s', item.video_id, error)
                return
            outcome.captions_outcome = CaptionsOutcome.FAILED
            raise _ItemFailed(Phase.CAPTIONS, error) from error
        except Exception as error:
            outcome.captions_outcome = CaptionsOutcome.FAILED
            raise _ItemFailed(Phase.CAPTIONS, error) from error
        outcome.captions_outcome = CaptionsOutcome.DOWNLOADED if published is not None else CaptionsOutcome.EXISTING
        outcome.captions_path = staging.relative_to_root(self._root, target)
        outcome.track_code = captions.language_code
        outcome.track_kind = TrackKind.GENERATED if captions.is_generated else TrackKind.MANUAL

    def _require_marker(self) -> None:
        """Refuse to publish once the staging marker is gone, so nothing lands on an unmounted root.

        Called after a file is staged and before it is published, and after each chunk of a copy: raising there
        discards the stage.

        Raises:
            StagingUnavailable: If the marker is missing.
        """
        if not self._check_marker():
            raise StagingUnavailable(f'Staging marker {self._root / staging.MARKER_NAME} is missing')

    def _check_marker(self) -> bool:
        """Check the staging marker, record the result for ``/health`` and return it."""
        present = staging.marker_present(self._root)
        self._staging_check = StagingCheck(present, self._monotonic())
        return present

    def _set_activity(self, step: str, *, uses_share: bool) -> None:
        """Publish the current step as one immutable object, which the API thread reads (decision C55)."""
        self._activity = Activity(step, uses_share, self._monotonic())

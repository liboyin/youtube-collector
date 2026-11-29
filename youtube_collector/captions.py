"""The caption adapter: list a video's caption tracks, choose one, and fetch it as SRT (DESIGN 5.6).

The adapter reports facts; the worker decides outcomes. Caption HTTP requests keep the source
revision's 10-second connect and 30-second read timeouts (decision D38); the read timeout bounds
silence between bytes, not total transfer time.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter
from youtube_transcript_api import Transcript, TranscriptsDisabled, YouTubeTranscriptApi
from youtube_transcript_api.formatters import SRTFormatter

from youtube_collector.languages import select_track

__all__ = ['CONNECT_TIMEOUT_SECONDS', 'READ_TIMEOUT_SECONDS', 'CaptionClient', 'FetchedCaptions', 'timeout_session']

CONNECT_TIMEOUT_SECONDS = 10.0
READ_TIMEOUT_SECONDS = 30.0

# requests' own timeout type, restated because requests keeps it in a private module.
type _Timeout = float | tuple[float | None, float | None] | None


class _TimeoutAdapter(HTTPAdapter):
    """An HTTP adapter that applies the default timeouts to requests that set none."""

    def send(
        self, request: requests.PreparedRequest, stream: bool = False, timeout: _Timeout = None,
        verify: bool | str = True, cert: str | tuple[str, str] | None = None, proxies: dict[str, str] | None = None,
    ) -> requests.Response:
        """Send the request, with the default connect and read timeouts unless it sets its own."""
        if timeout is None:
            timeout = (CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
        return super().send(request, stream=stream, timeout=timeout, verify=verify, cert=cert, proxies=proxies)


@dataclass(frozen=True)
class FetchedCaptions:
    """The captions of one video, as the worker publishes and records them.

    Attributes:
        srt: The track's text, formatted as SRT.
        language_code: YouTube's language code for the track, such as ``zh-Hans``.
        is_generated: Whether YouTube generated the track automatically.
    """

    srt: str
    language_code: str
    is_generated: bool


def timeout_session() -> requests.Session:
    """Return a session whose requests time out after 10 s connecting and 30 s of read silence."""
    session = requests.Session()
    adapter = _TimeoutAdapter()
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


class CaptionClient:
    """``youtube-transcript-api`` with the collector's timeouts, used only from the worker thread.

    The library's client is not thread-safe, so each instance belongs to one thread.

    Args:
        api: The transcript client; by default one using ``timeout_session``.
    """

    def __init__(self, api: YouTubeTranscriptApi | None = None) -> None:
        """Create the client; nothing contacts YouTube until a method is called."""
        self._session = None if api is not None else timeout_session()
        self._api = YouTubeTranscriptApi(http_client=self._session) if api is None else api

    def close(self) -> None:
        """Close the HTTP session this client created; an injected client stays with its owner.

        Call it only once nothing can use the client again, from the thread that owns it.
        """
        if self._session is not None:
            self._session.close()

    def fetch_captions(self, video_id: str, languages: Sequence[str]) -> FetchedCaptions | None:
        """Choose a video's caption track and fetch it as SRT, or return None when there is none to fetch.

        None means that captions are disabled or that no track matches, and it is decided before any
        fetch. Only listed tracks are considered, never translations, so auto-translated tracks are
        never selected (DESIGN 5.6). The library's track object stays inside this adapter.

        Raises:
            youtube_transcript_api.CouldNotRetrieveTranscript: For caption-service errors other than
                disabled captions, while listing or while fetching.
            requests.RequestException: For HTTP errors, including timeouts, while listing or while fetching.
        """
        try:
            listed = self._api.list(video_id)
        except TranscriptsDisabled:
            return None
        track: Transcript | None = select_track(languages, list(listed))
        if track is None:
            return None
        srt = SRTFormatter().format_transcript(track.fetch())
        return FetchedCaptions(srt, track.language_code, track.is_generated)

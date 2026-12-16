#!/usr/bin/env python3
"""Download a Spotify podcast episode from the show's public RSS feed.

Spotify streams are DRM-protected, so this does not download from Spotify. It reads the episode and show names
from Spotify's public embed page, finds the show's RSS feed through the Apple Podcasts search API, and downloads
the same episode from that feed. Spotify-exclusive shows have no public feed and are not supported.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen


USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
EPISODE_ID_PATTERN = re.compile(r"^[0-9A-Za-z]{22}$")
INVALID_TITLE_CHARS = re.compile(r"""[「」`~!@#$^&*()=|{}':;',\[\].<>/?~！@#￥……&*（）——|{}【】'；：""。，、？\s]+""")
NEXT_DATA_PATTERN = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)
ITUNES_NS = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
AUDIO_SUFFIXES = {".mp3", ".m4a", ".mp4", ".aac", ".wav", ".ogg", ".opus"}
CONTENT_TYPE_SUFFIXES = {"audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/aac": ".aac", "video/mp4": ".mp4"}
DURATION_TOLERANCE_SECONDS = 90
SEARCH_LIMIT = 5


@dataclass(frozen=True)
class SpotifyUrl:
    url: str
    episode_id: str


@dataclass(frozen=True)
class SpotifyEpisode:
    episode_id: str
    title: str
    show: str
    release_date: str
    duration: float | None


@dataclass(frozen=True)
class FeedEpisode:
    title: str
    audio_url: str
    published: datetime | None
    duration: float | None


@dataclass(frozen=True)
class DownloadResult:
    title: str
    show: str
    episode_id: str
    source_url: str
    feed_url: str
    audio_url: str
    output_path: str
    duration: float | None


class SpotifyDownloadError(RuntimeError):
    pass


def sanitize_title(title: str, fallback: str = "spotify-episode") -> str:
    value = INVALID_TITLE_CHARS.sub("", title).strip()
    return value or fallback


def classify_spotify_url(url: str) -> SpotifyUrl:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host != "open.spotify.com":
        raise ValueError("Only open.spotify.com episode URLs are supported.")

    # Links can carry a locale prefix (/intl-zh/episode/...) or come from the embed player (/embed/episode/...).
    match = re.match(r"^(?:/intl-[a-z-]+)?(?:/embed)?/episode/([^/?#]+)", parsed.path, re.IGNORECASE)
    if not match or not EPISODE_ID_PATTERN.match(match.group(1)):
        raise ValueError("Only concrete Spotify podcast episode URLs are supported, like https://open.spotify.com/episode/<id>.")

    episode_id = match.group(1)
    return SpotifyUrl(url=f"https://open.spotify.com/episode/{episode_id}", episode_id=episode_id)


def fetch(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=60) as response:
        return response.read()


def parse_embed_page(html: str, episode_id: str) -> SpotifyEpisode:
    match = NEXT_DATA_PATTERN.search(html)
    if not match:
        raise SpotifyDownloadError("Could not read episode data from the Spotify embed page.")
    try:
        entity = json.loads(match.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise SpotifyDownloadError("Spotify did not return data for this episode. Check that the link is correct.") from error
    if entity.get("type") != "episode":
        raise SpotifyDownloadError("The Spotify link is not a podcast episode.")

    duration_ms = entity.get("duration")
    return SpotifyEpisode(
        episode_id=episode_id,
        title=str(entity.get("title") or entity.get("name") or ""),
        show=str(entity.get("subtitle") or ""),
        release_date=str((entity.get("releaseDate") or {}).get("isoString") or ""),
        duration=duration_ms / 1000 if isinstance(duration_ms, (int, float)) else None,
    )


def normalize(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.lower())


def find_feed_urls(show: str) -> list[str]:
    """Feeds from the Apple Podcasts search, shows with the exact same name first."""
    query = f"https://itunes.apple.com/search?media=podcast&entity=podcast&limit={SEARCH_LIMIT}&term={quote_plus(show)}"
    results = json.loads(fetch(query)).get("results", [])
    feeds = [r for r in results if r.get("feedUrl")]
    feeds.sort(key=lambda r: normalize(str(r.get("collectionName", ""))) != normalize(show))
    return [str(r["feedUrl"]) for r in feeds]


def parse_duration(value: str | None) -> float | None:
    """itunes:duration is either seconds or [hh:]mm:ss."""
    if not value:
        return None
    try:
        seconds = 0.0
        for part in value.strip().split(":"):
            seconds = seconds * 60 + float(part)
        return seconds
    except ValueError:
        return None


def parse_feed(xml: bytes) -> list[FeedEpisode]:
    episodes = []
    for item in ET.fromstring(xml).iter("item"):
        enclosure = item.find("enclosure")
        if enclosure is None or not enclosure.get("url"):
            continue
        published = None
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (TypeError, ValueError):
            pass
        episodes.append(
            FeedEpisode(
                title=(item.findtext("title") or "").strip(),
                audio_url=str(enclosure.get("url")),
                published=published,
                duration=parse_duration(item.findtext(f"{ITUNES_NS}duration")),
            )
        )
    return episodes


def match_episode(episode: SpotifyEpisode, candidates: list[FeedEpisode]) -> FeedEpisode | None:
    """Same title first. Otherwise the episode released the same day with about the same length."""
    title = normalize(episode.title)
    for candidate in candidates:
        if normalize(candidate.title) == title:
            return candidate

    released = episode.release_date[:10]
    for candidate in candidates:
        same_day = candidate.published is not None and candidate.published.date().isoformat() == released
        similar_length = (
            episode.duration is not None
            and candidate.duration is not None
            and abs(candidate.duration - episode.duration) <= DURATION_TOLERANCE_SECONDS
        )
        if released and same_day and similar_length:
            return candidate
    return None


def audio_suffix(url: str, content_type: str) -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in AUDIO_SUFFIXES:
        return suffix
    return CONTENT_TYPE_SUFFIXES.get(content_type.split(";")[0].strip().lower(), ".mp3")


def download_audio(url: str, output_dir: Path, safe_title: str) -> Path:
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=60) as response:
        output_path = output_dir / f"{safe_title}{audio_suffix(response.geturl(), response.headers.get('Content-Type', ''))}"
        partial_path = output_path.with_name(output_path.name + ".part")
        with partial_path.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    partial_path.replace(output_path)
    return output_path


def download_spotify_episode(url: str, output_root: Path, feed_url: str | None = None) -> DownloadResult:
    parsed = classify_spotify_url(url)
    html = fetch(f"https://open.spotify.com/embed/episode/{parsed.episode_id}").decode("utf-8", errors="replace")
    episode = parse_embed_page(html, parsed.episode_id)
    if not episode.title:
        raise SpotifyDownloadError("Spotify did not return a title for this episode.")

    feed_urls = [feed_url] if feed_url else find_feed_urls(episode.show)
    if not feed_urls:
        raise SpotifyDownloadError(
            f"Could not find a public RSS feed for {episode.show!r}. It may be Spotify-only. "
            "If you know the feed URL, pass it with --feed."
        )

    match: FeedEpisode | None = None
    for candidate_feed in feed_urls:
        match = match_episode(episode, parse_feed(fetch(candidate_feed)))
        if match:
            feed_url = candidate_feed
            break
    if match is None or feed_url is None:
        raise SpotifyDownloadError(
            f"Could not find {episode.title!r} in the public feed for {episode.show!r}. "
            "It may be Spotify-only, or the feed uses another title. Pass the feed URL with --feed to try another feed."
        )

    safe_title = sanitize_title(episode.title, parsed.episode_id)
    output_dir = output_root.expanduser().resolve() / safe_title
    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {episode.show}: {episode.title}")
    output_path = download_audio(match.audio_url, output_dir, safe_title)

    result = DownloadResult(
        title=episode.title,
        show=episode.show,
        episode_id=parsed.episode_id,
        source_url=parsed.url,
        feed_url=feed_url,
        audio_url=match.audio_url,
        output_path=str(output_path),
        duration=episode.duration or match.duration,
    )
    (output_dir / "spotify.json").write_text(json.dumps(asdict(result), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download a Spotify podcast episode from the show's public RSS feed.")
    parser.add_argument("url", help="Spotify episode URL, like https://open.spotify.com/episode/<id>.")
    parser.add_argument("--output-root", type=Path, default=Path.cwd(), help="Output root. Default: current directory.")
    parser.add_argument("--feed", default=None, help="The show's RSS feed URL, if the automatic lookup cannot find it.")
    argv = sys.argv[1:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    try:
        result = download_spotify_episode(args.url, args.output_root, args.feed)
    except (SpotifyDownloadError, ValueError, OSError, ET.ParseError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {result.output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

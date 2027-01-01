import asyncio
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from backend.app.config import settings
from backend.app.services.http_clients import get_search_client, get_telemetry_client
from backend.app.services.url_safety import (
    has_control_chars,
    is_prowlarr_origin,
    is_valid_magnet_uri,
    validate_download_url,
)

logger = logging.getLogger(__name__)

_BRACKET_TAG_RE = re.compile(r"\[[^\]]*\]")
_EPISODE_TAIL_RE = re.compile(
    r"(?:^|\s)(?:"
    r"s\d{1,2}(?:e\d{1,3}(?:[-e]\d{1,3})*)?"
    r"|\d{1,2}x\d{2}"
    r"|season\s+\d+"
    r"|complete\s+series"
    r"|(?:19|20)\d{2}\s+\d{2}\s+\d{2}"
    r")\b.*$",
    re.IGNORECASE,
)
_RELEASE_TAIL_RE = re.compile(
    r"(?:^|\s)(?:"
    r"2160p|1080p|720p|480p|576p|4k|uhd|fhd|remux|blu-?ray|bdrip|brrip|"
    r"web-?dl|webdl|webrip|hdtv|dvdrip|hdrip|hdcam|camrip|telesync|"
    r"x264|x265|h\.?\s*264|h\.?\s*265|hevc|avc|av1|xvid|10bit|"
    r"hdr10?\+?|dovi|dolby\s+vision|atmos|truehd|dts-?hd|dtshd|ddp?\d(?:\s*\d)?|aac|ac3|eac3|flac|"
    r"remastered|proper|repack|internal|multi|dual|mp4|mkv|avi"
    r")\b.*$",
    re.IGNORECASE,
)
_PAREN_YEAR_RE = re.compile(r"\s*\(((?:19|20)\d{2})\)")
_TRAILING_YEAR_RE = re.compile(r"\s+((?:19|20)\d{2})$")


def _clean_release_title(title: str) -> tuple[str, int | None]:
    """Extract a clean media title (and optional trailing year) from a scene release name."""
    cleaned = _BRACKET_TAG_RE.sub(" ", title or "")
    cleaned = _PAREN_YEAR_RE.sub(r" \1", cleaned)
    cleaned = re.sub(r"[._]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    cleaned = _EPISODE_TAIL_RE.sub("", cleaned).strip()
    cleaned = _RELEASE_TAIL_RE.sub("", cleaned).strip()
    cleaned = re.sub(r"[\s\-]+$", "", cleaned).strip()

    extracted_year: int | None = None
    year_match = _TRAILING_YEAR_RE.search(cleaned)
    if year_match:
        extracted_year = int(year_match.group(1))

    return cleaned, extracted_year


def _build_lookup_candidates(
    title: str,
    is_sonarr: bool = False,
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
) -> tuple[list[str], int | None]:
    """Return ordered, deduplicated *arr lookup terms and any extracted release year."""
    candidates: list[str] = []
    if is_sonarr and tvdb_id:
        candidates.append(f"tvdb:{int(tvdb_id)}")
    elif not is_sonarr and tmdb_id:
        candidates.append(f"tmdb:{int(tmdb_id)}")

    cleaned, extracted_year = _clean_release_title(title)
    if cleaned:
        candidates.append(cleaned)
        no_year = _TRAILING_YEAR_RE.sub("", cleaned).strip()
        if no_year and no_year != cleaned:
            candidates.append(no_year)

    if title and title not in candidates:
        candidates.append(title)

    return list(dict.fromkeys(candidates)), extracted_year


_TMDB_POSTER_RE = re.compile(
    r"^https://image\.tmdb\.org/t/p/[^/]+/([A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp))$", re.IGNORECASE
)


def iso_to_epoch(value: Any) -> float:
    """Convert an ISO-8601 timestamp to Unix seconds; dates before 1970 and invalid values return 0.0."""
    if not isinstance(value, str):
        return 0.0
    raw = value.strip()
    if not raw:
        return 0.0
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        ts = dt.timestamp()
    except TypeError, ValueError, OverflowError:
        return 0.0
    return ts if ts >= 0 else 0.0


def tmdb_poster_proxy_url(images: Any) -> str | None:
    """Map an *arr ``images`` list to the same-origin TMDB poster proxy URL, or None.

    Radarr reports poster ``remoteUrl`` values on image.tmdb.org; the browser loads
    them through ``/api/media/preview/img`` so no third-party host is contacted.
    """
    if not isinstance(images, list):
        return None
    for img in images:
        if not isinstance(img, dict) or str(img.get("coverType") or "").lower() != "poster":
            continue
        match = _TMDB_POSTER_RE.match(str(img.get("remoteUrl") or "").strip())
        if match:
            return f"/api/media/preview/img/{match.group(1)}?size=w342"
    return None


def _rejection_messages(row: dict[str, Any]) -> list[str]:
    """Rejection texts from a v3 (strings) or v5 (`{message}` objects) release resource."""
    out: list[str] = []
    for rej in row.get("rejections") or []:
        text = rej.get("message") if isinstance(rej, dict) else rej
        if isinstance(text, str) and text.strip():
            out.append(text.strip())
    return out


_PROWLARR_ORIGIN_CACHE_TTL_SECONDS = 300.0
_PROWLARR_ORIGIN_NEG_CACHE_TTL_SECONDS = 30.0
_TUNNEL_ONLY_HOSTS = frozenset({"seedbox-tunnel"})


def _parse_origin_and_prefix(raw: str) -> tuple[str, int, str] | None:
    """Return (origin, effective_port, normalized_path_prefix) for a clean http(s) URL, or None."""
    text = (raw or "").strip()
    if not text or has_control_chars(text):
        return None
    try:
        parsed = urlsplit(text)
        scheme = (parsed.scheme or "").lower()
        if scheme not in ("http", "https"):
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        host = (parsed.hostname or "").rstrip(".").lower()
        if not host:
            return None
        port = int(parsed.port) if parsed.port is not None else (443 if scheme == "https" else 80)
        netloc = parsed.netloc
        path_prefix = (parsed.path or "").rstrip("/")
        return f"{scheme}://{netloc}", port, path_prefix
    except ValueError:
        return None


def _rewrite_url_origin(raw_url: str, target_origin: str) -> str:
    """Replace only scheme and netloc of raw_url with target_origin, preserving path, query, and fragment."""
    src = urlsplit(raw_url)
    dst = urlsplit(target_origin)
    return urlunsplit((dst.scheme, dst.netloc, src.path, src.query, src.fragment))


def _pick_prowlarr_origin_from_indexers(indexers: Any, prowlarr_url: str) -> str | None:
    """Find the most common Prowlarr-synced indexer origin from an *arr /api/v3/indexer payload."""
    if not isinstance(indexers, list):
        return None
    p_info = _parse_origin_and_prefix(prowlarr_url)
    if not p_info:
        return None
    _, p_port, p_prefix = p_info
    counts: Counter[str] = Counter()
    for idx in indexers:
        if not isinstance(idx, dict):
            continue
        fields = idx.get("fields")
        if not isinstance(fields, list):
            continue
        for field in fields:
            if not isinstance(field, dict) or field.get("name") != "baseUrl":
                continue
            val = field.get("value")
            if not isinstance(val, str):
                continue
            parsed = _parse_origin_and_prefix(val)
            if not parsed:
                continue
            origin, port, path = parsed
            if port != p_port:
                continue
            if p_prefix and not (path == p_prefix or path.startswith(f"{p_prefix}/")):
                continue
            counts[origin] += 1
    if not counts:
        return None
    return counts.most_common(1)[0][0]


def _push_decision(res: Any) -> tuple[bool, str | None]:
    """Read a `/release/push` response: (accepted, reason when not accepted).

    A temporarily rejected release (delay profile) counts as accepted: the *arr
    app keeps it pending and grabs it later.
    """
    try:
        body = res.json()
    except Exception:
        body = None

    if res.status_code not in (200, 201):
        detail = ""
        rows = body if isinstance(body, list) else [body] if isinstance(body, dict) else []
        for row in rows:
            if isinstance(row, dict):
                detail = str(row.get("errorMessage") or row.get("message") or "").strip()
                if detail:
                    break
        return False, (detail or f"HTTP {res.status_code}")[:200]

    rows = body if isinstance(body, list) else [body] if isinstance(body, dict) else []
    for row in rows:
        if not isinstance(row, dict):
            continue
        nested = row.get("decision")
        decision: dict[str, Any] = nested if isinstance(nested, dict) else row
        if decision.get("temporarilyRejected"):
            continue
        if decision.get("approved") is False or decision.get("rejected") is True:
            messages = _rejection_messages(decision)
            return False, ("; ".join(messages) or "The release was rejected.")[:300]
    return True, None


class ArrClient:
    def __init__(
        self,
        service_name: str,
        base_url: str = "",
        api_key: str = "",
        root_folder: str = "",
        *,
        settings_prefix: str | None = None,
    ):
        self.name = service_name
        self._settings_prefix = settings_prefix
        self._static_base_url = base_url.rstrip("/")
        self._static_api_key = api_key
        self._static_root_folder = root_folder
        self._prowlarr_origin_cache: tuple[tuple[str, str, str], float, str | None] | None = None

    @property
    def base_url(self) -> str:
        if self._settings_prefix:
            return str(getattr(settings, f"{self._settings_prefix}_URL", "") or "").rstrip("/")
        return self._static_base_url

    @base_url.setter
    def base_url(self, value: str) -> None:
        if self._settings_prefix:
            setattr(settings, f"{self._settings_prefix}_URL", value)
        else:
            self._static_base_url = value.rstrip("/")

    @property
    def api_key(self) -> str:
        if self._settings_prefix:
            return str(getattr(settings, f"{self._settings_prefix}_API_KEY", "") or "")
        return self._static_api_key

    @api_key.setter
    def api_key(self, value: str) -> None:
        if self._settings_prefix:
            setattr(settings, f"{self._settings_prefix}_API_KEY", value)
        else:
            self._static_api_key = value

    @property
    def root_folder(self) -> str:
        if self._settings_prefix:
            return str(getattr(settings, f"{self._settings_prefix}_ROOT_FOLDER", "") or "")
        return self._static_root_folder

    @root_folder.setter
    def root_folder(self, value: str) -> None:
        if self._settings_prefix:
            setattr(settings, f"{self._settings_prefix}_ROOT_FOLDER", value)
        else:
            self._static_root_folder = value

    def _get_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        return headers

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    async def check_health(self) -> tuple[bool, str | None, int | None]:
        if not self.base_url or not self.api_key:
            return False, "Not Configured", None
        try:
            client = get_telemetry_client()
            res = await client.get(
                self._url("/api/v3/system/status"),
                headers=self._get_headers(),
                timeout=1.5,
            )
            if res.status_code == 200:
                data = res.json()
                version = data.get("version", "Connected")
                return True, version, 200
            return False, None, res.status_code
        except Exception:
            return False, None, None

    async def _fetch_series_episode_file_path(self, client: Any, series_id: Any) -> str:
        """Return the first available episodeFile.path for a Sonarr/Whisparr-v2 series."""
        try:
            res = await client.get(
                self._url("/api/v3/episodefile"),
                headers=self._get_headers(),
                params={"seriesId": series_id},
                timeout=3.0,
            )
            if res.status_code == 200:
                files = res.json() or []
                for f in files:
                    if isinstance(f, dict) and f.get("path"):
                        return str(f["path"])
        except Exception as exc:
            logger.debug("%s series episode file lookup failed: %s", self.name, exc)
        return ""

    async def fetch_library_titles_with_status(
        self,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Returns (reachable_ok, library_items) without masking offline errors as empty libraries."""
        if not self.api_key or not self.base_url:
            return False, []
        is_sonarr = self.name.lower() == "sonarr"
        endpoints = ["/api/v3/series"] if is_sonarr else ["/api/v3/movie", "/api/v3/series"]
        try:
            client = get_search_client()
            res = None
            used_series = False
            for ep in endpoints:
                res = await client.get(self._url(ep), headers=self._get_headers(), timeout=5.0)
                if res.status_code == 200:
                    used_series = ep.endswith("/series")
                    break
                if res.status_code != 404:
                    break
            if res is not None and res.status_code == 200:
                items = res.json() or []
                series_path_map: dict[Any, str] = {}
                if used_series:
                    series_ids_needed = [
                        it.get("id")
                        for it in items
                        if int((it.get("statistics") or {}).get("episodeFileCount") or 0) > 0
                        and it.get("id") is not None
                    ]
                    if series_ids_needed:
                        sem = asyncio.Semaphore(6)

                        async def _get_ep_path(series_id: Any) -> str:
                            async with sem:
                                return await self._fetch_series_episode_file_path(client, series_id)

                        fetched_paths = await asyncio.gather(
                            *(_get_ep_path(sid) for sid in series_ids_needed),
                            return_exceptions=True,
                        )
                        series_path_map = {
                            sid: (p if isinstance(p, str) else "")
                            for sid, p in zip(series_ids_needed, fetched_paths, strict=True)
                        }

                results = []
                is_whisparr = self.name.lower() == "whisparr"
                for it in items:
                    if used_series:
                        stats = it.get("statistics") or {}
                        ep_count = int(stats.get("episodeFileCount") or 0)
                        episode_count = ep_count if ep_count > 0 else int(stats.get("totalEpisodeCount") or 0)
                        added_at = iso_to_epoch(it.get("added"))
                        file_path = series_path_map.get(it.get("id"), "") if ep_count > 0 else ""
                        has_file = bool(ep_count > 0 or file_path)
                        size_bytes = int(stats.get("sizeOnDisk") or it.get("sizeOnDisk") or 0)
                    else:
                        movie_file = it.get("movieFile") or {}
                        episode_count = 0
                        added_at = iso_to_epoch(movie_file.get("dateAdded")) or iso_to_epoch(it.get("added"))
                        file_path = str(movie_file.get("path") or "")
                        has_file = bool(it.get("hasFile") or file_path)
                        size_bytes = int(it.get("sizeOnDisk") or movie_file.get("size") or 0)
                    tmdb_id = 0 if is_whisparr else int(it.get("tmdbId") or 0)
                    results.append(
                        {
                            "title": it.get("title", ""),
                            "clean_title": it.get("cleanTitle", ""),
                            "year": it.get("year", 0),
                            "id": it.get("id"),
                            "has_file": has_file,
                            "monitored": it.get("monitored", True),
                            "file_path": file_path,
                            "size_bytes": size_bytes,
                            "added_at": added_at,
                            "episode_count": episode_count,
                            "tmdb_id": tmdb_id,
                            "poster_url": (None if is_whisparr else tmdb_poster_proxy_url(it.get("images"))),
                        }
                    )
                return True, results
        except Exception as exc:
            logger.debug("%s library fetch failed: %s", self.name, exc)
        return False, []

    async def fetch_item_file_path(self, external_id: int) -> str:
        """Fetch the concrete media file path for a Radarr/Whisparr/Sonarr item on demand."""
        if not self.api_key or not self.base_url:
            return ""
        client = get_search_client()
        svc = self.name.lower()
        if svc != "sonarr":
            try:
                res = await client.get(
                    self._url(f"/api/v3/movie/{external_id}"),
                    headers=self._get_headers(),
                    timeout=4.0,
                )
                if res.status_code == 200:
                    data = res.json() or {}
                    fp = str((data.get("movieFile") or {}).get("path") or "")
                    if fp:
                        return fp
            except Exception as exc:
                logger.debug("%s movie lookup %s failed: %s", self.name, external_id, exc)
        # Sonarr or Whisparr v2 series/episodefile mode
        try:
            res_ep = await client.get(
                self._url(f"/api/v3/episodefile/{external_id}"),
                headers=self._get_headers(),
                timeout=4.0,
            )
            if res_ep.status_code == 200:
                fp = str((res_ep.json() or {}).get("path") or "")
                if fp:
                    return fp
        except Exception as exc:
            logger.debug("%s episodefile lookup %s failed: %s", self.name, external_id, exc)
        return await self._fetch_series_episode_file_path(client, external_id)

    async def fetch_series_episodes(self, series_id: int) -> list[dict[str, Any]]:
        """Fetch all episodes (with embedded episodeFile metadata) for a Sonarr series."""
        if not self.api_key or not self.base_url or self.name.lower() != "sonarr":
            return []
        try:
            client = get_search_client()
            res = await client.get(
                self._url("/api/v3/episode"),
                headers=self._get_headers(),
                params={"seriesId": int(series_id), "includeEpisodeFile": "true"},
                timeout=6.0,
            )
            if res.status_code == 200 and isinstance(res.json(), list):
                return list(res.json())
        except Exception as exc:
            logger.debug("%s episode list %s failed: %s", self.name, series_id, exc)
        return []

    async def fetch_episode_by_id(self, episode_id: int) -> dict[str, Any] | None:
        """Fetch a single Sonarr episode with its episodeFile and series title."""
        if not self.api_key or not self.base_url or self.name.lower() != "sonarr":
            return None
        try:
            client = get_search_client()
            res = await client.get(
                self._url(f"/api/v3/episode/{int(episode_id)}"),
                headers=self._get_headers(),
                params={"includeEpisodeFile": "true", "includeSeries": "true"},
                timeout=4.0,
            )
            if res.status_code == 200 and isinstance(res.json(), dict):
                return dict(res.json())
        except Exception as exc:
            logger.debug("%s episode %s failed: %s", self.name, episode_id, exc)
        return None

    async def get_library_titles(self) -> list[dict[str, Any]]:
        """Returns existing library items (title, year, id, hasFile)."""
        _, items = await self.fetch_library_titles_with_status()
        return items

    async def lookup(self, term: str) -> list[dict[str, Any]]:
        """Performs metadata lookup for title."""
        endpoint = "/api/v3/series/lookup" if self.name.lower() == "sonarr" else "/api/v3/movie/lookup"
        try:
            client = get_search_client()
            res = await client.get(
                self._url(endpoint),
                headers=self._get_headers(),
                params={"term": term},
                timeout=6.0,
            )
            if res.status_code == 200:
                payload = res.json()
                return list(payload) if isinstance(payload, list) else []
        except Exception as exc:
            logger.debug("%s metadata lookup %r failed: %s", self.name, term, exc)
        return []

    async def add_and_monitor(
        self,
        title: str,
        year: int | None = None,
        tmdb_id: int | None = None,
        tvdb_id: int | None = None,
        download_url: str | None = None,
        protocol: str = "torrent",
    ) -> tuple[bool, str]:
        """Adds and monitors title in *arr, triggering search or release grab."""
        if not self.api_key:
            return False, f"{self.name} API key not configured"

        is_sonarr = self.name.lower() == "sonarr"
        candidates, extracted_year = _build_lookup_candidates(
            title,
            is_sonarr=is_sonarr,
            tmdb_id=tmdb_id,
            tvdb_id=tvdb_id,
        )

        # Lookup cleaned title (or external ID) first to obtain canonical metadata
        lookup_results: list[dict[str, Any]] = []
        for term in candidates:
            lookup_results = await self.lookup(term)
            if lookup_results:
                break
        if not lookup_results:
            return False, f"Could not find metadata for '{title}' in {self.name}"

        expected_year = year or extracted_year
        item = next(
            (r for r in lookup_results if expected_year and r.get("year") == expected_year),
            lookup_results[0],
        )
        # Already in the library (monitored or not): adding it again would fail,
        # so push this release and report what the *arr app decided.
        if (item.get("id") or 0) > 0:
            if download_url:
                pushed, reason = await self.push_release_with_reason(title, download_url, protocol)
                if not pushed:
                    return False, f"{self.name} did not take this release: {reason}"
                return True, f"Already in {self.name}; {self.name} accepted the release and is downloading it."
            return True, f"'{title}' is already in {self.name} library."

        endpoint = "/api/v3/series" if is_sonarr else "/api/v3/movie"

        payload: dict[str, Any] = {
            "title": item.get("title", title),
            "qualityProfileId": 1,
            "rootFolderPath": self.root_folder,
            "monitored": True,
        }

        # When pushing an explicit release, avoid racing *arr auto-search against it.
        if is_sonarr:
            payload.update(
                {
                    "tvdbId": tvdb_id or item.get("tvdbId"),
                    "titleSlug": item.get("titleSlug"),
                    "images": item.get("images", []),
                    "seasons": item.get("seasons", []),
                    "addOptions": {"searchForMissingEpisodes": not bool(download_url)},
                }
            )
        else:
            payload.update(
                {
                    "tmdbId": tmdb_id or item.get("tmdbId"),
                    "year": year or item.get("year"),
                    "titleSlug": item.get("titleSlug"),
                    "images": item.get("images", []),
                    "addOptions": {"searchForMovie": not bool(download_url)},
                }
            )

        try:
            client = get_search_client()
            res = await client.post(
                self._url(endpoint),
                headers=self._get_headers(),
                json=payload,
                timeout=8.0,
            )
            if res.status_code in (200, 201):
                # Also push the chosen release. The title is added either way, so a
                # rejection is reported in the message rather than as a failure.
                if download_url:
                    pushed, reason = await self.push_release_with_reason(title, download_url, protocol)
                    if not pushed:
                        added_id: int | None = None
                        try:
                            body = res.json()
                            if isinstance(body, dict) and isinstance(body.get("id"), int):
                                added_id = body["id"]
                        except Exception:
                            added_id = None
                        if added_id:
                            await self.trigger_search(media_id=added_id)
                        return (
                            True,
                            f"Added to {self.name}, but it did not take this release ({reason}). "
                            f"{self.name} will search for another one.",
                        )
                return (
                    True,
                    f"Successfully added and monitored in {self.name} (Destination: {self.root_folder})",
                )
            error_detail = res.text[:200]
            return False, f"Failed adding to {self.name}: {error_detail}"
        except Exception as e:
            return False, f"Error communicating with {self.name}: {e!s}"

    async def get_queue(self, page_size: int = 100) -> list[dict[str, Any]]:
        """Fetch active *arr queue records including tracked download status messages."""
        if not self.api_key or not self.base_url:
            return []
        try:
            client = get_telemetry_client()
            res = await client.get(
                self._url("/api/v3/queue"),
                headers=self._get_headers(),
                params={
                    "page": 1,
                    "pageSize": int(page_size),
                    "includeUnknownMovieItems": "true",
                    "includeUnknownSeriesItems": "true",
                },
                timeout=4.0,
            )
            if res.status_code == 200:
                payload = res.json()
                return list(payload.get("records") or []) if isinstance(payload, dict) else list(payload or [])
        except Exception as exc:
            logger.debug("%s queue lookup failed: %s", self.name, exc)
        return []

    async def delete_queue_item(
        self,
        queue_id: int,
        remove_from_client: bool = True,
        blocklist: bool = True,
    ) -> tuple[bool, str | None]:
        """Remove a stalled/failed queue entry and optionally blocklist its release."""
        if not self.api_key or not self.base_url:
            return False, f"{self.name} API key not configured"
        try:
            client = get_search_client()
            res = await client.delete(
                self._url(f"/api/v3/queue/{int(queue_id)}"),
                headers=self._get_headers(),
                params={
                    "removeFromClient": str(bool(remove_from_client)).lower(),
                    "blocklist": str(bool(blocklist)).lower(),
                },
                timeout=6.0,
            )
            if res.status_code in (200, 202, 204):
                return True, None
            return False, f"{self.name} queue delete returned HTTP {res.status_code}"
        except Exception as exc:
            return False, f"{self.name} queue delete failed: {exc}"

    async def trigger_search(
        self,
        media_id: int | None = None,
        episode_ids: list[int] | None = None,
    ) -> tuple[bool, str | None]:
        """Trigger a replacement *arr search command after blacklisting a bad queue entry."""
        if not self.api_key or not self.base_url:
            return False, f"{self.name} API key not configured"
        svc = self.name.lower()
        if svc == "sonarr":
            if episode_ids:
                cmd: dict[str, Any] = {
                    "name": "EpisodeSearch",
                    "episodeIds": [int(e) for e in episode_ids],
                }
            elif media_id:
                cmd = {"name": "SeriesSearch", "seriesId": int(media_id)}
            else:
                cmd = {"name": "MissingEpisodeSearch"}
        else:
            cmd = {"name": "MoviesSearch", "movieIds": [int(media_id)]} if media_id else {"name": "MissingMoviesSearch"}
        try:
            client = get_search_client()
            res = await client.post(
                self._url("/api/v3/command"),
                headers=self._get_headers(),
                json=cmd,
                timeout=6.0,
            )
            if res.status_code in (200, 201, 202):
                return True, None
            return False, f"{self.name} command returned HTTP {res.status_code}"
        except Exception as exc:
            return False, f"{self.name} search command failed: {exc}"

    async def push_release(self, title: str, download_url: str, protocol: str = "torrent") -> bool:
        """Pushes release to *arr /api/v3/release/push to trigger download client and hardlinks."""
        ok, _reason = await self.push_release_with_reason(title, download_url, protocol)
        return ok

    async def _discover_prowlarr_arr_origin(self) -> str | None:
        """Resolve the Prowlarr origin reachable from this *arr instance via config or /api/v3/indexer."""
        configured = _parse_origin_and_prefix(settings.PROWLARR_ARR_URL)
        if configured:
            return configured[0]
        if not self.api_key or not self.base_url:
            return None

        cache_key = (self.base_url, settings.PROWLARR_URL, settings.PROWLARR_ARR_URL)
        now = time.monotonic()
        cached = self._prowlarr_origin_cache
        if cached and cached[0] == cache_key and now < cached[1]:
            return cached[2]

        origin: str | None = None
        try:
            client = get_search_client()
            res = await client.get(
                self._url("/api/v3/indexer"),
                headers=self._get_headers(),
                timeout=4.0,
            )
            if res.status_code == 200:
                origin = _pick_prowlarr_origin_from_indexers(res.json(), settings.PROWLARR_URL)
        except Exception as exc:
            logger.debug("%s indexer lookup for Prowlarr origin failed: %s", self.name, type(exc).__name__)

        ttl = _PROWLARR_ORIGIN_CACHE_TTL_SECONDS if origin else _PROWLARR_ORIGIN_NEG_CACHE_TTL_SECONDS
        self._prowlarr_origin_cache = (cache_key, now + ttl, origin)
        return origin

    async def _prepare_push_url(self, clean_url: str) -> tuple[str | None, str | None]:
        """Validate download_url and rewrite tunnel-only Prowlarr URLs to an *arr-reachable origin."""
        if is_valid_magnet_uri(clean_url):
            return clean_url, None
        ok_url, unsafe_reason = await validate_download_url(clean_url, allow_prowlarr=True)
        if not ok_url:
            logger.warning(
                "Blocked unsafe download_url before %s release/push: %s",
                self.name,
                unsafe_reason,
            )
            return None, "Download link was blocked as unsafe."
        if is_prowlarr_origin(clean_url):
            configured = _parse_origin_and_prefix(settings.PROWLARR_ARR_URL)
            if configured:
                return _rewrite_url_origin(clean_url, configured[0]), None
            host = (urlsplit(clean_url).hostname or "").rstrip(".").lower()
            if host in _TUNNEL_ONLY_HOSTS:
                discovered = await self._discover_prowlarr_arr_origin()
                if not discovered:
                    logger.warning(
                        "%s cannot resolve tunnel host %s and no Prowlarr indexer origin was found.",
                        self.name,
                        host,
                    )
                    return (
                        None,
                        f"{self.name} cannot reach the internal Prowlarr tunnel URL. "
                        "Set PROWLARR_ARR_URL or use Direct to qBittorrent.",
                    )
                return _rewrite_url_origin(clean_url, discovered), None
        return clean_url, None

    async def push_release_with_reason(
        self, title: str, download_url: str, protocol: str = "torrent"
    ) -> tuple[bool, str | None]:
        """Pushes a release and reports whether the *arr app actually accepted it.

        `/release/push` answers HTTP 200 even when the decision engine rejects the
        release (wrong quality, existing file meets cutoff, unknown episode, ...):
        the rejection is only in the body (`approved: false`, `rejections`).
        """
        clean_url = (download_url or "").strip()
        if not clean_url or has_control_chars(clean_url):
            return False, "No usable download link."
        push_url, prep_error = await self._prepare_push_url(clean_url)
        if not push_url:
            return False, prep_error
        try:
            client = get_search_client()
            res = await client.post(
                self._url("/api/v3/release/push"),
                headers=self._get_headers(),
                json={
                    "title": title,
                    "downloadUrl": push_url,
                    "protocol": protocol,
                    "publishDate": "2026-01-01T00:00:00Z",
                },
                timeout=6.0,
            )
        except Exception as exc:
            logger.warning("%s release/push failed: %s", self.name, type(exc).__name__)
            return False, f"{self.name} could not be reached."
        accepted, push_reason = _push_decision(res)
        if not accepted:
            logger.warning("%s release/push not accepted: %s", self.name, push_reason)
        return accepted, push_reason


radarr_client = ArrClient("Radarr", settings_prefix="RADARR")
sonarr_client = ArrClient("Sonarr", settings_prefix="SONARR")
whisparr_client = ArrClient("Whisparr", settings_prefix="WHISPARR")

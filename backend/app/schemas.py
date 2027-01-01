from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


# Auth & Vault
class RegisterRequest(BaseModel):
    username: str
    email: str
    password: str
    invite_code: str | None = None


class AuthConfigResponse(BaseModel):
    allow_registration: bool
    invite_required: bool
    vault_timeout_minutes: int
    require_email_verification: bool = False


class VerificationSentResponse(BaseModel):
    status: str = "verification_sent"
    email: str
    message: str


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=512)


class ResendVerificationRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=512)
    new_password: str = Field(..., min_length=1, max_length=256)


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    role: str
    is_active: bool
    created_at: datetime


class LoginRequest(BaseModel):
    username: str  # Accepts username or email
    password: str


class LoginResponse(BaseModel):
    success: bool
    username: str
    email: str | None = None
    role: str = "user"
    vault_unlocked: bool
    message: str


class VaultUnlockRequest(BaseModel):
    pin: str


class VaultStatusResponse(BaseModel):
    unlocked: bool
    expires_in_seconds: int = 0
    message: str


class PasskeyOptionsResponse(BaseModel):
    challenge_id: str
    options: dict[str, Any]


class PasskeyRegisterVerifyRequest(BaseModel):
    challenge_id: str = Field(..., min_length=8, max_length=256)
    credential: dict[str, Any]
    device_name: str = Field(default="Passkey", max_length=128)


class PasskeyAuthVerifyRequest(BaseModel):
    challenge_id: str = Field(..., min_length=8, max_length=256)
    credential: dict[str, Any]


class PasskeyInfo(BaseModel):
    id: int
    device_name: str
    transports: list[str] = Field(default_factory=list)
    sign_count: int = 0
    created_at: datetime
    last_used_at: datetime | None = None


class PasskeyListResponse(BaseModel):
    passkeys: list[PasskeyInfo] = Field(default_factory=list)


# Search & AI
class SearchRequest(BaseModel):
    query: str
    category: str = "All"  # All, Movies, TV Shows, Adult
    format_filter: str = "all"  # all, 2160p, 1080p, 720p, 480p, vr, mp4, hevc
    expand_format: bool = False  # Explicit "Find more <res>" upstream query expansion
    ai_smart_search: bool = False
    deep: bool = False
    limit: int = 100
    page: int = 1
    page_size: int = 20
    sort_by: str = "smart"  # smart, seeders, size_desc, size_asc, newest, resolution_desc


class QualityBadge(BaseModel):
    label: str
    color: str = "blue"  # green, blue, yellow, purple, gray


class SearchResultItem(BaseModel):
    guid: str
    title: str
    category: str
    category_id: int | None = None
    indexer: str
    sources: list[str] = Field(default_factory=list)
    best_source: str | None = None
    size: int
    size_formatted: str
    seeders: int
    leechers: int
    download_url: str | None = None
    magnet_url: str | None = None
    info_hash: str | None = None
    publish_date: str | None = None
    already_grabbed: bool = False
    can_grab: bool = True
    in_library: bool = False
    library_item_title: str | None = None
    library_item_id: str | None = None
    quality_score: int | None = None
    muuvies_score: float | None = None
    badges: list[QualityBadge] = Field(default_factory=list)
    ai_pick: bool = False
    ai_analysis: str | None = None
    preview_token: str | None = None
    res: str | None = None
    cached_seen_at: str | None = None
    cached_age_minutes: int | None = None
    # Parsed from the release name (services/release_parse.py); all optional and additive.
    resolution: str | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    is_pack: bool = False
    subtitle_langs: list[str] = Field(default_factory=list)
    show_key: str | None = None

    @model_validator(mode="after")
    def _fill_parsed_release_fields(self) -> SearchResultItem:
        from backend.app.services.release_parse import parse_release

        parsed = parse_release(self.title)
        if self.resolution is None:
            self.resolution = parsed.resolution
        if self.season is None:
            self.season = parsed.season
            self.episode = parsed.episode
            self.episode_end = parsed.episode_end
            self.is_pack = parsed.is_pack
            self.show_key = parsed.show_key or None
        if not self.subtitle_langs:
            self.subtitle_langs = list(parsed.subtitle_langs)
        return self


class SeriesSeasonGroup(BaseModel):
    season: int
    packs: list[SearchResultItem] = Field(default_factory=list)
    episodes: list[SearchResultItem] = Field(default_factory=list)


class SeriesGroup(BaseModel):
    show_key: str
    title: str
    best_resolution: str | None = None
    seasons: list[SeriesSeasonGroup] = Field(default_factory=list)
    total_releases: int = 0


class FilmGroup(BaseModel):
    film_key: str
    title: str
    year: int
    best_resolution: str | None = None
    total_releases: int = 0
    results: list[SearchResultItem] = Field(default_factory=list)


class SubtitleHitOut(BaseModel):
    file_id: int
    language: str
    release: str
    downloads: int = 0
    hearing_impaired: bool = False
    ai_translated: bool = False
    fps: float | None = None
    url: str


class SubtitleSearchResponse(BaseModel):
    enabled: bool
    hits: list[SubtitleHitOut] = Field(default_factory=list)


class LibrarySubtitleOut(BaseModel):
    file_id: int
    language: str
    release: str
    fps: float | None = None
    match: int = 0
    saved: bool = False
    # Present only for online hits that are not saved yet (needed to save them).
    token: str | None = None
    srt_url: str | None = None
    vtt_url: str | None = None


class LibrarySubtitlesResponse(BaseModel):
    enabled: bool
    file_name: str = ""
    saved: list[LibrarySubtitleOut] = Field(default_factory=list)
    hits: list[LibrarySubtitleOut] = Field(default_factory=list)
    online_error: bool = False
    daily_left: int | None = None
    # Season/episode the search used (from the request, else read from the file name), and how many results were
    # hidden because their release name does not contain the title.
    season: int | None = None
    episode: int | None = None
    hidden: int = 0


class LibrarySubtitleSaveIn(BaseModel):
    file_id: int = Field(ge=1)
    token: str = Field(max_length=120)
    language: str = Field(default="", max_length=20)
    release: str = Field(default="", max_length=300)
    fps: float | None = None


class AdultPreviewImage(BaseModel):
    id: str
    role: str


class AdultPreviewResponse(BaseModel):
    images: list[AdultPreviewImage] = Field(default_factory=list)
    source: str


class SmartRankingSummary(BaseModel):
    ai_active: bool
    query_intent: str | None = None
    recommended_guid: str | None = None
    recommended_title: str | None = None
    recommendation_reason: str | None = None
    model_used: str | None = None


class CuratorCandidateInput(BaseModel):
    guid: str
    title: str
    size: int = 0
    size_formatted: str = ""
    seeders: int = 0
    indexer: str = "Unknown"
    sources: list[str] = Field(default_factory=list)
    quality_score: int | None = None
    muuvies_score: float | None = None
    badges: list[QualityBadge] = Field(default_factory=list)
    in_library: bool = False


class CuratorRequest(BaseModel):
    query: str
    category: str = "All"
    format_filter: str = "all"
    candidates: list[CuratorCandidateInput] = Field(default_factory=list)


class CuratorResponse(BaseModel):
    ai_ranking: SmartRankingSummary | None = None
    ratings: dict[str, str] = Field(default_factory=dict)
    cached: bool = False


class SearchResponse(BaseModel):
    query: str
    category: str
    format_filter: str = "all"
    total_results: int
    page: int = 1
    page_size: int = 20
    total_pages: int = 1
    total_found: int = 0
    results: list[SearchResultItem]
    series_groups: list[SeriesGroup] = Field(default_factory=list)
    film_groups: list[FilmGroup] = Field(default_factory=list)
    ai_ranking: SmartRankingSummary | None = None
    vault_active: bool = False  # True if stealth mode active
    deep_active: bool = False
    partial: bool = False
    slow_indexers: list[str] = Field(default_factory=list)
    skipped_indexers: list[str] = Field(default_factory=list)
    duration_ms: int | None = None


class SearchSuggestionItem(BaseModel):
    title: str
    category: str = "Media"  # Movie, TV Series, History
    year: int | None = None
    source: str = "library"  # library, history, trending


class SearchSuggestionsResponse(BaseModel):
    query: str
    suggestions: list[SearchSuggestionItem]


# Grabbing
class QuickGrabRequest(BaseModel):
    title: str
    download_url: str | None = None
    magnet_url: str | None = None
    info_hash: str | None = None
    category: str = "Movies"  # Movies, TV Shows, adult
    indexer: str = "Unknown"
    size: int = 0
    # Watch while downloading: sequential download + first/last pieces first.
    stream: bool = False


class ArrMonitorRequest(BaseModel):
    title: str
    category: str = "Movies"  # Movies, TV Shows, adult
    indexer: str = "Unknown"
    size: int = 0
    guid: str | None = None
    download_url: str | None = None
    magnet_url: str | None = None
    info_hash: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    tvdb_id: int | None = None


class GrabResponse(BaseModel):
    success: bool
    target: str  # qbittorrent, radarr, sonarr, whisparr
    message: str
    info_hash: str | None = None
    history_id: int | None = None


class GrabHistoryItem(BaseModel):
    id: int
    title: str
    category: str
    indexer: str
    size: int
    size_formatted: str
    target: str
    status: str
    info_hash: str | None = None
    created_at: datetime


# Queue
class TorrentQueueItem(BaseModel):
    hash: str
    name: str
    size: int
    size_formatted: str
    progress: float  # 0.0 - 100.0
    download_speed: int
    upload_speed: int
    download_speed_formatted: str
    upload_speed_formatted: str
    eta_seconds: int
    eta_formatted: str
    state: str
    category: str
    seeds: int
    peers: int
    # Sequential + first/last-piece priority on: can be watched while downloading.
    streaming: bool = False
    # Set when the files look unsafe (a program posing as, or next to, a video).
    file_warning: str | None = None
    # Matched library/direct title metadata (additive).
    title_id: str | None = None
    title: str | None = None
    year: int | None = None
    poster_url: str | None = None
    colour: str | None = None


class QueueActionRequest(BaseModel):
    hashes: list[str]
    action: str  # pause, resume, delete
    delete_files: bool = False


# Telemetry
class ServiceStatus(BaseModel):
    name: str
    connected: bool
    status_code: int | None = None
    latency_ms: float | None = None
    version: str | None = None
    url: str
    launcher_url: str
    protected_by_vault: bool = False


class BackgroundLoopStatus(BaseModel):
    name: str
    running: bool = False
    last_success_at: str | None = None
    last_error_at: str | None = None
    last_error: str | None = None
    restart_count: int = 0
    consecutive_failures: int = 0


class TelemetryResponse(BaseModel):
    services: list[ServiceStatus]
    download_speed_bps: int
    upload_speed_bps: int
    download_speed_formatted: str
    upload_speed_formatted: str
    free_disk_space_bytes: int
    free_disk_space_formatted: str
    # Admin-only infra details; empty strings for everyone else.
    seedbox_host: str = ""
    jellyfin_web_url: str = ""
    vault_unlocked: bool
    active_torrents_count: int
    background_loops: dict[str, BackgroundLoopStatus] = Field(default_factory=dict)


# Settings
class SettingsUpdateRequest(BaseModel):
    gemini_api_key: str | None = None
    github_token: str | None = None
    ai_provider: str | None = None
    prowlarr_api_key: str | None = None
    radarr_api_key: str | None = None
    sonarr_api_key: str | None = None
    whisparr_api_key: str | None = None
    cross_seed_api_key: str | None = None
    qbittorrent_password: str | None = None
    vault_pin: str | None = None
    sentry_dsn: str | None = None


class SettingsResponse(BaseModel):
    ai_provider: str
    gemini_api_key_configured: bool
    gemini_model: str
    github_token_configured: bool
    github_model: str
    seedbox_host: str
    seedbox_user: str
    qbittorrent_configured: bool
    prowlarr_configured: bool
    radarr_configured: bool
    sonarr_configured: bool
    whisparr_configured: bool
    cross_seed_configured: bool
    vault_pin_configured: bool
    sentry_configured: bool = False


# Playback Progress
class PlaybackProgressUpdate(BaseModel):
    item_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(default="", max_length=512)
    position_seconds: float = Field(..., ge=0.0)
    duration_seconds: float = Field(default=0.0, ge=0.0)


class PlaybackProgressResponse(BaseModel):
    item_id: str
    title: str = ""
    position_seconds: float = 0.0
    duration_seconds: float = 0.0
    progress_pct: float = 0.0
    completed: bool = False
    updated_at: datetime | None = None


class PlaybackProgressListResponse(BaseModel):
    items: list[PlaybackProgressResponse]


class HealthCheckResponse(BaseModel):
    status: str
    db_ok: bool
    service: str


class StatusMessageResponse(BaseModel):
    status: str
    message: str


class SuccessMessageResponse(BaseModel):
    success: bool
    message: str


class AuthMeResponse(BaseModel):
    authenticated: bool
    username: str
    email: str
    role: str
    vault_unlocked: bool


class PasskeyDeleteResponse(BaseModel):
    success: bool
    deleted_id: int


class SettingsUpdateResponse(BaseModel):
    success: bool
    updated: list[str]


class QueueActionResponse(BaseModel):
    success: bool
    action: str
    count: int


class LibraryOverviewResponse(BaseModel):
    model_config = {"extra": "allow"}

    movies: list[dict[str, Any]] = Field(default_factory=list)
    shows: list[dict[str, Any]] = Field(default_factory=list)
    adult: list[dict[str, Any]] = Field(default_factory=list)
    total_movies: int = 0
    total_shows: int = 0
    total_adult: int = 0


class TitleCopy(BaseModel):
    play_id: str
    label: str | None = None
    season_number: int | None = None
    episode_number: int | None = None
    is_pack: bool = False
    resolution: str | None = None
    source: str | None = None
    size_bytes: int = 0
    state: Literal["ready", "downloading"]
    download_pct: int | None = None
    file_warning: str | None = None


class TitleEpisode(BaseModel):
    episode_id: int
    season_number: int
    episode_number: int
    title: str
    air_date: str | None = None
    has_file: bool = False
    play_id: str | None = None
    size_bytes: int = 0
    resolution: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    jellyfin_compatible: bool = True
    warning: str | None = None


class TitlePackFile(BaseModel):
    index: int
    name: str
    play_id: str
    size_bytes: int = 0
    complete: bool = False
    progress_pct: int = 0
    season_number: int | None = None
    episode_number: int | None = None


class TitleResponse(BaseModel):
    title_id: str
    kind: Literal["movie", "tv", "adult"]
    title: str
    year: int | None = None
    runtime_min: int | None = None
    director: str | None = None
    overview: str | None = None
    poster_url: str | None = None
    backdrop_url: str | None = None
    colour: str
    episode_count: int | None = None
    first_episode_only: bool = False
    added_at: float | None = None
    state: Literal["ready", "downloading", "missing"]
    download_pct: int | None = None
    play_id: str | None = None
    position_seconds: float = 0.0
    duration_seconds: float = 0.0
    completed: bool = False
    copies: list[TitleCopy] = Field(default_factory=list)
    episodes: list[TitleEpisode] = Field(default_factory=list)
    pack_files: list[TitlePackFile] = Field(default_factory=list)


class SearchLogItem(BaseModel):
    id: int
    query: str
    category: str
    result_count: int
    ai_used: bool
    created_at: datetime


class QbStreamModeResponse(BaseModel):
    hash: str
    streaming: bool
    progress: float


class StreamManifestResponse(BaseModel):
    item_id: str
    title: str
    resolution: str
    hdr_format: str | None = None
    dv_profile_notice: bool = False
    hls_configured: bool = False
    hls_url: str | None = None
    direct_url: str
    vlc_url: str | None = None
    mpv_url: str | None = None
    infuse_url: str | None = None
    mpv_command: str | None = None
    resume_seconds: float = 0.0
    duration_seconds: float = 0.0
    is_adult: bool = False
    downloading: bool = False
    streaming_mode: bool = False
    download_progress: float | None = None
    playable_progress: float | None = None
    subtitles_url: str | None = None


class SubtitleTrack(BaseModel):
    id: str
    label: str
    language: str | None = None
    source: Literal["file", "embedded"]
    sdh: bool = False
    forced: bool = False
    status: Literal["ready", "extracting", "queued", "failed"]
    progress: float | None = None
    url: str


class SubtitleListResponse(BaseModel):
    tracks: list[SubtitleTrack]
    extracting: bool = False


# Loopback Ops API (/api/ops/v1)
OpsQueueState = Literal["downloading", "seeding", "completed", "paused", "stalled", "queued", "error"]


class OpsServiceStatus(BaseModel):
    name: str
    connected: bool
    latency_ms: float | None = None
    version: str | None = None


class OpsTransferInfo(BaseModel):
    down_bps: int = 0
    up_bps: int = 0


class OpsQueueItem(BaseModel):
    hash: str
    name: str
    category: str = ""
    state: OpsQueueState
    progress: float = 0.0
    size: int = 0
    dlspeed: int = 0
    upspeed: int = 0
    ratio: float = 0.0
    eta: int = 8640000
    num_seeds: int = 0
    num_leechs: int = 0


class OpsMaintenanceItem(BaseModel):
    id: str
    title: str
    source: str
    message: str


class OpsMaintenanceSummary(BaseModel):
    stalled: int = 0
    arr_warnings: int = 0
    duplicates: int = 0
    items: list[OpsMaintenanceItem] = Field(default_factory=list)


class OpsUserSummary(BaseModel):
    username: str
    role: Literal["admin", "user"]
    email_masked: str
    passkeys: int = 0
    active: bool = True


class OpsSnapshotResponse(BaseModel):
    services: list[OpsServiceStatus] = Field(default_factory=list)
    transfer: OpsTransferInfo = Field(default_factory=OpsTransferInfo)
    free_disk_bytes: int = 0
    active_torrents: int = 0
    queue: list[OpsQueueItem] = Field(default_factory=list)
    maintenance: OpsMaintenanceSummary = Field(default_factory=OpsMaintenanceSummary)
    users: list[OpsUserSummary] = Field(default_factory=list)
    loops: dict[str, BackgroundLoopStatus] = Field(default_factory=dict)


class OpsQueueActionRequest(BaseModel):
    hashes: list[str] = Field(..., min_length=1, max_length=1)
    action: Literal["pause", "resume"]


class OpsBlacklistResearchRequest(BaseModel):
    target: str = Field(..., min_length=3, max_length=64)

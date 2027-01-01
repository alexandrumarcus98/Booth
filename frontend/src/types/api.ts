import type { components } from './api.gen';

export type ThemeMode = 'dark' | 'light';
export type WorkspaceTab =
  | 'search'
  | 'library'
  | 'title'
  | 'downloads'
  | 'maintenance'
  | 'admin'
  | 'account'
  | 'settings';

export type AdminUserItem = components['schemas']['AdminUserItem'];
export type AdminUsersResponse = components['schemas']['AdminUsersResponse'];
export type AdminUserUpdateRequest = Partial<components['schemas']['AdminUserUpdateRequest']>;
export type AdminAuditItem = components['schemas']['AdminAuditItem'];
export type AdminAuditResponse = components['schemas']['AdminAuditResponse'];

export type AuthConfigResponse = components['schemas']['AuthConfigResponse'];
export type SubtitleTrack = components['schemas']['SubtitleTrack'];
export type OnlineSubtitleHit = components['schemas']['SubtitleHitOut'];
export type LibrarySubtitle = components['schemas']['LibrarySubtitleOut'];
export type LibrarySubtitlesResponse = components['schemas']['LibrarySubtitlesResponse'];
export type SubtitleListResponse = components['schemas']['SubtitleListResponse'];
export type PasskeyItem = components['schemas']['PasskeyInfo'];

export type SuggestionItem = components['schemas']['SearchSuggestionItem'];
export type QualityBadge = components['schemas']['QualityBadge'];
export type SearchResultItem = components['schemas']['SearchResultItem'] & {
  is_adult?: boolean;
};
export type AiRankingInfo = components['schemas']['SmartRankingSummary'];
export type SearchResponse = components['schemas']['SearchResponse'];

export type PreviewImageItem = components['schemas']['AdultPreviewImage'] & {
  width?: number;
  height?: number;
};
export type PreviewResponse = components['schemas']['AdultPreviewResponse'];

export type QueueTorrentItem = components['schemas']['TorrentQueueItem'];
export type ServiceHealthItem = components['schemas']['ServiceStatus'];
export type TelemetryResponse = components['schemas']['TelemetryResponse'];
export type GrabHistoryItem = components['schemas']['GrabHistoryItem'];
export type PlaybackProgressItem = components['schemas']['PlaybackProgressResponse'];
export type VaultStatusResponse = components['schemas']['VaultStatusResponse'];
export type TitleCopy = components['schemas']['TitleCopy'];
export type TitleEpisode = components['schemas']['TitleEpisode'];
export type TitlePackFile = components['schemas']['TitlePackFile'];
export type TitleResponse = components['schemas']['TitleResponse'];

// Endpoints without FastAPI response_model schemas yet:
export interface AuthMeResponse {
  authenticated: boolean;
  username?: string;
  email?: string;
  role?: 'user' | 'admin' | string;
  vault_unlocked?: boolean;
}

export interface AuthActionResponse {
  status?: string;
  username?: string;
  email?: string;
  role?: string;
  vault_unlocked?: boolean;
  message?: string;
  detail?: string;
  code?: string;
}

export interface MediaPreviewInfo {
  tmdb_id: number;
  media_type: 'movie' | 'tv' | string;
  title: string;
  year?: string | null;
  rating?: number | null;
  overview?: string;
  poster?: string | null;
  frames: string[];
}

export interface MediaPreviewResponse {
  found: boolean;
  preview: MediaPreviewInfo | null;
}

export interface LibraryItem {
  id: string | number;
  title_id?: string;
  title: string;
  year?: number | string | null;
  type?: string;
  resolution?: string | null;
  poster_url?: string | null;
  backdrop_url?: string | null;
  colour?: string | null;
  runtime_min?: number | null;
  /** Unix timestamp (seconds) when added; 0 or omitted when unknown. */
  added_at?: number | null;
  episode_count?: number | null;
  tmdb_id?: number | null;
  download_id?: string | null;
  download_pct?: number | null;
  /** Short-lived Vault-scoped preview token for adult cover art (never present when locked). */
  preview_token?: string | null;
  /** False when the *arr service has no file on disk for this title yet. */
  has_file?: boolean;
  /** Download progress percentage (0-100) for direct qBittorrent items. */
  progress_pct?: number | null;
}

/** Shape returned by `GET /api/suggest` (local FTS5 + grab history). */
export interface LocalSuggestionItem {
  title: string;
  source?: string | null;
  year?: number | null;
  res?: string | null;
}

export interface LibraryResponse {
  movies: LibraryItem[];
  shows: LibraryItem[];
  adult: LibraryItem[];
  total_movies: number;
  total_shows: number;
  total_adult: number;
  qbit_stale?: boolean;
}

export interface StreamManifestResponse {
  item_id: string;
  title: string;
  resolution?: string | null;
  hdr_format?: string | null;
  dv_profile_notice?: boolean;
  hls_url?: string | null;
  hls_configured?: boolean;
  direct_url?: string | null;
  vlc_url?: string | null;
  mpv_url?: string | null;
  infuse_url?: string | null;
  mpv_command?: string | null;
  resume_seconds?: number;
  is_adult?: boolean;
  /** A qBittorrent torrent that hasn't finished: direct play of the downloaded part only. */
  downloading?: boolean;
  streaming_mode?: boolean;
  download_progress?: number | null;
  /** Percent of the file playable from the start without a gap. */
  playable_progress?: number | null;
  /** Lists subtitle files next to the video and embedded text tracks (`/api/stream/subtitles/{token}`). */
  subtitles_url?: string | null;
}

export interface MaintenanceReport {
  disk_free_formatted?: string;
  low_disk_space?: boolean;
  stalled_torrents?: Array<{ hash: string; name: string; state?: string; age_hours?: number }>;
  arr_warnings?: Array<{
    service: string;
    queue_id?: number;
    title: string;
    message?: string;
    media_id?: number;
    episode_ids?: number[];
  }>;
  indexer_issues?: Array<{ name: string; message?: string }>;
  duplicates?: Array<{ title: string; count: number }>;
  heavy_files?: Array<{ name: string; size_formatted?: string }>;
  reclaimable_gb?: number;
  seeding_locked_gb?: number;
  issue_count: number;
}

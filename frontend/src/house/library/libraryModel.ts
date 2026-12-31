import { calcPlaybackPct } from '@/features/shell/shell';
import { formatTimeLeft, titleColourFor } from '@/house/home/homeModel';
import type { LibraryItem, LibraryResponse, PlaybackProgressItem } from '@/types/api';

export type HouseLibraryTab = 'all' | 'movies' | 'shows' | 'vault';
export type HouseLibrarySort = 'recent' | 'name' | 'year';
export type HouseLibraryQuality = 'all' | '2160p' | '1080p' | '720p';
export type HouseLibraryAvailability = 'all' | 'ready' | 'missing';
export type HouseLibraryView = 'posters' | 'list' | 'table';

export interface HouseLibraryEntry {
  titleId: string;
  title: string;
  kind: 'movie' | 'tv' | 'adult';
  year: number | null;
  resolution: string | null;
  addedAt: number;
  episodeCount: number | null;
  hasFile: boolean;
  downloadPct: number | null;
  posterUrl: string | null;
  previewToken: string | null;
  colour: string;
  fact: string | null;
}

export interface LibraryTabCounts {
  all: number;
  movies: number;
  shows: number;
  vault: number;
}

export interface FilterLibraryInput {
  library: LibraryResponse | null;
  playbackItems: ReadonlyArray<PlaybackProgressItem>;
  vaultUnlocked: boolean;
  tab: HouseLibraryTab;
  sort: HouseLibrarySort;
  quality: HouseLibraryQuality;
  availability: HouseLibraryAvailability;
  search: string;
}

function itemTitleId(item: LibraryItem, service: 'radarr' | 'sonarr' | 'whisparr'): string {
  if (item.title_id) return item.title_id;
  const raw = String(item.id);
  return raw.startsWith('qb:') ? raw : `${service}:${raw}`;
}

function parseYear(raw: number | string | null | undefined): number | null {
  if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) return Math.floor(raw);
  if (typeof raw === 'string') {
    const n = Number(raw);
    if (Number.isFinite(n) && n > 0) return Math.floor(n);
  }
  return null;
}

/**
 * One fact per card, first that applies (design §5.3):
 * 1. downloading N%
 * 2. Not downloaded
 * 3. 58m left (unfinished progress)
 * 4. N episodes
 * 5. year
 */
export function libraryCardFact(
  item: LibraryItem,
  progress?: PlaybackProgressItem | null,
): string | null {
  const dlPct =
    typeof item.download_pct === 'number'
      ? Math.round(item.download_pct)
      : item.has_file === false && typeof item.progress_pct === 'number' && item.progress_pct > 0 && item.progress_pct < 100
        ? Math.round(item.progress_pct)
        : null;

  if (dlPct !== null && dlPct < 100) {
    return `Downloading ${Math.max(0, dlPct)}%`;
  }

  if (item.has_file === false) {
    return 'Not downloaded';
  }

  if (progress && !progress.completed && (calcPlaybackPct(progress) > 0 || progress.position_seconds > 0)) {
    const remaining =
      progress.duration_seconds > 0
        ? Math.max(0, progress.duration_seconds - progress.position_seconds)
        : 0;
    const left = formatTimeLeft(remaining);
    if (left) return left;
  }

  if (item.episode_count && item.episode_count > 0) {
    return item.episode_count === 1 ? '1 episode' : `${item.episode_count} episodes`;
  }

  const yr = parseYear(item.year);
  return yr ? String(yr) : null;
}

function matchesQuality(res: string | null | undefined, filter: HouseLibraryQuality): boolean {
  if (filter === 'all') return true;
  const norm = (res || '').toLowerCase();
  if (filter === '2160p') return norm.includes('2160') || norm.includes('4k') || norm.includes('uhd');
  return norm.includes(filter);
}

/** Build counts for Library tabs; Vault count is always 0 when locked. */
export function buildLibraryCounts(
  library: LibraryResponse | null,
  vaultUnlocked: boolean,
): LibraryTabCounts {
  if (!library) return { all: 0, movies: 0, shows: 0, vault: 0 };
  const movies = (library.movies ?? []).length;
  const shows = (library.shows ?? []).length;
  const vault = vaultUnlocked ? (library.adult ?? []).length : 0;
  return {
    all: movies + shows + vault,
    movies,
    shows,
    vault,
  };
}

/** Filter and sort Library entries; default sort is Recently added (`added_at` desc). */
export function filterAndSortLibrary({
  library,
  playbackItems,
  vaultUnlocked,
  tab,
  sort,
  quality,
  availability,
  search,
}: FilterLibraryInput): HouseLibraryEntry[] {
  if (!library) return [];

  const progressById = new Map<string, PlaybackProgressItem>();
  for (const p of playbackItems) {
    if (!vaultUnlocked && p.item_id.startsWith('whisparr:')) continue;
    progressById.set(p.item_id, p);
  }

  const toEntry = (
    item: LibraryItem,
    service: 'radarr' | 'sonarr' | 'whisparr',
    kind: 'movie' | 'tv' | 'adult',
  ): HouseLibraryEntry => {
    const titleId = itemTitleId(item, service);
    const isAdult = kind === 'adult';
    const prog = progressById.get(titleId) ?? progressById.get(String(item.id)) ?? null;
    const downloadPct =
      typeof item.download_pct === 'number'
        ? Math.round(item.download_pct)
        : item.has_file === false && typeof item.progress_pct === 'number' && item.progress_pct < 100
          ? Math.round(item.progress_pct)
          : null;
    return {
      titleId,
      title: item.title,
      kind,
      year: parseYear(item.year),
      resolution: item.resolution ?? null,
      addedAt: typeof item.added_at === 'number' ? item.added_at : 0,
      episodeCount: item.episode_count && item.episode_count > 0 ? item.episode_count : null,
      hasFile: item.has_file !== false,
      downloadPct,
      posterUrl: item.poster_url ?? null,
      previewToken: isAdult ? (item.preview_token ?? null) : null,
      colour: isAdult ? titleColourFor(item.title, null) : titleColourFor(item.title, item.colour),
      fact: libraryCardFact(item, prog),
    };
  };

  const activeTab: HouseLibraryTab = tab === 'vault' && !vaultUnlocked ? 'all' : tab;
  let entries: HouseLibraryEntry[] = [];
  if (activeTab === 'all' || activeTab === 'movies') {
    entries = entries.concat((library.movies ?? []).map((it) => toEntry(it, 'radarr', 'movie')));
  }
  if (activeTab === 'all' || activeTab === 'shows') {
    entries = entries.concat((library.shows ?? []).map((it) => toEntry(it, 'sonarr', 'tv')));
  }
  if (vaultUnlocked && (activeTab === 'all' || activeTab === 'vault')) {
    entries = entries.concat((library.adult ?? []).map((it) => toEntry(it, 'whisparr', 'adult')));
  }

  const q = search.trim().toLowerCase();
  entries = entries.filter((e) => {
    if (q && !e.title.toLowerCase().includes(q)) return false;
    if (!matchesQuality(e.resolution, quality)) return false;
    if (availability === 'ready' && !e.hasFile) return false;
    if (availability === 'missing' && e.hasFile) return false;
    return true;
  });

  entries.sort((a, b) => {
    if (sort === 'name') return a.title.localeCompare(b.title);
    if (sort === 'year') {
      const diff = (b.year ?? 0) - (a.year ?? 0);
      return diff !== 0 ? diff : a.title.localeCompare(b.title);
    }
    // Default: Recently added
    if (b.addedAt !== a.addedAt) return b.addedAt - a.addedAt;
    return a.title.localeCompare(b.title);
  });

  return entries;
}

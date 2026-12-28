import { calcPlaybackPct } from '@/features/shell/shell';
import type { LibraryItem, LibraryResponse, PlaybackProgressItem } from '@/types/api';

export const SET_COLOURS = ['#b79be0', '#55b3a6', '#d8cfc0', '#d99e72'] as const;

export interface HomeCardItem {
  id: string;
  playId: string;
  title: string;
  year: string | null;
  colour: string;
  posterUrl: string | null;
  backdropUrl: string | null;
  previewToken: string | null;
  isAdult: boolean;
  action: 'resume' | 'watch';
  pct: number | null;
  meta: string | null;
}

export interface HomeLayout {
  empty: boolean;
  hero: HomeCardItem | null;
  side: HomeCardItem[];
  keepWatching: HomeCardItem[];
  addedLately: HomeCardItem[];
  totalTitles: number;
}

function isValidHexColour(value: string | null | undefined): value is string {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value.trim());
}

/** Deterministic fallback colour from the approved set for titles without a server colour. */
export function titleColourFor(title: string, serverColour?: string | null): string {
  if (isValidHexColour(serverColour)) return serverColour.trim().toLowerCase();
  const key = title.trim().toLowerCase().replace(/\s+/g, ' ');
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return SET_COLOURS[hash % SET_COLOURS.length];
}

/** Format remaining playback seconds ("1h 42m left", "58m left", "< 1m left"). */
export function formatTimeLeft(remainingSeconds: number): string | null {
  if (!Number.isFinite(remainingSeconds) || remainingSeconds <= 0) return null;
  if (remainingSeconds < 60) return '< 1m left';
  const totalMin = Math.floor(remainingSeconds / 60);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  if (h > 0) return m > 0 ? `${h}h ${m}m left` : `${h}h left`;
  return `${m}m left`;
}

function qualifiedTitleId(item: LibraryItem, service: 'radarr' | 'sonarr' | 'whisparr'): string {
  if (item.title_id) return item.title_id;
  const raw = String(item.id);
  return raw.startsWith('qb:') ? raw : `${service}:${raw}`;
}

function parseTimestamp(value: string | null | undefined): number {
  if (!value) return 0;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : 0;
}

function libraryMeta(item: LibraryItem): string | null {
  if (item.episode_count && item.episode_count > 0) {
    return item.episode_count === 1 ? '1 episode' : `${item.episode_count} episodes`;
  }
  if (item.year) return String(item.year);
  return null;
}

function toWatchCard(
  item: LibraryItem,
  service: 'radarr' | 'sonarr' | 'whisparr',
  isAdult: boolean,
): HomeCardItem {
  const playId = qualifiedTitleId(item, service);
  return {
    id: playId,
    playId,
    title: item.title,
    year: item.year ? String(item.year) : null,
    colour: isAdult ? titleColourFor(item.title, null) : titleColourFor(item.title, item.colour),
    posterUrl: item.poster_url ?? null,
    backdropUrl: isAdult ? null : (item.backdrop_url ?? null),
    previewToken: item.preview_token ?? null,
    isAdult,
    action: 'watch',
    pct: null,
    meta: libraryMeta(item),
  };
}

export interface PickHomeLayoutInput {
  library: LibraryResponse | null;
  playbackItems: ReadonlyArray<PlaybackProgressItem>;
  vaultUnlocked: boolean;
  addedLimit?: number;
}

/** Pure Home layout selector: hero card, side stack, Keep watching row, Added lately shelf, empty state. */
export function pickHomeLayout({
  library,
  playbackItems,
  vaultUnlocked,
  addedLimit = 12,
}: PickHomeLayoutInput): HomeLayout {
  type Entry = { item: LibraryItem; service: 'radarr' | 'sonarr' | 'whisparr'; isAdult: boolean };
  const entries: Entry[] = [];
  const byId = new Map<string, Entry>();
  const safeIds = new Set<string>();

  if (library) {
    const groups: Array<['radarr' | 'sonarr' | 'whisparr', LibraryItem[], boolean]> = [
      ['radarr', library.movies ?? [], false],
      ['sonarr', library.shows ?? [], false],
      ...(vaultUnlocked
        ? ([['whisparr', library.adult ?? [], true]] as Array<
            ['whisparr', LibraryItem[], boolean]
          >)
        : []),
    ];

    for (const [service, items, isAdult] of groups) {
      for (const item of items) {
        const entry: Entry = { item, service, isAdult };
        entries.push(entry);
        const qid = qualifiedTitleId(item, service);
        const raw = String(item.id);
        byId.set(qid, entry);
        if (!byId.has(raw)) byId.set(raw, entry);
        if (!isAdult) {
          safeIds.add(qid);
          safeIds.add(raw);
        }
      }
    }
  }

  const totalTitles = library
    ? (library.total_movies ?? library.movies?.length ?? 0) +
      (library.total_shows ?? library.shows?.length ?? 0) +
      (vaultUnlocked ? (library.total_adult ?? library.adult?.length ?? 0) : 0)
    : 0;

  // Filter unfinished progress items safely for vault state.
  const resumeList = playbackItems
    .filter((p) => {
      if (p.completed) return false;
      const pct = calcPlaybackPct(p);
      if (pct <= 0 && p.position_seconds <= 0) return false;
      if (!vaultUnlocked) {
        if (p.item_id.startsWith('whisparr:')) return false;
        if (p.item_id.startsWith('qb:') && !safeIds.has(p.item_id)) return false;
      }
      return true;
    })
    .slice()
    .sort((a, b) => parseTimestamp(b.updated_at) - parseTimestamp(a.updated_at));

  const resumeCards: HomeCardItem[] = resumeList.map((p) => {
    const matched = byId.get(p.item_id);
    const isAdult = matched ? matched.isAdult : p.item_id.startsWith('whisparr:');
    const displayTitle = matched?.item.title || p.title || p.item_id;
    const pct = calcPlaybackPct(p);
    const remaining =
      p.duration_seconds > 0 ? Math.max(0, p.duration_seconds - p.position_seconds) : 0;
    const meta = formatTimeLeft(remaining) || (pct > 0 ? `${pct}% watched` : 'In progress');
    return {
      id: p.item_id,
      playId: p.item_id,
      title: displayTitle,
      year: matched?.item.year ? String(matched.item.year) : null,
      colour: isAdult
        ? titleColourFor(displayTitle, null)
        : titleColourFor(displayTitle, matched?.item.colour),
      posterUrl: matched?.item.poster_url ?? null,
      backdropUrl: isAdult ? null : (matched?.item.backdrop_url ?? null),
      previewToken: matched?.item.preview_token ?? null,
      isAdult,
      action: 'resume',
      pct,
      meta,
    };
  });

  const readyCards = entries
    .filter((e) => e.item.has_file !== false)
    .slice()
    .sort((a, b) => {
      const aAdded = typeof a.item.added_at === 'number' ? a.item.added_at : 0;
      const bAdded = typeof b.item.added_at === 'number' ? b.item.added_at : 0;
      if (bAdded !== aAdded) return bAdded - aAdded;
      return a.item.title.localeCompare(b.item.title);
    })
    .map((e) => toWatchCard(e.item, e.service, e.isAdult));

  if (resumeCards.length > 0) {
    return {
      empty: false,
      hero: resumeCards[0],
      side: resumeCards.slice(1, 3),
      keepWatching: resumeCards.slice(3),
      addedLately: readyCards.slice(0, addedLimit),
      totalTitles,
    };
  }

  if (readyCards.length > 0) {
    const hero = readyCards[0];
    return {
      empty: false,
      hero,
      side: [],
      keepWatching: [],
      addedLately: readyCards.slice(1, 1 + addedLimit),
      totalTitles,
    };
  }

  return {
    empty: true,
    hero: null,
    side: [],
    keepWatching: [],
    addedLately: [],
    totalTitles,
  };
}

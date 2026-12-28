import { isAdultCategory, normRes } from '@/features/search/release';
import type { CategoryKey } from '@/features/search/types';
import type { LibraryResponse, SearchResultItem } from '@/types/api';

export interface GroupedSearchTitle {
  key: string;
  kind: 'movie' | 'tv';
  title: string;
  year: number | null;
  bestResolution: string | null;
  ownedTitleId: string | null;
  releases: SearchResultItem[];
}

export interface SearchViewGroups {
  titles: GroupedSearchTitle[];
  unmatched: SearchResultItem[];
}

export interface OwnedMatch {
  titleId: string;
  title: string;
  kind: 'movie' | 'tv';
  year: number | null;
  posterUrl: string | null;
  colour: string | null;
  hasFile: boolean;
}

const NOISE_RE =
  /\b(2160p|1080p|720p|480p|576p|4k|uhd|web-?dl|webrip|bluray|blu-ray|bdrip|brrip|hdtv|remux|hdr10\+?|hdr|dovi|dv|dolby|atmos|ddp?\d(?:\.\d)?|aac\d?(?:\.\d)?|eac3|ac3|truehd|dts|x264|x265|h\.?264|h\.?265|hevc|av1|repack|proper|extended|unrated|directors?\.?cut|theatrical)\b/i;

const YEAR_RE = /\b(19|20)\d{2}\b/;

function normKey(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
    .replace(/\s+/g, ' ');
}

function scoreRelease(item: SearchResultItem): number {
  if (typeof item.muuvies_score === 'number') return item.muuvies_score;
  return item.quality_score ?? 0;
}

function resRank(res: string | null | undefined): number {
  const n = normRes(res || '');
  if (n.includes('2160')) return 4;
  if (n.includes('1080')) return 3;
  if (n.includes('720')) return 2;
  if (n.includes('480')) return 1;
  return 0;
}

function parseMovieKey(rawTitle: string): { key: string; title: string; year: number } | null {
  const cleaned = rawTitle.replace(/[._]/g, ' ');
  const yearMatch = cleaned.match(YEAR_RE);
  if (!yearMatch || yearMatch.index === undefined) return null;
  const year = Number(yearMatch[0]);
  const beforeYear = cleaned.slice(0, yearMatch.index).trim();
  const stripped = beforeYear.replace(NOISE_RE, '').replace(/[\s\-()[\]]+$/g, '').trim();
  if (stripped.length < 2) return null;
  const key = `movie:${normKey(stripped)}:${year}`;
  return { key, title: stripped, year };
}

function toTitleCase(input: string): string {
  return input
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

/** Match the user's query against non-adult owned library titles (shown instantly while searching). */
export function findOwnedMatches(
  query: string,
  library: LibraryResponse | null,
): OwnedMatch[] {
  const q = normKey(query);
  if (!library || q.length < 2) return [];
  const matches: OwnedMatch[] = [];
  const add = (
    items: LibraryResponse['movies'],
    service: 'radarr' | 'sonarr',
    kind: 'movie' | 'tv',
  ) => {
    for (const item of items ?? []) {
      const k = normKey(item.title);
      if (!k || !k.includes(q)) continue;
      const rawId = String(item.id);
      const titleId = item.title_id || (rawId.startsWith('qb:') ? rawId : `${service}:${rawId}`);
      const yr = typeof item.year === 'number' ? item.year : Number(item.year) || null;
      matches.push({
        titleId,
        title: item.title,
        kind,
        year: yr && yr > 0 ? Math.floor(yr) : null,
        posterUrl: item.poster_url ?? null,
        colour: item.colour ?? null,
        hasFile: item.has_file !== false,
      });
    }
  };
  add(library.movies, 'radarr', 'movie');
  add(library.shows, 'sonarr', 'tv');
  return matches.slice(0, 6);
}

/**
 * Group search results into title cards first and raw files second.
 * Games and Vault/adult items (even when unlocked) ALWAYS go into `unmatched`.
 */
export function groupSearchResults(
  results: ReadonlyArray<SearchResultItem>,
  activeCategory: CategoryKey,
  vaultUnlocked: boolean,
  library: LibraryResponse | null,
): SearchViewGroups {
  const ownedMap = new Map<string, string>();
  if (library) {
    for (const m of library.movies ?? []) {
      const rawId = String(m.id);
      const id = m.title_id || (rawId.startsWith('qb:') ? rawId : `radarr:${rawId}`);
      const yr = typeof m.year === 'number' ? m.year : Number(m.year) || 0;
      if (yr > 0) ownedMap.set(`movie:${normKey(m.title)}:${Math.floor(yr)}`, id);
    }
    for (const s of library.shows ?? []) {
      const rawId = String(s.id);
      const id = s.title_id || (rawId.startsWith('qb:') ? rawId : `sonarr:${rawId}`);
      ownedMap.set(`tv:${normKey(s.title)}`, id);
    }
  }

  const buckets = new Map<string, GroupedSearchTitle>();
  const unmatched: SearchResultItem[] = [];

  for (const item of results) {
    const isAdult = Boolean(item.is_adult) || isAdultCategory(item.category);
    if (isAdult && !vaultUnlocked) continue;
    const isGame =
      activeCategory === 'games' ||
      (item.category || '').toLowerCase().includes('game');
    if (isAdult || activeCategory === 'adult' || isGame) {
      unmatched.push(item);
      continue;
    }

    if (item.season != null && item.show_key) {
      const key = `tv:${normKey(item.show_key)}`;
      let g = buckets.get(key);
      if (!g) {
        g = {
          key,
          kind: 'tv',
          title: toTitleCase(item.show_key),
          year: null,
          bestResolution: null,
          ownedTitleId: ownedMap.get(key) ?? null,
          releases: [],
        };
        buckets.set(key, g);
      }
      g.releases.push(item);
      continue;
    }

    const movie = parseMovieKey(item.title);
    if (movie) {
      let g = buckets.get(movie.key);
      if (!g) {
        g = {
          key: movie.key,
          kind: 'movie',
          title: movie.title,
          year: movie.year,
          bestResolution: null,
          ownedTitleId: ownedMap.get(movie.key) ?? null,
          releases: [],
        };
        buckets.set(movie.key, g);
      }
      g.releases.push(item);
      continue;
    }

    unmatched.push(item);
  }

  const titles = Array.from(buckets.values()).map((g) => {
    const releases = g.releases
      .slice()
      .sort((a, b) => scoreRelease(b) - scoreRelease(a) || (b.seeders ?? 0) - (a.seeders ?? 0));
    let bestRes: string | null = null;
    for (const r of releases) {
      if (resRank(r.resolution) > resRank(bestRes)) bestRes = r.resolution ?? null;
    }
    return { ...g, releases, bestResolution: bestRes };
  });

  titles.sort((a, b) => {
    const aOwned = a.ownedTitleId ? 1 : 0;
    const bOwned = b.ownedTitleId ? 1 : 0;
    if (bOwned !== aOwned) return bOwned - aOwned;
    return scoreRelease(b.releases[0]) - scoreRelease(a.releases[0]);
  });

  return { titles, unmatched };
}

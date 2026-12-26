import type { LibraryItem } from '@/types/api';

export type LibraryKindFilter = 'all' | 'movies' | 'tv' | 'adult';
export type LibraryStatusFilter = 'all' | 'downloaded' | 'missing';
export type LibraryResolutionFilter = 'all' | '2160p' | '1080p' | '720p' | '480p' | 'vr';
export type LibrarySourceFilter = 'all' | 'arr' | 'qb';
export type LibrarySortOrder =
  | 'default'
  | 'title_asc'
  | 'title_desc'
  | 'year_desc'
  | 'year_asc'
  | 'resolution_desc'
  | 'downloaded_first';
export type LibraryViewMode = 'grid' | 'list';

export interface TaggedLibraryItem {
  item: LibraryItem;
  key: string;
  playId: string;
  kind: Exclude<LibraryKindFilter, 'all'>;
  source: Exclude<LibrarySourceFilter, 'all'>;
}

export const LIBRARY_PAGE_SIZE = 24;
export const LIBRARY_VIEW_STORAGE_KEY = 'muuvies_library_view';

const RES_RANK: Record<string, number> = {
  '2160p': 4,
  '1080p': 3,
  '720p': 2,
  '480p': 1,
  vr: 5,
};

export function detectLibraryResolution(item: LibraryItem): Exclude<LibraryResolutionFilter, 'all'> | null {
  const raw = `${item.resolution ?? ''} ${item.title ?? ''}`.toLowerCase().replace(/_/g, ' ');
  if (/\b(?:vr|vr180|180x180|360x180|sbs|oculus|gearvr)\b/.test(raw)) return 'vr';
  if (/\b(?:2160p|4k|uhd)\b/.test(raw)) return '2160p';
  if (/\b(?:1080p|fhd)\b/.test(raw)) return '1080p';
  if (/\b720p\b/.test(raw)) return '720p';
  if (/\b(?:480p|360p|sd|dvdrip)\b/.test(raw)) return '480p';
  return null;
}

export function formatLibraryResolutionLabel(item: LibraryItem): string | null {
  const res = detectLibraryResolution(item);
  if (res === '2160p') return '4K';
  if (res === '1080p') return '1080p';
  if (res === '720p') return '720p';
  if (res === '480p') return '480p';
  if (res === 'vr') return 'VR';
  return item.resolution ? String(item.resolution) : null;
}

export interface LibraryFilterOptions {
  kind: LibraryKindFilter;
  status: LibraryStatusFilter;
  resolution: LibraryResolutionFilter;
  source: LibrarySourceFilter;
  query: string;
  sort: LibrarySortOrder;
}

export function filterAndSortLibrary(
  items: TaggedLibraryItem[],
  opts: LibraryFilterOptions,
): TaggedLibraryItem[] {
  const tokens = opts.query
    .trim()
    .toLowerCase()
    .replace(/[._]/g, ' ')
    .split(/\s+/)
    .filter(Boolean);

  const filtered = items.filter((entry) => {
    const { item, kind, source } = entry;
    if (opts.kind !== 'all' && kind !== opts.kind) return false;
    if (opts.status === 'downloaded' && item.has_file === false) return false;
    if (opts.status === 'missing' && item.has_file !== false) return false;
    if (opts.source !== 'all' && source !== opts.source) return false;
    if (opts.resolution !== 'all' && detectLibraryResolution(item) !== opts.resolution) {
      return false;
    }
    if (tokens.length > 0) {
      const hay = `${item.title} ${item.year ?? ''} ${item.resolution ?? ''} ${source === 'qb' ? 'direct qbit' : 'arr'}`
        .toLowerCase()
        .replace(/[._]/g, ' ');
      if (!tokens.every((t) => hay.includes(t))) return false;
    }
    return true;
  });

  if (opts.sort === 'default') return filtered;

  return [...filtered].sort((a, b) => {
    if (opts.sort === 'title_asc') return a.item.title.localeCompare(b.item.title);
    if (opts.sort === 'title_desc') return b.item.title.localeCompare(a.item.title);
    if (opts.sort === 'year_desc') return Number(b.item.year ?? 0) - Number(a.item.year ?? 0);
    if (opts.sort === 'year_asc') return Number(a.item.year ?? 0) - Number(b.item.year ?? 0);
    if (opts.sort === 'resolution_desc') {
      const ra = RES_RANK[detectLibraryResolution(a.item) ?? ''] ?? 0;
      const rb = RES_RANK[detectLibraryResolution(b.item) ?? ''] ?? 0;
      return rb - ra || a.item.title.localeCompare(b.item.title);
    }
    if (opts.sort === 'downloaded_first') {
      const da = a.item.has_file === false ? 0 : 1;
      const db = b.item.has_file === false ? 0 : 1;
      return db - da || a.item.title.localeCompare(b.item.title);
    }
    return 0;
  });
}

export interface LibraryPageResult<T> {
  pageItems: T[];
  page: number;
  totalPages: number;
  startIndex: number;
  endIndex: number;
}

export function paginateLibrary<T>(
  items: T[],
  requestedPage: number,
  pageSize = LIBRARY_PAGE_SIZE,
): LibraryPageResult<T> {
  const safeSize = Math.max(1, pageSize);
  const totalPages = Math.max(1, Math.ceil(items.length / safeSize));
  const page = Math.min(Math.max(1, requestedPage), totalPages);
  const start = (page - 1) * safeSize;
  const pageItems = items.slice(start, start + safeSize);
  return {
    pageItems,
    page,
    totalPages,
    startIndex: items.length === 0 ? 0 : start + 1,
    endIndex: start + pageItems.length,
  };
}

export function getStoredLibraryView(): LibraryViewMode {
  try {
    if (typeof window === 'undefined') return 'grid';
    return window.localStorage.getItem(LIBRARY_VIEW_STORAGE_KEY) === 'list' ? 'list' : 'grid';
  } catch {
    return 'grid';
  }
}

export function setStoredLibraryView(mode: LibraryViewMode): void {
  try {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(LIBRARY_VIEW_STORAGE_KEY, mode);
    }
  } catch {
    // Ignore storage errors (private mode / quota).
  }
}

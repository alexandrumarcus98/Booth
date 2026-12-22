import type { MediaPreviewInfo, PreviewImageItem, SearchResultItem } from '@/types/api';
import type { CategoryKey, FormatKey, LightboxImageItem, SortKey } from './types';

export const CATEGORIES: Array<{ key: CategoryKey; label: string }> = [
  { key: 'all', label: 'All' },
  { key: 'movies', label: 'Movies' },
  { key: 'tv', label: 'Series' },
  { key: 'adult', label: 'Adult' },
  { key: 'games', label: 'Games' },
];

export const FORMAT_OPTIONS: Array<{ key: FormatKey; label: string; adultOnly?: boolean }> = [
  { key: 'all', label: 'Any format' },
  { key: '2160p', label: '4K' },
  { key: '1080p', label: '1080p' },
  { key: '720p', label: '720p' },
  { key: '480p', label: '480p' },
  { key: 'mp4', label: 'MP4' },
  { key: 'hevc', label: 'HEVC' },
  { key: 'vr', label: 'VR', adultOnly: true },
];

export const SORT_OPTIONS: Array<{ key: SortKey; label: string }> = [
  { key: 'smart', label: 'Smart rank' },
  { key: 'seeders', label: 'Most seeders' },
  { key: 'size_desc', label: 'Largest' },
  { key: 'size_asc', label: 'Smallest' },
  { key: 'newest', label: 'Newest' },
  { key: 'resolution_desc', label: 'Highest resolution' },
];

export const PAGE_SIZE = 20;
export const MAX_CLIENT_RESULTS = 500;
export const ZOOM_LEVELS = [1, 1.5, 2, 3] as const;

// Parity with backend/app/services/search_scoring.py:matches_format_filter
const RES_2160_RE = /\b(?:2160p|4k|uhd)\b/i;
const RES_1080_RE = /\b(?:1080p|fhd)\b/i;
const RES_720_RE = /\b720p\b/i;
const RES_480_RE = /\b(?:480p|360p|sd|dvdrip|web-?sd)\b/i;
const RES_VR_RE = /\b(?:vr|vr180|180x180|360x180|sbs|oculus|gearvr)\b/i;
const CODEC_HEVC_RE = /\b(?:hevc|x265|h\.?265)\b/i;
const FORMAT_MP4_RE = /(?:\.mp4\b|\bmp4\b)/i;

export function matchesFormatFilter(item: SearchResultItem, formatFilter: FormatKey | string): boolean {
  const fmt = (formatFilter || 'all').trim().toLowerCase();
  if (!fmt || fmt === 'all') return true;
  const title = (item.title || '').replace(/_/g, ' ');
  const resLabel = (item.res || '').toLowerCase();
  if (fmt === '2160p') return RES_2160_RE.test(title) || resLabel.includes('2160p') || resLabel.includes('4k');
  if (fmt === '1080p') return RES_1080_RE.test(title) || resLabel.includes('1080p');
  if (fmt === '720p') return RES_720_RE.test(title) || resLabel.includes('720p');
  if (fmt === '480p') return RES_480_RE.test(title) || resLabel.includes('480p');
  if (fmt === 'vr') return RES_VR_RE.test(title) || resLabel.includes('vr');
  if (fmt === 'mp4') return FORMAT_MP4_RE.test(title);
  if (fmt === 'hevc') return CODEC_HEVC_RE.test(title);
  return true;
}

export function isAdultResultRow(item: SearchResultItem): boolean {
  if (item.is_adult || item.preview_token || isAdultCategory(item.category)) return true;
  return typeof item.category_id === 'number' && item.category_id >= 6000 && item.category_id < 7000;
}

export function isGamesRow(item: SearchResultItem): boolean {
  if (typeof item.category_id === 'number' && item.category_id >= 4000 && item.category_id < 5000) return true;
  return /game/i.test(item.category || '');
}

const RESOLUTION_RANK: Record<string, number> = { '480p': 1, '720p': 2, '1080p': 3, '2160p': 4 };

function resolutionRank(item: SearchResultItem): number {
  return RESOLUTION_RANK[item.resolution ?? ''] ?? 0;
}

export function matchesClientCategory(
  item: SearchResultItem,
  category: CategoryKey,
  fetchedCategory: CategoryKey = 'all',
): boolean {
  if (category === 'all') return true;
  const adult = isAdultResultRow(item);
  if (category === 'adult') return adult;
  if (adult) return false;
  if (category === 'games') return isGamesRow(item) || fetchedCategory === 'games';
  if (isGamesRow(item)) return false;
  if (fetchedCategory === category) return true;

  const catId = typeof item.category_id === 'number' ? item.category_id : null;
  const catText = (item.category || '').toLowerCase();
  if (category === 'tv') {
    if (catId !== null && catId >= 5000 && catId < 6000) return true;
    return /\btv\b|series|shows/.test(catText);
  }
  if (category === 'movies') {
    if (catId !== null && catId >= 2000 && catId < 3000) return true;
    if (catId !== null && catId >= 5000 && catId < 6000) return false;
    if (/\btv\b|series|shows/.test(catText)) return false;
    return /movie|film/.test(catText);
  }
  return true;
}

export function sortSearchResults(
  items: SearchResultItem[],
  sortBy: SortKey,
  rankingOrder?: Map<string, number> | null,
): SearchResultItem[] {
  const out = [...items];
  if (sortBy === 'seeders') {
    out.sort((a, b) => (b.seeders ?? 0) - (a.seeders ?? 0));
  } else if (sortBy === 'size_desc') {
    out.sort((a, b) => (b.size ?? 0) - (a.size ?? 0));
  } else if (sortBy === 'size_asc') {
    out.sort((a, b) => (a.size ?? 0) - (b.size ?? 0));
  } else if (sortBy === 'newest') {
    out.sort((a, b) => (b.publish_date || '').localeCompare(a.publish_date || ''));
  } else if (sortBy === 'resolution_desc') {
    out.sort(
      (a, b) =>
        resolutionRank(b) - resolutionRank(a) ||
        (b.muuvies_score ?? b.quality_score ?? 0) - (a.muuvies_score ?? a.quality_score ?? 0),
    );
  } else {
    out.sort((a, b) => {
      if (rankingOrder && rankingOrder.size > 0) {
        const rankA = rankingOrder.get(a.guid);
        const rankB = rankingOrder.get(b.guid);
        if (rankA !== undefined && rankB !== undefined && rankA !== rankB) {
          return rankA - rankB;
        }
        if (rankA !== undefined && rankB === undefined) return -1;
        if (rankA === undefined && rankB !== undefined) return 1;
      }
      const pickDiff = (b.ai_pick ? 1 : 0) - (a.ai_pick ? 1 : 0);
      if (pickDiff !== 0) return pickDiff;
      const scoreA = a.muuvies_score ?? a.quality_score ?? 0;
      const scoreB = b.muuvies_score ?? b.quality_score ?? 0;
      if (scoreB !== scoreA) return scoreB - scoreA;
      return (b.seeders ?? 0) - (a.seeders ?? 0);
    });
  }
  return out;
}

export function itemMergeKey(item: SearchResultItem): string {
  const ih = (item.info_hash || '').trim().toLowerCase();
  if (ih.length >= 32) return `ih:${ih}`;
  // Same release from another indexer: the server matches by normalized title and size when no hash exists.
  const title = (item.title || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
  if (title && typeof item.size === 'number' && item.size > 0) return `ts:${title}:${item.size}`;
  return `g:${item.guid}`;
}

export function sortWithDisplayLock(
  items: SearchResultItem[],
  sortBy: SortKey,
  rankingOrder?: Map<string, number> | null,
  lockedOrder?: string[] | null,
): SearchResultItem[] {
  if (!lockedOrder || lockedOrder.length === 0) {
    return sortSearchResults(items, sortBy, rankingOrder);
  }
  const pos = new Map<string, number>();
  lockedOrder.forEach((key, idx) => pos.set(key, idx));
  const fallback = sortSearchResults(items, sortBy, rankingOrder);
  const fallbackPos = new Map<string, number>();
  fallback.forEach((item, idx) => fallbackPos.set(itemMergeKey(item), idx));
  return [...items].sort((a, b) => {
    const keyA = itemMergeKey(a);
    const keyB = itemMergeKey(b);
    const posA = pos.get(keyA);
    const posB = pos.get(keyB);
    if (posA !== undefined && posB !== undefined) return posA - posB;
    if (posA !== undefined) return -1;
    if (posB !== undefined) return 1;
    return (fallbackPos.get(keyA) ?? 0) - (fallbackPos.get(keyB) ?? 0);
  });
}

export function formatCachedSeenAge(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes < 1) return 'last seen <1 min ago';
  if (minutes < 60) return `last seen ${Math.round(minutes)} min ago`;
  if (minutes < 1440) return `last seen ${Math.round(minutes / 60)}h ago`;
  return `last seen ${Math.round(minutes / 1440)}d ago`;
}

export function mergeSearchResults(
  existing: SearchResultItem[],
  incoming: SearchResultItem[],
): { merged: SearchResultItem[]; added: number } {
  const byKey = new Map<string, SearchResultItem>();
  for (const item of existing) {
    byKey.set(itemMergeKey(item), item);
  }
  let added = 0;
  for (const item of incoming) {
    const key = itemMergeKey(item);
    const prev = byKey.get(key);
    if (!prev) {
      byKey.set(key, item);
      added += 1;
    } else {
      const prevWasCached = typeof prev.cached_age_minutes === 'number';
      const incomingIsLive = item.cached_age_minutes === null || item.cached_age_minutes === undefined;
      const shouldReplace =
        (prevWasCached && incomingIsLive) ||
        (!prevWasCached === incomingIsLive && (item.seeders ?? 0) > (prev.seeders ?? 0));
      if (shouldReplace) {
        byKey.set(key, {
          ...prev,
          ...item,
          cached_seen_at: incomingIsLive ? null : (item.cached_seen_at ?? prev.cached_seen_at),
          cached_age_minutes: incomingIsLive ? null : (item.cached_age_minutes ?? prev.cached_age_minutes),
          ai_pick: prev.ai_pick || item.ai_pick,
        });
      }
    }
  }
  return { merged: Array.from(byKey.values()).slice(0, MAX_CLIENT_RESULTS), added };
}

export function refreshCachedRowsInPlace(
  rendered: SearchResultItem[],
  incoming: SearchResultItem[],
): { nextRendered: SearchResultItem[]; refreshed: boolean; remainingIncoming: SearchResultItem[] } {
  const incomingLiveByKey = new Map<string, SearchResultItem>();
  for (const item of incoming) {
    if (item.cached_age_minutes === null || item.cached_age_minutes === undefined) {
      incomingLiveByKey.set(itemMergeKey(item), item);
    }
  }
  if (incomingLiveByKey.size === 0) {
    return { nextRendered: rendered, refreshed: false, remainingIncoming: incoming };
  }

  let refreshed = false;
  const consumedKeys = new Set<string>();
  const nextRendered = rendered.map((row) => {
    if (typeof row.cached_age_minutes !== 'number') return row;
    const key = itemMergeKey(row);
    const live = incomingLiveByKey.get(key);
    if (!live) return row;
    refreshed = true;
    consumedKeys.add(key);
    return {
      ...row,
      ...live,
      cached_seen_at: null,
      cached_age_minutes: null,
      ai_pick: row.ai_pick || live.ai_pick,
    };
  });

  if (!refreshed) {
    return { nextRendered: rendered, refreshed: false, remainingIncoming: incoming };
  }
  const remainingIncoming = incoming.filter((item) => !consumedKeys.has(itemMergeKey(item)));
  return { nextRendered, refreshed: true, remainingIncoming };
}

export function collectNewPendingResults(
  rendered: SearchResultItem[],
  pending: SearchResultItem[],
  incoming: SearchResultItem[],
): SearchResultItem[] {
  const seen = new Set<string>();
  for (const item of rendered) seen.add(itemMergeKey(item));
  for (const item of pending) seen.add(itemMergeKey(item));
  const next = [...pending];
  for (const item of incoming) {
    const key = itemMergeKey(item);
    if (seen.has(key)) continue;
    seen.add(key);
    next.push(item);
  }
  return next;
}

const EXPANDABLE_FORMATS = new Set<FormatKey>(['2160p', '1080p', '720p', '480p', 'vr']);

export function canExpandFormat(formatFilter: FormatKey, vaultUnlocked: boolean): boolean {
  if (!EXPANDABLE_FORMATS.has(formatFilter)) return false;
  if (formatFilter === 'vr' && !vaultUnlocked) return false;
  return true;
}

export function formatExpandLabel(formatFilter: FormatKey): string {
  return FORMAT_OPTIONS.find((opt) => opt.key === formatFilter)?.label ?? formatFilter;
}

// One muted line of release facts: resolution, type, indexer, then quality badges
// with the resolution duplicates ("4K UHD" next to "2160p") dropped.
export function normRes(v: string): string {
  const t = v.trim().toLowerCase();
  if (/2160|\b4k\b|\buhd\b/.test(t)) return '2160p';
  if (/1080|full hd|\bfhd\b/.test(t)) return '1080p';
  if (/720/.test(t)) return '720p';
  if (/480|\bsd\b/.test(t)) return '480p';
  return t;
}

// Split a scene name into the bit you recognise (title, year, episode) and the
// technical tail (resolution, source, codec, group), so the name reads first.
const TECH_TOKEN =
  /^(2160p|1080p|720p|576p|480p|4k|uhd|hdr|hdr10\+?|dv|remux|bluray|blu-ray|bdrip|brrip|web|web-?dl|webrip|hdtv|dvdrip|remastered|complete|extended|unrated|directors|docu|proper|repack|internal|imax|x26[45]|h\.?26[45]|hevc|avc|amzn|nf|dsnp|hmax|max|atvp|hulu|pcok|soundtrack|flac|10bit|ddp?\d?|dts|truehd|atmos|aac)$/i;
const ANCHOR_TOKEN = /^((19|20)\d{2}|s\d{1,2}(e\d{1,3})*|e\d{1,3})$/i;

export function splitReleaseTitle(title: string): [string, string] {
  const parts = title.split(/([._ ]+)/); // keep separators so the text is unchanged
  const words = parts.map((p, i) => (i % 2 === 0 ? p : ''));
  const anchor = words.findIndex((w) => ANCHOR_TOKEN.test(w));
  const from = anchor >= 0 ? anchor + 2 : 2; // parts alternate word, separator
  for (let i = from; i < parts.length; i += 2) {
    if (TECH_TOKEN.test(parts[i])) {
      return [parts.slice(0, i - 1).join(''), parts.slice(i - 1).join('')];
    }
  }
  return [title, ''];
}

// Seed health for the little bar under the seed count: log scale, 100+ seeds is full.
export function seedHealth(seeders?: number): { pct: number; weak: boolean } {
  const s = typeof seeders === 'number' && seeders > 0 ? seeders : 0;
  return { pct: Math.min(100, Math.round((Math.log10(s + 1) / 2) * 100)), weak: s < 5 };
}

export function releaseFacts(item: SearchResultItem): string {
  const norm = normRes;
  const res = item.res ? norm(item.res) : '';
  const seen = new Set<string>(res ? [res] : []);
  const parts: string[] = [];
  if (item.res) parts.push(item.res.replace(/^4K\s+/i, ''));
  if (item.category) parts.push(item.category);
  if (item.indexer) parts.push(item.indexer);
  for (const badge of item.badges || []) {
    // The API sends {label, color}; rendering the object itself crashed the list (React #31).
    const label = typeof badge === 'string' ? badge : badge?.label;
    if (!label) continue;
    const key = norm(label);
    if (seen.has(key)) continue;
    seen.add(key);
    parts.push(label);
  }
  return parts.join(' · ');
}

export function isAdultCategory(cat?: string | null): boolean {
  // Prowlarr names include "XXX/HD", "XXX/Other" etc., not just "XXX".
  const c = (cat || '').trim().toLowerCase();
  return c.includes('adult') || c.includes('xxx');
}

export function resolveArrTarget(cat?: string | null): 'sonarr' | 'whisparr' | 'radarr' {
  const c = (cat || '').trim().toLowerCase();
  if (c === 'tv' || c === 'shows' || c === 'series') return 'sonarr';
  if (c === 'adult' || c === 'xxx') return 'whisparr';
  return 'radarr';
}

export function isEditableElement(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  const tag = el.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
}

export function normalizeMediaLookupKey(rawTitle: string, cat?: string | null): string {
  const cleaned = (rawTitle || '')
    .trim()
    .replace(/\.(?:mkv|mp4|avi|mov|m4v|ts|wmv|iso|webm)$/i, '')
    .replace(/\[[^\]]*\]/g, ' ')
    .replace(/[._]+/g, ' ')
    .replace(/\b(?:s\d{1,2}(?:\s*e\d{1,3})?|season\s*\d{1,2}|complete\s+series)\b.*$/i, '')
    .replace(
      /\b(?:2160p|1080p|720p|576p|480p|360p|4k|uhd|fhd|sd|hdr10\+?|hdr|dv|dovi|remux|blu-?ray|bdrip|brrip|web-?dl|webdl|webrip|hdtv|dvdrip|x264|x265|h\.?264|h\.?265|hevc|av1|atmos|truehd|dts|ddp?\d(?:\.\d)?|aac)\b.*$/i,
      '',
    )
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const c = (cat || 'all').trim().toLowerCase();
  const bucket = c.includes('tv') || c === 'shows' || c === 'series' ? 'tv' : c.includes('movie') ? 'movie' : 'multi';
  return `${bucket}:${cleaned}`;
}

export function isNonAdultRow(item: SearchResultItem, activeCat: CategoryKey): boolean {
  if (activeCat === 'adult') return false;
  if (item.is_adult || item.preview_token || isAdultCategory(item.category)) return false;
  return true;
}

export function adultToLightboxImages(imgs: PreviewImageItem[]): LightboxImageItem[] {
  return imgs.map((img) => ({
    key: img.id,
    src: `/api/vault/x/preview/img/${encodeURIComponent(img.id)}`,
    role: img.role,
  }));
}

export function mediaToLightboxImages(media: MediaPreviewInfo): LightboxImageItem[] {
  return (media.frames || []).map((frame, i) => ({
    key: frame,
    src: `/api/media/preview/img/${encodeURIComponent(frame)}?size=w780`,
    role: i === 0 ? 'cover' : 'shot',
  }));
}

export function formatMediaSub(media: MediaPreviewInfo): string {
  const parts: string[] = [];
  if (media.year) parts.push(media.year);
  if (typeof media.rating === 'number' && media.rating > 0) parts.push(`★ ${media.rating.toFixed(1)}`);
  parts.push(media.media_type === 'tv' ? 'TV Series' : 'Movie');
  return parts.join(' · ');
}

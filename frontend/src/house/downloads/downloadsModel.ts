import {
  detectQueueResolution,
  isQueueItemPaused,
  matchesQueueQuery,
  type ResolutionKey,
} from '@/features/downloads/queue';
import { titleColourFor } from '@/house/home/homeModel';
import type { LibraryItem, LibraryResponse, QueueTorrentItem, ServiceHealthItem } from '@/types/api';

/** 50 GiB threshold matching `backend/app/services/qbittorrent.py:format_bytes` (base 1024). */
export const LOW_DISK_THRESHOLD_BYTES = 50 * 1024 * 1024 * 1024;

export type DownloadBucket = 'incoming' | 'waiting' | 'finished';

export interface EnrichedDownloadItem {
  item: QueueTorrentItem;
  displayTitle: string;
  isMatched: boolean;
  isAdult: boolean;
  coverCacheKey: string;
  previewToken: string | null;
  colour: string;
  progressPct: number;
  isPaused: boolean;
  bucket: DownloadBucket;
  statusLabel: string;
  canWatchNow: boolean;
  findAnotherTarget:
    | { kind: 'title'; titleId: string }
    | { kind: 'search'; query: string }
    | null;
}

export interface GroupedDownloads {
  incoming: EnrichedDownloadItem[];
  waiting: EnrichedDownloadItem[];
  finished: EnrichedDownloadItem[];
}

const ADULT_CATEGORIES = new Set(['adult', 'adult-manual', 'whisparr', 'xxx']);
const DOWNLOAD_SERVICES = new Set(['qbittorrent', 'radarr', 'sonarr']);
const FINISHED_STATES = new Set([
  'uploading',
  'forcedup',
  'stalledup',
  'queuedup',
  'pausedup',
  'stoppedup',
]);
const SHARING_STATES = new Set(['uploading', 'forcedup', 'stalledup']);

function normalizeState(state: string | null | undefined): string {
  return (state || '').trim().toLowerCase();
}

export function isLowDiskSpace(freeBytes: number | null | undefined): boolean {
  return typeof freeBytes === 'number' && Number.isFinite(freeBytes) && freeBytes > 0 && freeBytes < LOW_DISK_THRESHOLD_BYTES;
}

/**
 * Plain-words notice for offline services that affect downloads.
 * Never reveals Whisparr when the vault is locked.
 */
export function downloadsOfflineNotice(
  services: ReadonlyArray<Pick<ServiceHealthItem, 'name' | 'connected'>> | null | undefined,
  vaultUnlocked: boolean,
): string | null {
  if (!services || services.length === 0) return null;
  const offline = services
    .filter((svc) => {
      if (svc.connected) return false;
      const key = svc.name.trim().toLowerCase();
      if (DOWNLOAD_SERVICES.has(key)) return true;
      return vaultUnlocked && key === 'whisparr';
    })
    .map((svc) => svc.name.trim())
    .filter(Boolean);

  if (offline.length === 0) return null;
  if (offline.length === 1) return `${offline[0]} is offline`;
  if (offline.length === 2) return `${offline[0]} and ${offline[1]} are offline`;
  return `${offline.slice(0, -1).join(', ')} and ${offline[offline.length - 1]} are offline`;
}

/** Plain-language waiting reason (design §5.5 and §9). */
export function waitingReason(state: string | null | undefined): string {
  const key = normalizeState(state);
  if (key === 'stalleddl') return 'Nobody is sharing this copy';
  if (key === 'pauseddl' || key === 'stoppeddl' || key.includes('pause') || key.includes('stop')) {
    return 'Paused';
  }
  if (key === 'queueddl') return 'In line';
  if (key === 'metadl' || key === 'forcedmetadl') return 'Looking for people sharing';
  if (key === 'missingfiles') return 'Missing files';
  if (key === 'error' || key.includes('error')) return 'Problem with this download';
  if (key.startsWith('checking')) return 'Checking files';
  if (key === 'moving') return 'Moving files';
  if (key === 'allocating') return 'Getting ready';
  return 'Waiting';
}

/** Plain label for finished transfers (`Sharing` or `Done`). */
export function finishedLabel(state: string | null | undefined): 'Sharing' | 'Done' {
  const key = normalizeState(state);
  if (SHARING_STATES.has(key)) return 'Sharing';
  if (key === 'pausedup' || key === 'stoppedup' || key === 'queuedup') return 'Done';
  return key.includes('up') ? 'Sharing' : 'Done';
}

/** Enough has arrived to start playback (matches storyboard preview's 1% threshold). */
export function canWatchNow(item: Pick<QueueTorrentItem, 'progress' | 'streaming'>): boolean {
  return Boolean(item.streaming) || Number(item.progress || 0) >= 1;
}

export function isLikelyAdultQueueItem(item: Pick<QueueTorrentItem, 'title_id' | 'category'>): boolean {
  if (item.title_id && item.title_id.toLowerCase().startsWith('whisparr:')) return true;
  const cat = (item.category || '').trim().toLowerCase();
  return ADULT_CATEGORIES.has(cat);
}

function classifyBucket(item: QueueTorrentItem, progressPct: number): { bucket: DownloadBucket; statusLabel: string } {
  const key = normalizeState(item.state);
  if (key === 'error' || key === 'missingfiles') {
    return { bucket: 'waiting', statusLabel: waitingReason(key) };
  }
  if (progressPct >= 100 || FINISHED_STATES.has(key)) {
    return { bucket: 'finished', statusLabel: finishedLabel(key) };
  }
  if (
    key === 'stalleddl' ||
    key === 'pauseddl' ||
    key === 'stoppeddl' ||
    key === 'queueddl' ||
    key === 'metadl' ||
    key === 'forcedmetadl' ||
    key.startsWith('checking') ||
    key === 'moving' ||
    key === 'allocating' ||
    key.includes('pause') ||
    key.includes('stop') ||
    key.includes('error')
  ) {
    return { bucket: 'waiting', statusLabel: waitingReason(key) };
  }
  return { bucket: 'incoming', statusLabel: `${Math.round(progressPct)}%` };
}

function cleanTorrentSearchQuery(rawName: string): string {
  const withoutExt = rawName.replace(/\.(mkv|mp4|avi|mov|wmv|ts|m4v)$/i, '');
  const spaced = withoutExt.replace(/[._]+/g, ' ').replace(/\s+/g, ' ').trim();
  const stripped = spaced.split(/\s+(?:(?:19|20)\d{2}|2160p|1080p|720p|480p|4k|web-?dl|webrip|bluray|brrip|hdtv|s\d{2}e\d{2})\b/i)[0];
  return (stripped || spaced).trim();
}

function buildAdultLookup(library: LibraryResponse | null, vaultUnlocked: boolean): Map<string, LibraryItem> {
  const map = new Map<string, LibraryItem>();
  if (!vaultUnlocked || !library?.adult) return map;
  for (const adult of library.adult) {
    if (adult.title_id) map.set(adult.title_id, adult);
    const rawId = String(adult.id);
    map.set(rawId, adult);
    if (adult.download_id) {
      map.set(adult.download_id, adult);
      map.set(`qb:${adult.download_id}`, adult);
    }
  }
  return map;
}

/**
 * Enrich queue items with title metadata, set colours, vault guards, and bucket classification.
 * Drops vault items completely when `vaultUnlocked` is false.
 */
export function enrichQueueItems(
  queue: ReadonlyArray<QueueTorrentItem>,
  library: LibraryResponse | null,
  vaultUnlocked: boolean,
): EnrichedDownloadItem[] {
  const adultLookup = buildAdultLookup(library, vaultUnlocked);
  const out: EnrichedDownloadItem[] = [];

  for (const item of queue) {
    const qbId = `qb:${item.hash}`;
    const adultMatch =
      (item.title_id ? adultLookup.get(item.title_id) : undefined) ??
      adultLookup.get(qbId) ??
      adultLookup.get(item.hash);
    const isAdult = Boolean(adultMatch) || isLikelyAdultQueueItem(item);

    if (isAdult && !vaultUnlocked) continue;

    const cleanServerTitle = (item.title || '').trim();
    const fallbackAdultTitle = (adultMatch?.title || '').trim();
    const displayTitle = cleanServerTitle || fallbackAdultTitle || item.name;
    const isMatched = Boolean(cleanServerTitle || fallbackAdultTitle);

    const progressPct = Math.max(0, Math.min(100, Number(item.progress || 0)));
    const { bucket, statusLabel } = classifyBucket(item, progressPct);

    const titleId = item.title_id || adultMatch?.title_id || null;
    const findAnotherTarget: EnrichedDownloadItem['findAnotherTarget'] = titleId
      ? { kind: 'title', titleId }
      : isAdult
        ? null
        : { kind: 'search', query: cleanTorrentSearchQuery(item.name) };

    const coverCacheKey = titleId || qbId;

    out.push({
      item,
      displayTitle,
      isMatched,
      isAdult,
      coverCacheKey,
      previewToken: isAdult ? (adultMatch?.preview_token ?? null) : null,
      colour: isAdult ? titleColourFor(displayTitle, null) : titleColourFor(displayTitle, item.colour),
      progressPct,
      isPaused: isQueueItemPaused(item.state),
      bucket,
      statusLabel,
      canWatchNow: canWatchNow(item),
      findAnotherTarget,
    });
  }

  return out;
}

export function splitQueueGroups(items: ReadonlyArray<EnrichedDownloadItem>): GroupedDownloads {
  const incoming: EnrichedDownloadItem[] = [];
  const waiting: EnrichedDownloadItem[] = [];
  const finished: EnrichedDownloadItem[] = [];

  for (const entry of items) {
    if (entry.bucket === 'incoming') incoming.push(entry);
    else if (entry.bucket === 'waiting') waiting.push(entry);
    else finished.push(entry);
  }

  return { incoming, waiting, finished };
}

export function filterDownloadItems(
  items: ReadonlyArray<EnrichedDownloadItem>,
  query: string,
  resolution: ResolutionKey,
): EnrichedDownloadItem[] {
  const tokens = query
    .trim()
    .toLowerCase()
    .replace(/_/g, ' ')
    .split(/\s+/)
    .filter(Boolean);

  return items.filter((entry) => {
    const resInfo = detectQueueResolution(entry.item.name);
    if (resolution !== 'all' && resInfo.key !== resolution) return false;
    if (tokens.length === 0) return true;
    const extraHaystack = `${entry.displayTitle} ${entry.statusLabel}`.toLowerCase();
    const matchedBase = matchesQueueQuery(entry.item, tokens, resInfo);
    if (matchedBase) return true;
    const combined = `${entry.item.name} ${entry.item.category} ${entry.item.state} ${extraHaystack} ${resInfo.label || ''} ${resInfo.key || ''}`
      .toLowerCase()
      .replace(/_/g, ' ');
    return tokens.every((tok) => combined.includes(tok));
  });
}

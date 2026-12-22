import type { QueueTorrentItem } from '@/types/api';

export type QueueTorrentDisplayItem = QueueTorrentItem & {
  download_speed_formatted?: string;
  upload_speed_formatted?: string;
};

export type QueueAction = 'pause' | 'resume' | 'delete';
export type ResolutionKey = 'all' | '2160p' | '1080p' | '720p' | '480p' | 'vr';

export interface StoryboardFrame {
  url: string;
  timeSeconds: number;
  label: string;
}

export interface StoryboardState {
  frames: Array<StoryboardFrame | null>;
  durationSeconds: number;
  loading: boolean;
  error: string | null;
  partial: boolean;
}

export const DOWNLOADS_PAGE_SIZE = 10;
export const STORYBOARD_SLICE_COUNT = 5;
export const STORYBOARD_SLICE_MS = 1000;

export const RESOLUTION_OPTIONS: Array<{ value: ResolutionKey; label: string }> = [
  { value: 'all', label: 'All resolutions' },
  { value: '2160p', label: '4K / 2160p' },
  { value: '1080p', label: '1080p' },
  { value: '720p', label: '720p' },
  { value: '480p', label: '480p / SD' },
  { value: 'vr', label: 'VR / 180°' },
];

export function detectQueueResolution(
  name: string,
): { key: Exclude<ResolutionKey, 'all'> | null; label: string | null } {
  const norm = (name || '').toLowerCase().replace(/_/g, ' ');
  if (/\b(?:2160p|4k|uhd)\b/.test(norm)) return { key: '2160p', label: '4K UHD' };
  if (/\b(?:1080p|fhd)\b/.test(norm)) return { key: '1080p', label: '1080p' };
  if (/\b720p\b/.test(norm)) return { key: '720p', label: '720p' };
  if (/\b(?:480p|360p|sd|dvdrip|web-?sd)\b/.test(norm)) return { key: '480p', label: '480p' };
  if (/\b(?:vr|vr180|180x180|360x180|sbs|oculus|gearvr)\b/.test(norm)) return { key: 'vr', label: 'VR' };
  return { key: null, label: null };
}

export function formatDurationLabel(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(whole / 3600);
  const mins = Math.floor((whole % 3600) / 60);
  const secs = whole % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${mins}:${pad(secs)}`;
}

export type QueueStateTone = 'active' | 'done' | 'paused' | 'error' | 'queued';

export interface QueueStateDisplay {
  label: string;
  tone: QueueStateTone;
}

const RAW_STATE_MAP: Record<string, QueueStateDisplay> = {
  downloading: { label: 'Downloading', tone: 'active' },
  forceddl: { label: 'Downloading', tone: 'active' },
  metadl: { label: 'Finding peers', tone: 'active' },
  forcedmetadl: { label: 'Finding peers', tone: 'active' },
  stalleddl: { label: 'Stalled', tone: 'error' },
  queueddl: { label: 'Queued', tone: 'queued' },
  pauseddl: { label: 'Paused', tone: 'paused' },
  stoppeddl: { label: 'Paused', tone: 'paused' },
  uploading: { label: 'Seeding', tone: 'done' },
  forcedup: { label: 'Seeding', tone: 'done' },
  stalledup: { label: 'Seeding', tone: 'done' },
  queuedup: { label: 'Queued', tone: 'done' },
  pausedup: { label: 'Complete', tone: 'done' },
  stoppedup: { label: 'Complete', tone: 'done' },
  checkingdl: { label: 'Checking', tone: 'queued' },
  checkingup: { label: 'Checking', tone: 'queued' },
  checkingresumedata: { label: 'Checking', tone: 'queued' },
  moving: { label: 'Moving', tone: 'queued' },
  allocating: { label: 'Preparing', tone: 'queued' },
  error: { label: 'Error', tone: 'error' },
  missingfiles: { label: 'Missing files', tone: 'error' },
};

export function isQueueItemPaused(state: string): boolean {
  const s = (state || '').toLowerCase();
  return s.includes('pause') || s.includes('stop');
}

export function isQueueItemDownloading(state: string, progressPct: number): boolean {
  const s = (state || '').toLowerCase();
  if (isQueueItemPaused(s)) return false;
  if (s === 'error' || s === 'missingfiles') return false;
  if (s.includes('up') || Number(progressPct || 0) >= 100) return false;
  return true;
}

export function formatQueueState(state: string, progressPct: number): QueueStateDisplay {
  const raw = (state || '').trim();
  const key = raw.toLowerCase();
  const mapped = RAW_STATE_MAP[key];
  if (mapped) return mapped;
  if (key.includes('error') || key.includes('missing')) {
    return { label: 'Error', tone: 'error' };
  }
  if (isQueueItemPaused(key)) {
    return { label: progressPct >= 100 ? 'Complete' : 'Paused', tone: progressPct >= 100 ? 'done' : 'paused' };
  }
  if (progressPct >= 100 || key.includes('up')) {
    return { label: 'Seeding', tone: 'done' };
  }
  if (key.includes('dl') || key.includes('download')) {
    return { label: 'Downloading', tone: 'active' };
  }
  return { label: raw || 'Unknown', tone: 'queued' };
}

export function matchesQueueQuery(
  item: QueueTorrentItem,
  queryTokens: string[],
  resInfo: { key: Exclude<ResolutionKey, 'all'> | null; label: string | null },
): boolean {
  if (queryTokens.length === 0) return true;
  const stateDisplay = formatQueueState(item.state || '', Number(item.progress || 0));
  const haystackParts = [
    item.name || '',
    item.category || '',
    item.state || '',
    stateDisplay.label,
    resInfo.label || '',
    resInfo.key || '',
  ];
  if (resInfo.key === '2160p') haystackParts.push('4k', 'uhd', '2160p');
  if (resInfo.key === '1080p') haystackParts.push('1080p', 'fhd');
  if (resInfo.key === '480p') haystackParts.push('480p', 'sd');
  const norm = haystackParts.join(' ').toLowerCase().replace(/_/g, ' ');
  return queryTokens.every((tok) => norm.includes(tok));
}

import type { PlaybackProgressItem } from '@/types/api';

export const POLL_INTERVAL_MS = 5000;
export const MANIFEST_CACHE_TTL_MS = 60_000;

export function readInitialQuery(): string {
  try {
    const fromUrl = new URLSearchParams(window.location.search).get('q')?.trim();
    if (fromUrl) {
      sessionStorage.removeItem('muuvies_pending_q');
      return fromUrl;
    }
    const pending = sessionStorage.getItem('muuvies_pending_q')?.trim() || '';
    if (pending) {
      sessionStorage.removeItem('muuvies_pending_q');
    }
    return pending;
  } catch {
    return '';
  }
}

export function formatCountdown(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export function readSidebarCollapsed(): boolean {
  try {
    return localStorage.getItem('muuvies_sidebar_collapsed') === '1';
  } catch {
    return false;
  }
}

export function saveSidebarCollapsed(collapsed: boolean): void {
  try {
    localStorage.setItem('muuvies_sidebar_collapsed', collapsed ? '1' : '0');
  } catch {
    // ignore storage errors
  }
}

export function readActivitySeenMs(): number {
  try {
    const raw = localStorage.getItem('muuvies_activity_seen_ms');
    if (raw !== null) {
      const parsed = Number(raw);
      if (Number.isFinite(parsed) && parsed > 0) return parsed;
    }
    const now = Date.now();
    localStorage.setItem('muuvies_activity_seen_ms', String(now));
    return now;
  } catch {
    return Date.now();
  }
}

export function saveActivitySeenMs(seenAtMs: number): void {
  try {
    localStorage.setItem('muuvies_activity_seen_ms', String(seenAtMs));
  } catch {
    // Ignore storage failures in restricted browsing contexts.
  }
}

export function calcPlaybackPct(
  item: Omit<PlaybackProgressItem, 'progress_pct'> & { progress_pct?: number | null },
): number {
  if (typeof item.progress_pct === 'number' && !Number.isNaN(item.progress_pct)) {
    return Math.max(0, Math.min(100, Math.round(item.progress_pct)));
  }
  if (item.duration_seconds > 0) {
    return Math.max(0, Math.min(100, Math.round((item.position_seconds / item.duration_seconds) * 100)));
  }
  return 0;
}

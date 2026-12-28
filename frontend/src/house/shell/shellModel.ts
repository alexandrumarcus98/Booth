import type { LocalSuggestionItem, ServiceHealthItem } from '@/types/api';

export interface HouseSuggestion {
  title: string;
  source: 'library' | 'history' | 'other';
  year?: number | null;
  res?: string | null;
}

export interface GroupedSuggestions {
  owned: HouseSuggestion[];
  other: HouseSuggestion[];
}

export interface LocalLibrarySuggestionSource {
  title: string;
  year?: number | string | null;
  isAdult?: boolean;
}

function normTitle(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, ' ');
}

function looksAdultTerm(value: string): boolean {
  const lower = value.toLowerCase();
  return /\b(adult|xxx|nsfw|whisparr|porn|jav)\b/.test(lower);
}

/** Format remaining vault unlock seconds as whole minutes ("29m") or "< 1m". */
export function formatVaultMinutes(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  if (safe < 60) return '< 1m';
  return `${Math.floor(safe / 60)}m`;
}

/** Build a plain-words offline notice for disconnected services, or null when all are up. */
export function offlineNotice(
  services: ReadonlyArray<Pick<ServiceHealthItem, 'name' | 'connected'>> | null | undefined,
): string | null {
  if (!services || services.length === 0) return null;
  const offline = services.filter((s) => !s.connected).map((s) => s.name.trim()).filter(Boolean);
  if (offline.length === 0) return null;
  if (offline.length === 1) return `${offline[0]} is offline`;
  if (offline.length === 2) return `${offline[0]} and ${offline[1]} are offline`;
  return `${offline.slice(0, -1).join(', ')} and ${offline[offline.length - 1]} are offline`;
}

/** Return true when pressing `/` should move focus to the desktop search box. */
export function shouldFocusSearchOnSlash(target: EventTarget | null): boolean {
  if (!target || typeof target !== 'object') return true;
  const el = target as {
    tagName?: string;
    isContentEditable?: boolean;
    getAttribute?: (name: string) => string | null;
    closest?: (selector: string) => unknown;
  };
  const tag = (el.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return false;
  if (el.isContentEditable) return false;
  const contentEditable = el.getAttribute?.('contenteditable');
  if (contentEditable === '' || contentEditable === 'true') return false;
  if (typeof el.closest === 'function' && el.closest('[contenteditable="true"], [contenteditable=""]')) {
    return false;
  }
  return true;
}

/**
 * Group suggestions with owned titles first, deduplicated case-insensitively.
 * When `vaultUnlocked` is false, adult library items and adult history terms are dropped.
 */
export function groupSuggestions(
  query: string,
  localLibrary: ReadonlyArray<LocalLibrarySuggestionSource>,
  remoteSuggestions: ReadonlyArray<LocalSuggestionItem>,
  vaultUnlocked: boolean,
  maxTotal = 8,
): GroupedSuggestions {
  const q = normTitle(query);
  if (q.length < 2) return { owned: [], other: [] };

  const seen = new Set<string>();
  const owned: HouseSuggestion[] = [];
  const other: HouseSuggestion[] = [];
  const count = () => owned.length + other.length;

  const parseYear = (y: number | string | null | undefined): number | null => {
    const n = typeof y === 'number' ? y : y ? Number(y) : 0;
    return Number.isFinite(n) && n > 0 ? Math.floor(n) : null;
  };

  for (const item of localLibrary) {
    if (count() >= maxTotal) break;
    if (item.isAdult && !vaultUnlocked) continue;
    const key = normTitle(item.title);
    if (!key || !key.includes(q) || seen.has(key)) continue;
    seen.add(key);
    owned.push({
      title: item.title.trim(),
      source: 'library',
      year: parseYear(item.year),
    });
  }

  for (const item of remoteSuggestions) {
    if (count() >= maxTotal) break;
    const title = (item.title || '').trim();
    const key = normTitle(title);
    if (!key || seen.has(key)) continue;
    const src = (item.source || '').toLowerCase();
    if (!vaultUnlocked && (src === 'adult' || src === 'whisparr' || looksAdultTerm(title))) {
      continue;
    }
    seen.add(key);
    if (src === 'library') {
      owned.push({
        title,
        source: 'library',
        year: parseYear(item.year),
        res: item.res ?? null,
      });
    } else {
      other.push({
        title,
        source: src === 'history' ? 'history' : 'other',
        year: parseYear(item.year),
        res: item.res ?? null,
      });
    }
  }

  return { owned, other };
}

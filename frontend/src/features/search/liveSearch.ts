import type { SuggestionItem } from '@/types/api';
import type { CategoryKey } from './types';

export const LIVE_SEARCH_DEBOUNCE_MS = 400;
export const LIVE_SEARCH_MIN_CHARS = 3;

interface NetworkInformationLike {
  saveData?: boolean;
  effectiveType?: string;
}

export function shouldSkipLiveSearchForNetwork(): boolean {
  if (typeof navigator === 'undefined') return false;
  const conn = (navigator as Navigator & { connection?: NetworkInformationLike }).connection;
  if (!conn) return false;
  if (conn.saveData) return true;
  const eff = (conn.effectiveType || '').toLowerCase();
  return eff === 'slow-2g' || eff === '2g';
}

export function isNavigatingSuggestionPrefix(
  query: string,
  suggestOpen: boolean,
  activeSuggestIdx: number,
  suggestions: SuggestionItem[],
): boolean {
  if (!suggestOpen || activeSuggestIdx < 0 || activeSuggestIdx >= suggestions.length) {
    return false;
  }
  const activeTitle = (suggestions[activeSuggestIdx]?.title || '').trim().toLowerCase();
  const normQuery = query.trim().toLowerCase();
  if (!activeTitle || !normQuery) return false;
  return activeTitle.startsWith(normQuery);
}

export interface ShouldTriggerLiveSearchArgs {
  query: string;
  category: CategoryKey;
  suggestOpen: boolean;
  activeSuggestIdx: number;
  suggestions: SuggestionItem[];
  lastFetchedQuery: string | null;
  lastInFlightQuery: string | null;
  skipForNetwork: boolean;
}

export function shouldTriggerLiveSearch({
  query,
  category,
  suggestOpen,
  activeSuggestIdx,
  suggestions,
  lastFetchedQuery,
  lastInFlightQuery,
  skipForNetwork,
}: ShouldTriggerLiveSearchArgs): boolean {
  if (skipForNetwork) return false;
  // Never stream adult queries over GET EventSource.
  if (category === 'adult') return false;
  const trimmed = query.trim();
  if (trimmed.length < LIVE_SEARCH_MIN_CHARS) return false;
  if (isNavigatingSuggestionPrefix(trimmed, suggestOpen, activeSuggestIdx, suggestions)) {
    return false;
  }
  const lower = trimmed.toLowerCase();
  if (lower === lastFetchedQuery || lower === lastInFlightQuery) return false;
  return true;
}

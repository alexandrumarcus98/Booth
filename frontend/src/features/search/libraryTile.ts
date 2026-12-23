import type { LibraryItem } from '@/types/api';

export interface MissingSearchTarget {
  query: string;
  category: 'movies' | 'tv';
}

/** Resolve search destination for a missing library title; never emits adult queries to GET URLs. */
export function resolveMissingSearchTarget(item: LibraryItem, playId: string): MissingSearchTarget | null {
  const pid = (playId || '').toLowerCase();
  const itemType = (item.type || '').toLowerCase();
  if (pid.startsWith('whisparr:') || /adult|xxx|whisparr/.test(itemType)) {
    return null;
  }
  const title = (item.title || '').trim();
  if (!title) return null;
  const isShow = pid.startsWith('sonarr:') || /show|series|tv|episode/.test(itemType);
  return { query: title, category: isShow ? 'tv' : 'movies' };
}

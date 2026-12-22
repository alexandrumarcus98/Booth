import { describe, expect, it } from 'vitest';
import {
  canCommitLiveSearch,
  isNavigatingSuggestionPrefix,
  shouldTriggerLiveSearch,
} from './liveSearch';
import type { SuggestionItem } from '@/types/api';

const suggestions: SuggestionItem[] = [
  { title: 'Interstellar', category: 'movies', source: 'library', year: 2014 },
  { title: 'Inception', category: 'movies', source: 'library', year: 2010 },
];

describe('isNavigatingSuggestionPrefix', () => {
  it('returns true only when navigating a matching suggestion prefix', () => {
    expect(isNavigatingSuggestionPrefix('inter', true, 0, suggestions)).toBe(true);
    expect(isNavigatingSuggestionPrefix('inter', true, -1, suggestions)).toBe(false);
    expect(isNavigatingSuggestionPrefix('inter', false, 0, suggestions)).toBe(false);
    expect(isNavigatingSuggestionPrefix('matrix', true, 0, suggestions)).toBe(false);
  });
});

describe('shouldTriggerLiveSearch', () => {
  const base = {
    query: 'dune',
    category: 'all' as const,
    suggestOpen: false,
    activeSuggestIdx: -1,
    suggestions,
    lastFetchedQuery: null,
    lastInFlightQuery: null,
    skipForNetwork: false,
  };

  it('triggers for normal queries >= 3 chars', () => {
    expect(shouldTriggerLiveSearch(base)).toBe(true);
  });

  it('skips short queries, adult category, and save-data/slow connections', () => {
    expect(shouldTriggerLiveSearch({ ...base, query: 'du' })).toBe(false);
    expect(shouldTriggerLiveSearch({ ...base, category: 'adult' })).toBe(false);
    expect(shouldTriggerLiveSearch({ ...base, skipForNetwork: true })).toBe(false);
  });

  it('skips when navigating a suggestion prefix or query is already fetched/in-flight', () => {
    expect(
      shouldTriggerLiveSearch({
        ...base,
        query: 'inter',
        suggestOpen: true,
        activeSuggestIdx: 0,
      }),
    ).toBe(false);
    expect(shouldTriggerLiveSearch({ ...base, lastFetchedQuery: 'dune' })).toBe(false);
    expect(shouldTriggerLiveSearch({ ...base, lastInFlightQuery: 'dune' })).toBe(false);
  });
});

describe('canCommitLiveSearch', () => {
  const inFlight = { query: 'dune', category: 'all' as const, deep: false, vaultUnlocked: false };

  it('reuses the running live search when the submitted search is the same', () => {
    expect(canCommitLiveSearch(inFlight, { ...inFlight, query: ' Dune ' })).toBe(true);
  });

  it('starts a new search when nothing is running or anything differs', () => {
    expect(canCommitLiveSearch(null, inFlight)).toBe(false);
    expect(canCommitLiveSearch(inFlight, { ...inFlight, query: 'dune two' })).toBe(false);
    expect(canCommitLiveSearch(inFlight, { ...inFlight, category: 'movies' })).toBe(false);
    expect(canCommitLiveSearch(inFlight, { ...inFlight, deep: true })).toBe(false);
    expect(canCommitLiveSearch(inFlight, { ...inFlight, vaultUnlocked: true })).toBe(false);
  });
});

import { describe, expect, it } from 'vitest';
import type { LibraryResponse, SearchResultItem } from '@/types/api';
import { findOwnedMatches, groupSearchResults } from './searchModel';

function makeRel(overrides: Partial<SearchResultItem>): SearchResultItem {
  return {
    guid: 'g1',
    title: 'Sample.Film.2024.1080p.WEB-DL',
    indexer: 'Mock',
    size: 1024 ** 3,
    size_formatted: '1.0 GB',
    seeders: 10,
    leechers: 1,
    category: 'Movies',
    ai_pick: false,
    already_grabbed: false,
    in_library: false,
    is_pack: false,
    can_grab: true,
    ...overrides,
  };
}

describe('findOwnedMatches', () => {
  it('returns matching non-adult titles only', () => {
    const lib: LibraryResponse = {
      movies: [{ id: 1, title_id: 'radarr:1', title: 'Metropolis', year: 1927, has_file: true }],
      shows: [{ id: 2, title_id: 'sonarr:2', title: 'Metro Station', year: 2020, has_file: true }],
      adult: [{ id: 9, title_id: 'whisparr:9', title: 'Metro Secret', year: 2024, has_file: true }],
      total_movies: 1,
      total_shows: 1,
      total_adult: 1,
    };
    const hits = findOwnedMatches('met', lib);
    expect(hits.map((h) => h.title)).toEqual(['Metropolis', 'Metro Station']);
  });
});

describe('groupSearchResults', () => {
  it('groups movies by name+year and shows by show_key, keeping games and vault in unmatched', () => {
    const lib: LibraryResponse = {
      movies: [{ id: 5, title_id: 'radarr:5', title: 'Dune Part Two', year: 2024, has_file: true }],
      shows: [],
      adult: [],
      total_movies: 1,
      total_shows: 0,
      total_adult: 0,
    };
    const results: SearchResultItem[] = [
      makeRel({ guid: 'm1', title: 'Dune.Part.Two.2024.2160p.WEB-DL', resolution: '2160p', muuvies_score: 90 }),
      makeRel({ guid: 'm2', title: 'Dune Part Two 2024 1080p BluRay', resolution: '1080p', muuvies_score: 70 }),
      makeRel({ guid: 's1', title: 'Severance.S02E01.1080p', category: 'TV Shows', season: 2, show_key: 'severance', muuvies_score: 85 }),
      makeRel({ guid: 'g1', title: 'Cool.Game.2025.REPACK', category: 'PC/Games' }),
      makeRel({ guid: 'a1', title: 'Vault.Clip.2025.2160p', category: 'adult', is_adult: true }),
      makeRel({ guid: 'u1', title: 'Unknown.Raw.File.NoYear' }),
    ];

    const locked = groupSearchResults(results, 'all', false, lib);
    expect(locked.titles.map((t) => t.title)).toEqual(['Dune Part Two', 'Severance']);
    expect(locked.titles[0].ownedTitleId).toBe('radarr:5');
    expect(locked.titles[0].bestResolution).toBe('2160p');
    expect(locked.unmatched.map((r) => r.guid)).toEqual(['g1', 'u1']);

    const unlocked = groupSearchResults(results, 'all', true, lib);
    expect(unlocked.unmatched.map((r) => r.guid)).toEqual(['g1', 'a1', 'u1']);
  });
});

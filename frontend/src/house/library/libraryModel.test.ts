import { describe, expect, it } from 'vitest';
import type { LibraryResponse, PlaybackProgressItem } from '@/types/api';
import {
  buildLibraryCounts,
  filterAndSortLibrary,
  libraryCardFact,
} from './libraryModel';

function makeLib(): LibraryResponse {
  return {
    movies: [
      { id: 1, title_id: 'radarr:1', title: 'Zeta', year: 2020, resolution: '2160p', has_file: true, added_at: 300 },
      { id: 2, title_id: 'radarr:2', title: 'Alpha', year: 1995, resolution: '1080p', has_file: false, added_at: 100 },
    ],
    shows: [
      { id: 3, title_id: 'sonarr:3', title: 'Beta Show', year: 2022, resolution: '1080p', has_file: true, episode_count: 8, added_at: 200 },
    ],
    adult: [
      { id: 9, title_id: 'whisparr:9', title: 'Vault Item', year: 2024, has_file: true, added_at: 400 },
    ],
    total_movies: 2,
    total_shows: 1,
    total_adult: 1,
  };
}

describe('libraryCardFact', () => {
  it('follows priority: downloading > not downloaded > time left > episodes > year', () => {
    expect(libraryCardFact({ id: 1, title: 'A', has_file: false, download_pct: 62, year: 2020 })).toBe(
      'Downloading 62%',
    );
    expect(libraryCardFact({ id: 1, title: 'A', has_file: false, year: 2020 })).toBe(
      'Not downloaded',
    );
    const prog: PlaybackProgressItem = {
      item_id: 'radarr:1',
      title: 'A',
      position_seconds: 600,
      duration_seconds: 4080,
      progress_pct: 15,
      completed: false,
    };
    expect(libraryCardFact({ id: 1, title: 'A', has_file: true, episode_count: 8, year: 2020 }, prog)).toBe(
      '58m left',
    );
    expect(libraryCardFact({ id: 1, title: 'A', has_file: true, episode_count: 8, year: 2020 })).toBe(
      '8 episodes',
    );
    expect(libraryCardFact({ id: 1, title: 'A', has_file: true, episode_count: 1, year: 2020 })).toBe(
      '1 episode',
    );
    expect(libraryCardFact({ id: 1, title: 'A', has_file: true, year: 1999 })).toBe('1999');
  });
});

describe('buildLibraryCounts & filterAndSortLibrary', () => {
  it('hides vault items and forces tab away from vault when locked', () => {
    const lib = makeLib();
    expect(buildLibraryCounts(lib, false)).toEqual({ all: 3, movies: 2, shows: 1, vault: 0 });
    expect(buildLibraryCounts(lib, true)).toEqual({ all: 4, movies: 2, shows: 1, vault: 1 });

    const locked = filterAndSortLibrary({
      library: lib,
      playbackItems: [],
      vaultUnlocked: false,
      tab: 'vault',
      sort: 'recent',
      quality: 'all',
      availability: 'all',
      search: '',
    });
    expect(locked.map((e) => e.title)).toEqual(['Zeta', 'Beta Show', 'Alpha']);
  });

  it('filters by quality, availability, and search, and sorts by name or year', () => {
    const lib = makeLib();
    const res = filterAndSortLibrary({
      library: lib,
      playbackItems: [],
      vaultUnlocked: false,
      tab: 'all',
      sort: 'name',
      quality: '1080p',
      availability: 'missing',
      search: 'alp',
    });
    expect(res.map((e) => e.title)).toEqual(['Alpha']);

    const byYear = filterAndSortLibrary({
      library: lib,
      playbackItems: [],
      vaultUnlocked: false,
      tab: 'all',
      sort: 'year',
      quality: 'all',
      availability: 'all',
      search: '',
    });
    expect(byYear.map((e) => e.title)).toEqual(['Beta Show', 'Zeta', 'Alpha']);
  });
});

import { describe, expect, it } from 'vitest';
import type { LibraryResponse, PlaybackProgressItem } from '@/types/api';
import { SET_COLOURS, formatTimeLeft, pickHomeLayout, titleColourFor } from './homeModel';

function makeLibrary(overrides: Partial<LibraryResponse> = {}): LibraryResponse {
  return {
    movies: [],
    shows: [],
    adult: [],
    total_movies: 0,
    total_shows: 0,
    total_adult: 0,
    ...overrides,
  };
}

function makeProgress(overrides: Partial<PlaybackProgressItem>): PlaybackProgressItem {
  return {
    item_id: 'radarr:1',
    title: 'Sample Film',
    position_seconds: 1200,
    duration_seconds: 6000,
    progress_pct: 20,
    completed: false,
    updated_at: '2026-12-28T10:00:00Z',
    ...overrides,
  };
}

describe('formatTimeLeft', () => {
  it('formats hours, minutes, and sub-minute values', () => {
    expect(formatTimeLeft(0)).toBeNull();
    expect(formatTimeLeft(-10)).toBeNull();
    expect(formatTimeLeft(45)).toBe('< 1m left');
    expect(formatTimeLeft(58 * 60)).toBe('58m left');
    expect(formatTimeLeft(60 * 60)).toBe('1h left');
    expect(formatTimeLeft(102 * 60)).toBe('1h 42m left');
  });
});

describe('titleColourFor', () => {
  it('uses valid hex colours and falls back deterministically to the approved set', () => {
    expect(titleColourFor('Any Film', '#55B3A6')).toBe('#55b3a6');
    const fallbackA = titleColourFor('Film Without Colour', null);
    const fallbackB = titleColourFor('Film Without Colour', 'invalid');
    expect(fallbackA).toBe(fallbackB);
    expect(SET_COLOURS).toContain(fallbackA);
  });
});

describe('pickHomeLayout', () => {
  it('puts most recently updated unfinished item in hero, next 2 in side, 4th+ in keepWatching', () => {
    const library = makeLibrary({
      movies: [
        { id: 1, title_id: 'radarr:1', title: 'Alpha', has_file: true, colour: '#b79be0', added_at: 100 },
        { id: 2, title_id: 'radarr:2', title: 'Beta', has_file: true, colour: '#55b3a6', added_at: 200 },
      ],
      total_movies: 2,
    });
    const playbackItems = [
      makeProgress({ item_id: 'radarr:1', title: 'Alpha', updated_at: '2026-12-28T09:00:00Z' }),
      makeProgress({ item_id: 'radarr:2', title: 'Beta', updated_at: '2026-12-28T12:00:00Z' }),
      makeProgress({ item_id: 'radarr:3', title: 'Gamma', updated_at: '2026-12-28T11:00:00Z' }),
      makeProgress({ item_id: 'radarr:4', title: 'Delta', updated_at: '2026-12-28T08:00:00Z' }),
      makeProgress({ item_id: 'radarr:5', title: 'Done', completed: true, updated_at: '2026-12-28T13:00:00Z' }),
    ];

    const layout = pickHomeLayout({ library, playbackItems, vaultUnlocked: false });
    expect(layout.empty).toBe(false);
    expect(layout.hero?.title).toBe('Beta');
    expect(layout.hero?.action).toBe('resume');
    expect(layout.hero?.colour).toBe('#55b3a6');
    expect(layout.side.map((i) => i.title)).toEqual(['Gamma', 'Alpha']);
    expect(layout.keepWatching.map((i) => i.title)).toEqual(['Delta']);
    expect(layout.addedLately.map((i) => i.title)).toEqual(['Beta', 'Alpha']);
  });

  it('uses newest ready title as hero (watch) when nothing to resume, excluding missing items', () => {
    const library = makeLibrary({
      movies: [
        { id: 1, title_id: 'radarr:1', title: 'Old', has_file: true, added_at: 10 },
        { id: 2, title_id: 'radarr:2', title: 'Missing', has_file: false, added_at: 999 },
        { id: 3, title_id: 'radarr:3', title: 'Newest', has_file: true, added_at: 500 },
      ],
      total_movies: 3,
    });

    const layout = pickHomeLayout({ library, playbackItems: [], vaultUnlocked: false });
    expect(layout.empty).toBe(false);
    expect(layout.hero?.title).toBe('Newest');
    expect(layout.hero?.action).toBe('watch');
    expect(layout.side).toEqual([]);
    expect(layout.keepWatching).toEqual([]);
    expect(layout.addedLately.map((i) => i.title)).toEqual(['Old']);
  });

  it('returns empty state when library has no ready items and nothing to resume', () => {
    const layout = pickHomeLayout({
      library: makeLibrary({
        movies: [{ id: 1, title_id: 'radarr:1', title: 'Wanted', has_file: false }],
        total_movies: 1,
      }),
      playbackItems: [],
      vaultUnlocked: false,
    });
    expect(layout.empty).toBe(true);
    expect(layout.hero).toBeNull();
  });

  it('strips whisparr and unmatched qb items when vault is locked', () => {
    const library = makeLibrary({
      movies: [{ id: 'qb:safe', title_id: 'qb:safe', title: 'Safe Film', has_file: true, added_at: 10 }],
      adult: [{ id: 9, title_id: 'whisparr:9', title: 'Secret', has_file: true, added_at: 999 }],
      total_movies: 1,
      total_adult: 1,
    });
    const playbackItems = [
      makeProgress({ item_id: 'whisparr:9', title: 'Secret', updated_at: '2026-12-28T14:00:00Z' }),
      makeProgress({ item_id: 'qb:unknown', title: 'Mystery', updated_at: '2026-12-28T13:00:00Z' }),
      makeProgress({ item_id: 'qb:safe', title: 'Safe Film', updated_at: '2026-12-28T12:00:00Z' }),
    ];

    const locked = pickHomeLayout({ library, playbackItems, vaultUnlocked: false });
    expect(locked.hero?.title).toBe('Safe Film');
    expect(locked.side).toEqual([]);
    expect(locked.addedLately.map((i) => i.title)).toEqual(['Safe Film']);
    expect(locked.totalTitles).toBe(1);

    const unlocked = pickHomeLayout({ library, playbackItems, vaultUnlocked: true });
    expect(unlocked.hero?.title).toBe('Secret');
    expect(unlocked.hero?.isAdult).toBe(true);
    expect(unlocked.totalTitles).toBe(2);
  });

  it('handles 60-letter names, Romanian diacritics, and missing art/colour gracefully', () => {
    const longTitle = 'Noaptea orașului șters în ceață ăâîșț ' + 'x'.repeat(24);
    const layout = pickHomeLayout({
      library: makeLibrary({
        movies: [
          {
            id: 42,
            title_id: 'radarr:42',
            title: longTitle,
            has_file: true,
            poster_url: null,
            backdrop_url: null,
            colour: null,
            added_at: 1,
          },
        ],
        total_movies: 1,
      }),
      playbackItems: [],
      vaultUnlocked: false,
    });

    expect(layout.hero?.title).toBe(longTitle);
    expect(layout.hero?.posterUrl).toBeNull();
    expect(layout.hero?.backdropUrl).toBeNull();
    expect(SET_COLOURS).toContain(layout.hero?.colour);
  });
});

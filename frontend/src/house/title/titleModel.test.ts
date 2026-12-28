import { describe, expect, it } from 'vitest';
import type { SearchResultItem, TitleResponse } from '@/types/api';
import {
  copyDetails,
  formatFileSize,
  formatTitleFacts,
  primaryActionFor,
  rankVersionReleases,
  titleDisplaySize,
} from './titleModel';

function makeTitle(overrides: Partial<TitleResponse> = {}): TitleResponse {
  return {
    title_id: 'radarr:1',
    kind: 'movie',
    title: 'Metropolis',
    year: 1927,
    runtime_min: 153,
    director: 'Fritz Lang',
    overview: 'A city divided.',
    colour: '#b79be0',
    state: 'ready',
    play_id: 'radarr:1',
    completed: false,
    position_seconds: 0,
    duration_seconds: 0,
    first_episode_only: false,
    copies: [
      {
        play_id: 'radarr:1',
        resolution: '1080p',
        source: 'BluRay',
        size_bytes: 5.4 * 1024 ** 3,
        state: 'ready',
      },
    ],
    ...overrides,
  };
}

describe('titleDisplaySize', () => {
  it('matches design §3 breakpoints', () => {
    expect(titleDisplaySize('Metropolis')).toBe('xl'); // 10
    expect(titleDisplaySize('The General 1926')).toBe('lg'); // 16
    expect(titleDisplaySize('A Slightly Longer Film Title')).toBe('md'); // 28
    expect(titleDisplaySize('A'.repeat(45))).toBe('sm');
  });
});

describe('formatTitleFacts', () => {
  it('joins year, runtime, and director, and hides facts for adult titles', () => {
    expect(formatTitleFacts(makeTitle())).toBe('1927, 2h 33m, directed by Fritz Lang');
    expect(formatTitleFacts(makeTitle({ director: null, runtime_min: 45 }))).toBe('1927, 45m');
    expect(formatTitleFacts(makeTitle({ kind: 'adult' }))).toBeNull();
  });
});

describe('primaryActionFor', () => {
  it('chooses Resume when unfinished progress exists on a ready title', () => {
    const action = primaryActionFor(
      makeTitle({ position_seconds: 3060, duration_seconds: 9180, completed: false }),
    );
    expect(action.label).toBe('Resume');
    expect(action.action).toBe('resume');
    expect(action.meta).toBe('1h 42m left');
  });

  it('chooses Watch first episode for Sonarr shows with first_episode_only', () => {
    const action = primaryActionFor(makeTitle({ kind: 'tv', first_episode_only: true }));
    expect(action.label).toBe('Watch first episode');
    expect(action.action).toBe('watch_first_episode');
  });

  it('chooses Watch now when downloading with a playable id', () => {
    const action = primaryActionFor(
      makeTitle({ state: 'downloading', download_pct: 62, play_id: 'qb:abc' }),
    );
    expect(action.label).toBe('Watch now');
    expect(action.meta).toBe('Downloading 62%');
  });

  it('chooses Get the best version when missing', () => {
    const action = primaryActionFor(
      makeTitle({ state: 'missing', play_id: null, copies: [] }),
    );
    expect(action.label).toBe('Get the best version');
    expect(action.action).toBe('get');
    expect(action.meta).toBe('Not downloaded');
  });
});

describe('formatFileSize & copyDetails', () => {
  it('formats GB and MB cleanly', () => {
    expect(formatFileSize(5.4 * 1024 ** 3)).toBe('5.4 GB');
    expect(formatFileSize(820 * 1024 ** 2)).toBe('820 MB');
    expect(
      copyDetails({
        play_id: 'radarr:1',
        resolution: '1080p',
        source: 'BluRay',
        size_bytes: 5.4 * 1024 ** 3,
        state: 'ready',
      }),
    ).toBe('1080p · BluRay · 5.4 GB');
  });
});

describe('rankVersionReleases', () => {
  it('puts ai_pick first, then score, then seeders', () => {
    const r = [
      { guid: 'a', title: 'A', seeders: 20, quality_score: 70 },
      { guid: 'b', title: 'B', seeders: 5, quality_score: 90 },
      { guid: 'c', title: 'C', seeders: 10, quality_score: 50, ai_pick: true },
    ] as SearchResultItem[];
    const ranked = rankVersionReleases(r);
    expect(ranked.bestGuid).toBe('c');
    expect(ranked.sorted.map((x) => x.guid)).toEqual(['c', 'b', 'a']);
  });
});

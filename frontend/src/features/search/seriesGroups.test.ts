import { describe, expect, it } from 'vitest';
import { groupSeries, seasonLabel } from './seriesGroups';

function row(guid: string, title: string, extra: Record<string, unknown> = {}) {
  return {
    guid,
    title,
    category: 'TV Shows',
    ai_pick: false,
    already_grabbed: false,
    can_grab: true,
    in_library: false,
    indexer: 'x',
    leechers: 0,
    seeders: 1,
    size: 1,
    size_formatted: '1 B',
    is_pack: false,
    subtitle_langs: [],
    ...extra,
  } as never;
}

describe('seasonLabel', () => {
  it('describes packs and episodes with plurals', () => {
    expect(seasonLabel(1, 2, 3)).toBe('Season 1 · 2 packs · 3 episodes');
    expect(seasonLabel(2, 1, 0)).toBe('Season 2 · 1 pack');
    expect(seasonLabel(3, 0, 1)).toBe('Season 3 · 1 episode');
  });
});

describe('groupSeries', () => {
  it('groups by show then season, packs apart from episodes, and leaves non-series rows ungrouped', () => {
    const items = [
      row('a', 'The.Witcher.S01.1080p', { season: 1, show_key: 'the witcher', is_pack: true, resolution: '1080p' }),
      row('b', 'The Witcher S01 2160p', { season: 1, show_key: 'the witcher', is_pack: true, resolution: '2160p' }),
      row('c', 'The.Witcher.S02E01.1080p', { season: 2, episode: 1, show_key: 'the witcher', resolution: '1080p' }),
      row('d', 'Dune 2021', { season: null, show_key: null }),
    ];
    const { groups, ungrouped } = groupSeries(items);
    expect(groups).toHaveLength(1);
    expect(groups[0].title).toBe('The Witcher');
    expect(groups[0].bestResolution).toBe('2160p');
    expect(groups[0].total).toBe(3);
    expect(groups[0].seasons.map((s) => s.season)).toEqual([1, 2]);
    expect(groups[0].seasons[0].packs.map((r) => r.guid)).toEqual(['a', 'b']);
    expect(groups[0].seasons[1].episodes.map((r) => r.guid)).toEqual(['c']);
    expect(ungrouped.map((r) => r.guid)).toEqual(['d']);
  });

  it('keeps group order by the first (best-ranked) row and handles empty input', () => {
    const items = [
      row('1', 'Beta.S01', { season: 1, show_key: 'beta', is_pack: true }),
      row('2', 'Alpha.S01', { season: 1, show_key: 'alpha', is_pack: true }),
    ];
    expect(groupSeries(items).groups.map((g) => g.showKey)).toEqual(['beta', 'alpha']);
    expect(groupSeries([])).toEqual({ groups: [], ungrouped: [] });
  });
});

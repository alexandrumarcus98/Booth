import { describe, expect, it } from 'vitest';
import {
  CATEGORIES,
  canExpandFormat,
  collectNewPendingResults,
  formatCachedSeenAge,
  isAdultCategory,
  isNonAdultRow,
  itemMergeKey,
  matchesClientCategory,
  matchesFormatFilter,
  mergeSearchResults,
  normalizeMediaLookupKey,
  normRes,
  refreshCachedRowsInPlace,
  releaseFacts,
  resolveArrTarget,
  seedHealth,
  sortSearchResults,
  sortWithDisplayLock,
  splitReleaseTitle,
} from './release';

describe('normRes', () => {
  it('normalizes 4K/2160p/UHD variants', () => {
    expect(normRes('4K')).toBe('2160p');
    expect(normRes('UHD')).toBe('2160p');
    expect(normRes('2160p')).toBe('2160p');
  });

  it('normalizes 1080p/FHD, 720p, and 480p/SD variants', () => {
    expect(normRes('Full HD')).toBe('1080p');
    expect(normRes('FHD')).toBe('1080p');
    expect(normRes('720p')).toBe('720p');
    expect(normRes('SD')).toBe('480p');
  });
});

describe('splitReleaseTitle', () => {
  it('splits scene release title into readable name and technical tail', () => {
    const [name, tail] = splitReleaseTitle('Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.H.265-GRP');
    expect(name).toBe('Dune.Part.Two.2024');
    expect(tail).toBe('.2160p.WEB-DL.DDP5.1.H.265-GRP');
  });

  it('keeps original title intact when no technical token follows', () => {
    const [name, tail] = splitReleaseTitle('The Bear S03E01');
    expect(name).toBe('The Bear S03E01');
    expect(tail).toBe('');
  });
});

describe('seedHealth', () => {
  it('computes log-scale percentage and weak flag', () => {
    expect(seedHealth(0)).toEqual({ pct: 0, weak: true });
    expect(seedHealth(4).weak).toBe(true);
    expect(seedHealth(5).weak).toBe(false);
    expect(seedHealth(99)).toEqual({ pct: 100, weak: false });
    expect(seedHealth(500)).toEqual({ pct: 100, weak: false });
  });
});

function makeSearchItem(overrides: { guid: string; title: string; category: string } & Record<string, unknown>) {
  return {
    ai_pick: false,
    already_grabbed: false,
    can_grab: true,
    in_library: false,
    is_pack: false,
    subtitle_langs: [] as string[],
    indexer: 'NZBgeek',
    leechers: 0,
    seeders: 1,
    size: 1024,
    size_formatted: '1 KB',
    ...overrides,
  };
}

describe('releaseFacts', () => {
  it('deduplicates resolution badges and formats facts line', () => {
    const line = releaseFacts(
      makeSearchItem({
        guid: 'g1',
        title: 'Test Movie',
        res: '4K 2160p',
        category: 'Movies',
        indexer: 'NZBgeek',
        badges: [
          { label: '4K UHD', color: 'gold' },
          { label: 'HDR', color: 'blue' },
          'HEVC' as never,
        ],
      }),
    );
    expect(line).toBe('2160p · Movies · NZBgeek · HDR · HEVC');
  });
});

describe('resolveArrTarget and adult category guards', () => {
  it('routes categories to radarr, sonarr, or whisparr', () => {
    expect(resolveArrTarget('Movies')).toBe('radarr');
    expect(resolveArrTarget('TV')).toBe('sonarr');
    expect(resolveArrTarget('Shows')).toBe('sonarr');
    expect(resolveArrTarget('Adult')).toBe('whisparr');
    expect(resolveArrTarget('xxx')).toBe('whisparr');
  });

  it('detects adult categories and non-adult rows accurately', () => {
    expect(isAdultCategory('XXX/HD')).toBe(true);
    expect(isAdultCategory('Movies/HD')).toBe(false);
    expect(
      isNonAdultRow(makeSearchItem({ guid: '1', title: 'Movie', category: 'Movies' }), 'all'),
    ).toBe(true);
    expect(
      isNonAdultRow(makeSearchItem({ guid: '2', title: 'Clip', category: 'XXX/HD' }), 'all'),
    ).toBe(false);
    expect(
      isNonAdultRow(makeSearchItem({ guid: '3', title: 'Movie', category: 'Movies' }), 'adult'),
    ).toBe(false);
  });
});

describe('normalizeMediaLookupKey', () => {
  it('strips scene tags and buckets by tv/movie/multi', () => {
    expect(normalizeMediaLookupKey('Severance.S02E01.1080p.ATVP.WEB-DL.mkv', 'TV')).toBe(
      'tv:severance',
    );
    expect(normalizeMediaLookupKey('Oppenheimer.2023.2160p.REMUX.HEVC.mkv', 'Movies')).toBe(
      'movie:oppenheimer 2023',
    );
  });
});

describe('matchesFormatFilter parity with backend matches_format_filter', () => {
  it('matches resolution, codec, container, underscore titles, and res fallback accurately', () => {
    const r4k = makeSearchItem({ guid: '1', title: 'Dune.2024.2160p.UHD.HEVC.MP4', category: 'Movies' });
    const r4kAlias = makeSearchItem({ guid: '2', title: 'Dune 4K WEB-DL', category: 'Movies' });
    const r1080 = makeSearchItem({ guid: '3', title: 'Dune_1080p_WEB-DL.x264', category: 'Movies' });
    const rFhd = makeSearchItem({ guid: '4', title: 'Dune FHD', category: 'Movies', res: '1080p' });
    const r720 = makeSearchItem({ guid: '5', title: 'Movie_720p_WEB-DL.MP4', category: 'Movies' });
    const r480 = makeSearchItem({ guid: '6', title: 'Classic.DVDRip.x264', category: 'Movies' });
    const rVr = makeSearchItem({ guid: '7', title: 'Scene.VR180.SBS.MP4', category: 'XXX/VR' });
    const rHevc = makeSearchItem({ guid: '8', title: 'Show.S01E01.1080p.H.265', category: 'TV/HD' });

    expect(matchesFormatFilter(r4k, 'all')).toBe(true);
    expect(matchesFormatFilter(r4k, '2160p')).toBe(true);
    expect(matchesFormatFilter(r4kAlias, '2160p')).toBe(true);
    expect(matchesFormatFilter(r1080, '2160p')).toBe(false);
    expect(matchesFormatFilter(r1080, '1080p')).toBe(true);
    expect(matchesFormatFilter(rFhd, '1080p')).toBe(true);
    expect(matchesFormatFilter(r720, '720p')).toBe(true);
    expect(matchesFormatFilter(r480, '480p')).toBe(true);
    expect(matchesFormatFilter(rVr, 'vr')).toBe(true);
    expect(matchesFormatFilter(r1080, 'vr')).toBe(false);
    expect(matchesFormatFilter(r720, 'mp4')).toBe(true);
    expect(matchesFormatFilter(r1080, 'mp4')).toBe(false);
    expect(matchesFormatFilter(r4k, 'hevc')).toBe(true);
    expect(matchesFormatFilter(rHevc, 'hevc')).toBe(true);
    expect(matchesFormatFilter(r1080, 'hevc')).toBe(false);
  });
});

describe('matchesClientCategory, sortSearchResults, mergeSearchResults, and canExpandFormat', () => {
  it('filters Movies and TV inside All while keeping adult rows out of non-adult categories', () => {
    const movie = makeSearchItem({ guid: 'm1', title: 'Dune', category: 'Movies/UHD', category_id: 2045 });
    const movieHdNullId = makeSearchItem({ guid: 'm2', title: 'Dune HD', category: 'Movies/HD', category_id: null });
    const movieUhdNullId = makeSearchItem({ guid: 'm3', title: 'Dune UHD', category: 'Movies/UHD', category_id: null });
    const tv = makeSearchItem({ guid: 't1', title: 'Severance S01', category: 'TV/HD', category_id: 5040 });
    const adult = makeSearchItem({ guid: 'a1', title: 'Clip', category: 'XXX/HD', category_id: 6000, is_adult: true });

    expect(matchesClientCategory(movie, 'movies', 'all')).toBe(true);
    expect(matchesClientCategory(movieHdNullId, 'movies', 'all')).toBe(true);
    expect(matchesClientCategory(movieUhdNullId, 'movies', 'all')).toBe(true);
    expect(matchesClientCategory(tv, 'movies', 'all')).toBe(false);
    expect(matchesClientCategory(adult, 'movies', 'all')).toBe(false);

    expect(matchesClientCategory(tv, 'tv', 'all')).toBe(true);
    expect(matchesClientCategory(movie, 'tv', 'all')).toBe(false);
    expect(matchesClientCategory(adult, 'tv', 'all')).toBe(false);

    expect(matchesClientCategory(adult, 'adult', 'all')).toBe(true);
    expect(matchesClientCategory(movie, 'adult', 'all')).toBe(false);
  });

  it('sorts by smart rank, seeders, size, and newest without mutating input', () => {
    const items = [
      makeSearchItem({
        guid: 'a',
        title: 'A',
        category: 'Movies',
        size: 5000,
        seeders: 10,
        muuvies_score: 0.7,
        publish_date: '2026-01-01T00:00:00Z',
      }),
      makeSearchItem({
        guid: 'b',
        title: 'B',
        category: 'Movies',
        size: 2000,
        seeders: 100,
        muuvies_score: 0.5,
        publish_date: '2026-06-01T00:00:00Z',
      }),
      makeSearchItem({
        guid: 'c',
        title: 'C',
        category: 'Movies',
        size: 9000,
        seeders: 40,
        muuvies_score: 0.9,
        ai_pick: true,
        publish_date: '2026-03-01T00:00:00Z',
      }),
    ];

    expect(sortSearchResults(items, 'smart').map((r) => r.guid)).toEqual(['c', 'a', 'b']);
    expect(sortSearchResults(items, 'seeders').map((r) => r.guid)).toEqual(['b', 'c', 'a']);
    expect(sortSearchResults(items, 'size_desc').map((r) => r.guid)).toEqual(['c', 'a', 'b']);
    expect(sortSearchResults(items, 'size_asc').map((r) => r.guid)).toEqual(['b', 'a', 'c']);
    expect(sortSearchResults(items, 'newest').map((r) => r.guid)).toEqual(['b', 'c', 'a']);
    expect(items.map((r) => r.guid)).toEqual(['a', 'b', 'c']);
  });

  it('merges expanded results deduplicating by info_hash/guid and enforces vault lock on VR expansion', () => {
    const existing = [
      makeSearchItem({ guid: 'g1', title: 'Movie 1080p', category: 'Movies', info_hash: 'a'.repeat(40), seeders: 20 }),
    ];
    const incoming = [
      makeSearchItem({ guid: 'g1-dup', title: 'Movie 1080p', category: 'Movies', info_hash: 'A'.repeat(40), seeders: 45 }),
      makeSearchItem({ guid: 'g2', title: 'Movie 2160p', category: 'Movies', info_hash: 'b'.repeat(40), seeders: 30 }),
    ];
    const { merged, added } = mergeSearchResults(existing, incoming);
    expect(added).toBe(1);
    expect(merged).toHaveLength(2);
    expect(merged.find((r) => r.info_hash?.toLowerCase() === 'a'.repeat(40))?.seeders).toBe(45);

    expect(canExpandFormat('2160p', false)).toBe(true);
    expect(canExpandFormat('mp4', false)).toBe(false);
    expect(canExpandFormat('vr', false)).toBe(false);
    expect(canExpandFormat('vr', true)).toBe(true);
  });

  it('queues only genuinely new pending stream batches and applies server final ranking on Smart sort', () => {
    const rendered = [
      makeSearchItem({ guid: 'r1', title: 'Movie 1080p', category: 'Movies', info_hash: '1'.repeat(40), seeders: 20 }),
    ];
    const pending = collectNewPendingResults(rendered, [], [
      makeSearchItem({ guid: 'r1-dup', title: 'Movie 1080p', category: 'Movies', info_hash: '1'.repeat(40), seeders: 30 }),
      makeSearchItem({ guid: 'r2', title: 'Movie 2160p', category: 'Movies', info_hash: '2'.repeat(40), seeders: 50 }),
    ]);
    expect(pending.map((r) => r.guid)).toEqual(['r2']);

    const pending2 = collectNewPendingResults(rendered, pending, [
      makeSearchItem({ guid: 'r2', title: 'Movie 2160p', category: 'Movies', info_hash: '2'.repeat(40), seeders: 50 }),
      makeSearchItem({ guid: 'r3', title: 'Movie 720p', category: 'Movies', info_hash: '3'.repeat(40), seeders: 10 }),
    ]);
    expect(pending2.map((r) => r.guid)).toEqual(['r2', 'r3']);

    const all = [...rendered, ...pending2];
    const ranking = new Map<string, number>([
      ['r3', 0],
      ['r1', 1],
      ['r2', 2],
    ]);
    expect(sortSearchResults(all, 'smart', ranking).map((r) => r.guid)).toEqual(['r3', 'r1', 'r2']);
    expect(sortSearchResults(all, 'seeders', ranking).map((r) => r.guid)).toEqual(['r2', 'r1', 'r3']);
  });

  it('formats cached seen ages and refreshes cached rows in place without shifting order', () => {
    expect(formatCachedSeenAge(0)).toBe('last seen <1 min ago');
    expect(formatCachedSeenAge(12)).toBe('last seen 12 min ago');
    expect(formatCachedSeenAge(180)).toBe('last seen 3h ago');
    expect(formatCachedSeenAge(2880)).toBe('last seen 2d ago');

    const cached1 = makeSearchItem({
      guid: 'c1',
      title: 'Dune 2160p',
      category: 'Movies/UHD',
      info_hash: 'a'.repeat(40),
      seeders: 40,
      cached_age_minutes: 15,
      cached_seen_at: '2026-12-14T10:00:00Z',
    });
    const cached2 = makeSearchItem({
      guid: 'c2',
      title: 'Dune 1080p',
      category: 'Movies/HD',
      info_hash: 'b'.repeat(40),
      seeders: 25,
      cached_age_minutes: 15,
      cached_seen_at: '2026-12-14T10:00:00Z',
    });
    const live1LowerSeeds = makeSearchItem({
      guid: 'c1-live',
      title: 'Dune 2160p',
      category: 'Movies/UHD',
      info_hash: 'A'.repeat(40),
      seeders: 18,
      cached_age_minutes: null,
    });
    const brandNew = makeSearchItem({
      guid: 'n1',
      title: 'Dune 720p',
      category: 'Movies/HD',
      info_hash: 'c'.repeat(40),
      seeders: 75,
    });

    // mergeSearchResults: live row always supersedes cached row even if seeders decreased,
    // and a cached row never downgrades an already-live row.
    const mergedLive = mergeSearchResults([cached1], [live1LowerSeeds]);
    expect(mergedLive.added).toBe(0);
    expect(mergedLive.merged[0].seeders).toBe(18);
    expect(mergedLive.merged[0].cached_age_minutes).toBeNull();

    const noDowngrade = mergeSearchResults([live1LowerSeeds], [cached1]);
    expect(noDowngrade.merged[0].seeders).toBe(18);
    expect(noDowngrade.merged[0].cached_age_minutes).toBeNull();

    // refreshCachedRowsInPlace updates cached rows in place, preserves order, and leaves brand new rows for "+N more".
    const { nextRendered, refreshed, remainingIncoming } = refreshCachedRowsInPlace(
      [cached1, cached2],
      [live1LowerSeeds, brandNew],
    );
    expect(refreshed).toBe(true);
    expect(nextRendered.map((r) => r.title)).toEqual(['Dune 2160p', 'Dune 1080p']);
    expect(nextRendered[0].seeders).toBe(18);
    expect(nextRendered[0].cached_age_minutes).toBeNull();
    expect(nextRendered[1].cached_age_minutes).toBe(15);
    expect(remainingIncoming.map((r) => r.guid)).toEqual(['n1']);

    // Displayed order remains pinned under sortBy='seeders' even after row 0's live seeders drop below row 1,
    // until lockedOrder is cleared (e.g. explicit re-sort or accepting pending updates).
    const initialOrder = sortWithDisplayLock([cached1, cached2], 'seeders').map(itemMergeKey);
    expect(initialOrder).toEqual([itemMergeKey(cached1), itemMergeKey(cached2)]);
    const pinnedAfterRefresh = sortWithDisplayLock(nextRendered, 'seeders', null, initialOrder);
    expect(pinnedAfterRefresh.map((r) => r.title)).toEqual(['Dune 2160p', 'Dune 1080p']);
    const unlockedResort = sortWithDisplayLock(nextRendered, 'seeders', null, null);
    expect(unlockedResort.map((r) => r.title)).toEqual(['Dune 1080p', 'Dune 2160p']);
  });
});

describe('categories, games and resolution sort', () => {
  it('lists Series and Games tabs, with Adult still available for the vault gate', () => {
    const labels = CATEGORIES.map((c) => c.label);
    expect(labels).toEqual(['All', 'Movies', 'Series', 'Adult', 'Games']);
  });

  it('matches games rows by Newznab category 4xxx or name, and keeps them out of movies and series', () => {
    const game = makeSearchItem({ guid: 'g', title: 'Starfall Protocol', category: 'PC/Games', category_id: 4050 });
    const movie = makeSearchItem({ guid: 'm', title: 'Dune 2021', category: 'Movies', category_id: 2040 });
    expect(matchesClientCategory(game as never, 'games', 'games')).toBe(true);
    expect(matchesClientCategory(movie as never, 'games', 'all')).toBe(false);
    expect(matchesClientCategory(game as never, 'movies', 'all')).toBe(false);
    expect(matchesClientCategory(game as never, 'tv', 'all')).toBe(false);
  });

  it('sorts by highest resolution first, then score, with unknown last', () => {
    const rows = [
      makeSearchItem({ guid: 'a', title: 'A', category: 'Movies', resolution: '1080p', muuvies_score: 0.9 }),
      makeSearchItem({ guid: 'b', title: 'B', category: 'Movies', resolution: null, muuvies_score: 1 }),
      makeSearchItem({ guid: 'c', title: 'C', category: 'Movies', resolution: '2160p', muuvies_score: 0.1 }),
    ];
    const sorted = sortSearchResults(rows as never, 'resolution_desc');
    expect(sorted.map((r) => r.guid)).toEqual(['c', 'a', 'b']);
  });
});

describe('itemMergeKey without an info hash', () => {
  it('matches the same release from two indexers by normalized title and size, like the server', () => {
    const a = makeSearchItem({ category: 'Movies', guid: 'idx1-a', title: 'Some.Show.S01E02.1080p', size: 1_500_000_000, info_hash: '' });
    const b = makeSearchItem({ category: 'Movies', guid: 'idx2-b', title: 'some show s01e02 1080p', size: 1_500_000_000, info_hash: '' });
    expect(itemMergeKey(a as never)).toBe(itemMergeKey(b as never));
  });

  it('keeps different sizes apart and prefers the info hash when present', () => {
    const a = makeSearchItem({ category: 'Movies', guid: 'a', title: 'Same.Title.1080p', size: 1_000, info_hash: '' });
    const b = makeSearchItem({ category: 'Movies', guid: 'b', title: 'Same.Title.1080p', size: 2_000, info_hash: '' });
    expect(itemMergeKey(a as never)).not.toBe(itemMergeKey(b as never));
    const hash = 'a'.repeat(40);
    expect(itemMergeKey(makeSearchItem({ category: 'Movies', guid: 'x', title: 't', size: 1, info_hash: hash }) as never)).toBe(`ih:${hash}`);
  });
});

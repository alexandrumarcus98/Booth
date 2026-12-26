import { describe, expect, it } from 'vitest';
import {
  detectLibraryResolution,
  filterAndSortLibrary,
  formatMissingStatusLabel,
  paginateLibrary,
  type TaggedLibraryItem,
} from './libraryFilter';

const sample: TaggedLibraryItem[] = [
  {
    key: 'radarr:1',
    playId: 'radarr:1',
    kind: 'movies',
    source: 'arr',
    item: { id: 1, title: 'Shrek 2', year: 2004, has_file: true, resolution: '1080p' },
  },
  {
    key: 'qb:aaa',
    playId: 'qb:aaa',
    kind: 'movies',
    source: 'qb',
    item: { id: 'qb:aaa', title: 'Interstellar.2014.2160p.UHD', year: 2014, has_file: true },
  },
  {
    key: 'whisparr:2',
    playId: 'whisparr:2',
    kind: 'adult',
    source: 'arr',
    item: { id: 2, title: 'Clip A', year: 2026, has_file: false },
  },
  {
    key: 'qb:bbb',
    playId: 'qb:bbb',
    kind: 'adult',
    source: 'qb',
    item: { id: 'qb:bbb', title: 'Scene.VR180.720p', year: 2025, has_file: true },
  },
];

describe('detectLibraryResolution', () => {
  it('detects 4K, 1080p, 720p, and VR from resolution or title', () => {
    expect(detectLibraryResolution(sample[0].item)).toBe('1080p');
    expect(detectLibraryResolution(sample[1].item)).toBe('2160p');
    expect(detectLibraryResolution(sample[2].item)).toBeNull();
    expect(detectLibraryResolution(sample[3].item)).toBe('vr');
  });
});

describe('filterAndSortLibrary', () => {
  const base = {
    kind: 'all' as const,
    status: 'all' as const,
    resolution: 'all' as const,
    source: 'all' as const,
    query: '',
    sort: 'default' as const,
  };

  it('filters by status, source, resolution, and multi-token text', () => {
    expect(filterAndSortLibrary(sample, { ...base, status: 'missing' }).map((e) => e.key)).toEqual([
      'whisparr:2',
    ]);
    expect(filterAndSortLibrary(sample, { ...base, source: 'qb' }).map((e) => e.key)).toEqual([
      'qb:aaa',
      'qb:bbb',
    ]);
    expect(filterAndSortLibrary(sample, { ...base, resolution: '2160p' }).map((e) => e.key)).toEqual([
      'qb:aaa',
    ]);
    expect(filterAndSortLibrary(sample, { ...base, query: 'shrek 2004' }).map((e) => e.key)).toEqual([
      'radarr:1',
    ]);
  });

  it('sorts by year, resolution, and downloaded status', () => {
    expect(filterAndSortLibrary(sample, { ...base, sort: 'year_desc' }).map((e) => e.key)).toEqual([
      'whisparr:2',
      'qb:bbb',
      'qb:aaa',
      'radarr:1',
    ]);
    expect(filterAndSortLibrary(sample, { ...base, sort: 'resolution_desc' }).map((e) => e.key)).toEqual([
      'qb:bbb',
      'qb:aaa',
      'radarr:1',
      'whisparr:2',
    ]);
    expect(
      filterAndSortLibrary(sample, { ...base, sort: 'downloaded_first' }).map((e) => e.key).at(-1),
    ).toBe('whisparr:2');
  });
});

describe('paginateLibrary', () => {
  it('clamps pages and reports start/end indices accurately', () => {
    const items = Array.from({ length: 50 }, (_, i) => i + 1);
    const p1 = paginateLibrary(items, 1, 24);
    expect(p1.page).toBe(1);
    expect(p1.totalPages).toBe(3);
    expect(p1.startIndex).toBe(1);
    expect(p1.endIndex).toBe(24);
    expect(p1.pageItems).toHaveLength(24);

    const p3 = paginateLibrary(items, 99, 24);
    expect(p3.page).toBe(3);
    expect(p3.startIndex).toBe(49);
    expect(p3.endIndex).toBe(50);
    expect(p3.pageItems).toEqual([49, 50]);

    const empty = paginateLibrary([], 1, 24);
    expect(empty.startIndex).toBe(0);
    expect(empty.endIndex).toBe(0);
    expect(empty.totalPages).toBe(1);
  });
});

describe('formatMissingStatusLabel', () => {
  it('shows download percentage for partial qBittorrent items', () => {
    expect(formatMissingStatusLabel({ id: 'qb:1', title: 'X', has_file: false, progress_pct: 45 })).toBe(
      'Downloading 45%',
    );
    expect(formatMissingStatusLabel({ id: 'radarr:1', title: 'Y', has_file: false })).toBe('Not downloaded');
    expect(formatMissingStatusLabel({ id: 'qb:2', title: 'Z', has_file: false, progress_pct: 0 })).toBe(
      'Not downloaded',
    );
  });
});

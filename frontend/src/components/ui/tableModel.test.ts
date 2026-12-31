import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  activeColumnFilterCount,
  filterAndSortRows,
  getUniqueSelectOptions,
  loadColumnPrefs,
  resetColumnPrefs,
  saveColumnPrefs,
  toggleSort,
  type DataColumn,
} from './tableModel';

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.get(key) ?? null;
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
  };
}

interface Row {
  id: string;
  title: string;
  kind: 'movie' | 'tv';
  year: number | null;
  ready: boolean;
}

const ROWS: Row[] = [
  { id: '1', title: 'Metropolis', kind: 'movie', year: 1927, ready: true },
  { id: '2', title: 'Severance', kind: 'tv', year: 2022, ready: true },
  { id: '3', title: 'Untitled Draft', kind: 'movie', year: null, ready: false },
];

const COLS: DataColumn<Row>[] = [
  { id: 'title', label: 'Title', accessor: (r) => r.title, hideable: false, filterKind: 'text', render: (r) => r.title },
  { id: 'kind', label: 'Type', accessor: (r) => r.kind, filterKind: 'select', render: (r) => r.kind },
  { id: 'year', label: 'Year', accessor: (r) => r.year, filterKind: 'number-min', defaultVisible: false, render: (r) => r.year },
  { id: 'ready', label: 'Ready', accessor: (r) => r.ready, filterKind: 'boolean', render: (r) => String(r.ready) },
];

describe('tableModel', () => {
  beforeEach(() => {
    vi.stubGlobal('localStorage', createMemoryStorage());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('cycles sort asc -> desc -> null', () => {
    expect(toggleSort(null, 'year')).toEqual({ columnId: 'year', direction: 'asc' });
    expect(toggleSort({ columnId: 'year', direction: 'asc' }, 'year')).toEqual({ columnId: 'year', direction: 'desc' });
    expect(toggleSort({ columnId: 'year', direction: 'desc' }, 'year')).toBeNull();
    expect(toggleSort({ columnId: 'year', direction: 'desc' }, 'title')).toEqual({ columnId: 'title', direction: 'asc' });
  });

  it('filters by global query and per-column filters', () => {
    expect(filterAndSortRows(ROWS, COLS, { query: 'metro', columnFilters: {}, sort: null }).map((r) => r.id)).toEqual(['1']);
    expect(filterAndSortRows(ROWS, COLS, { query: '', columnFilters: { kind: 'tv' }, sort: null }).map((r) => r.id)).toEqual(['2']);
    expect(filterAndSortRows(ROWS, COLS, { query: '', columnFilters: { year: '2000' }, sort: null }).map((r) => r.id)).toEqual(['2']);
    expect(filterAndSortRows(ROWS, COLS, { query: '', columnFilters: { ready: 'no' }, sort: null }).map((r) => r.id)).toEqual(['3']);
    expect(activeColumnFilterCount({ kind: 'tv', year: '   ', ready: 'yes' })).toBe(2);
  });

  it('sorts nulls last regardless of direction', () => {
    const asc = filterAndSortRows(ROWS, COLS, { query: '', columnFilters: {}, sort: { columnId: 'year', direction: 'asc' } });
    const desc = filterAndSortRows(ROWS, COLS, { query: '', columnFilters: {}, sort: { columnId: 'year', direction: 'desc' } });
    expect(asc.map((r) => r.id)).toEqual(['1', '2', '3']);
    expect(desc.map((r) => r.id)).toEqual(['2', '1', '3']);
  });

  it('persists column prefs, enforces non-hideable columns, and survives bad JSON', () => {
    const def = loadColumnPrefs('k', COLS);
    expect(def.has('title')).toBe(true);
    expect(def.has('year')).toBe(false);

    saveColumnPrefs('k', new Set(['kind', 'year']));
    const loaded = loadColumnPrefs('k', COLS);
    expect(loaded.has('title')).toBe(true); // forced back on
    expect(loaded.has('kind')).toBe(true);
    expect(loaded.has('year')).toBe(true);

    localStorage.setItem('k', '{broken');
    expect(loadColumnPrefs('k', COLS).has('year')).toBe(false);

    const reset = resetColumnPrefs('k', COLS);
    expect(reset.has('year')).toBe(false);
    expect(localStorage.getItem('k')).toBeNull();
  });

  it('extracts sorted unique select options', () => {
    expect(getUniqueSelectOptions(ROWS, (r) => r.kind)).toEqual([
      { value: 'movie', label: 'movie' },
      { value: 'tv', label: 'tv' },
    ]);
  });
});

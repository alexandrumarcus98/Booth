import type { ReactNode } from 'react';

export type SortDirection = 'asc' | 'desc';

export interface TableSort {
  columnId: string;
  direction: SortDirection;
}

export type ColumnFilterKind = 'text' | 'select' | 'number-min' | 'boolean';

export interface ColumnFilterOption {
  value: string;
  label: string;
}

export interface DataColumn<T> {
  id: string;
  label: string;
  /** Used for global search, sorting fallback, and default text/select filtering. */
  accessor?: (row: T) => string | number | boolean | null | undefined;
  /** Override sort value (e.g., timestamp ms or byte size). */
  sortValue?: (row: T) => string | number | null | undefined;
  /** Include in global search box (defaults to true when accessor exists). */
  searchable?: boolean;
  sortable?: boolean;
  filterKind?: ColumnFilterKind;
  filterOptions?: ReadonlyArray<ColumnFilterOption>;
  filterPlaceholder?: string;
  /** Show by default before the user customizes columns (defaults to true). */
  defaultVisible?: boolean;
  /** Allow toggling in the Columns chooser (defaults to true). */
  hideable?: boolean;
  /** Primary column shown prominently on mobile stacked cards. */
  primary?: boolean;
  /** Action column rendered right-aligned without label on mobile. */
  isActions?: boolean;
  /** CSS grid track template on desktop (e.g. `minmax(220px, 2.2fr)`, `110px`). */
  width?: string;
  align?: 'left' | 'right';
  numeric?: boolean;
  render: (row: T) => ReactNode;
}

export type ColumnFilters = Record<string, string>;

export interface TableFilterState {
  query: string;
  columnFilters: ColumnFilters;
  sort: TableSort | null;
}

/** Cycle column sort: asc -> desc -> cleared. */
export function toggleSort(current: TableSort | null, columnId: string): TableSort | null {
  if (!current || current.columnId !== columnId) {
    return { columnId, direction: 'asc' };
  }
  if (current.direction === 'asc') {
    return { columnId, direction: 'desc' };
  }
  return null;
}

export function activeColumnFilterCount(filters: ColumnFilters): number {
  let count = 0;
  for (const val of Object.values(filters)) {
    if (val && val.trim() !== '') count += 1;
  }
  return count;
}

function defaultVisibleSet<T>(columns: ReadonlyArray<DataColumn<T>>): Set<string> {
  const out = new Set<string>();
  for (const col of columns) {
    if (col.defaultVisible !== false || col.hideable === false) {
      out.add(col.id);
    }
  }
  if (out.size === 0 && columns.length > 0) out.add(columns[0].id);
  return out;
}

/** Load persisted column visibility safely, always keeping non-hideable columns on. */
export function loadColumnPrefs<T>(
  storageKey: string | undefined,
  columns: ReadonlyArray<DataColumn<T>>,
): Set<string> {
  const fallback = defaultVisibleSet(columns);
  if (!storageKey) return fallback;
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return fallback;
    const validIds = new Set(columns.map((c) => c.id));
    const next = new Set<string>();
    for (const id of parsed) {
      if (typeof id === 'string' && validIds.has(id)) next.add(id);
    }
    for (const col of columns) {
      if (col.hideable === false) next.add(col.id);
    }
    if (next.size === 0) return fallback;
    return next;
  } catch {
    return fallback;
  }
}

export function saveColumnPrefs(storageKey: string | undefined, visibleIds: ReadonlySet<string>): void {
  if (!storageKey) return;
  try {
    localStorage.setItem(storageKey, JSON.stringify(Array.from(visibleIds)));
  } catch {
    // ignore storage quota/privacy errors
  }
}

export function resetColumnPrefs<T>(
  storageKey: string | undefined,
  columns: ReadonlyArray<DataColumn<T>>,
): Set<string> {
  const next = defaultVisibleSet(columns);
  if (storageKey) {
    try {
      localStorage.removeItem(storageKey);
    } catch {
      // ignore storage errors
    }
  }
  return next;
}

/** Extract sorted unique non-empty string options for a select filter column. */
export function getUniqueSelectOptions<T>(
  rows: ReadonlyArray<T>,
  accessor: (row: T) => string | number | boolean | null | undefined,
): ColumnFilterOption[] {
  const seen = new Set<string>();
  for (const row of rows) {
    const raw = accessor(row);
    if (raw === null || raw === undefined) continue;
    const str = String(raw).trim();
    if (str) seen.add(str);
  }
  return Array.from(seen)
    .sort((a, b) => a.localeCompare(b))
    .map((value) => ({ value, label: value }));
}

function matchesColumnFilter<T>(row: T, col: DataColumn<T>, rawFilter: string): boolean {
  const filterVal = rawFilter.trim();
  if (!filterVal || !col.accessor) return true;
  const cellVal = col.accessor(row);

  if (col.filterKind === 'select') {
    if (cellVal === null || cellVal === undefined) return false;
    return String(cellVal).toLowerCase() === filterVal.toLowerCase();
  }
  if (col.filterKind === 'boolean') {
    const truthy = Boolean(cellVal);
    if (filterVal === 'yes') return truthy;
    if (filterVal === 'no') return !truthy;
    return true;
  }
  if (col.filterKind === 'number-min') {
    const threshold = Number(filterVal);
    if (!Number.isFinite(threshold)) return true;
    const num = typeof cellVal === 'number' ? cellVal : Number(cellVal);
    return Number.isFinite(num) && num >= threshold;
  }
  // Default: case-insensitive substring text match
  if (cellVal === null || cellVal === undefined) return false;
  return String(cellVal).toLowerCase().includes(filterVal.toLowerCase());
}

/** Filter and sort rows cleanly; null/undefined/empty values always sort last. */
export function filterAndSortRows<T>(
  rows: ReadonlyArray<T>,
  columns: ReadonlyArray<DataColumn<T>>,
  state: TableFilterState,
): T[] {
  const qTokens = state.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const searchableCols = columns.filter((c) => c.accessor && c.searchable !== false);
  const filteredCols = columns.filter(
    (c) => c.filterKind && c.accessor && (state.columnFilters[c.id] || '').trim() !== '',
  );

  let out = rows.filter((row) => {
    if (qTokens.length > 0 && searchableCols.length > 0) {
      const haystack = searchableCols
        .map((c) => {
          const v = c.accessor?.(row);
          return v === null || v === undefined ? '' : String(v);
        })
        .join(' ')
        .toLowerCase();
      if (!qTokens.every((tok) => haystack.includes(tok))) return false;
    }
    for (const col of filteredCols) {
      if (!matchesColumnFilter(row, col, state.columnFilters[col.id] || '')) return false;
    }
    return true;
  });

  if (state.sort) {
    const sortCol = columns.find((c) => c.id === state.sort?.columnId);
    const getter = sortCol?.sortValue ?? sortCol?.accessor;
    if (sortCol && getter) {
      const mult = state.sort.direction === 'asc' ? 1 : -1;
      out = [...out].sort((a, b) => {
        const av = getter(a);
        const bv = getter(b);
        const aEmpty = av === null || av === undefined || av === '';
        const bEmpty = bv === null || bv === undefined || bv === '';
        if (aEmpty && bEmpty) return 0;
        if (aEmpty) return 1;
        if (bEmpty) return -1;
        if (typeof av === 'number' && typeof bv === 'number') {
          if (av === bv) return 0;
          return av < bv ? -mult : mult;
        }
        return String(av).localeCompare(String(bv), undefined, { numeric: true, sensitivity: 'base' }) * mult;
      });
    }
  }

  return out;
}

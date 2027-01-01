import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { useWindowVirtualizer } from '@tanstack/react-virtual';
import { CheckIcon, ChevronDownIcon, ChevronUpIcon, CloseIcon, ColumnsIcon, FiltersIcon } from './Icons';
import {
  activeColumnFilterCount,
  filterAndSortRows,
  getUniqueSelectOptions,
  loadColumnPrefs,
  resetColumnPrefs,
  saveColumnPrefs,
  toggleSort,
  type ColumnFilters,
  type DataColumn,
  type TableSort,
} from './tableModel';

export const VIRTUAL_TABLE_THRESHOLD = 40;

export interface VirtualDataTableProps<T> {
  rows: ReadonlyArray<T>;
  columns: ReadonlyArray<DataColumn<T>>;
  getRowKey: (row: T, index: number) => string | number;
  ariaLabel: string;
  /** Optional localStorage key for persisting visible columns. */
  storageKey?: string;
  /** Optional initial sort. */
  initialSort?: TableSort | null;
  /** Search placeholder text. */
  searchPlaceholder?: string;
  /** Show global search input (default true). */
  showSearch?: boolean;
  /** Optional extra controls rendered on the left of the toolbar (e.g., chips/pills). */
  toolbarExtra?: ReactNode;
  /** Optional extra controls rendered on the right of the toolbar (e.g., Refresh). */
  toolbarRight?: ReactNode;
  /** Empty state text when there are zero matching rows. */
  emptyMessage?: string;
  /** Number of rows above which virtualization activates (default 40). */
  virtualThreshold?: number;
  /** Estimated row height in px for virtualization (default 62). */
  estimateRowSize?: number;
  /** Incrementing or changing this value clears search & column filters (e.g. on Vault lock). */
  resetFiltersKey?: string | number | boolean;
  /** Optional click handler on row body (ignored when clicking buttons/links/inputs). */
  onRowClick?: (row: T) => void;
}

/**
 * Reusable zero-dependency data table built on `@tanstack/react-virtual` and Radix DropdownMenu.
 * Supports global row search, per-column filters, multi-type sorting, persisted column chooser,
 * virtualized window scrolling, and responsive stacked mobile rows.
 */
export function VirtualDataTable<T>({
  rows,
  columns,
  getRowKey,
  ariaLabel,
  storageKey,
  initialSort = null,
  searchPlaceholder = 'Filter rows…',
  showSearch = true,
  toolbarExtra,
  toolbarRight,
  emptyMessage = 'No rows match the current filters.',
  virtualThreshold = VIRTUAL_TABLE_THRESHOLD,
  estimateRowSize = 62,
  resetFiltersKey,
  onRowClick,
}: VirtualDataTableProps<T>) {
  const [query, setQuery] = useState('');
  const [columnFilters, setColumnFilters] = useState<ColumnFilters>({});
  const [sort, setSort] = useState<TableSort | null>(initialSort);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [visibleIds, setVisibleIds] = useState<Set<string>>(() => loadColumnPrefs(storageKey, columns));
  const lastResetKeyRef = useRef(resetFiltersKey);

  // Clear filters automatically when caller signals reset (e.g. Vault lock/unlock).
  useEffect(() => {
    if (lastResetKeyRef.current !== resetFiltersKey) {
      lastResetKeyRef.current = resetFiltersKey;
      setQuery('');
      setColumnFilters({});
    }
  }, [resetFiltersKey]);

  const filterableColumns = useMemo(
    () => columns.filter((c) => Boolean(c.filterKind && c.accessor)),
    [columns],
  );

  const visibleColumns = useMemo(
    () => columns.filter((c) => visibleIds.has(c.id) || c.hideable === false),
    [columns, visibleIds],
  );

  const processedRows = useMemo(
    () => filterAndSortRows(rows, columns, { query, columnFilters, sort }),
    [columnFilters, columns, query, rows, sort],
  );

  const filterCount = activeColumnFilterCount(columnFilters);
  const hasAnyFilter = Boolean(query.trim()) || filterCount > 0;

  const toggleColumn = useCallback(
    (colId: string, hideable?: boolean) => {
      if (hideable === false) return;
      setVisibleIds((prev) => {
        const next = new Set(prev);
        if (next.has(colId)) {
          if (next.size <= 1) return prev;
          next.delete(colId);
        } else {
          next.add(colId);
        }
        saveColumnPrefs(storageKey, next);
        return next;
      });
    },
    [storageKey],
  );

  const handleResetColumns = useCallback(() => {
    setVisibleIds(resetColumnPrefs(storageKey, columns));
  }, [columns, storageKey]);

  const clearAllFilters = useCallback(() => {
    setQuery('');
    setColumnFilters({});
  }, []);

  // Build dynamic CSS grid template from currently visible columns.
  const gridTemplate = useMemo(
    () => visibleColumns.map((col) => col.width ?? (col.primary ? 'minmax(200px, 2fr)' : col.isActions ? 'auto' : 'minmax(100px, 1fr)')).join(' '),
    [visibleColumns],
  );

  const isVirtualized = processedRows.length > virtualThreshold;
  const listRef = useRef<HTMLDivElement>(null);
  const [scrollMargin, setScrollMargin] = useState(0);

  const getRowKeyRef = useRef(getRowKey);
  getRowKeyRef.current = getRowKey;
  const stableGetKey = useCallback(
    (index: number) => getRowKeyRef.current(processedRows[index], index),
    [processedRows],
  );

  useLayoutEffect(() => {
    if (!isVirtualized) return;
    const update = () => {
      if (!listRef.current) return;
      const rect = listRef.current.getBoundingClientRect();
      setScrollMargin(rect.top + window.scrollY);
    };
    update();
    window.addEventListener('resize', update);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null;
    if (ro && document.body) ro.observe(document.body);
    return () => {
      window.removeEventListener('resize', update);
      ro?.disconnect();
    };
  }, [isVirtualized, filtersOpen, visibleColumns.length]);

  const virtualizer = useWindowVirtualizer({
    count: processedRows.length,
    enabled: isVirtualized,
    estimateSize: () => estimateRowSize,
    overscan: 8,
    scrollMargin,
    getItemKey: stableGetKey,
  });

  const handleRowSurfaceClick = (row: T, e: React.MouseEvent<HTMLElement>) => {
    if (!onRowClick) return;
    const target = e.target as HTMLElement | null;
    if (target?.closest('button, a, input, select, textarea, [role="menuitem"], [role="menu"]')) return;
    onRowClick(row);
  };

  const renderRowCells = (row: T, idx: number) => {
    const rowKey = getRowKey(row, idx);
    return (
      <div
        role="row"
        className={`vdt-row${onRowClick ? ' is-clickable' : ''}`}
        onClick={onRowClick ? (e) => handleRowSurfaceClick(row, e) : undefined}
        data-row-key={String(rowKey)}
      >
        {visibleColumns.map((col) => (
          <div
            key={col.id}
            role="cell"
            className={`vdt-cell${col.primary ? ' is-primary' : ''}${col.isActions ? ' is-actions' : ''}${col.align === 'right' ? ' is-right' : ''}${col.numeric ? ' is-num' : ''}`}
            data-label={col.primary || col.isActions ? undefined : col.label}
          >
            {col.render(row)}
          </div>
        ))}
      </div>
    );
  };

  const hideableColumns = useMemo(() => columns.filter((c) => c.hideable !== false), [columns]);

  return (
    <div className="vdt-root" style={{ '--vdt-cols': gridTemplate } as CSSProperties}>
      <div className="vdt-toolbar">
        <div className="vdt-toolbar-left">
          {showSearch ? (
            <div className="vdt-search-wrap">
              <input
                type="search"
                className="bp-search-input vdt-search-input"
                aria-label={searchPlaceholder}
                placeholder={searchPlaceholder}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              {query ? (
                <button
                  type="button"
                  className="vdt-search-clear"
                  aria-label="Clear search"
                  onClick={() => setQuery('')}
                >
                  <CloseIcon />
                </button>
              ) : null}
            </div>
          ) : null}
          {toolbarExtra}
        </div>

        <div className="vdt-toolbar-right">
          {filterableColumns.length > 0 ? (
            <button
              type="button"
              className={`bp-pill ${filtersOpen || filterCount > 0 ? 'bp-pill-active' : 'bp-pill-ghost'}`}
              aria-expanded={filtersOpen}
              onClick={() => setFiltersOpen((o) => !o)}
            >
              <FiltersIcon />
              <span>{filterCount > 0 ? `Filters (${filterCount})` : 'Filters'}</span>
            </button>
          ) : null}

          {hideableColumns.length > 0 ? (
            <DropdownMenu.Root modal={false}>
              <DropdownMenu.Trigger asChild>
                <button type="button" className="bp-pill bp-pill-ghost" aria-label="Choose columns">
                  <ColumnsIcon />
                  <span>Columns</span>
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content className="ws-more-menu-radix vdt-cols-menu" align="end" sideOffset={6}>
                  {columns.map((col) => {
                    const checked = visibleIds.has(col.id) || col.hideable === false;
                    const disabled = col.hideable === false || (checked && visibleIds.size <= 1);
                    return (
                      <DropdownMenu.CheckboxItem
                        key={col.id}
                        className="ws-menu-item vdt-col-item"
                        checked={checked}
                        disabled={disabled}
                        onSelect={(e) => {
                          e.preventDefault();
                          toggleColumn(col.id, col.hideable);
                        }}
                      >
                        <span className="vdt-col-check" aria-hidden="true">
                          {checked ? <CheckIcon /> : null}
                        </span>
                        <span>{col.label}</span>
                      </DropdownMenu.CheckboxItem>
                    );
                  })}
                  <DropdownMenu.Separator className="vdt-menu-sep" />
                  <DropdownMenu.Item className="ws-menu-item" onSelect={handleResetColumns}>
                    Reset columns
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          ) : null}

          {toolbarRight}
        </div>
      </div>

      {filtersOpen && filterableColumns.length > 0 ? (
        <div className="vdt-filters-panel" role="region" aria-label="Column filters">
          {filterableColumns.map((col) => {
            const val = columnFilters[col.id] ?? '';
            const setVal = (next: string) =>
              setColumnFilters((prev) => {
                const updated = { ...prev };
                if (next === '') delete updated[col.id];
                else updated[col.id] = next;
                return updated;
              });

            const selectOptions =
              col.filterKind === 'select'
                ? col.filterOptions ?? (col.accessor ? getUniqueSelectOptions(rows, col.accessor) : [])
                : [];

            return (
              <label key={col.id} className="vdt-filter-field">
                <span className="vdt-filter-label">{col.label}</span>
                {col.filterKind === 'select' ? (
                  <select className="bp-input vdt-filter-control" value={val} onChange={(e) => setVal(e.target.value)}>
                    <option value="">All</option>
                    {selectOptions.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                ) : col.filterKind === 'boolean' ? (
                  <select className="bp-input vdt-filter-control" value={val} onChange={(e) => setVal(e.target.value)}>
                    <option value="">All</option>
                    <option value="yes">Yes</option>
                    <option value="no">No</option>
                  </select>
                ) : col.filterKind === 'number-min' ? (
                  <input
                    type="number"
                    inputMode="numeric"
                    className="bp-input vdt-filter-control"
                    placeholder={col.filterPlaceholder ?? 'Min…'}
                    value={val}
                    onChange={(e) => setVal(e.target.value)}
                  />
                ) : (
                  <input
                    type="search"
                    className="bp-input vdt-filter-control"
                    placeholder={col.filterPlaceholder ?? `Filter ${col.label.toLowerCase()}…`}
                    value={val}
                    onChange={(e) => setVal(e.target.value)}
                  />
                )}
              </label>
            );
          })}
          {hasAnyFilter ? (
            <button type="button" className="bp-pill bp-pill-ghost vdt-clear-btn" onClick={clearAllFilters}>
              Clear filters
            </button>
          ) : null}
        </div>
      ) : null}

      <div className="vdt-meta">
        <span>
          Showing {processedRows.length} of {rows.length}
          {isVirtualized ? ' · virtualized' : ''}
        </span>
        {hasAnyFilter && !filtersOpen ? (
          <button type="button" className="vdt-link-btn" onClick={clearAllFilters}>
            Clear filters
          </button>
        ) : null}
      </div>

      <div className="vdt-table" role="table" aria-label={ariaLabel} aria-rowcount={processedRows.length}>
        <div className="vdt-head" role="row">
          {visibleColumns.map((col) => {
            const canSort = col.sortable !== false && Boolean(col.sortValue ?? col.accessor);
            const isSorted = sort?.columnId === col.id;
            const ariaSort = isSorted ? (sort?.direction === 'asc' ? 'ascending' : 'descending') : 'none';
            return (
              <div
                key={col.id}
                role="columnheader"
                aria-sort={canSort ? ariaSort : undefined}
                className={`vdt-hcell${col.align === 'right' || col.isActions ? ' is-right' : ''}`}
              >
                {canSort ? (
                  <button
                    type="button"
                    className={`vdt-sort-btn${isSorted ? ' is-active' : ''}`}
                    onClick={() => setSort((prev) => toggleSort(prev, col.id))}
                  >
                    <span>{col.label}</span>
                    {isSorted ? (
                      sort?.direction === 'asc' ? (
                        <ChevronUpIcon />
                      ) : (
                        <ChevronDownIcon />
                      )
                    ) : null}
                  </button>
                ) : (
                  <span>{col.label}</span>
                )}
              </div>
            );
          })}
        </div>

        <div className="vdt-body" role="rowgroup" ref={listRef}>
          {processedRows.length === 0 ? (
            <div className="vdt-empty">{emptyMessage}</div>
          ) : isVirtualized ? (
            <div
              style={{
                height: `${virtualizer.getTotalSize()}px`,
                width: '100%',
                position: 'relative',
              }}
            >
              {virtualizer.getVirtualItems().map((vRow) => {
                const row = processedRows[vRow.index];
                if (row === undefined) return null;
                return (
                  <div
                    key={vRow.key}
                    data-index={vRow.index}
                    ref={virtualizer.measureElement}
                    className="vdt-vrow"
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: '100%',
                      transform: `translateY(${vRow.start - virtualizer.options.scrollMargin}px)`,
                    }}
                  >
                    {renderRowCells(row, vRow.index)}
                  </div>
                );
              })}
            </div>
          ) : (
            processedRows.map((row, idx) => (
              <div key={getRowKey(row, idx)} className="vdt-vrow">
                {renderRowCells(row, idx)}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}

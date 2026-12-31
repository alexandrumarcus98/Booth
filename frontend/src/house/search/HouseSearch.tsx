import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { CloseIcon, FiltersIcon, SearchIcon, TableIcon, VirtualDataTable, type DataColumn } from '@/components/ui';
import { PreviewLightbox } from '@/features/search/PreviewLightbox';
import { ReleaseDetailModal } from '@/features/search/ReleaseDetailModal';
import { ResultRow } from '@/features/search/ResultRow';
import {
  CATEGORIES,
  FORMAT_OPTIONS,
  isAdultCategory,
  SORT_OPTIONS,
} from '@/features/search/release';
import type { CategoryKey, FormatKey, LightboxState, SortKey } from '@/features/search/types';
import { usePreviews } from '@/features/search/usePreviews';
import { useSearch } from '@/features/search/useSearch';
import { titleColourFor } from '@/house/home/homeModel';
import { Artwork } from '@/house/ui/Artwork';
import type { SearchRouteParams } from '@/router';
import type { LibraryResponse, SearchResultItem } from '@/types/api';
import { findOwnedMatches, groupSearchResults } from './searchModel';

export interface HouseSearchProps {
  library: LibraryResponse | null;
  vaultUnlocked: boolean;
  initialQuery?: string;
  urlSearch: {
    q?: string;
    cat?: SearchRouteParams['cat'];
    fmt?: SearchRouteParams['fmt'];
    sort?: SearchRouteParams['sort'];
    page?: number;
  };
  onSyncSearchParams: (next: {
    q?: string;
    cat?: SearchRouteParams['cat'];
    fmt?: SearchRouteParams['fmt'];
    sort?: SearchRouteParams['sort'];
    page?: number;
  }) => void;
  onOpenTitle: (titleId: string) => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

/** House lights Search view: titles first, files second, stable streaming, full actions behind "All N files". */
export function HouseSearch({
  library,
  vaultUnlocked,
  initialQuery = '',
  urlSearch,
  onSyncSearchParams,
  onOpenTitle,
  onOpenPlayer,
  onPrefetchManifest,
}: HouseSearchProps) {
  const [filterOpen, setFilterOpen] = useState(false);
  const [expandedAllFiles, setExpandedAllFiles] = useState(false);
  const [tableMode, setTableMode] = useState(false);
  const [lightbox, setLightbox] = useState<LightboxState | null>(null);
  const [detailItem, setDetailItem] = useState<SearchResultItem | null>(null);
  const [detailCategory, setDetailCategory] = useState('all');

  const categoryRef = useRef<CategoryKey>('all');
  const previews = usePreviews(vaultUnlocked, categoryRef);
  const { clearVaultPreviews, resetOnBeforeSearch, resetOnClearSearch } = previews;

  const handleVaultLockedCleanup = useCallback(() => {
    clearVaultPreviews();
    setLightbox((prev) => (prev?.kind === 'adult' ? null : prev));
    setDetailItem((prev) =>
      prev &&
      (prev.is_adult ||
        isAdultCategory(prev.category) ||
        Boolean(prev.preview_token) ||
        categoryRef.current === 'adult')
        ? null
        : prev,
    );
  }, [clearVaultPreviews]);

  const search = useSearch({
    vaultUnlocked,
    initialQuery,
    urlSearch,
    onSyncSearchParams,
    onOpenPlayer,
    onBeforeSearch: (trimmedQuery, cat) => {
      setExpandedAllFiles(false);
      resetOnBeforeSearch(trimmedQuery, cat);
    },
    onClearSearch: () => {
      setExpandedAllFiles(false);
      resetOnClearSearch();
    },
    onVaultLockedCleanup: handleVaultLockedCleanup,
  });

  categoryRef.current = search.category;

  useEffect(() => {
    if (!filterOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFilterOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [filterOpen]);

  const ownedMatches = useMemo(
    () => findOwnedMatches(search.query, library),
    [library, search.query],
  );

  const grouped = useMemo(
    () => groupSearchResults(search.filteredResults, search.category, vaultUnlocked, library),
    [library, search.category, search.filteredResults, vaultUnlocked],
  );

  const visibleTabs = useMemo(
    () => CATEGORIES.filter((c) => c.key !== 'adult' || vaultUnlocked),
    [vaultUnlocked],
  );

  const featured = grouped.titles[0] ?? null;
  const otherTitles = grouped.titles.slice(1);
  const activeFilterCount =
    (search.formatFilter !== 'all' ? 1 : 0) +
    (search.sortBy !== 'smart' ? 1 : 0) +
    (search.deep ? 1 : 0);

  const triggerBestGrab = (item: SearchResultItem) => {
    const isAdultRow = Boolean(item.is_adult) || isAdultCategory(item.category);
    const isGame = (item.category || '').toLowerCase().includes('game');
    const magnetOnly = !item.download_url && Boolean(item.magnet_url || item.info_hash);
    if (isAdultRow || isGame || magnetOnly) {
      void search.handleQuickGrab(item);
    } else {
      void search.handleArrGrab(item);
    }
  };

  const renderResultRow = (item: SearchResultItem) => (
    <ResultRow
      key={item.guid}
      item={item}
      category={search.category}
      resultsCategory={search.resultsCategory}
      vaultUnlocked={vaultUnlocked}
      compact={false}
      isRecommended={search.aiRanking?.recommended_guid === item.guid}
      recommendationReason={search.aiRanking?.recommendation_reason ?? undefined}
      isGrabbing={Boolean(search.grabbingMap[item.guid])}
      isGrabbed={Boolean(search.grabbedMap[item.guid] || item.already_grabbed)}
      previewsByGuid={previews.previewsByGuid}
      previewLoading={previews.previewLoading}
      previewErrors={previews.previewErrors}
      expandedPreviewGuid={previews.expandedPreviewGuid}
      mediaPreviewsByKey={previews.mediaPreviewsByKey}
      mediaLoadingKeys={previews.mediaLoadingKeys}
      expandedMediaRow={previews.expandedMediaRow}
      onScheduleHoverPreview={previews.scheduleHoverPreview}
      onScheduleHoverClose={previews.scheduleHoverClose}
      onPrefetchManifest={onPrefetchManifest}
      onOpenPlayer={onOpenPlayer}
      onLoadPreview={previews.handleLoadPreview}
      onToggleMediaFrames={previews.handleToggleMediaFrames}
      onQuickGrab={search.handleQuickGrab}
      onArrGrab={search.handleArrGrab}
      onOpenDetail={(target, resultsCat) => {
        setDetailCategory(resultsCat);
        setDetailItem(target);
      }}
      onOpenLightbox={setLightbox}
    />
  );

  const searchColumns = useMemo<DataColumn<SearchResultItem>[]>(
    () => [
      {
        id: 'title',
        label: 'Release',
        primary: true,
        hideable: false,
        width: 'minmax(240px, 2.6fr)',
        accessor: (it) => it.title,
        render: (it) => (
          <button
            type="button"
            className="vdt-title-btn"
            onClick={() => {
              setDetailCategory(search.resultsCategory);
              setDetailItem(it);
            }}
          >
            {it.title}
          </button>
        ),
      },
      {
        id: 'indexer',
        label: 'Indexer',
        width: '120px',
        accessor: (it) => it.indexer || '',
        filterKind: 'select',
        render: (it) => it.indexer || '—',
      },
      {
        id: 'category',
        label: 'Category',
        width: '110px',
        defaultVisible: false,
        accessor: (it) => it.category || '',
        filterKind: 'select',
        render: (it) => it.category || '—',
      },
      {
        id: 'res',
        label: 'Quality',
        width: '96px',
        accessor: (it) => it.res || '',
        filterKind: 'select',
        render: (it) => it.res || '—',
      },
      {
        id: 'size',
        label: 'Size',
        width: '100px',
        numeric: true,
        accessor: (it) => (typeof it.size === 'number' ? it.size : null),
        render: (it) => it.size_formatted || '—',
      },
      {
        id: 'seeders',
        label: 'Seeds',
        width: '84px',
        numeric: true,
        accessor: (it) => (typeof it.seeders === 'number' ? it.seeders : null),
        filterKind: 'number-min',
        filterPlaceholder: 'Min',
        render: (it) => (typeof it.seeders === 'number' ? it.seeders : '—'),
      },
      {
        id: 'leechers',
        label: 'Peers',
        width: '84px',
        numeric: true,
        defaultVisible: false,
        accessor: (it) => (typeof it.leechers === 'number' ? it.leechers : null),
        render: (it) => (typeof it.leechers === 'number' ? it.leechers : '—'),
      },
      {
        id: 'score',
        label: 'Score',
        width: '84px',
        numeric: true,
        accessor: (it) => (typeof it.muuvies_score === 'number' ? it.muuvies_score : null),
        filterKind: 'number-min',
        filterPlaceholder: 'Min',
        render: (it) => (typeof it.muuvies_score === 'number' ? it.muuvies_score : '—'),
      },
      {
        id: 'status',
        label: 'Status',
        width: '120px',
        accessor: (it) =>
          it.in_library
            ? 'In library'
            : search.grabbedMap[it.guid] || it.already_grabbed
              ? 'Grabbed'
              : 'Available',
        filterKind: 'select',
        filterOptions: [
          { value: 'In library', label: 'In library' },
          { value: 'Grabbed', label: 'Grabbed' },
          { value: 'Available', label: 'Available' },
        ],
        render: (it) => {
          const inLib = Boolean(it.in_library);
          const grabbed = Boolean(search.grabbedMap[it.guid] || it.already_grabbed);
          return (
            <span className={`ws-detail-badge${inLib || grabbed ? ' is-ok' : ''}`}>
              {inLib ? 'In library' : grabbed ? 'Grabbed' : 'Available'}
            </span>
          );
        },
      },
      {
        id: 'actions',
        label: 'Action',
        isActions: true,
        hideable: false,
        sortable: false,
        width: '140px',
        render: (it) => {
          const inLib = Boolean(it.in_library && it.library_item_id != null);
          const grabbed = Boolean(search.grabbedMap[it.guid] || it.already_grabbed);
          const grabbing = Boolean(search.grabbingMap[it.guid]);
          if (inLib) {
            return (
              <button
                type="button"
                className="bp-pill bp-pill-solid"
                onClick={() => onOpenPlayer(String(it.library_item_id), it.title)}
              >
                Watch
              </button>
            );
          }
          return (
            <button
              type="button"
              className="bp-pill bp-pill-ghost"
              disabled={grabbing || grabbed || it.can_grab === false}
              onClick={() => triggerBestGrab(it)}
            >
              {grabbed ? 'Grabbed' : grabbing ? 'Getting…' : 'Get'}
            </button>
          );
        },
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [search.grabbedMap, search.grabbingMap, search.resultsCategory, onOpenPlayer],
  );

  const headingText = search.query.trim() ? `Results for “${search.query.trim()}”` : 'Find';

  return (
    <section className="hl-search-page" aria-label="Search">
      <div className="hl-library-head">
        <h1 className="hl-page-title">{headingText}</h1>
        <button
          type="button"
          className="hl-quiet-btn"
          aria-expanded={filterOpen}
          onClick={() => setFilterOpen((v) => !v)}
        >
          <FiltersIcon />
          <span>Filter{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}</span>
        </button>
      </div>

      <form
        className="hl-search-page-form"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          search.submitSearch(search.query);
        }}
      >
        <span className="hl-search-icon" aria-hidden="true">
          <SearchIcon />
        </span>
        <label htmlFor="hl-search-page-input" className="sr-only">
          Search movies, shows, or games
        </label>
        <input
          id="hl-search-page-input"
          type="search"
          className="hl-search-input"
          placeholder="Search movies, shows, or games"
          value={search.query}
          onChange={(e) => search.dispatch({ type: 'SET_QUERY', query: e.target.value })}
        />
        <button type="submit" className="hl-btn-primary">
          Find
        </button>
      </form>

      <div className="hl-tabs" role="tablist" aria-label="Search categories">
        {visibleTabs.map((c) => (
          <button
            key={c.key}
            type="button"
            role="tab"
            aria-selected={search.category === c.key}
            className={`hl-tab${search.category === c.key ? ' is-active' : ''}`}
            onClick={() => search.selectCategory(c.key, c.key === 'adult' ? search.formatFilter : 'all')}
          >
            {c.key === 'adult' ? 'Vault' : c.key === 'tv' ? 'Shows' : c.label}
          </button>
        ))}
      </div>

      {search.grabNotice && (
        <div role="status" className="hl-notice">
          <span>{search.grabNotice}</span>
          <button
            type="button"
            className="hl-quiet-btn"
            aria-label="Dismiss"
            onClick={() => search.setGrabNotice(null)}
          >
            <CloseIcon />
          </button>
        </div>
      )}

      {search.searchError && (
        <div role="alert" className="hl-empty">
          <p className="hl-row-problem">{search.searchError}</p>
        </div>
      )}

      {(search.searching || search.pendingMoreCount > 0) && (
        <div className="hl-search-status" aria-live="polite">
          {search.searching && (
            <span className="hl-row-status">Looking across indexers…</span>
          )}
          {search.pendingMoreCount > 0 && (
            <button
              type="button"
              className="hl-quiet-btn is-active"
              onClick={() => search.applyPendingResults()}
            >
              Show {search.pendingMoreCount} more
            </button>
          )}
        </div>
      )}

      {/* Owned library titles appear immediately while live indexers respond */}
      {ownedMatches.length > 0 && search.searching && !search.filteredResults.length && (
        <div className="hl-title-section">
          <h2 className="hl-shelf-title">In your library</h2>
          <div className="hl-shelf-grid">
            {ownedMatches.map((m) => (
              <button
                key={m.titleId}
                type="button"
                className="hl-card hl-on-colour"
                style={{ '--title-colour': titleColourFor(m.title, m.colour) } as CSSProperties}
                onClick={() => onOpenTitle(m.titleId)}
              >
                <Artwork
                  title={m.title}
                  cacheKey={m.titleId}
                  posterUrl={m.posterUrl}
                  colour={titleColourFor(m.title, m.colour)}
                  variant="poster"
                />
                <div className="hl-card-body">
                  <h3 className="hl-card-title">{m.title}</h3>
                  <p className="hl-card-meta">{m.hasFile ? 'Yours' : 'Not downloaded'}</p>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Featured first matching title with its 3 best versions */}
      {featured && (
        <div
          className="hl-search-featured hl-on-colour"
          style={{ '--title-colour': titleColourFor(featured.title, null) } as CSSProperties}
        >
          <div className="hl-search-featured-head">
            <div>
              <p className="hl-title-facts">
                {[
                  featured.year,
                  featured.kind === 'tv' ? 'Show' : 'Movie',
                  featured.bestResolution,
                  featured.ownedTitleId ? 'In your library' : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
              <h2 className="hl-search-featured-title">{featured.title}</h2>
            </div>
            <div className="hl-row-end">
              {featured.ownedTitleId && (
                <button
                  type="button"
                  className="hl-quiet-btn"
                  onClick={() => onOpenTitle(featured.ownedTitleId!)}
                >
                  Open title
                </button>
              )}
              <button
                type="button"
                className="hl-btn-primary hl-btn-primary--on-colour"
                disabled={
                  Boolean(search.grabbingMap[featured.releases[0].guid]) ||
                  Boolean(
                    search.grabbedMap[featured.releases[0].guid] ||
                      featured.releases[0].already_grabbed,
                  )
                }
                onClick={() => triggerBestGrab(featured.releases[0])}
              >
                {search.grabbingMap[featured.releases[0].guid]
                  ? 'Getting it'
                  : search.grabbedMap[featured.releases[0].guid] ||
                      featured.releases[0].already_grabbed
                    ? 'In downloads'
                    : 'Get'}
              </button>
            </div>
          </div>

          <ul className="hl-featured-versions">
            {featured.releases.slice(0, 3).map((rel, idx) => {
              const grabbing = Boolean(search.grabbingMap[rel.guid]);
              const grabbed = Boolean(search.grabbedMap[rel.guid] || rel.already_grabbed);
              return (
                <li key={rel.guid} className="hl-featured-version">
                  <div className="hl-row-main">
                    <span className="hl-featured-meta">
                      {idx === 0 && <span className="hl-best-tag">Best pick</span>}
                      {[
                        rel.resolution,
                        rel.sources?.[0],
                        rel.size_formatted,
                        typeof rel.seeders === 'number' ? `${rel.seeders} seeders` : null,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                    <span className="hl-featured-sub">{rel.title}</span>
                  </div>
                  <button
                    type="button"
                    className="hl-side-action"
                    disabled={grabbing || grabbed}
                    onClick={() => triggerBestGrab(rel)}
                  >
                    {grabbing ? 'Getting it' : grabbed ? 'In downloads' : 'Get'}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* Other matching titles as compact rows */}
      {otherTitles.length > 0 && (
        <div className="hl-title-section">
          <h2 className="hl-shelf-title">More titles</h2>
          <ul className="hl-rows">
            {otherTitles.map((g) => {
              const best = g.releases[0];
              const grabbing = Boolean(search.grabbingMap[best.guid]);
              const grabbed = Boolean(search.grabbedMap[best.guid] || best.already_grabbed);
              return (
                <li key={g.key} className="hl-row">
                  <div className="hl-row-main">
                    <span className="hl-row-title">{g.title}</span>
                    <span className="hl-row-sub">
                      {[
                        g.year,
                        g.kind === 'tv' ? 'Show' : 'Movie',
                        `${g.releases.length} ${g.releases.length === 1 ? 'file' : 'files'}`,
                        g.bestResolution,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </div>
                  <div className="hl-row-end">
                    {g.ownedTitleId && (
                      <button
                        type="button"
                        className="hl-quiet-btn"
                        onClick={() => onOpenTitle(g.ownedTitleId!)}
                      >
                        Open
                      </button>
                    )}
                    <button
                      type="button"
                      className="hl-quiet-btn"
                      disabled={grabbing || grabbed}
                      onClick={() => triggerBestGrab(best)}
                    >
                      {grabbing ? 'Getting it' : grabbed ? 'In downloads' : 'Get'}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* Files without a title (games, vault results, and unparsed raw filenames) */}
      {grouped.unmatched.length > 0 && (
        <div className="hl-title-section">
          <h2 className="hl-shelf-title">
            {search.category === 'games'
              ? 'Games'
              : search.category === 'adult'
                ? 'Vault results'
                : 'Files without a title'}
          </h2>
          <div className="hl-file-list">{grouped.unmatched.map(renderResultRow)}</div>
        </div>
      )}

      {/* Full file list toggle preserving every row action and shortcut */}
      {search.filteredResults.length > 0 && (
        <div className="hl-title-section">
          <div className="hl-library-controls">
            {grouped.titles.length > 0 && (
              <button
                type="button"
                className={`hl-quiet-btn${expandedAllFiles && !tableMode ? ' is-active' : ''}`}
                onClick={() => {
                  setTableMode(false);
                  setExpandedAllFiles((v) => !v);
                }}
              >
                {expandedAllFiles && !tableMode
                  ? 'Hide full file list'
                  : `All ${search.filteredResults.length} ${search.filteredResults.length === 1 ? 'file' : 'files'}`}
              </button>
            )}
            <button
              type="button"
              className={`hl-quiet-btn${tableMode ? ' is-active' : ''}`}
              aria-pressed={tableMode}
              onClick={() => setTableMode((v) => !v)}
            >
              <TableIcon />
              <span>{tableMode ? 'Hide table' : `Table (${search.filteredResults.length})`}</span>
            </button>
          </div>
          {tableMode && (
            <div className="hl-search-table-wrap">
              <VirtualDataTable<SearchResultItem>
                rows={search.filteredResults}
                getRowKey={(it) => it.guid}
                ariaLabel="Search results table"
                storageKey="booth_vdt_cols_search"
                searchPlaceholder="Filter search results…"
                resetFiltersKey={`${vaultUnlocked}:${search.resultsCategory}`}
                columns={searchColumns}
              />
            </div>
          )}
          {expandedAllFiles && !tableMode && grouped.titles.length > 0 && (
            <div className="hl-file-list">{search.filteredResults.map(renderResultRow)}</div>
          )}
        </div>
      )}

      {/* Empty state */}
      {search.hasSearched &&
        !search.searching &&
        !search.searchError &&
        search.filteredResults.length === 0 && (
          <div className="hl-empty">
            <h2 className="hl-empty-title">
              Nothing found{search.query.trim() ? ` for “${search.query.trim()}”` : ''}
            </h2>
            <p className="hl-empty-body">Try searching deeper or clearing your filters.</p>
            <div className="hl-filter-actions">
              <button
                type="button"
                className="hl-btn-primary"
                onClick={() => {
                  search.dispatch({ type: 'SET_DEEP', deep: true });
                  search.submitSearch(search.query);
                }}
              >
                Search deeper
              </button>
              <button
                type="button"
                className="hl-quiet-btn"
                onClick={() => {
                  search.selectFormat('all');
                  search.selectSort('smart');
                  search.dispatch({ type: 'SET_DEEP', deep: false });
                }}
              >
                Clear filters
              </button>
            </div>
          </div>
        )}

      {/* Filter panel (desktop) / bottom sheet (phone) */}
      {filterOpen && (
        <div className="hl-filter-backdrop" onClick={() => setFilterOpen(false)}>
          <div
            className="hl-filter-panel"
            role="dialog"
            aria-label="Search filters"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="hl-filter-head">
              <h2 className="hl-shelf-title">Filter</h2>
              <button
                type="button"
                className="hl-quiet-btn"
                aria-label="Close filters"
                onClick={() => setFilterOpen(false)}
              >
                <CloseIcon />
              </button>
            </div>

            <label className="hl-filter-field">
              <span>Sort</span>
              <select
                value={search.sortBy}
                onChange={(e) => search.selectSort(e.target.value as SortKey)}
              >
                {SORT_OPTIONS.map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="hl-filter-field">
              <span>Quality &amp; format</span>
              <select
                value={search.formatFilter}
                onChange={(e) => search.selectFormat(e.target.value as FormatKey)}
              >
                {FORMAT_OPTIONS.map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="hl-filter-check">
              <input
                type="checkbox"
                checked={search.deep}
                onChange={(e) => search.dispatch({ type: 'SET_DEEP', deep: e.target.checked })}
              />
              <span>Search deeper (more indexers, slower)</span>
            </label>

            <div className="hl-filter-actions">
              <button
                type="button"
                className="hl-quiet-btn"
                onClick={() => {
                  search.selectFormat('all');
                  search.selectSort('smart');
                  search.dispatch({ type: 'SET_DEEP', deep: false });
                }}
              >
                Clear filters
              </button>
            </div>
          </div>
        </div>
      )}

      <ReleaseDetailModal
        detailItem={detailItem}
        detailCategory={detailCategory}
        aiRanking={search.aiRanking}
        grabbingMap={search.grabbingMap}
        grabbedMap={search.grabbedMap}
        grabNotice={search.grabNotice}
        onClose={() => setDetailItem(null)}
        onPrefetchManifest={onPrefetchManifest}
        onOpenPlayer={onOpenPlayer}
        onArrGrab={search.handleArrGrab}
        onQuickGrab={search.handleQuickGrab}
      />

      <PreviewLightbox
        lightbox={lightbox}
        vaultUnlocked={vaultUnlocked}
        onChange={setLightbox}
      />
    </section>
  );
}

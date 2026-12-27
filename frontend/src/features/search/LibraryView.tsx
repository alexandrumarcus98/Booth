import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { LayoutGrid, List } from 'lucide-react';
import { useGetLibraryQuery, useRefreshLibraryMutation } from '@/app/api';
import { PlayIcon, RefreshIcon, SearchIcon } from '@/components/ui';
import LibraryTile from './LibraryTile';
import { LibrarySubtitles } from './LibrarySubtitles';
import {
  LIBRARY_PAGE_SIZE,
  filterAndSortLibrary,
  formatLibraryResolutionLabel,
  formatMissingStatusLabel,
  getStoredLibraryFilters,
  getStoredLibraryView,
  paginateLibrary,
  setStoredLibraryFilters,
  setStoredLibraryView,
  type LibraryKindFilter,
  type LibraryResolutionFilter,
  type LibrarySortOrder,
  type LibrarySourceFilter,
  type LibraryStatusFilter,
  type LibraryViewMode,
  type TaggedLibraryItem,
} from './libraryFilter';
import { resolveMissingSearchTarget } from './libraryTile';
import { useAdultCover } from './useAdultCover';
import type { LibraryItem } from '@/types/api';

export interface LibraryViewProps {
  vaultUnlocked: boolean;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

function LibraryListRow({
  entry,
  vaultUnlocked,
  onOpenPlayer,
  onPrefetchManifest,
  onSearchReleases,
}: {
  entry: TaggedLibraryItem;
  vaultUnlocked: boolean;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
  onSearchReleases: (query: string, category: 'movies' | 'tv') => void;
}) {
  const { item, playId, kind, source } = entry;
  const [posterFailed, setPosterFailed] = useState(false);
  useEffect(() => {
    setPosterFailed(false);
  }, [item.poster_url]);

  const missing = item.has_file === false;
  const searchTarget = missing ? resolveMissingSearchTarget(item, playId) : null;
  const usePoster = Boolean(item.poster_url) && !posterFailed;
  const adultCover = useAdultCover(
    playId,
    usePoster ? null : item.preview_token,
    vaultUnlocked,
  );
  const coverUrl = usePoster ? item.poster_url : adultCover;
  const missingLabel = formatMissingStatusLabel(item);
  const resBadge = formatLibraryResolutionLabel(item);
  const canSubtitles = !playId.startsWith('whisparr:') && !playId.startsWith('qb:');

  return (
    <article className="bp-library-row">
      <div className="bp-library-row-thumb" aria-hidden="true">
        {coverUrl ? (
          <img
            src={coverUrl}
            alt=""
            referrerPolicy="no-referrer"
            loading="lazy"
            onError={usePoster ? () => setPosterFailed(true) : undefined}
          />
        ) : (
          <span>{item.title.trim().slice(0, 1).toUpperCase() || '·'}</span>
        )}
      </div>
      <div className="bp-library-row-main">
        <h3 className="bp-library-row-title">{item.title}</h3>
        <p className="bp-library-row-meta">
          {[
            item.year ? String(item.year) : '',
            kind === 'movies' ? 'Movie' : kind === 'tv' ? 'TV' : 'Adult',
            resBadge,
            source === 'qb' ? 'qBit' : '*arr',
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      </div>
      <span className={`ws-dl-state${missing ? '' : ' is-done'}`}>
        {missing ? missingLabel : 'Ready'}
      </span>
      <div className="bp-library-row-actions">
        {canSubtitles && (
          <LibrarySubtitles
            itemId={playId}
            title={item.title}
            year={item.year ? Number(item.year) : null}
            isShow={playId.startsWith('sonarr:')}
          />
        )}
        {missing ? (
          searchTarget ? (
            <button
              type="button"
              className="bp-pill bp-pill-ghost"
              onClick={() => onSearchReleases(searchTarget.query, searchTarget.category)}
            >
              <SearchIcon />
              <span>Search</span>
            </button>
          ) : (
            <button type="button" className="bp-pill bp-pill-ghost" disabled>
              Not downloaded
            </button>
          )
        ) : (
          <button
            type="button"
            className="bp-pill bp-pill-solid"
            onMouseEnter={() => onPrefetchManifest(playId)}
            onFocus={() => onPrefetchManifest(playId)}
            onClick={() => onOpenPlayer(playId, item.title)}
          >
            <PlayIcon />
            <span>Play</span>
          </button>
        )}
      </div>
    </article>
  );
}

/** Library page: RTK Query-cached movies, series, and Vault-gated adult items with filters, sort, grid/list view, and pagination. */
export default function LibraryView({ vaultUnlocked, onOpenPlayer, onPrefetchManifest }: LibraryViewProps) {
  const navigate = useNavigate();
  const rootRef = useRef<HTMLElement | null>(null);
  const {
    data: library,
    error: queryError,
    isLoading,
    isFetching,
  } = useGetLibraryQuery(vaultUnlocked);
  const [refreshLibrary, { isLoading: isRefreshing }] = useRefreshLibraryMutation();

  const initialFilters = useMemo(() => getStoredLibraryFilters(vaultUnlocked), [vaultUnlocked]);
  const [kind, setKind] = useState<LibraryKindFilter>(initialFilters.kind);
  const [status, setStatus] = useState<LibraryStatusFilter>(initialFilters.status);
  const [resolution, setResolution] = useState<LibraryResolutionFilter>(initialFilters.resolution);
  const [source, setSource] = useState<LibrarySourceFilter>(initialFilters.source);
  const [sort, setSort] = useState<LibrarySortOrder>(initialFilters.sort);
  const [text, setText] = useState(initialFilters.text);
  const [view, setView] = useState<LibraryViewMode>(getStoredLibraryView);
  const [page, setPage] = useState(1);

  useEffect(() => {
    setStoredLibraryFilters({ kind, status, resolution, source, sort, text });
  }, [kind, status, resolution, source, sort, text]);

  useEffect(() => {
    if (!vaultUnlocked && kind === 'adult') {
      setKind('all');
    }
  }, [vaultUnlocked, kind]);

  useEffect(() => {
    setPage(1);
  }, [kind, status, resolution, source, sort, text]);

  const movies = useMemo(() => library?.movies ?? [], [library]);
  const shows = useMemo(() => library?.shows ?? [], [library]);
  const adult = useMemo(() => (vaultUnlocked ? (library?.adult ?? []) : []), [library, vaultUnlocked]);

  const allTagged = useMemo(() => {
    const tag = (
      rows: LibraryItem[],
      service: string,
      entryKind: Exclude<LibraryKindFilter, 'all'>,
    ): TaggedLibraryItem[] =>
      rows.map((item) => {
        const rawId = String(item.id);
        const isQb = rawId.startsWith('qb:');
        const playId = isQb ? rawId : `${service}:${rawId}`;
        return {
          item,
          key: playId,
          playId,
          kind: entryKind,
          source: isQb ? 'qb' : 'arr',
        };
      });
    return [
      ...tag(movies, 'radarr', 'movies'),
      ...tag(shows, 'sonarr', 'tv'),
      ...tag(adult, 'whisparr', 'adult'),
    ];
  }, [movies, shows, adult]);

  const filtered = useMemo(
    () =>
      filterAndSortLibrary(allTagged, {
        kind,
        status,
        resolution,
        source,
        query: text,
        sort,
      }),
    [allTagged, kind, status, resolution, source, text, sort],
  );

  const paged = useMemo(() => paginateLibrary(filtered, page, LIBRARY_PAGE_SIZE), [filtered, page]);

  const hasFilters =
    kind !== 'all' ||
    status !== 'all' ||
    resolution !== 'all' ||
    source !== 'all' ||
    sort !== 'default' ||
    text.trim().length > 0;

  const pills: Array<{ key: LibraryKindFilter; label: string; count: number }> = [
    { key: 'all', label: 'All', count: movies.length + shows.length + adult.length },
    { key: 'movies', label: 'Movies', count: movies.length },
    { key: 'tv', label: 'TV', count: shows.length },
    ...(vaultUnlocked ? [{ key: 'adult' as LibraryKindFilter, label: 'Adult', count: adult.length }] : []),
  ];

  const errorMessage =
    queryError && 'message' in queryError && typeof queryError.message === 'string'
      ? queryError.message
      : queryError
        ? 'Failed to load library.'
        : null;

  function goToPage(nextPage: number) {
    setPage(nextPage);
    rootRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function changeView(next: LibraryViewMode) {
    setView(next);
    setStoredLibraryView(next);
  }

  function handleSearchReleases(q: string, cat: 'movies' | 'tv') {
    void navigate({ to: '/search', search: { q, cat } });
  }

  return (
    <section ref={rootRef} className="bp-container bp-library" aria-label="Library">
      <div className="bp-library-head">
        <div>
          <h1 className="bp-page-title">Your Library</h1>
          <p className="bp-muted">
            Stream mirrored *arr libraries and direct qBittorrent grabs.
          </p>
        </div>
        <div className="bp-library-tools">
          <label className="bp-field-search">
            <SearchIcon />
            <input
              type="search"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Filter library…"
              aria-label="Filter library"
            />
          </label>
          <div className="bp-library-view-toggle" role="group" aria-label="Library layout">
            <button
              type="button"
              className={`bp-pill ${view === 'grid' ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
              aria-pressed={view === 'grid'}
              aria-label="Grid view"
              onClick={() => changeView('grid')}
            >
              <LayoutGrid size={15} />
            </button>
            <button
              type="button"
              className={`bp-pill ${view === 'list' ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
              aria-pressed={view === 'list'}
              aria-label="List view"
              onClick={() => changeView('list')}
            >
              <List size={15} />
            </button>
          </div>
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            onClick={() => void refreshLibrary(vaultUnlocked)}
            disabled={isFetching || isRefreshing}
          >
            <RefreshIcon />
            <span>{isFetching || isRefreshing ? 'Syncing…' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      <div className="bp-library-bar">
        <div className="bp-pillrow" role="tablist" aria-label="Library kind">
          {pills.map((p) => (
            <button
              key={p.key}
              type="button"
              role="tab"
              aria-selected={kind === p.key}
              className={`bp-pill ${kind === p.key ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
              onClick={() => setKind(p.key)}
            >
              {p.label} ({p.count})
            </button>
          ))}
        </div>

        <div className="bp-library-filters">
          <select
            className="bp-select"
            value={status}
            onChange={(e) => setStatus(e.target.value as LibraryStatusFilter)}
            aria-label="Filter by download status"
          >
            <option value="all">All statuses</option>
            <option value="downloaded">Downloaded</option>
            <option value="missing">Not downloaded</option>
          </select>
          <select
            className="bp-select"
            value={resolution}
            onChange={(e) => setResolution(e.target.value as LibraryResolutionFilter)}
            aria-label="Filter by resolution"
          >
            <option value="all">All resolutions</option>
            <option value="2160p">4K / 2160p</option>
            <option value="1080p">1080p</option>
            <option value="720p">720p</option>
            <option value="480p">480p / SD</option>
            <option value="vr">VR</option>
          </select>
          <select
            className="bp-select"
            value={source}
            onChange={(e) => setSource(e.target.value as LibrarySourceFilter)}
            aria-label="Filter by source"
          >
            <option value="all">All sources</option>
            <option value="arr">*arr</option>
            <option value="qb">Direct (qBit)</option>
          </select>
          <select
            className="bp-select"
            value={sort}
            onChange={(e) => setSort(e.target.value as LibrarySortOrder)}
            aria-label="Sort library"
          >
            <option value="default">Default order</option>
            <option value="title_asc">Title (A–Z)</option>
            <option value="title_desc">Title (Z–A)</option>
            <option value="year_desc">Newest first</option>
            <option value="year_asc">Oldest first</option>
            <option value="resolution_desc">Highest resolution</option>
            <option value="downloaded_first">Downloaded first</option>
          </select>
          {hasFilters && (
            <button
              type="button"
              className="bp-pill bp-pill-ghost"
              onClick={() => {
                setKind('all');
                setStatus('all');
                setResolution('all');
                setSource('all');
                setSort('default');
                setText('');
              }}
            >
              Reset
            </button>
          )}
        </div>
      </div>

      {errorMessage && <div className="bp-alert">{errorMessage}</div>}
      {library?.qbit_stale && (
        <div className="bp-card" role="status" style={{ marginBottom: 14 }}>
          <p className="bp-muted" style={{ margin: 0 }}>
            qBittorrent is responding slowly — showing your last known direct downloads.
          </p>
        </div>
      )}
      {isLoading && !library && !errorMessage && <p className="bp-muted">Loading library…</p>}
      {library && filtered.length === 0 && (
        <p className="bp-muted">Nothing matches your current filters.</p>
      )}

      {filtered.length > 0 && (
        <p className="bp-muted bp-library-count">
          Showing {paged.startIndex}–{paged.endIndex} of {filtered.length}
        </p>
      )}

      {view === 'grid' ? (
        <div className="ws-media-grid ws-media-grid--poster bp-library-grid">
          {paged.pageItems.map(({ item, key, playId: id, source: src }) => (
            <article key={key} className="ws-tile-card">
              <LibraryTile
                item={item}
                playId={id}
                source={src}
                vaultUnlocked={vaultUnlocked}
                onOpenPlayer={onOpenPlayer}
                onPrefetchManifest={onPrefetchManifest}
                onSearchReleases={handleSearchReleases}
              />
              {!id.startsWith('whisparr:') && !id.startsWith('qb:') && (
                <LibrarySubtitles
                  itemId={id}
                  title={item.title}
                  year={item.year ? Number(item.year) : null}
                  isShow={id.startsWith('sonarr:')}
                />
              )}
            </article>
          ))}
        </div>
      ) : (
        <div className="bp-library-list">
          {paged.pageItems.map((entry) => (
            <LibraryListRow
              key={entry.key}
              entry={entry}
              vaultUnlocked={vaultUnlocked}
              onOpenPlayer={onOpenPlayer}
              onPrefetchManifest={onPrefetchManifest}
              onSearchReleases={handleSearchReleases}
            />
          ))}
        </div>
      )}

      {paged.totalPages > 1 && (
        <nav className="bp-library-pager" aria-label="Library pagination">
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            disabled={paged.page <= 1}
            onClick={() => goToPage(paged.page - 1)}
          >
            Previous
          </button>
          <span className="bp-muted">
            Page {paged.page} of {paged.totalPages}
          </span>
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            disabled={paged.page >= paged.totalPages}
            onClick={() => goToPage(paged.page + 1)}
          >
            Next
          </button>
        </nav>
      )}
    </section>
  );
}

import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { useQueueActionMutation, useStartStreamModeMutation } from '@/app/api';
import {
  AlertIcon,
  CloseIcon,
  FiltersIcon,
  PlayIcon,
  RefreshIcon,
  RowActionMenu,
  TableIcon,
  VirtualDataTable,
  type DataColumn,
  type RowActionMenuItem,
} from '@/components/ui';
import { DeleteConfirmModal } from '@/features/downloads/DeleteConfirmModal';
import {
  RESOLUTION_OPTIONS,
  type QueueAction,
  type ResolutionKey,
} from '@/features/downloads/queue';
import { StoryboardPanel } from '@/features/downloads/Storyboard';
import { useStoryboardPreview } from '@/features/downloads/useStoryboardPreview';
import { Artwork } from '@/house/ui/Artwork';
import type { LibraryResponse, QueueTorrentItem, TelemetryResponse } from '@/types/api';
import {
  downloadsOfflineNotice,
  enrichQueueItems,
  filterDownloadItems,
  isLowDiskSpace,
  splitQueueGroups,
  type EnrichedDownloadItem,
} from './downloadsModel';

export interface HouseDownloadsProps {
  queue: QueueTorrentItem[];
  loading: boolean;
  telemetry: TelemetryResponse | null;
  library: LibraryResponse | null;
  vaultUnlocked: boolean;
  onRefresh: () => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onOpenTitle: (titleId: string) => void;
  onOpenSearch: (query?: string) => void;
}

/**
 * House lights Downloads view (/downloads):
 * 3-fact summary line, Coming in cards where artwork is the progress bar,
 * Waiting rows with plain reasons, Finished rows with Sharing/Done,
 * one Filter button/sheet, and preserved Delete/Show frames/warning flows.
 */
export function HouseDownloads({
  queue,
  loading,
  telemetry,
  library,
  vaultUnlocked,
  onRefresh,
  onOpenPlayer,
  onOpenTitle,
  onOpenSearch,
}: HouseDownloadsProps) {
  const [busyHash, setBusyHash] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmDeleteHash, setConfirmDeleteHash] = useState<string | null>(null);
  const [deleteFiles, setDeleteFiles] = useState(false);

  const [filterOpen, setFilterOpen] = useState(false);
  const [viewMode, setViewMode] = useState<'cards' | 'table'>('cards');
  const [searchQuery, setSearchQuery] = useState('');
  const [resolutionFilter, setResolutionFilter] = useState<ResolutionKey>('all');
  const filterInputRef = useRef<HTMLInputElement | null>(null);

  const [queueActionMutation] = useQueueActionMutation();
  const [startStreamMode] = useStartStreamModeMutation();

  const {
    activePreviewHash,
    storyboards,
    activeSliceIdx,
    hoveredSliceIdx,
    previewPaused,
    setActiveSliceIdx,
    setHoveredSliceIdx,
    setPreviewPaused,
    togglePreview,
  } = useStoryboardPreview(vaultUnlocked);

  useEffect(() => {
    if (!filterOpen) return;
    const prevFocus = document.activeElement as HTMLElement | null;
    filterInputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFilterOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      if (prevFocus?.isConnected) prevFocus.focus();
    };
  }, [filterOpen]);

  const enriched = useMemo(
    () => enrichQueueItems(queue, library, vaultUnlocked),
    [library, queue, vaultUnlocked],
  );

  const filtered = useMemo(
    () => filterDownloadItems(enriched, searchQuery, resolutionFilter),
    [enriched, resolutionFilter, searchQuery],
  );

  const groups = useMemo(() => splitQueueGroups(filtered), [filtered]);

  const activeFilterCount = (searchQuery.trim() ? 1 : 0) + (resolutionFilter !== 'all' ? 1 : 0);

  const offlineMsg = useMemo(
    () => downloadsOfflineNotice(telemetry?.services, vaultUnlocked),
    [telemetry?.services, vaultUnlocked],
  );

  const lowDisk = isLowDiskSpace(telemetry?.free_disk_space_bytes);
  const freeLabel =
    telemetry && telemetry.free_disk_space_bytes > 0
      ? telemetry.free_disk_space_formatted
      : '—';

  const confirmDeleteItem = useMemo(
    () =>
      confirmDeleteHash
        ? enriched.find((entry) => entry.item.hash === confirmDeleteHash)?.item ?? null
        : null,
    [confirmDeleteHash, enriched],
  );

  async function watch(entry: EnrichedDownloadItem) {
    const { item } = entry;
    const itemId = `qb:${item.hash}`;
    const safeTitle = entry.isAdult ? '' : entry.displayTitle;
    if (entry.progressPct >= 100 || item.streaming) {
      onOpenPlayer(itemId, safeTitle);
      return;
    }
    setBusyHash(item.hash);
    setError(null);
    try {
      await startStreamMode(item.hash).unwrap();
      onOpenPlayer(itemId, safeTitle);
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : 'Could not start streaming this torrent.';
      setError(msg);
    } finally {
      setBusyHash(null);
    }
  }

  async function runAction(hash: string, action: QueueAction, shouldDeleteFiles = false) {
    setBusyHash(hash);
    setError(null);
    try {
      await queueActionMutation({
        hashes: [hash],
        action,
        delete_files: action === 'delete' ? shouldDeleteFiles : false,
      }).unwrap();
      if (action === 'delete') {
        setConfirmDeleteHash(null);
        setDeleteFiles(false);
      }
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : 'Queue action failed.';
      setError(msg);
    } finally {
      setBusyHash(null);
    }
  }

  function buildMenuItems(entry: EnrichedDownloadItem): RowActionMenuItem[] {
    const { item } = entry;
    const isBusy = busyHash === item.hash;
    const previewOpen = activePreviewHash === item.hash;
    const items: RowActionMenuItem[] = [
      {
        label: previewOpen ? 'Hide frames' : 'Show frames',
        disabled: isBusy || entry.progressPct <= 0,
        onSelect: () => void togglePreview(item),
      },
    ];

    if (entry.bucket === 'waiting' && entry.canWatchNow) {
      items.push({
        label: 'Watch now',
        disabled: isBusy,
        onSelect: () => void watch(entry),
      });
    }

    items.push(
      {
        label: entry.isPaused ? 'Resume' : 'Pause',
        disabled: isBusy,
        onSelect: () => void runAction(item.hash, entry.isPaused ? 'resume' : 'pause'),
      },
      {
        label: 'Delete',
        disabled: isBusy,
        danger: true,
        onSelect: () => {
          setConfirmDeleteHash(item.hash);
          setDeleteFiles(false);
        },
      },
    );

    return items;
  }

  function openEntryTitle(entry: EnrichedDownloadItem) {
    if (entry.item.title_id) {
      onOpenTitle(entry.item.title_id);
    } else if (entry.findAnotherTarget?.kind === 'title') {
      onOpenTitle(entry.findAnotherTarget.titleId);
    }
  }

  function handleFindAnother(entry: EnrichedDownloadItem) {
    const target = entry.findAnotherTarget;
    if (!target) return;
    if (target.kind === 'title') onOpenTitle(target.titleId);
    else onOpenSearch(target.query);
  }

  function renderStoryboard(entry: EnrichedDownloadItem) {
    const previewOpen = activePreviewHash === entry.item.hash;
    const board = storyboards[entry.item.hash];
    if (!previewOpen || !board) return null;
    return (
      <div className="hl-dl-storyboard">
        <StoryboardPanel
          item={entry.item}
          board={board}
          activeSliceIdx={activeSliceIdx}
          hoveredSliceIdx={hoveredSliceIdx}
          previewPaused={previewPaused}
          onTogglePaused={() => setPreviewPaused((p) => !p)}
          onClose={() => void togglePreview(entry.item)}
          onWatch={() => void watch(entry)}
          onHoverSlice={setHoveredSliceIdx}
          onSelectSlice={setActiveSliceIdx}
        />
      </div>
    );
  }

  const downloadColumns = useMemo<DataColumn<EnrichedDownloadItem>[]>(
    () => [
      {
        id: 'title',
        label: 'Title',
        primary: true,
        hideable: false,
        width: 'minmax(220px, 2.4fr)',
        accessor: (e) => `${e.displayTitle} ${e.item.name}`,
        render: (e) => {
          const canOpen = Boolean(e.item.title_id || e.findAnotherTarget?.kind === 'title');
          return (
            <div>
              {canOpen ? (
                <button type="button" className="vdt-title-btn" onClick={() => openEntryTitle(e)}>
                  {e.displayTitle}
                </button>
              ) : (
                <span>{e.displayTitle}</span>
              )}
              {e.item.file_warning ? (
                <div className="hl-dl-warn" role="note" style={{ marginTop: 4 }}>
                  <AlertIcon />
                  <span>{e.item.file_warning}</span>
                </div>
              ) : null}
            </div>
          );
        },
      },
      {
        id: 'bucket',
        label: 'State',
        width: '120px',
        accessor: (e) =>
          e.bucket === 'incoming' ? 'Downloading' : e.bucket === 'waiting' ? 'Waiting' : 'Finished',
        filterKind: 'select',
        filterOptions: [
          { value: 'Downloading', label: 'Downloading' },
          { value: 'Waiting', label: 'Waiting' },
          { value: 'Finished', label: 'Finished' },
        ],
        render: (e) => (
          <span
            className={`ws-detail-badge${
              e.bucket === 'finished'
                ? ' is-ok'
                : e.item.file_warning || e.item.state.toLowerCase().includes('error')
                  ? ' is-accent is-problem'
                  : ''
            }`}
          >
            {e.statusLabel}
          </span>
        ),
      },
      {
        id: 'progress',
        label: 'Progress',
        width: '120px',
        numeric: true,
        accessor: (e) => Math.round(e.progressPct),
        filterKind: 'number-min',
        filterPlaceholder: 'Min %',
        render: (e) => {
          const pct = Math.round(e.progressPct);
          return (
            <div className="hl-progress-cell">
              <span>{pct}%</span>
              <div className="hl-progress-bar" aria-hidden="true">
                <div className="hl-progress-fill" style={{ width: `${pct}%` }} />
              </div>
            </div>
          );
        },
      },
      {
        id: 'size',
        label: 'Size',
        width: '100px',
        numeric: true,
        accessor: (e) => e.item.size ?? null,
        sortValue: (e) => e.item.size ?? null,
        render: (e) => e.item.size_formatted || '—',
      },
      {
        id: 'speed',
        label: 'Down speed',
        width: '110px',
        numeric: true,
        accessor: (e) => e.item.download_speed ?? 0,
        render: (e) => e.item.download_speed_formatted || '—',
      },
      {
        id: 'upload',
        label: 'Up speed',
        width: '110px',
        numeric: true,
        defaultVisible: false,
        accessor: (e) => e.item.upload_speed ?? 0,
        render: (e) => e.item.upload_speed_formatted || '—',
      },
      {
        id: 'eta',
        label: 'ETA',
        width: '100px',
        numeric: true,
        defaultVisible: false,
        accessor: (e) => (e.item.eta_seconds && e.item.eta_seconds < 8640000 ? e.item.eta_seconds : null),
        render: (e) => e.item.eta_formatted || '—',
      },
      {
        id: 'seeds',
        label: 'Seeds / Peers',
        width: '120px',
        numeric: true,
        defaultVisible: false,
        accessor: (e) => e.item.seeds ?? 0,
        filterKind: 'number-min',
        filterPlaceholder: 'Min seeds',
        render: (e) => `${e.item.seeds ?? 0} / ${e.item.peers ?? 0}`,
      },
      {
        id: 'category',
        label: 'Category',
        width: '120px',
        accessor: (e) => e.item.category || '',
        filterKind: 'select',
        render: (e) => e.item.category || '—',
      },
      {
        id: 'warning',
        label: 'Warning',
        width: '110px',
        defaultVisible: false,
        accessor: (e) => Boolean(e.item.file_warning),
        filterKind: 'boolean',
        render: (e) => (e.item.file_warning ? 'Yes' : 'No'),
      },
      {
        id: 'actions',
        label: 'Actions',
        isActions: true,
        hideable: false,
        sortable: false,
        width: '150px',
        render: (e) => {
          const isBusy = busyHash === e.item.hash;
          return (
            <>
              {e.canWatchNow ? (
                <button type="button" className="bp-pill bp-pill-ghost" disabled={isBusy} onClick={() => void watch(e)}>
                  <PlayIcon />
                  <span>Watch</span>
                </button>
              ) : null}
              <RowActionMenu label={`More actions for ${e.displayTitle}`} items={buildMenuItems(e)} />
            </>
          );
        },
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [busyHash, activePreviewHash],
  );

  const clearFilters = () => {
    setSearchQuery('');
    setResolutionFilter('all');
  };

  return (
    <section className="hl-downloads" aria-label="Downloads">
      <header className="hl-downloads-head">
        <div>
          <h1 className="hl-page-title">Downloads</h1>
          <div className="hl-dl-summary" aria-label="Transfer summary">
            <span>
              <strong>{telemetry?.download_speed_formatted || '0 B/s'}</strong> coming in
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <strong>{telemetry?.upload_speed_formatted || '0 B/s'}</strong> sharing
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <strong>{freeLabel}</strong> free
              {lowDisk ? <span className="hl-dl-low"> · Running low</span> : null}
            </span>
          </div>
        </div>

        <div className="hl-library-controls">
          <button
            type="button"
            className={`hl-quiet-btn${viewMode === 'table' ? ' is-active' : ''}`}
            aria-pressed={viewMode === 'table'}
            onClick={() => setViewMode((m) => (m === 'table' ? 'cards' : 'table'))}
          >
            <TableIcon />
            <span>Table</span>
          </button>
          <button
            type="button"
            className={`hl-quiet-btn${activeFilterCount > 0 ? ' is-active' : ''}`}
            aria-expanded={filterOpen}
            onClick={() => setFilterOpen(true)}
          >
            <FiltersIcon />
            <span>{activeFilterCount > 0 ? `Filter (${activeFilterCount})` : 'Filter'}</span>
          </button>
          <button
            type="button"
            className="hl-quiet-btn"
            onClick={onRefresh}
            disabled={loading}
            aria-label={loading ? 'Refreshing downloads' : 'Refresh downloads'}
          >
            <RefreshIcon />
            <span className="hl-dl-refresh-label">{loading ? 'Refreshing…' : 'Refresh'}</span>
          </button>
        </div>
      </header>

      {offlineMsg ? (
        <div className="hl-notice" role="status">
          <span className="hl-row-problem">{offlineMsg}</span>
        </div>
      ) : null}

      {error ? (
        <div className="hl-notice" role="alert">
          <span className="hl-row-problem">{error}</span>
          <button type="button" className="hl-quiet-btn" onClick={() => setError(null)}>
            Dismiss
          </button>
        </div>
      ) : null}

      {activeFilterCount > 0 && enriched.length > 0 ? (
        <div className="hl-dl-filter-meta">
          <span className="hl-muted">
            Showing {filtered.length} of {enriched.length}
          </span>
          <button type="button" className="hl-quiet-btn" onClick={clearFilters}>
            Clear filters
          </button>
        </div>
      ) : null}

      {loading && enriched.length === 0 ? (
        <div className="hl-empty">
          <p className="hl-empty-body">Loading downloads…</p>
        </div>
      ) : null}

      {!loading && enriched.length === 0 ? (
        <div className="hl-empty">
          <h2 className="hl-empty-title">No downloads</h2>
          <p className="hl-empty-body">Find a movie or show to start downloading.</p>
          <button type="button" className="hl-btn-primary" onClick={() => onOpenSearch()}>
            Find a movie
          </button>
        </div>
      ) : null}

      {enriched.length > 0 && filtered.length === 0 ? (
        <div className="hl-empty">
          <p className="hl-empty-body">No downloads match your filters.</p>
          <button type="button" className="hl-quiet-btn" onClick={clearFilters}>
            Clear filters
          </button>
        </div>
      ) : null}

      {viewMode === 'table' && enriched.length > 0 ? (
        <div className="hl-dl-table-wrap">
          <VirtualDataTable<EnrichedDownloadItem>
            rows={filtered}
            getRowKey={(entry) => entry.item.hash}
            ariaLabel="Downloads table"
            storageKey="booth_vdt_cols_downloads"
            searchPlaceholder="Filter downloads…"
            initialSort={{ columnId: 'progress', direction: 'desc' }}
            resetFiltersKey={vaultUnlocked}
            columns={downloadColumns}
          />
          {activePreviewHash ? (() => {
            const match = enriched.find((e) => e.item.hash === activePreviewHash);
            return match ? renderStoryboard(match) : null;
          })() : null}
        </div>
      ) : null}

      {viewMode === 'cards' && groups.incoming.length > 0 ? (
        <section className="hl-dl-section" aria-label="Coming in">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Coming in</h2>
            <span className="hl-muted">{groups.incoming.length}</span>
          </div>
          <div className="hl-dl-cards">
            {groups.incoming.map((entry) => {
              const pct = Math.round(entry.progressPct);
              const isBusy = busyHash === entry.item.hash;
              const style = entry.isAdult
                ? undefined
                : ({ '--title-colour': entry.colour } as CSSProperties);
              const canOpenTitle = Boolean(
                entry.item.title_id || entry.findAnotherTarget?.kind === 'title',
              );

              return (
                <article key={entry.item.hash} className="hl-dl-card" style={style}>
                  <div
                    className={`hl-dl-art${entry.isAdult ? ' hl-dl-art--vault' : ''}`}
                    role="progressbar"
                    aria-valuenow={pct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={`${entry.displayTitle}: ${pct}% downloaded`}
                  >
                    <Artwork
                      title={entry.displayTitle}
                      cacheKey={entry.coverCacheKey}
                      posterUrl={entry.item.poster_url}
                      previewToken={entry.previewToken}
                      isAdult={entry.isAdult}
                      vaultUnlocked={vaultUnlocked}
                      variant="wide"
                      className="hl-dl-art-base"
                    />
                    <div
                      className="hl-dl-art-fill"
                      style={{ clipPath: `inset(0 ${100 - entry.progressPct}% 0 0)` }}
                      aria-hidden="true"
                    >
                      <Artwork
                        title={entry.displayTitle}
                        cacheKey={entry.coverCacheKey}
                        posterUrl={entry.item.poster_url}
                        previewToken={entry.previewToken}
                        colour={entry.colour}
                        isAdult={entry.isAdult}
                        vaultUnlocked={vaultUnlocked}
                        variant="wide"
                      />
                    </div>
                  </div>

                  <div className="hl-dl-card-body">
                    <div className="hl-dl-card-top">
                      <div className="hl-dl-card-text">
                        {canOpenTitle ? (
                          <button
                            type="button"
                            className="hl-dl-title-btn"
                            onClick={() => openEntryTitle(entry)}
                          >
                            {entry.displayTitle}
                          </button>
                        ) : (
                          <h3 className="hl-dl-title">{entry.displayTitle}</h3>
                        )}
                        <p className="hl-dl-meta">
                          <strong>{pct}%</strong>
                          {entry.item.download_speed_formatted
                            ? ` · ${entry.item.download_speed_formatted}`
                            : ''}
                          {entry.item.eta_formatted && entry.item.eta_formatted !== '∞'
                            ? ` · ${entry.item.eta_formatted} left`
                            : ''}
                          {entry.item.size_formatted ? ` · ${entry.item.size_formatted}` : ''}
                        </p>
                      </div>
                    </div>

                    {entry.item.file_warning ? (
                      <p className="hl-dl-warn" role="note">
                        <AlertIcon />
                        <span>
                          <span className="sr-only">Unsafe files: </span>
                          {entry.item.file_warning}
                        </span>
                      </p>
                    ) : null}

                    <div className="hl-dl-card-actions">
                      {entry.canWatchNow ? (
                        <button
                          type="button"
                          className="hl-btn-primary"
                          disabled={isBusy}
                          onClick={() => void watch(entry)}
                        >
                          <PlayIcon />
                          <span>Watch now</span>
                        </button>
                      ) : (
                        <span className="hl-muted">Starting…</span>
                      )}
                      <RowActionMenu
                        label={`More actions for ${entry.displayTitle}`}
                        items={buildMenuItems(entry)}
                      />
                    </div>
                  </div>

                  {renderStoryboard(entry)}
                </article>
              );
            })}
          </div>
        </section>
      ) : null}

      {viewMode === 'cards' && groups.waiting.length > 0 ? (
        <section className="hl-dl-section" aria-label="Waiting">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Waiting</h2>
            <span className="hl-muted">{groups.waiting.length}</span>
          </div>
          <div className="hl-rows">
            {groups.waiting.map((entry) => {
              const style = entry.isAdult
                ? undefined
                : ({ '--title-colour': entry.colour } as CSSProperties);
              const canOpenTitle = Boolean(
                entry.item.title_id || entry.findAnotherTarget?.kind === 'title',
              );
              const metaParts = [entry.statusLabel];
              if (entry.progressPct > 0) metaParts.push(`${Math.round(entry.progressPct)}%`);
              if (entry.item.size_formatted) metaParts.push(entry.item.size_formatted);

              return (
                <article key={entry.item.hash} className="hl-dl-row-wrap" style={style}>
                  <div className="hl-row">
                    <div className="hl-dl-row-lead">
                      <Artwork
                        title={entry.displayTitle}
                        cacheKey={entry.coverCacheKey}
                        posterUrl={entry.item.poster_url}
                        previewToken={entry.previewToken}
                        colour={entry.colour}
                        isAdult={entry.isAdult}
                        vaultUnlocked={vaultUnlocked}
                        variant="poster"
                        className="hl-dl-thumb"
                      />
                      <div className="hl-row-main">
                        {canOpenTitle ? (
                          <button
                            type="button"
                            className="hl-dl-title-btn"
                            onClick={() => openEntryTitle(entry)}
                          >
                            {entry.displayTitle}
                          </button>
                        ) : (
                          <span className="hl-row-title">{entry.displayTitle}</span>
                        )}
                        <span className="hl-row-sub">{metaParts.join(' · ')}</span>
                        {entry.item.file_warning ? (
                          <p className="hl-dl-warn" role="note">
                            <AlertIcon />
                            <span>
                              <span className="sr-only">Unsafe files: </span>
                              {entry.item.file_warning}
                            </span>
                          </p>
                        ) : null}
                      </div>
                    </div>

                    <div className="hl-row-end">
                      {entry.findAnotherTarget ? (
                        <button
                          type="button"
                          className="hl-quiet-btn"
                          onClick={() => handleFindAnother(entry)}
                        >
                          Find another
                        </button>
                      ) : null}
                      <RowActionMenu
                        label={`More actions for ${entry.displayTitle}`}
                        items={buildMenuItems(entry)}
                      />
                    </div>
                  </div>
                  {renderStoryboard(entry)}
                </article>
              );
            })}
          </div>
        </section>
      ) : null}

      {viewMode === 'cards' && groups.finished.length > 0 ? (
        <section className="hl-dl-section" aria-label="Finished">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Finished</h2>
            <span className="hl-muted">{groups.finished.length}</span>
          </div>
          <div className="hl-rows">
            {groups.finished.map((entry) => {
              const isBusy = busyHash === entry.item.hash;
              const style = entry.isAdult
                ? undefined
                : ({ '--title-colour': entry.colour } as CSSProperties);
              const canOpenTitle = Boolean(
                entry.item.title_id || entry.findAnotherTarget?.kind === 'title',
              );
              const metaParts = [entry.statusLabel];
              if (
                entry.statusLabel === 'Sharing' &&
                entry.item.upload_speed > 0 &&
                entry.item.upload_speed_formatted
              ) {
                metaParts.push(entry.item.upload_speed_formatted);
              }
              if (entry.item.size_formatted) metaParts.push(entry.item.size_formatted);

              return (
                <article key={entry.item.hash} className="hl-dl-row-wrap" style={style}>
                  <div className="hl-row">
                    <div className="hl-dl-row-lead">
                      <Artwork
                        title={entry.displayTitle}
                        cacheKey={entry.coverCacheKey}
                        posterUrl={entry.item.poster_url}
                        previewToken={entry.previewToken}
                        colour={entry.colour}
                        isAdult={entry.isAdult}
                        vaultUnlocked={vaultUnlocked}
                        variant="poster"
                        className="hl-dl-thumb"
                      />
                      <div className="hl-row-main">
                        {canOpenTitle ? (
                          <button
                            type="button"
                            className="hl-dl-title-btn"
                            onClick={() => openEntryTitle(entry)}
                          >
                            {entry.displayTitle}
                          </button>
                        ) : (
                          <span className="hl-row-title">{entry.displayTitle}</span>
                        )}
                        <span className="hl-row-sub">{metaParts.join(' · ')}</span>
                        {entry.item.file_warning ? (
                          <p className="hl-dl-warn" role="note">
                            <AlertIcon />
                            <span>
                              <span className="sr-only">Unsafe files: </span>
                              {entry.item.file_warning}
                            </span>
                          </p>
                        ) : null}
                      </div>
                    </div>

                    <div className="hl-row-end">
                      <button
                        type="button"
                        className="hl-quiet-btn"
                        disabled={isBusy}
                        onClick={() => void watch(entry)}
                      >
                        <PlayIcon />
                        <span>Watch</span>
                      </button>
                      <RowActionMenu
                        label={`More actions for ${entry.displayTitle}`}
                        items={buildMenuItems(entry)}
                      />
                    </div>
                  </div>
                  {renderStoryboard(entry)}
                </article>
              );
            })}
          </div>
        </section>
      ) : null}

      {filterOpen ? (
        <div
          className="hl-filter-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Filter downloads"
          onClick={(e) => {
            if (e.target === e.currentTarget) setFilterOpen(false);
          }}
        >
          <div className="hl-filter-panel">
            <div className="hl-filter-head">
              <h2 className="hl-shelf-title">Filter downloads</h2>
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
              <span>Name or status</span>
              <input
                ref={filterInputRef}
                type="search"
                value={searchQuery}
                placeholder="Filter by name, status, or quality"
                onChange={(e) => setSearchQuery(e.target.value)}
              />
            </label>

            <label className="hl-filter-field">
              <span>Quality</span>
              <select
                value={resolutionFilter}
                onChange={(e) => setResolutionFilter(e.target.value as ResolutionKey)}
              >
                {RESOLUTION_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <div className="hl-filter-actions">
              {activeFilterCount > 0 ? (
                <button type="button" className="hl-quiet-btn" onClick={clearFilters}>
                  Clear filters
                </button>
              ) : null}
              <button
                type="button"
                className="hl-btn-primary"
                onClick={() => setFilterOpen(false)}
              >
                Done
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <DeleteConfirmModal
        item={confirmDeleteItem}
        deleteFiles={deleteFiles}
        busy={Boolean(confirmDeleteItem && busyHash === confirmDeleteItem.hash)}
        error={error}
        onChangeDeleteFiles={setDeleteFiles}
        onClose={() => {
          setConfirmDeleteHash(null);
          setDeleteFiles(false);
        }}
        onConfirm={() => {
          if (confirmDeleteItem) {
            void runAction(confirmDeleteItem.hash, 'delete', deleteFiles);
          }
        }}
      />
    </section>
  );
}

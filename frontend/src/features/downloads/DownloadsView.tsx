import { useMemo, useRef, useState } from 'react';
import { useQueueActionMutation, useStartStreamModeMutation } from '@/app/api';
import { useStaggerIn } from '@/motion/useStaggerIn';
import { CloseIcon, RefreshIcon, VirtualWindowList } from '@/components/ui';
import type { QueueTorrentItem, TelemetryResponse } from '@/types/api';
import {
  detectQueueResolution,
  matchesQueueQuery,
  RESOLUTION_OPTIONS,
  type QueueAction,
  type QueueTorrentDisplayItem,
  type ResolutionKey,
} from './queue';
import { DeleteConfirmModal } from './DeleteConfirmModal';
import { QueueRow } from './QueueRow';
import { useStoryboardPreview } from './useStoryboardPreview';

interface DownloadsViewProps {
  queue: QueueTorrentItem[];
  loading: boolean;
  telemetry: TelemetryResponse | null;
  vaultUnlocked: boolean;
  onRefresh: () => void;
  onOpenPlayer: (itemId: string, title: string) => void;
}

export function DownloadsView({
  queue,
  loading,
  telemetry,
  vaultUnlocked,
  onRefresh,
  onOpenPlayer,
}: DownloadsViewProps) {
  const [busyHash, setBusyHash] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmDeleteHash, setConfirmDeleteHash] = useState<string | null>(null);
  const [deleteFiles, setDeleteFiles] = useState(false);

  const [queueActionMutation] = useQueueActionMutation();
  const [startStreamMode] = useStartStreamModeMutation();

  const [searchQuery, setSearchQuery] = useState('');
  const [resolutionFilter, setResolutionFilter] = useState<ResolutionKey>('all');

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

  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const downloadingCount = useMemo(
    () =>
      queue.filter((q) => {
        const s = q.state.toLowerCase();
        if (s.includes('pause') || s.includes('stop')) return false;
        if (s.includes('up') || Number(q.progress || 0) >= 100) return false;
        return true;
      }).length,
    [queue],
  );
  const pausedCount = useMemo(
    () =>
      queue.filter((q) => {
        const s = q.state.toLowerCase();
        return s.includes('pause') || s.includes('stop');
      }).length,
    [queue],
  );
  const confirmDeleteItem = useMemo(
    () => (confirmDeleteHash ? queue.find((q) => q.hash === confirmDeleteHash) ?? null : null),
    [confirmDeleteHash, queue],
  );

  const filteredQueue = useMemo(() => {
    const tokens = searchQuery
      .trim()
      .toLowerCase()
      .replace(/_/g, ' ')
      .split(/\s+/)
      .filter(Boolean);
    return queue.filter((item) => {
      const resInfo = detectQueueResolution(item.name);
      if (resolutionFilter !== 'all' && resInfo.key !== resolutionFilter) {
        return false;
      }
      return matchesQueueQuery(item, tokens, resInfo);
    });
  }, [queue, searchQuery, resolutionFilter]);

  // New torrents or filter updates rise into view; already shown rows stay still.
  const rootRef = useRef<HTMLElement | null>(null);
  useStaggerIn(rootRef, 'article', [filteredQueue]);

  // Finished: just play. Still downloading: switch that torrent to sequential
  // download first, so the start of the file arrives next.
  async function watch(item: QueueTorrentItem) {
    const itemId = `qb:${item.hash}`;
    if (Number(item.progress || 0) >= 100 || item.streaming) {
      onOpenPlayer(itemId, item.name);
      return;
    }
    setBusyHash(item.hash);
    setError(null);
    try {
      await startStreamMode(item.hash).unwrap();
      onOpenPlayer(itemId, item.name);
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

  return (
    <section ref={rootRef} className="bp-container" aria-label="Downloads Queue">
      <header className="ws-page-head">
        <div>
          <nav className="ws-breadcrumb" aria-label="Breadcrumb">
            <span>Muuvies</span>
            <span aria-hidden="true">/</span>
            <span>Downloads</span>
          </nav>
          <h1 className="ws-page-heading">Active Transfer Queue</h1>
        </div>
        <div className="bp-nav-actions">
          <span className="ws-live-pill">
            <span className="ws-live-dot" aria-hidden="true" />
            <span>Live Telemetry: ON</span>
          </span>
          {telemetry?.jellyfin_web_url ? (
            <a
              href={telemetry.jellyfin_web_url}
              target="_blank"
              rel="noreferrer"
              className="bp-pill bp-pill-ghost"
            >
              Open Jellyfin
            </a>
          ) : null}
          <button type="button" className="bp-pill bp-pill-solid" onClick={onRefresh} disabled={loading}>
            <RefreshIcon />
            <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
          </button>
        </div>
      </header>

      <div className="ws-kpi-grid" aria-label="Transfer telemetry summary">
        <article className="ws-kpi-card">
          <p className="ws-kpi-label">Download rate</p>
          <p className="ws-kpi-val">{telemetry?.download_speed_formatted || '0 B/s'}</p>
          <p className="ws-kpi-sub">Active ingress</p>
        </article>
        <article className="ws-kpi-card">
          <p className="ws-kpi-label">Upload rate</p>
          <p className="ws-kpi-val">{telemetry?.upload_speed_formatted || '0 B/s'}</p>
          <p className="ws-kpi-sub">Seeding egress</p>
        </article>
        <article className="ws-kpi-card">
          <p className="ws-kpi-label">Active torrents</p>
          <p className="ws-kpi-val">
            {downloadingCount} / {telemetry?.active_torrents_count ?? queue.length}
          </p>
          <p className="ws-kpi-sub">{pausedCount} paused</p>
        </article>
        <article className="ws-kpi-card">
          <p className="ws-kpi-label">Pool free space</p>
          <p className="ws-kpi-val">{telemetry?.free_disk_space_formatted || '—'}</p>
          <p className="ws-kpi-sub">{telemetry?.seedbox_host || 'Seedbox storage'}</p>
        </article>
      </div>

      {error ? (
        <div className="bp-alert" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      <div className="bp-card ws-dl-card">
        <div className="ws-dl-head">
          <div>
            <h2 className="bp-section-title">Transfer queue</h2>
            <p className="bp-panel-note" style={{ margin: '2px 0 0' }}>
              {telemetry?.seedbox_host
                ? `qBittorrent stream via ${telemetry.seedbox_host}`
                : 'Real-time qBittorrent transfer queue'}
            </p>
          </div>
          <div className="ws-dl-badges">
            <span className={`ws-dl-pill${downloadingCount > 0 ? ' is-active' : ''}`}>
              {downloadingCount} Downloading
            </span>
            <span className="ws-dl-pill">{pausedCount} Paused</span>
          </div>
        </div>

        <div className="ws-dl-toolbar">
          <div className="ws-search-field">
            <label htmlFor="downloads-search-input" className="sr-only">
              Search downloads by name or resolution
            </label>
            <input
              id="downloads-search-input"
              ref={searchInputRef}
              type="search"
              className="bp-search-input"
              placeholder="Filter by name or resolution…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            {searchQuery ? (
              <button
                type="button"
                className="ws-search-clear ws-dl-clear"
                aria-label="Clear download filter"
                onClick={() => {
                  setSearchQuery('');
                  searchInputRef.current?.focus();
                }}
              >
                <CloseIcon />
              </button>
            ) : null}
          </div>

          <div className="ws-search-select-wrap">
            <select
              className="ws-select"
              aria-label="Filter downloads by resolution"
              value={resolutionFilter}
              onChange={(e) => setResolutionFilter(e.target.value as ResolutionKey)}
            >
              {RESOLUTION_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {queue.length > 0 ? (
          <div className="ws-dl-meta-bar">
            <span>
              {filteredQueue.length === queue.length
                ? `${queue.length} torrent${queue.length === 1 ? '' : 's'}`
                : `Showing ${filteredQueue.length} of ${queue.length} torrents`}
            </span>
            {(searchQuery || resolutionFilter !== 'all') ? (
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                onClick={() => {
                  setSearchQuery('');
                  setResolutionFilter('all');
                }}
              >
                Reset filters
              </button>
            ) : null}
          </div>
        ) : null}

        {loading && queue.length === 0 ? (
          <p className="bp-muted" style={{ padding: '16px 0', margin: 0 }}>
            Loading download queue…
          </p>
        ) : null}

        {!loading && queue.length === 0 ? (
          <p className="bp-muted" style={{ padding: '16px 0', margin: 0 }}>
            The download queue is empty.
          </p>
        ) : null}

        {queue.length > 0 && filteredQueue.length === 0 ? (
          <p className="bp-muted" style={{ padding: '16px 0', margin: 0 }}>
            No downloads match your current name or resolution filter.
          </p>
        ) : null}

        <div className="ws-dl-list">
          <div className="ws-dl-headrow" aria-hidden="true">
            <span>Title &amp; release</span>
            <span>Status</span>
            <span>Progress</span>
            <span>Size</span>
            <span>ETA / speed</span>
            <span />
          </div>
          <VirtualWindowList
            items={filteredQueue}
            getItemKey={(item) => item.hash}
            estimateSize={96}
            gap={10}
            renderItem={(rawItem) => {
              const item = rawItem as QueueTorrentDisplayItem;
              return (
                <QueueRow
                  item={item}
                  isBusy={busyHash === item.hash}
                  previewOpen={activePreviewHash === item.hash}
                  board={storyboards[item.hash]}
                  activeSliceIdx={activeSliceIdx}
                  hoveredSliceIdx={hoveredSliceIdx}
                  previewPaused={previewPaused}
                  onTogglePreview={(target) => void togglePreview(target)}
                  onWatch={(target) => void watch(target)}
                  onAction={(hash, action) => void runAction(hash, action)}
                  onRequestDelete={(hash) => {
                    setConfirmDeleteHash(hash);
                    setDeleteFiles(false);
                  }}
                  onTogglePaused={() => setPreviewPaused((p) => !p)}
                  onHoverSlice={setHoveredSliceIdx}
                  onSelectSlice={setActiveSliceIdx}
                />
              );
            }}
          />
        </div>
      </div>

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

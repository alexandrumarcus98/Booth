import { useEffect, useMemo, useRef, useState } from 'react';
import { useGetLibraryQuery } from '@/app/api';
import { useStaggerIn } from '@/motion/useStaggerIn';
import { apiFetch } from '@/lib/api';
import { PlayIcon } from '@/components/ui';
import LibraryTile from './LibraryTile';
import type {
  GrabHistoryItem,
  LibraryItem,
  PlaybackProgressItem,
} from '@/types/api';

export interface IdleLibraryViewProps {
  vaultUnlocked: boolean;
  playbackItems: PlaybackProgressItem[];
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
  onRunSearch: (q: string) => void;
}

function calcProgressPct(item: PlaybackProgressItem): number {
  if (typeof item.progress_pct === 'number' && !Number.isNaN(item.progress_pct)) {
    return Math.max(0, Math.min(100, Math.round(item.progress_pct)));
  }
  if (item.duration_seconds > 0) {
    return Math.max(0, Math.min(100, Math.round((item.position_seconds / item.duration_seconds) * 100)));
  }
  return 0;
}

function formatLeft(seconds: number): string {
  const total = Math.max(0, Math.round(seconds / 60));
  const h = Math.floor(total / 60);
  const m = total % 60;
  return h > 0 ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`;
}

export default function IdleLibraryView({
  vaultUnlocked,
  playbackItems,
  onOpenPlayer,
  onPrefetchManifest,
  onRunSearch,
}: IdleLibraryViewProps) {
  const {
    data: library = null,
    error: queryError,
    isLoading: loading,
  } = useGetLibraryQuery(vaultUnlocked);
  const [history, setHistory] = useState<GrabHistoryItem[]>([]);
  const error =
    queryError && 'message' in queryError && typeof queryError.message === 'string'
      ? queryError.message
      : queryError
        ? 'Failed to load library.'
        : null;

  useEffect(() => {
    const controller = new AbortController();
    // Don't keep rows from the other vault state on screen while refetching.
    setHistory([]);

    apiFetch<GrabHistoryItem[] | { items?: GrabHistoryItem[]; history?: GrabHistoryItem[] }>(
      '/api/grab/history?limit=5',
      { signal: controller.signal },
    )
      .then((histRes) => {
        if (controller.signal.aborted) return;
        const histList = Array.isArray(histRes)
          ? histRes
          : histRes.items || histRes.history || [];
        setHistory(histList.slice(0, 5));
      })
      .catch(() => {
        if (!controller.signal.aborted) setHistory([]);
      });

    return () => controller.abort();
  }, [vaultUnlocked]);

  const continueWatching = playbackItems.filter(
    (p) => !p.completed && (calcProgressPct(p) > 0 || p.position_seconds > 0),
  );

  const posterById = useMemo(() => {
    const map = new Map<string, string>();
    if (!library) return map;
    const groups: Array<[string, LibraryItem[]]> = [
      ['radarr', library.movies ?? []],
      ['sonarr', library.shows ?? []],
      ['whisparr', vaultUnlocked ? (library.adult ?? []) : []],
    ];
    for (const [svc, items] of groups) {
      for (const item of items) {
        if (item.poster_url) {
          const rawId = String(item.id);
          const qualified = rawId.startsWith('qb:') ? rawId : `${svc}:${rawId}`;
          map.set(qualified, item.poster_url);
          if (!map.has(rawId)) {
            map.set(rawId, item.poster_url);
          }
        }
      }
    }
    return map;
  }, [library, vaultUnlocked]);

  // Shelves and cards rise in once their data arrives.
  const rootRef = useRef<HTMLElement | null>(null);
  useStaggerIn(rootRef, 'article', [library, playbackItems]);

  const renderShelf = (title: string, service: string, items: LibraryItem[], total?: number) => {
    if (!items || items.length === 0) return null;
    return (
      <div className="ws-shelf">
        <div className="ws-shelf-head">
          <h2 className="bp-section-title">{title}</h2>
          {typeof total === 'number' && <span className="bp-kicker">{total} items</span>}
        </div>
        <div className="ws-media-grid ws-media-grid--poster">
          {items.map((item) => {
            const rawId = String(item.id);
            const isQb = rawId.startsWith('qb:');
            const playId = isQb ? rawId : `${service}:${rawId}`;
            return (
              <article key={playId} className="ws-tile-card">
                <LibraryTile
                  item={item}
                  playId={playId}
                  source={isQb ? 'qb' : 'arr'}
                  vaultUnlocked={vaultUnlocked}
                  onOpenPlayer={onOpenPlayer}
                  onPrefetchManifest={onPrefetchManifest}
                  onSearchReleases={(q) => onRunSearch(q)}
                />
              </article>
            );
          })}
        </div>
      </div>
    );
  };

  return (
    <section ref={rootRef} className="bp-container ws-idle" aria-label="Library overview">
      {continueWatching.length > 0 && (
        <div className="ws-shelf">
          <div className="ws-shelf-head">
            <h2 className="bp-section-title">Continue watching</h2>
            <span className="bp-kicker">{continueWatching.length} in progress</span>
          </div>
          <div className="ws-media-grid ws-media-grid--hero">
            {continueWatching.map((item) => {
              const pct = calcProgressPct(item);
              const posterUrl = posterById.get(String(item.item_id));
              return (
                <article key={item.item_id} className="ws-tile-card">
                  <button
                    type="button"
                    className="ws-tile"
                    onMouseEnter={() => onPrefetchManifest(item.item_id)}
                    onFocus={() => onPrefetchManifest(item.item_id)}
                    onClick={() => onOpenPlayer(item.item_id, item.title)}
                  >
                    <div className="ws-tile-art">
                      {posterUrl ? (
                        <img
                          src={posterUrl}
                          alt={item.title}
                          referrerPolicy="no-referrer"
                          loading="lazy"
                        />
                      ) : (
                        <span className="ws-tile-fallback" aria-hidden="true">
                          {item.title.trim().slice(0, 1) || '·'}
                        </span>
                      )}
                      <span className="ws-tile-play ws-tile-play--hero" aria-hidden="true">
                        <PlayIcon />
                      </span>
                      <div
                        className="ws-tile-progress"
                        role="progressbar"
                        aria-valuenow={pct}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-label={`${pct}% watched`}
                      >
                        <span style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                    <div className="ws-tile-body">
                      <div className="ws-tile-line">
                        <h3 className="ws-tile-title">{item.title}</h3>
                        <span className="ws-tile-pct">{pct}%</span>
                      </div>
                      <p className="ws-tile-meta">
                        {item.duration_seconds > 0
                          ? `${formatLeft(item.duration_seconds - item.position_seconds)} left`
                          : 'In progress'}
                      </p>
                    </div>
                  </button>
                </article>
              );
            })}
          </div>
        </div>
      )}

      {error && <div className="bp-alert ws-idle-state">{error}</div>}

      {loading && !library && (
        <div className="bp-card ws-idle-state">
          <p className="bp-muted">Loading library shelves…</p>
        </div>
      )}

      {library && (
        <>
          {renderShelf('Movies', 'radarr', library.movies, library.total_movies)}
          {renderShelf('TV Shows', 'sonarr', library.shows, library.total_shows)}
          {vaultUnlocked && renderShelf('Adult Vault', 'whisparr', library.adult, library.total_adult)}
        </>
      )}

      {history.length > 0 && (
        <div className="ws-shelf">
          <div className="ws-shelf-head">
            <h2 className="bp-section-title">Recent grabs</h2>
            <span className="bp-kicker">Click to search</span>
          </div>
          <div className="bp-card ws-grab-card">
            {history.map((grab, idx) => {
              const meta = [grab.target, grab.category, grab.indexer].filter(Boolean).join(' · ');
              return (
                <button
                  key={`${grab.id ?? idx}-${grab.title}`}
                  type="button"
                  onClick={() => onRunSearch(grab.title)}
                  className="ws-grab-row"
                >
                  <span className="ws-grab-title">{grab.title}</span>
                  {meta && <span className="ws-grab-meta">{meta}</span>}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

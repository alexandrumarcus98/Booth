import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { apiFetch } from '@/lib/api';
import { SearchIcon } from '@/components/ui';
import LibraryTile from './LibraryTile';
import { LibrarySubtitles } from './LibrarySubtitles';
import type { LibraryItem, LibraryResponse } from '@/types/api';

type Tagged = { item: LibraryItem; key: string; playId: string };
type Filter = 'all' | 'movies' | 'tv' | 'adult';
type Order = 'default' | 'title' | 'year';

export interface LibraryViewProps {
  vaultUnlocked: boolean;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

/** Library page: mirrored movies and series with a filter box, kind pills and sort. */
export default function LibraryView({ vaultUnlocked, onOpenPlayer, onPrefetchManifest }: LibraryViewProps) {
  const navigate = useNavigate();
  const [library, setLibrary] = useState<LibraryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('all');
  const [order, setOrder] = useState<Order>('default');
  const [text, setText] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    apiFetch<LibraryResponse>('/api/library', { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setLibrary(res);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Failed to load library.');
      });
    return () => controller.abort();
  }, [vaultUnlocked]);

  const movies = useMemo(() => library?.movies ?? [], [library]);
  const shows = useMemo(() => library?.shows ?? [], [library]);
  const adult = useMemo(() => (vaultUnlocked ? (library?.adult ?? []) : []), [library, vaultUnlocked]);

  const items = useMemo(() => {
    // Ids are per-service (a movie and a show can share one), so keys are namespaced by shelf.
    // Direct qBittorrent items already carry `qb:<hash>`; *arr items get `<service>:<id>`.
    const tag = (rows: LibraryItem[], service: string): Tagged[] =>
      rows.map((item) => {
        const rawId = String(item.id);
        const playId = rawId.startsWith('qb:') ? rawId : `${service}:${rawId}`;
        return { item, key: playId, playId };
      });
    let list: Tagged[] =
      filter === 'movies'
        ? tag(movies, 'radarr')
        : filter === 'tv'
          ? tag(shows, 'sonarr')
          : filter === 'adult'
            ? tag(adult, 'whisparr')
            : [...tag(movies, 'radarr'), ...tag(shows, 'sonarr'), ...tag(adult, 'whisparr')];
    const q = text.trim().toLowerCase();
    if (q) list = list.filter(({ item }) => item.title.toLowerCase().includes(q));
    if (order === 'title') list = [...list].sort((a, b) => a.item.title.localeCompare(b.item.title));
    if (order === 'year') list = [...list].sort((a, b) => Number(b.item.year ?? 0) - Number(a.item.year ?? 0));
    return list;
  }, [filter, order, text, movies, shows, adult]);

  const pills: Array<{ key: Filter; label: string; count: number }> = [
    { key: 'all', label: 'All', count: movies.length + shows.length + adult.length },
    { key: 'movies', label: 'Movies', count: movies.length },
    { key: 'tv', label: 'TV', count: shows.length },
    ...(vaultUnlocked ? [{ key: 'adult' as Filter, label: 'Adult', count: adult.length }] : []),
  ];

  return (
    <section className="bp-container bp-library" aria-label="Library">
      <div className="bp-library-head">
        <div>
          <h1 className="bp-page-title">Your Library</h1>
          <p className="bp-muted">Stream mirrored movies and series instantly.</p>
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
          <select
            className="bp-select"
            value={order}
            onChange={(e) => setOrder(e.target.value as Order)}
            aria-label="Sort library"
          >
            <option value="default">Default order</option>
            <option value="title">Title</option>
            <option value="year">Year</option>
          </select>
        </div>
      </div>

      <div className="bp-pillrow" role="tablist" aria-label="Library kind">
        {pills.map((p) => (
          <button
            key={p.key}
            type="button"
            role="tab"
            aria-selected={filter === p.key}
            className={`bp-pill ${filter === p.key ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
            onClick={() => setFilter(p.key)}
          >
            {p.label} ({p.count})
          </button>
        ))}
      </div>

      {error && <div className="bp-alert">{error}</div>}
      {!library && !error && <p className="bp-muted">Loading library…</p>}
      {library && items.length === 0 && <p className="bp-muted">Nothing matches.</p>}

      <div className="ws-media-grid ws-media-grid--poster">
        {items.map(({ item, key, playId: id }) => {
          return (
            <article key={key} className="ws-tile-card">
              <LibraryTile
                item={item}
                playId={id}
                onOpenPlayer={onOpenPlayer}
                onPrefetchManifest={onPrefetchManifest}
                onSearchReleases={(q, cat) => {
                  void navigate({ to: '/search', search: { q, cat } });
                }}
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
          );
        })}
      </div>
    </section>
  );
}

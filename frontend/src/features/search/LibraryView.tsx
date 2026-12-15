import { useEffect, useMemo, useState } from 'react';
import { apiFetch } from '@/lib/api';
import { PlayIcon, SearchIcon } from '@/components/ui';
import type { LibraryItem, LibraryResponse } from '@/types/api';

type Filter = 'all' | 'movies' | 'tv' | 'adult';
type Order = 'recent' | 'title' | 'year';

export interface LibraryViewProps {
  vaultUnlocked: boolean;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

/** Library page: mirrored movies and series with a filter box, kind pills and sort. */
export default function LibraryView({ vaultUnlocked, onOpenPlayer, onPrefetchManifest }: LibraryViewProps) {
  const [library, setLibrary] = useState<LibraryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('all');
  const [order, setOrder] = useState<Order>('recent');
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
    let list: LibraryItem[] =
      filter === 'movies' ? movies : filter === 'tv' ? shows : filter === 'adult' ? adult : [...movies, ...shows, ...adult];
    const q = text.trim().toLowerCase();
    if (q) list = list.filter((i) => i.title.toLowerCase().includes(q));
    if (order === 'title') list = [...list].sort((a, b) => a.title.localeCompare(b.title));
    if (order === 'year') list = [...list].sort((a, b) => Number(b.year ?? 0) - Number(a.year ?? 0));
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
            <option value="recent">Recently added</option>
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
        {items.map((item) => {
          const id = String(item.id);
          const meta = [item.year, item.resolution, item.type].filter(Boolean).join(' · ');
          return (
            <article key={id} className="ws-tile-card">
              <button
                type="button"
                className="ws-tile"
                onMouseEnter={() => onPrefetchManifest(id)}
                onFocus={() => onPrefetchManifest(id)}
                onClick={() => onOpenPlayer(id, item.title)}
              >
                <div className="ws-tile-art">
                  {item.poster_url ? (
                    <img src={item.poster_url} alt={item.title} referrerPolicy="no-referrer" loading="lazy" />
                  ) : (
                    <span className="ws-tile-fallback" aria-hidden="true">
                      {item.title.trim().slice(0, 1) || '·'}
                    </span>
                  )}
                  <span className="ws-tile-play" aria-hidden="true">
                    <PlayIcon />
                  </span>
                </div>
                <div className="ws-tile-body">
                  <h3 className="ws-tile-title">{item.title}</h3>
                  {meta && <p className="ws-tile-meta">{meta}</p>}
                </div>
              </button>
            </article>
          );
        })}
      </div>
    </section>
  );
}

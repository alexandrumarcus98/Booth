import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { useRefreshLibraryMutation } from '@/app/api';
import { CloseIcon, FiltersIcon, RefreshIcon } from '@/components/ui';
import { Artwork } from '@/house/ui/Artwork';
import type { LibraryResponse, PlaybackProgressItem } from '@/types/api';
import {
  buildLibraryCounts,
  filterAndSortLibrary,
  type HouseLibraryAvailability,
  type HouseLibraryQuality,
  type HouseLibrarySort,
  type HouseLibraryTab,
  type HouseLibraryView,
} from './libraryModel';

export interface HouseLibraryProps {
  library: LibraryResponse | null;
  libraryLoading: boolean;
  libraryError: string | null;
  playbackItems: ReadonlyArray<PlaybackProgressItem>;
  vaultUnlocked: boolean;
  onOpenTitle: (titleId: string) => void;
}

const PAGE_SIZE = 24;
const STATE_KEY = 'booth_hl_library_state';

interface StoredLibraryState {
  tab: HouseLibraryTab;
  sort: HouseLibrarySort;
  quality: HouseLibraryQuality;
  availability: HouseLibraryAvailability;
  view: HouseLibraryView;
  search: string;
  shown: number;
  scrollY: number;
}

function readStoredState(): StoredLibraryState {
  try {
    const raw = sessionStorage.getItem(STATE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<StoredLibraryState>;
      return {
        tab: parsed.tab ?? 'all',
        sort: parsed.sort ?? 'recent',
        quality: parsed.quality ?? 'all',
        availability: parsed.availability ?? 'all',
        view: parsed.view ?? 'posters',
        search: parsed.search ?? '',
        shown: typeof parsed.shown === 'number' && parsed.shown >= PAGE_SIZE ? parsed.shown : PAGE_SIZE,
        scrollY: typeof parsed.scrollY === 'number' ? parsed.scrollY : 0,
      };
    }
  } catch {
    // ignore storage errors
  }
  return {
    tab: 'all',
    sort: 'recent',
    quality: 'all',
    availability: 'all',
    view: 'posters',
    search: '',
    shown: PAGE_SIZE,
    scrollY: 0,
  };
}

/** House lights Library view: Recently added default, one fact per card, Filter panel/sheet, 24-at-a-time Show more. */
export function HouseLibrary({
  library,
  libraryLoading,
  libraryError,
  playbackItems,
  vaultUnlocked,
  onOpenTitle,
}: HouseLibraryProps) {
  const initial = useMemo(readStoredState, []);
  const [tab, setTab] = useState<HouseLibraryTab>(initial.tab);
  const [sort, setSort] = useState<HouseLibrarySort>(initial.sort);
  const [quality, setQuality] = useState<HouseLibraryQuality>(initial.quality);
  const [availability, setAvailability] = useState<HouseLibraryAvailability>(initial.availability);
  const [view, setView] = useState<HouseLibraryView>(initial.view);
  const [search, setSearch] = useState<string>(initial.search);
  const [shown, setShown] = useState<number>(initial.shown);
  const [filterOpen, setFilterOpen] = useState(false);
  const restoredScrollRef = useRef(false);

  const [refreshLibrary, { isLoading: refreshing }] = useRefreshLibraryMutation();

  // If vault locks while viewing Vault tab, jump back to All.
  useEffect(() => {
    if (!vaultUnlocked && tab === 'vault') setTab('all');
  }, [tab, vaultUnlocked]);

  // Persist filters & count so returning from /title/$titleId lands in the same spot.
  useEffect(() => {
    const save = (scrollY: number) => {
      try {
        const next: StoredLibraryState = {
          tab: vaultUnlocked || tab !== 'vault' ? tab : 'all',
          sort,
          quality,
          availability,
          view,
          search: vaultUnlocked ? search : tab === 'vault' ? '' : search,
          shown,
          scrollY,
        };
        sessionStorage.setItem(STATE_KEY, JSON.stringify(next));
      } catch {
        // ignore storage errors
      }
    };
    save(window.scrollY);
    const onScroll = () => save(window.scrollY);
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, [availability, quality, search, shown, sort, tab, vaultUnlocked, view]);

  // Restore saved scroll position once library data has rendered.
  useEffect(() => {
    if (restoredScrollRef.current || !library) return;
    restoredScrollRef.current = true;
    if (initial.scrollY > 0) {
      requestAnimationFrame(() => window.scrollTo({ top: initial.scrollY, behavior: 'auto' }));
    }
  }, [initial.scrollY, library]);

  // Close filter panel/sheet on Escape.
  useEffect(() => {
    if (!filterOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFilterOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [filterOpen]);

  const counts = useMemo(
    () => buildLibraryCounts(library, vaultUnlocked),
    [library, vaultUnlocked],
  );

  const filtered = useMemo(
    () =>
      filterAndSortLibrary({
        library,
        playbackItems,
        vaultUnlocked,
        tab,
        sort,
        quality,
        availability,
        search,
      }),
    [availability, library, playbackItems, quality, search, sort, tab, vaultUnlocked],
  );

  const visible = filtered.slice(0, shown);
  const remaining = Math.max(0, filtered.length - visible.length);

  const tabs: Array<{ key: HouseLibraryTab; label: string; count: number }> = [
    { key: 'all', label: 'All', count: counts.all },
    { key: 'movies', label: 'Movies', count: counts.movies },
    { key: 'shows', label: 'Shows', count: counts.shows },
    ...(vaultUnlocked ? [{ key: 'vault' as const, label: 'Vault', count: counts.vault }] : []),
  ];

  const activeFilterCount =
    (quality !== 'all' ? 1 : 0) +
    (availability !== 'all' ? 1 : 0) +
    (search.trim() ? 1 : 0);

  return (
    <section className="hl-library" aria-label="Library">
      <div className="hl-library-head">
        <h1 className="hl-page-title">Library</h1>
        <div className="hl-library-controls">
          <label className="sr-only" htmlFor="hl-library-sort">
            Sort library
          </label>
          <select
            id="hl-library-sort"
            className="hl-select"
            value={sort}
            onChange={(e) => setSort(e.target.value as HouseLibrarySort)}
          >
            <option value="recent">Recently added</option>
            <option value="name">Name</option>
            <option value="year">Year</option>
          </select>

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
      </div>

      <div className="hl-tabs" role="tablist" aria-label="Library categories">
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={`hl-tab${tab === t.key ? ' is-active' : ''}`}
            onClick={() => {
              setTab(t.key);
              setShown(PAGE_SIZE);
            }}
          >
            <span>{t.label}</span>
            <span className="hl-tab-count">{t.count}</span>
          </button>
        ))}
      </div>

      {filterOpen && (
        <div className="hl-filter-backdrop" onClick={() => setFilterOpen(false)}>
          <div
            className="hl-filter-panel"
            role="dialog"
            aria-label="Filter library"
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
              <span>Search your library</span>
              <input
                type="search"
                value={search}
                placeholder="Type a title"
                onChange={(e) => {
                  setSearch(e.target.value);
                  setShown(PAGE_SIZE);
                }}
              />
            </label>

            <div className="hl-filter-grid">
              <label className="hl-filter-field">
                <span>Quality</span>
                <select
                  value={quality}
                  onChange={(e) => {
                    setQuality(e.target.value as HouseLibraryQuality);
                    setShown(PAGE_SIZE);
                  }}
                >
                  <option value="all">Any</option>
                  <option value="2160p">4K (2160p)</option>
                  <option value="1080p">1080p</option>
                  <option value="720p">720p</option>
                </select>
              </label>

              <label className="hl-filter-field">
                <span>Status</span>
                <select
                  value={availability}
                  onChange={(e) => {
                    setAvailability(e.target.value as HouseLibraryAvailability);
                    setShown(PAGE_SIZE);
                  }}
                >
                  <option value="all">All</option>
                  <option value="ready">Downloaded</option>
                  <option value="missing">Not downloaded</option>
                </select>
              </label>
            </div>

            <div className="hl-filter-field">
              <span>Layout</span>
              <div className="hl-segmented">
                <button
                  type="button"
                  className={`hl-quiet-btn${view === 'posters' ? ' is-active' : ''}`}
                  onClick={() => setView('posters')}
                >
                  Posters
                </button>
                <button
                  type="button"
                  className={`hl-quiet-btn${view === 'list' ? ' is-active' : ''}`}
                  onClick={() => setView('list')}
                >
                  List
                </button>
              </div>
            </div>

            <div className="hl-filter-actions">
              <button
                type="button"
                className="hl-quiet-btn"
                disabled={refreshing}
                onClick={() => void refreshLibrary(vaultUnlocked)}
              >
                <RefreshIcon />
                <span>{refreshing ? 'Checking…' : 'Check for new titles'}</span>
              </button>
              {activeFilterCount > 0 && (
                <button
                  type="button"
                  className="hl-quiet-btn"
                  onClick={() => {
                    setQuality('all');
                    setAvailability('all');
                    setSearch('');
                    setShown(PAGE_SIZE);
                  }}
                >
                  Clear filters
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {libraryLoading && !library && (
        <div className="hl-empty">
          <p className="hl-empty-body">Loading your library…</p>
        </div>
      )}

      {libraryError && !library && (
        <div className="hl-empty" role="alert">
          <p className="hl-row-problem">{libraryError}</p>
        </div>
      )}

      {library && filtered.length === 0 && (
        <div className="hl-empty">
          <p className="hl-empty-body">No titles match these filters.</p>
          {activeFilterCount > 0 && (
            <button
              type="button"
              className="hl-quiet-btn"
              onClick={() => {
                setQuality('all');
                setAvailability('all');
                setSearch('');
              }}
            >
              Clear filters
            </button>
          )}
        </div>
      )}

      {view === 'posters' && visible.length > 0 && (
        <div className="hl-shelf-grid">
          {visible.map((entry) => {
            const isAdult = entry.kind === 'adult';
            return (
              <button
                key={entry.titleId}
                type="button"
                className={`hl-card${isAdult ? ' hl-card--vault' : ' hl-on-colour'}${!entry.hasFile ? ' hl-card--missing' : ''}`}
                style={
                  isAdult ? undefined : ({ '--title-colour': entry.colour } as CSSProperties)
                }
                onClick={() => onOpenTitle(entry.titleId)}
              >
                <Artwork
                  title={entry.title}
                  cacheKey={entry.titleId}
                  posterUrl={entry.posterUrl}
                  previewToken={entry.previewToken}
                  colour={entry.colour}
                  isAdult={isAdult}
                  vaultUnlocked={vaultUnlocked}
                  variant="poster"
                />
                <div className="hl-card-body">
                  <h2 className="hl-card-title">{entry.title}</h2>
                  {entry.fact && <p className="hl-card-meta">{entry.fact}</p>}
                </div>
              </button>
            );
          })}
        </div>
      )}

      {view === 'list' && visible.length > 0 && (
        <ul className="hl-rows">
          {visible.map((entry) => (
            <li key={entry.titleId} className="hl-row">
              <button
                type="button"
                className="hl-row-link"
                onClick={() => onOpenTitle(entry.titleId)}
              >
                <span className="hl-row-title">{entry.title}</span>
                {entry.fact && <span className="hl-row-status">{entry.fact}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}

      {remaining > 0 && (
        <div className="hl-show-more">
          <button
            type="button"
            className="hl-quiet-btn"
            onClick={() => setShown((n) => n + PAGE_SIZE)}
          >
            Show more ({remaining} left)
          </button>
        </div>
      )}
    </section>
  );
}

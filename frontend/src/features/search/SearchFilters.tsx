import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type RefObject } from 'react';
import { CloseIcon, SearchIcon, SegmentedTabs, SparklesIcon } from '@/components/ui';
import type { SuggestionItem } from '@/types/api';
import { CATEGORIES, FORMAT_OPTIONS, SORT_OPTIONS } from './release';
import type { CategoryKey, FormatKey, SortKey } from './types';

interface SearchFiltersProps {
  vaultUnlocked: boolean;
  query: string;
  category: CategoryKey;
  formatFilter: FormatKey;
  sortBy: SortKey;
  deep: boolean;
  searching: boolean;
  searchError: string | null;
  aiError: string | null;
  suggestions: SuggestionItem[];
  suggestOpen: boolean;
  activeSuggestIdx: number;
  inputRef: RefObject<HTMLInputElement | null>;
  onChangeQuery: (value: string) => void;
  onSetSuggestOpen: (open: boolean) => void;
  onSetActiveSuggestIdx: (idx: number | ((prev: number) => number)) => void;
  onSelectCategory: (cat: CategoryKey, nextFmt: FormatKey) => void;
  onSelectFormat: (fmt: FormatKey) => void;
  onSelectSort: (sort: SortKey) => void;
  onToggleDeep: (deep: boolean) => void;
  onSubmitSearch: (overrideQuery?: string) => void;
  onClearSearch: () => void;
}

export function SearchFilters({
  vaultUnlocked,
  query,
  category,
  formatFilter,
  sortBy,
  deep,
  searching,
  searchError,
  aiError,
  suggestions,
  suggestOpen,
  activeSuggestIdx,
  inputRef,
  onChangeQuery,
  onSetSuggestOpen,
  onSetActiveSuggestIdx,
  onSelectCategory,
  onSelectFormat,
  onSelectSort,
  onToggleDeep,
  onSubmitSearch,
  onClearSearch,
}: SearchFiltersProps) {
  const [filtersOpen, setFiltersOpen] = useState(false);
  const rankPopoverRef = useRef<HTMLDivElement | null>(null);
  const rankTriggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!filtersOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setFiltersOpen(false);
        rankTriggerRef.current?.focus();
      }
    };
    const onPointer = (e: PointerEvent) => {
      if (rankPopoverRef.current && !rankPopoverRef.current.contains(e.target as Node)) {
        setFiltersOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('pointerdown', onPointer);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onPointer);
    };
  }, [filtersOpen]);

  const handleInputKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (!suggestOpen || suggestions.length === 0) {
      if (e.key === 'ArrowDown' && suggestions.length > 0) {
        onSetSuggestOpen(true);
        onSetActiveSuggestIdx(0);
        e.preventDefault();
      }
      return;
    }

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      onSetActiveSuggestIdx((prev) => (prev + 1) % suggestions.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      onSetActiveSuggestIdx((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1));
    } else if (e.key === 'Escape') {
      onSetSuggestOpen(false);
      onSetActiveSuggestIdx(-1);
    } else if (e.key === 'Enter' && activeSuggestIdx >= 0) {
      e.preventDefault();
      const chosen = suggestions[activeSuggestIdx];
      if (chosen) {
        onChangeQuery(chosen.title);
        onSetSuggestOpen(false);
        onSubmitSearch(chosen.title);
      }
    }
  };

  const hasActiveRankFilters = formatFilter !== 'all' || sortBy !== 'smart' || deep;

  return (
    <div className="bp-card ws-search-panel">
      <form
        className="ws-search-bar"
        onSubmit={(e) => {
          e.preventDefault();
          setFiltersOpen(false);
          onSubmitSearch();
        }}
      >
        <div className="ws-searchbox">
          <SearchIcon className="ws-searchbox-icon" />
          <label htmlFor="muuvies-search-input" className="sr-only">
            Search media
          </label>
          <input
            id="muuvies-search-input"
            ref={inputRef}
            type="search"
            className="ws-searchbox-input"
            placeholder={
              category === 'adult' && vaultUnlocked
                ? 'Performer, studio, title…'
                : 'Search movies, shows, releases…'
            }
            value={query}
            onChange={(e) => {
              onChangeQuery(e.target.value);
              onSetSuggestOpen(true);
            }}
            onFocus={() => {
              if (suggestions.length > 0) onSetSuggestOpen(true);
            }}
            onBlur={() => {
              window.setTimeout(() => onSetSuggestOpen(false), 140);
            }}
            onKeyDown={handleInputKeyDown}
            aria-autocomplete="list"
            aria-expanded={suggestOpen && suggestions.length > 0}
            aria-controls="muuvies-suggest-list"
          />
          {query ? (
            <button
              type="button"
              className="ws-searchbox-btn"
              aria-label="Clear search query"
              onClick={() => {
                onClearSearch();
                inputRef.current?.focus();
              }}
            >
              <CloseIcon />
            </button>
          ) : (
            <kbd className="ws-search-kbd" aria-hidden="true">/</kbd>
          )}
        </div>

        <div className="ws-rank-wrap" ref={rankPopoverRef}>
          <button
            ref={rankTriggerRef}
            type="button"
            className={`bp-pill bp-pill-ghost ws-rank-btn${hasActiveRankFilters ? ' has-active' : ''}`}
            aria-haspopup="true"
            aria-expanded={filtersOpen}
            aria-controls="muuvies-search-filters"
            onClick={() => setFiltersOpen((v) => !v)}
          >
            <SparklesIcon />
            <span>Smart Rank</span>
          </button>

          {filtersOpen && (
            <div id="muuvies-search-filters" className="ws-rank-popover" role="region" aria-label="Smart Rank options">
              <div className="ws-rank-field">
                <label htmlFor="muuvies-format-select" className="ws-rank-label">
                  Format / Resolution
                </label>
                <select
                  id="muuvies-format-select"
                  className="ws-rank-select"
                  value={formatFilter}
                  onChange={(e) => onSelectFormat(e.target.value as FormatKey)}
                >
                  {FORMAT_OPTIONS.filter((opt) => !opt.adultOnly || (vaultUnlocked && category === 'adult')).map((opt) => (
                    <option key={opt.key} value={opt.key}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="ws-rank-field">
                <label htmlFor="muuvies-sort-select" className="ws-rank-label">
                  Sort order
                </label>
                <select
                  id="muuvies-sort-select"
                  className="ws-rank-select"
                  value={sortBy}
                  onChange={(e) => onSelectSort(e.target.value as SortKey)}
                >
                  {SORT_OPTIONS.map((opt) => (
                    <option key={opt.key} value={opt.key}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <label className="ws-rank-check" title="Query every indexer, slower">
                <input type="checkbox" checked={deep} onChange={(e) => onToggleDeep(e.target.checked)} />
                <span>Deep search (all indexers)</span>
              </label>
            </div>
          )}
        </div>

        <button
          type="submit"
          className="bp-pill bp-pill-solid ws-search-submit"
          disabled={searching || !query.trim()}
        >
          {searching ? 'Searching…' : 'Search'}
        </button>

        {suggestOpen && suggestions.length > 0 && (
          <ul id="muuvies-suggest-list" className="ws-suggest-list" role="listbox">
            {suggestions.map((s, idx) => {
              const active = idx === activeSuggestIdx;
              return (
                <li
                  key={`${s.title}-${idx}`}
                  role="option"
                  aria-selected={active}
                  className={`ws-suggest-item ${active ? 'is-active' : ''}`}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    onChangeQuery(s.title);
                    onSetSuggestOpen(false);
                    onSubmitSearch(s.title);
                  }}
                  onMouseEnter={() => onSetActiveSuggestIdx(idx)}
                >
                  <span>{s.title}</span>
                  <span className="bp-tag">{[s.year, s.category].filter(Boolean).join(' · ')}</span>
                </li>
              );
            })}
          </ul>
        )}
      </form>

      <SegmentedTabs
        value={category}
        onValueChange={(nextCat) => {
          const nextFmt: FormatKey = nextCat !== 'adult' && formatFilter === 'vr' ? 'all' : formatFilter;
          onSelectCategory(nextCat, nextFmt);
        }}
        items={CATEGORIES.filter((cat) => cat.key !== 'adult' || vaultUnlocked).map((cat) => ({
          value: cat.key,
          label: cat.label,
        }))}
        ariaLabel="Search categories"
        listClassName="bp-segmented ws-search-cats"
        tabClassName="bp-seg-btn"
      />

      {searchError && <div className="bp-alert ws-search-alert">{searchError}</div>}
      {aiError && <div className="bp-alert ws-search-alert">{aiError}</div>}
    </div>
  );
}

import type { ReactNode, RefObject } from 'react';
import type { LocalSuggestionItem, WorkspaceTab } from '@/types/api';
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import {
  BrandIcon,
  LockIcon,
  SearchIcon,
  UnlockIcon,
  UserIcon,
} from '@/components/ui';
import { apiFetch } from '@/lib/api';
import {
  formatVaultMinutes,
  groupSuggestions,
  shouldFocusSearchOnSlash,
  type HouseSuggestion,
  type LocalLibrarySuggestionSource,
} from './shellModel';

type Tab = Exclude<WorkspaceTab, 'settings'>;

export interface HouseTopBarProps {
  isHome: boolean;
  activeTab: Tab;
  vaultUnlocked: boolean;
  vaultExpiresIn: number;
  username?: string | null;
  activeDownloadsCount: number;
  offlineMessage: string | null;
  libraryTitles: ReadonlyArray<LocalLibrarySuggestionSource>;
  menuOpen: boolean;
  menuRef: RefObject<HTMLDivElement | null>;
  accountMenu: ReactNode;
  onGoHome: () => void;
  onSelectTab: (tab: Tab) => void;
  onSubmitSearch: (query: string) => void;
  onOpenVault: () => void;
  onLockVault: () => void;
  onToggleMenu: () => void;
}

/**
 * Desktop top bar + phone top header for House lights.
 * Phone keeps Booth brand, vault lock (one press to lock), and account button on every page.
 */
export function HouseTopBar({
  isHome,
  activeTab,
  vaultUnlocked,
  vaultExpiresIn,
  username,
  activeDownloadsCount,
  offlineMessage,
  libraryTitles,
  menuOpen,
  menuRef,
  accountMenu,
  onGoHome,
  onSelectTab,
  onSubmitSearch,
  onOpenVault,
  onLockVault,
  onToggleMenu,
}: HouseTopBarProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const searchWrapRef = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState('');
  const [remote, setRemote] = useState<LocalSuggestionItem[]>([]);
  const [suggestOpen, setSuggestOpen] = useState(false);
  const [activeIdx, setActiveIdx] = useState(-1);

  // `/` focuses search on desktop outside inputs.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
      if (!shouldFocusSearchOnSlash(e.target)) return;
      const el = inputRef.current;
      if (!el || el.offsetParent === null) return;
      e.preventDefault();
      el.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Close suggestions when clicking outside.
  useEffect(() => {
    if (!suggestOpen) return;
    const onPointer = (e: PointerEvent) => {
      if (!searchWrapRef.current?.contains(e.target as Node)) {
        setSuggestOpen(false);
        setActiveIdx(-1);
      }
    };
    window.addEventListener('pointerdown', onPointer);
    return () => window.removeEventListener('pointerdown', onPointer);
  }, [suggestOpen]);

  // Clear stale suggestions immediately when the vault locks.
  useEffect(() => {
    if (!vaultUnlocked) {
      setRemote([]);
      setActiveIdx(-1);
    }
  }, [vaultUnlocked]);

  // Debounced /api/suggest lookup.
  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setRemote([]);
      setActiveIdx(-1);
      return;
    }

    const ctrl = new AbortController();
    const timer = window.setTimeout(() => {
      apiFetch<LocalSuggestionItem[]>(`/api/suggest?q=${encodeURIComponent(trimmed)}`, {
        signal: ctrl.signal,
      })
        .then((items) => {
          if (ctrl.signal.aborted) return;
          setRemote(Array.isArray(items) ? items : []);
          setActiveIdx(-1);
        })
        .catch(() => {
          if (!ctrl.signal.aborted) setRemote([]);
        });
    }, 150);

    return () => {
      window.clearTimeout(timer);
      ctrl.abort();
    };
  }, [query, vaultUnlocked]);

  const grouped = useMemo(
    () => groupSuggestions(query, libraryTitles, remote, vaultUnlocked, 8),
    [query, libraryTitles, remote, vaultUnlocked],
  );

  const flat: HouseSuggestion[] = useMemo(
    () => [...grouped.owned, ...grouped.other],
    [grouped.owned, grouped.other],
  );

  const runSearch = (value: string) => {
    const trimmed = value.trim();
    setSuggestOpen(false);
    setActiveIdx(-1);
    if (!trimmed) {
      onSelectTab('search');
      return;
    }
    onSubmitSearch(trimmed);
  };

  const handleKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      if (suggestOpen) {
        e.stopPropagation();
        setSuggestOpen(false);
        setActiveIdx(-1);
      }
      return;
    }
    if (e.key === 'ArrowDown' && flat.length > 0) {
      e.preventDefault();
      setSuggestOpen(true);
      setActiveIdx((prev) => (prev + 1) % flat.length);
      return;
    }
    if (e.key === 'ArrowUp' && flat.length > 0) {
      e.preventDefault();
      setSuggestOpen(true);
      setActiveIdx((prev) => (prev <= 0 ? flat.length - 1 : prev - 1));
      return;
    }
    if (e.key === 'Enter' && suggestOpen && activeIdx >= 0 && flat[activeIdx]) {
      e.preventDefault();
      const chosen = flat[activeIdx].title;
      setQuery(chosen);
      runSearch(chosen);
    }
  };

  const vaultLabel = vaultUnlocked
    ? vaultExpiresIn > 0
      ? formatVaultMinutes(vaultExpiresIn)
      : 'Open'
    : 'Lock';

  const navItems: Array<{
    key: string;
    label: string;
    current: boolean;
    badge?: number;
    onClick: () => void;
  }> = [
    { key: 'home', label: 'Home', current: isHome, onClick: onGoHome },
    {
      key: 'library',
      label: 'Library',
      current: !isHome && activeTab === 'library',
      onClick: () => onSelectTab('library'),
    },
    {
      key: 'downloads',
      label: 'Downloads',
      current: !isHome && activeTab === 'downloads',
      badge: activeDownloadsCount > 0 ? activeDownloadsCount : undefined,
      onClick: () => onSelectTab('downloads'),
    },
  ];

  return (
    <header className="hl-topbar">
      <div className="hl-topbar-inner">
        <a
          href="/"
          className="hl-brand"
          onClick={(e) => {
            e.preventDefault();
            onGoHome();
          }}
        >
          <BrandIcon />
          <span>Booth</span>
        </a>

        <nav className="hl-nav" aria-label="Sections">
          {navItems.map((item) => (
            <button
              key={item.key}
              type="button"
              className="hl-nav-btn"
              aria-current={item.current ? 'page' : undefined}
              onClick={item.onClick}
            >
              <span>{item.label}</span>
              {item.badge !== undefined && <span className="hl-nav-count">{item.badge}</span>}
            </button>
          ))}
        </nav>

        <div className="hl-search-wrap" ref={searchWrapRef}>
          <form
            className="hl-search-form"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              runSearch(query);
            }}
          >
            <span className="hl-search-icon" aria-hidden="true">
              <SearchIcon />
            </span>
            <label htmlFor="hl-topbar-search" className="sr-only">
              Find a movie or show
            </label>
            <input
              id="hl-topbar-search"
              ref={inputRef}
              type="search"
              className="hl-search-input"
              placeholder="Find a movie or show"
              autoComplete="off"
              value={query}
              onFocus={() => {
                if (flat.length > 0) setSuggestOpen(true);
              }}
              onChange={(e) => {
                setQuery(e.target.value);
                setSuggestOpen(true);
              }}
              onKeyDown={handleKeyDown}
            />
          </form>

          {suggestOpen && flat.length > 0 && (
            <div className="hl-suggest" role="listbox" aria-label="Suggestions">
              {grouped.owned.length > 0 && (
                <>
                  <p className="hl-suggest-label">In your library</p>
                  {grouped.owned.map((item, idx) => (
                    <button
                      key={`own-${item.title}`}
                      type="button"
                      role="option"
                      aria-selected={activeIdx === idx}
                      className={`hl-suggest-item${activeIdx === idx ? ' is-active' : ''}`}
                      onClick={() => {
                        setQuery(item.title);
                        runSearch(item.title);
                      }}
                    >
                      <span className="hl-suggest-title">{item.title}</span>
                      <span className="hl-suggest-meta">
                        {[item.year, item.res].filter(Boolean).join(' · ') || 'Yours'}
                      </span>
                    </button>
                  ))}
                </>
              )}
              {grouped.other.length > 0 && (
                <>
                  {grouped.owned.length > 0 && <p className="hl-suggest-label">Search</p>}
                  {grouped.other.map((item, offset) => {
                    const idx = grouped.owned.length + offset;
                    return (
                      <button
                        key={`other-${item.title}`}
                        type="button"
                        role="option"
                        aria-selected={activeIdx === idx}
                        className={`hl-suggest-item${activeIdx === idx ? ' is-active' : ''}`}
                        onClick={() => {
                          setQuery(item.title);
                          runSearch(item.title);
                        }}
                      >
                        <span className="hl-suggest-title">{item.title}</span>
                        {item.year && <span className="hl-suggest-meta">{item.year}</span>}
                      </button>
                    );
                  })}
                </>
              )}
            </div>
          )}
        </div>

        <div className="hl-actions">
          <button
            type="button"
            className={`hl-vault-btn${vaultUnlocked ? ' is-open' : ''}`}
            onClick={vaultUnlocked ? onLockVault : onOpenVault}
            aria-label={
              vaultUnlocked
                ? `Lock vault (${vaultLabel} remaining)`
                : 'Unlock vault'
            }
            title={vaultUnlocked ? 'Press to lock vault' : 'Unlock vault'}
          >
            {vaultUnlocked ? <UnlockIcon /> : <LockIcon />}
            {vaultUnlocked ? (
              <span>{vaultLabel}</span>
            ) : (
              <span className="hl-vault-text-long">Vault</span>
            )}
          </button>

          <div className="hl-menu-wrap" ref={menuRef}>
            <button
              type="button"
              className="hl-account-btn"
              aria-label={`${username || 'Account'} — account menu${offlineMessage ? ` (${offlineMessage})` : ''}`}
              aria-haspopup="true"
              aria-expanded={menuOpen}
              aria-controls="hl-account-menu"
              onClick={onToggleMenu}
              title={offlineMessage || username || 'Account'}
            >
              <UserIcon />
              <span className="hl-account-label">{username || 'Account'}</span>
              {offlineMessage && <span className="hl-offline-mark" aria-hidden="true" />}
            </button>
            {accountMenu}
          </div>
        </div>
      </div>
    </header>
  );
}

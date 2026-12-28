import type { WorkspaceTab } from '@/types/api';
import { DownloadIcon, HomeIcon, LibraryIcon, SearchIcon } from '@/components/ui';

type Tab = Exclude<WorkspaceTab, 'settings'>;

export interface HouseBottomBarProps {
  isHome: boolean;
  activeTab: Tab;
  activeDownloadsCount: number;
  onGoHome: () => void;
  onSelectTab: (tab: Tab) => void;
}

/** Phone bottom bar in a darker shade than raised panels: Home, Library, Find, Downloads. */
export function HouseBottomBar({
  isHome,
  activeTab,
  activeDownloadsCount,
  onGoHome,
  onSelectTab,
}: HouseBottomBarProps) {
  return (
    <nav className="hl-bottombar" aria-label="Sections">
      <button
        type="button"
        className="hl-bottom-btn"
        aria-current={isHome ? 'page' : undefined}
        onClick={onGoHome}
      >
        <HomeIcon />
        <span>Home</span>
      </button>
      <button
        type="button"
        className="hl-bottom-btn"
        aria-current={!isHome && activeTab === 'library' ? 'page' : undefined}
        onClick={() => onSelectTab('library')}
      >
        <LibraryIcon />
        <span>Library</span>
      </button>
      <button
        type="button"
        className="hl-bottom-btn"
        aria-current={!isHome && activeTab === 'search' ? 'page' : undefined}
        onClick={() => onSelectTab('search')}
      >
        <SearchIcon />
        <span>Find</span>
      </button>
      <button
        type="button"
        className="hl-bottom-btn"
        aria-current={!isHome && activeTab === 'downloads' ? 'page' : undefined}
        onClick={() => onSelectTab('downloads')}
      >
        <span className="hl-bottom-icon">
          <DownloadIcon />
          {activeDownloadsCount > 0 && (
            <span className="hl-bottom-badge" aria-label={`${activeDownloadsCount} active`}>
              {activeDownloadsCount}
            </span>
          )}
        </span>
        <span>Downloads</span>
      </button>
    </nav>
  );
}

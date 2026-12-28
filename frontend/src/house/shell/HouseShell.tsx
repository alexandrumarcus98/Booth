import type { ReactNode, RefObject } from 'react';
import { LoadingBar } from '@/components/ui';
import type { WorkspaceTab } from '@/types/api';
import { HouseBottomBar } from './HouseBottomBar';
import { HouseTopBar } from './HouseTopBar';
import type { LocalLibrarySuggestionSource } from './shellModel';

type Tab = Exclude<WorkspaceTab, 'settings'>;

export interface HouseShellProps {
  isHome: boolean;
  activeTab: Tab;
  vaultUnlocked: boolean;
  vaultExpiresIn: number;
  username?: string | null;
  activeDownloadsCount: number;
  offlineMessage: string | null;
  loading: boolean;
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
  children: ReactNode;
  modals: ReactNode;
}

/** Frame wrapper for House lights: desktop top bar, phone header + bottom bar, main column, and shared modals. */
export function HouseShell({
  isHome,
  activeTab,
  vaultUnlocked,
  vaultExpiresIn,
  username,
  activeDownloadsCount,
  offlineMessage,
  loading,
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
  children,
  modals,
}: HouseShellProps) {
  return (
    <div className="hl-shell">
      <HouseTopBar
        isHome={isHome}
        activeTab={activeTab}
        vaultUnlocked={vaultUnlocked}
        vaultExpiresIn={vaultExpiresIn}
        username={username}
        activeDownloadsCount={activeDownloadsCount}
        offlineMessage={offlineMessage}
        libraryTitles={libraryTitles}
        menuOpen={menuOpen}
        menuRef={menuRef}
        accountMenu={accountMenu}
        onGoHome={onGoHome}
        onSelectTab={onSelectTab}
        onSubmitSearch={onSubmitSearch}
        onOpenVault={onOpenVault}
        onLockVault={onLockVault}
        onToggleMenu={onToggleMenu}
      />

      <LoadingBar active={loading} />

      <main className="hl-main" key={isHome ? 'home' : activeTab}>
        {children}
      </main>

      <HouseBottomBar
        isHome={isHome}
        activeTab={activeTab}
        activeDownloadsCount={activeDownloadsCount}
        onGoHome={onGoHome}
        onSelectTab={onSelectTab}
      />

      {modals}
    </div>
  );
}

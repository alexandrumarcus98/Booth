import { type ReactNode, type RefObject } from 'react';
import type { ThemeMode, WorkspaceTab } from '@/types/api';
import {
  BellIcon,
  CloseIcon,
  DownloadIcon,
  MenuIcon,
  MoonIcon,
  PulseIcon,
  SearchIcon,
  ShieldIcon,
  SunIcon,
} from '@/components/ui';
import { formatCountdown } from './shell';

interface MobileHeaderProps {
  vaultUnlocked: boolean;
  vaultExpiresIn: number;
  username?: string | null;
  email?: string | null;
  activityCount: number;
  activityDrawerOpen: boolean;
  theme: ThemeMode;
  menuOpen: boolean;
  mobileMenuRef: RefObject<HTMLDivElement | null>;
  accountMenu: ReactNode;
  onSelectSearch: () => void;
  onOpenVault: () => void;
  onOpenActivity: () => void;
  onToggleTheme: () => void;
  onToggleMenu: () => void;
}

export function MobileHeader({
  vaultUnlocked,
  vaultExpiresIn,
  username,
  email,
  activityCount,
  activityDrawerOpen,
  theme,
  menuOpen,
  mobileMenuRef,
  accountMenu,
  onSelectSearch,
  onOpenVault,
  onOpenActivity,
  onToggleTheme,
  onToggleMenu,
}: MobileHeaderProps) {
  return (
    <header className="ws-mobile-header">
      <a
        href="/"
        className="bp-brand ws-sb-brand-link"
        onClick={(e) => {
          e.preventDefault();
          onSelectSearch();
        }}
      >
        <span className="bp-brand-dot" aria-hidden="true" />
        <span>Muuvies</span>
      </a>

      <div className="ws-mobile-controls">
        {vaultUnlocked && (
          <button
            type="button"
            className="ws-vault-chip"
            onClick={onOpenVault}
            title="Vault unlocked"
          >
            Vault {vaultExpiresIn > 0 ? formatCountdown(vaultExpiresIn) : 'open'}
          </button>
        )}
        <span className="ws-mobile-user" title={email || username || 'Member'}>
          {username || 'Member'}
        </span>
        <button
          type="button"
          className="bp-icon-btn ws-mobile-activity-btn"
          onClick={onOpenActivity}
          aria-label={
            activityCount > 0
              ? `Open activity and audit log (${activityCount} unread)`
              : 'Open activity and audit log'
          }
          aria-expanded={activityDrawerOpen}
          title={
            activityCount > 0
              ? `Activity & audit log (${activityCount} unread)`
              : 'Activity & audit log'
          }
        >
          <BellIcon />
          {activityCount > 0 && <span className="ws-mobile-activity-dot" aria-hidden="true" />}
        </button>
        <button
          type="button"
          className="bp-icon-btn"
          onClick={onToggleTheme}
          aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
          title={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
        >
          {theme === 'light' ? <MoonIcon /> : <SunIcon />}
        </button>
        <div className="ws-menu" ref={mobileMenuRef}>
          <button
            type="button"
            className="bp-icon-btn"
            aria-label="Account menu"
            aria-haspopup="true"
            aria-expanded={menuOpen}
            aria-controls="ws-account-actions-mobile"
            onClick={onToggleMenu}
          >
            {menuOpen ? <CloseIcon /> : <MenuIcon />}
          </button>
          {accountMenu}
        </div>
      </div>
    </header>
  );
}

interface MobileNavProps {
  activeTab: Exclude<WorkspaceTab, 'settings'>;
  isAdmin: boolean;
  activeDownloadsCount: number;
  onSelectTab: (tab: Exclude<WorkspaceTab, 'settings'>) => void;
}

export function MobileNav({
  activeTab,
  isAdmin,
  activeDownloadsCount,
  onSelectTab,
}: MobileNavProps) {
  return (
    <nav className="ws-mobile-nav" aria-label="Mobile workspace">
      <button
        type="button"
        className="ws-mobile-tab"
        aria-current={activeTab === 'search' ? 'page' : undefined}
        onClick={() => onSelectTab('search')}
      >
        <SearchIcon />
        <span>Search</span>
      </button>
      <button
        type="button"
        className="ws-mobile-tab"
        aria-current={activeTab === 'downloads' ? 'page' : undefined}
        onClick={() => onSelectTab('downloads')}
      >
        <DownloadIcon />
        <span>Downloads</span>
        {activeDownloadsCount > 0 ? <span className="ws-mobile-tab-badge">{activeDownloadsCount}</span> : null}
      </button>
      <button
        type="button"
        className="ws-mobile-tab"
        aria-current={activeTab === 'maintenance' ? 'page' : undefined}
        onClick={() => onSelectTab('maintenance')}
      >
        <PulseIcon />
        <span>Health</span>
      </button>
      {isAdmin && (
        <button
          type="button"
          className="ws-mobile-tab"
          aria-current={activeTab === 'admin' ? 'page' : undefined}
          onClick={() => onSelectTab('admin')}
        >
          <ShieldIcon />
          <span>Admin</span>
        </button>
      )}
    </nav>
  );
}

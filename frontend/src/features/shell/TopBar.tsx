import type { ReactNode, RefObject } from 'react';
import type { ThemeMode, WorkspaceTab } from '@/types/api';
import {
  BellIcon,
  BrandIcon,
  DownloadIcon,
  HomeIcon,
  LibraryIcon,
  LockIcon,
  MoonIcon,
  SunIcon,
  UnlockIcon,
  UserIcon,
} from '@/components/ui';
import { formatCountdown } from './shell';

type Tab = Exclude<WorkspaceTab, 'settings'>;

interface TopBarProps {
  activeTab: Tab;
  vaultUnlocked: boolean;
  vaultExpiresIn: number;
  username?: string | null;
  activityCount: number;
  activityDrawerOpen: boolean;
  activeDownloadsCount: number;
  offlineCount: number;
  theme: ThemeMode;
  menuOpen: boolean;
  menuRef: RefObject<HTMLDivElement | null>;
  accountMenu: ReactNode;
  onSelectTab: (tab: Tab) => void;
  onOpenActivity: () => void;
  onOpenVault: () => void;
  onToggleTheme: () => void;
  onToggleMenu: () => void;
}

const TABS: Array<{ tab: Tab; label: string; icon: ReactNode }> = [
  { tab: 'search', label: 'Home', icon: <HomeIcon /> },
  { tab: 'library', label: 'Library', icon: <LibraryIcon /> },
  { tab: 'downloads', label: 'Downloads', icon: <DownloadIcon /> },
];

/** Booth header: brand and section tabs on the left; activity, theme, vault and account on the right. */
export function TopBar({
  activeTab,
  vaultUnlocked,
  vaultExpiresIn,
  username,
  activityCount,
  activityDrawerOpen,
  activeDownloadsCount,
  offlineCount,
  theme,
  menuOpen,
  menuRef,
  accountMenu,
  onSelectTab,
  onOpenActivity,
  onOpenVault,
  onToggleTheme,
  onToggleMenu,
}: TopBarProps) {
  const nextTheme = theme === 'light' ? 'dark' : 'light';
  return (
    <header className="bp-topbar">
      <div className="bp-topbar-inner">
        <a
          href="/"
          className="bp-topbar-brand"
          onClick={(e) => {
            e.preventDefault();
            onSelectTab('search');
          }}
        >
          <span className="bp-topbar-logo" aria-hidden="true">
            <BrandIcon />
          </span>
          <span className="bp-topbar-name">Booth</span>
        </a>

        <nav className="bp-topbar-tabs" aria-label="Sections">
          {TABS.map(({ tab, label, icon }) => (
            <button
              key={tab}
              type="button"
              className="bp-topbar-tab"
              aria-current={activeTab === tab ? 'page' : undefined}
              onClick={() => onSelectTab(tab)}
            >
              {icon}
              <span>{label}</span>
              {tab === 'downloads' && activeDownloadsCount > 0 ? (
                <span className="bp-topbar-count">{activeDownloadsCount}</span>
              ) : null}
            </button>
          ))}
        </nav>

        <div className="bp-topbar-actions">
          <button
            type="button"
            className="bp-icon-btn bp-topbar-bell"
            onClick={onOpenActivity}
            aria-label={
              activityCount > 0
                ? `Open activity and audit log (${activityCount} unread)`
                : 'Open activity and audit log'
            }
            aria-expanded={activityDrawerOpen}
          >
            <BellIcon />
            {activityCount > 0 && <span className="bp-topbar-dot" aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="bp-icon-btn"
            onClick={onToggleTheme}
            aria-label={`Switch to ${nextTheme} theme`}
            title={`Switch to ${nextTheme} theme`}
          >
            {theme === 'light' ? <MoonIcon /> : <SunIcon />}
          </button>
          <button
            type="button"
            className={`bp-vault-pill${vaultUnlocked ? ' is-open' : ''}`}
            onClick={onOpenVault}
            title={vaultUnlocked ? 'Vault unlocked' : 'Vault locked'}
          >
            {vaultUnlocked ? <UnlockIcon /> : <LockIcon />}
            <span className="bp-vault-label">
              {vaultUnlocked
                ? `Vault ${vaultExpiresIn > 0 ? formatCountdown(vaultExpiresIn) : 'open'}`
                : 'Vault locked'}
            </span>
          </button>
          <div className="ws-menu" ref={menuRef}>
            <button
              type="button"
              className="bp-topbar-account"
              aria-label="Account menu"
              aria-haspopup="true"
              aria-expanded={menuOpen}
              aria-controls="ws-account-actions"
              onClick={onToggleMenu}
              title={username || 'Account'}
            >
              <UserIcon />
              <span className="bp-topbar-username">{username || 'Account'}</span>
              <span
                className={`bp-topbar-health${offlineCount > 0 ? ' is-warn' : ''}`}
                aria-label={offlineCount > 0 ? `${offlineCount} services offline` : 'All services up'}
              />
            </button>
            {accountMenu}
          </div>
        </div>
      </div>
    </header>
  );
}

interface BottomTabsProps {
  activeTab: Tab;
  activeDownloadsCount: number;
  menuOpen: boolean;
  onSelectTab: (tab: Tab) => void;
  onToggleMenu: () => void;
}

/** Floating tab bar on phones: Home, Library, Downloads and the account menu. */
export function BottomTabs({
  activeTab,
  activeDownloadsCount,
  menuOpen,
  onSelectTab,
  onToggleMenu,
}: BottomTabsProps) {
  return (
    <nav className="bp-bottomtabs" aria-label="Sections">
      {TABS.map(({ tab, label, icon }) => (
        <button
          key={tab}
          type="button"
          className="bp-bottomtab"
          aria-current={activeTab === tab ? 'page' : undefined}
          onClick={() => onSelectTab(tab)}
        >
          {icon}
          <span>{label}</span>
          {tab === 'downloads' && activeDownloadsCount > 0 ? (
            <span className="bp-topbar-count">{activeDownloadsCount}</span>
          ) : null}
        </button>
      ))}
      <button
        type="button"
        className="bp-bottomtab"
        aria-haspopup="true"
        aria-expanded={menuOpen}
        aria-controls="ws-account-actions"
        onClick={onToggleMenu}
      >
        <UserIcon />
        <span>Account</span>
      </button>
    </nav>
  );
}

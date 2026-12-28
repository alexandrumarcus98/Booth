export interface HouseAccountMenuProps {
  id: string;
  menuOpen: boolean;
  username?: string | null;
  email?: string | null;
  isAdmin: boolean;
  activityUnreadCount: number;
  offlineMessage: string | null;
  jellyfinUrl?: string | null;
  loggingOut: boolean;
  onCloseMenu: () => void;
  onOpenActivity: () => void;
  onOpenSettings: () => void;
  onNavigate: (tab: 'account' | 'maintenance' | 'admin') => void;
  onToggleLook: () => void;
  onLogout: () => void;
}

/** Account popover for House lights collecting Activity, Account, Health, Admin, Settings, Jellyfin, New look, Sign out. */
export function HouseAccountMenu({
  id,
  menuOpen,
  username,
  email,
  isAdmin,
  activityUnreadCount,
  offlineMessage,
  jellyfinUrl,
  loggingOut,
  onCloseMenu,
  onOpenActivity,
  onOpenSettings,
  onNavigate,
  onToggleLook,
  onLogout,
}: HouseAccountMenuProps) {
  return (
    <div
      id={id}
      className={`hl-menu${menuOpen ? ' is-open' : ''}`}
      onClick={(e) => {
        if ((e.target as HTMLElement).closest('button, a')) onCloseMenu();
      }}
    >
      {offlineMessage && (
        <p className="hl-menu-offline" role="status">
          {offlineMessage}
        </p>
      )}
      <p className="hl-menu-user" title={email || username || 'Member'}>
        {username || 'Member'}
      </p>
      <button type="button" className="hl-menu-item" onClick={onOpenActivity}>
        <span>Activity</span>
        {activityUnreadCount > 0 && (
          <span className="hl-menu-badge">{activityUnreadCount}</span>
        )}
      </button>
      <button type="button" className="hl-menu-item" onClick={() => onNavigate('account')}>
        Account
      </button>
      <button type="button" className="hl-menu-item" onClick={() => onNavigate('maintenance')}>
        Health
      </button>
      {isAdmin && (
        <button type="button" className="hl-menu-item" onClick={() => onNavigate('admin')}>
          Admin
        </button>
      )}
      {isAdmin && (
        <button type="button" className="hl-menu-item" onClick={onOpenSettings}>
          Settings
        </button>
      )}
      {jellyfinUrl && (
        <a
          href={jellyfinUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="hl-menu-item"
        >
          Jellyfin
        </a>
      )}
      <button type="button" className="hl-menu-item" onClick={onToggleLook}>
        <span>New look</span>
        <span className="hl-menu-badge">On</span>
      </button>
      <button
        type="button"
        className="hl-menu-item hl-menu-item--signout"
        onClick={onLogout}
        disabled={loggingOut}
      >
        {loggingOut ? 'Signing out…' : 'Sign out'}
      </button>
    </div>
  );
}

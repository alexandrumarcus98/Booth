interface AccountMenuProps {
  id: string;
  upward?: boolean;
  menuOpen: boolean;
  username?: string | null;
  email?: string | null;
  isAdmin: boolean;
  vaultUnlocked: boolean;
  loggingOut: boolean;
  onCloseMenu: () => void;
  onOpenVault: () => void;
  onOpenHistory: () => void;
  onOpenPasskeys: () => void;
  onOpenSettings: () => void;
  onNavigate: (tab: 'maintenance' | 'admin') => void;
  onLogout: () => void;
}

export function AccountMenu({
  id,
  upward = false,
  menuOpen,
  username,
  email,
  isAdmin,
  vaultUnlocked,
  loggingOut,
  onCloseMenu,
  onOpenVault,
  onOpenHistory,
  onOpenPasskeys,
  onOpenSettings,
  onNavigate,
  onLogout,
}: AccountMenuProps) {
  return (
    <div
      id={id}
      className={`ws-actions${upward ? ' ws-actions--up' : ''}${menuOpen ? ' is-open' : ''}`}
      onClick={(e) => {
        if ((e.target as HTMLElement).closest('button')) onCloseMenu();
      }}
    >
      <p className="ws-menu-user" title={email || username || 'Member'}>
        {username || 'Member'}
      </p>
      <button
        type="button"
        className={`ws-menu-item${vaultUnlocked ? ' is-open' : ''}`}
        onClick={onOpenVault}
      >
        {vaultUnlocked ? 'Vault (unlocked)' : 'Unlock vault'}
      </button>
      <button type="button" className="ws-menu-item" onClick={onOpenHistory}>
        History
      </button>
      <button type="button" className="ws-menu-item" onClick={onOpenPasskeys}>
        Passkeys
      </button>
      <button type="button" className="ws-menu-item" onClick={() => onNavigate('maintenance')}>
        Health
      </button>
      {isAdmin && (
        <button type="button" className="ws-menu-item" onClick={() => onNavigate('admin')}>
          Admin
        </button>
      )}
      {isAdmin && (
        <button type="button" className="ws-menu-item" onClick={onOpenSettings}>
          Settings
        </button>
      )}
      <button
        type="button"
        className="ws-menu-item ws-menu-signout"
        onClick={onLogout}
        disabled={loggingOut}
      >
        {loggingOut ? 'Signing out…' : 'Sign out'}
      </button>
    </div>
  );
}

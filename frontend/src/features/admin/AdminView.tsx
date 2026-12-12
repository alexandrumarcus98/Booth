import { useMemo, useState } from 'react';
import { useGetAdminUsersQuery, useUpdateAdminUserMutation } from '@/app/api';
import { CloseIcon, RefreshIcon, SegmentedTabs, ShieldIcon } from '@/components/ui';
import type { AdminUserItem, AdminUserUpdateRequest } from '@/types/api';
import { EditUserModal } from './EditUserModal';

interface AdminViewProps {
  currentUsername?: string;
  onOpenSettings: () => void;
}

type AdminSection = 'users' | 'config';
type RoleFilter = 'all' | 'admin' | 'user';

function formatDate(iso: string): string {
  if (!iso) return '—';
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return '—';
  return new Date(ts).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function getInitials(name: string): string {
  const clean = (name || '?').trim();
  const parts = clean.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return clean.slice(0, 2).toUpperCase();
}

export default function AdminView({ currentUsername, onOpenSettings }: AdminViewProps) {
  const [section, setSection] = useState<AdminSection>('users');
  const {
    data: usersData,
    isFetching: loading,
    error: queryError,
    refetch: loadUsers,
  } = useGetAdminUsersQuery();
  const [updateAdminUser] = useUpdateAdminUserMutation();
  const users = useMemo(() => usersData?.users ?? [], [usersData]);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busyMap, setBusyMap] = useState<Record<number, boolean>>({});

  const [filterText, setFilterText] = useState('');
  const [roleFilter, setRoleFilter] = useState<RoleFilter>('all');

  const [editingUser, setEditingUser] = useState<AdminUserItem | null>(null);
  const [draftRole, setDraftRole] = useState<'admin' | 'user'>('user');
  const [draftActive, setDraftActive] = useState(true);
  const [modalError, setModalError] = useState('');

  const displayError =
    error ||
    (queryError && typeof queryError === 'object' && 'message' in queryError && typeof queryError.message === 'string'
      ? queryError.message
      : queryError
        ? 'Failed to load users'
        : '');

  const updateUser = async (
    user: AdminUserItem,
    patch: AdminUserUpdateRequest,
    label: string,
    inModal = false,
  ): Promise<boolean> => {
    setBusyMap((prev) => ({ ...prev, [user.id]: true }));
    setError('');
    setNotice('');
    if (inModal) setModalError('');
    try {
      const updated = await updateAdminUser({ userId: user.id, patch }).unwrap();
      setEditingUser((prev) => (prev && prev.id === updated.id ? updated : prev));
      setNotice(`${updated.username}: ${label}`);
      return true;
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : `Could not update ${user.username}`;
      if (inModal) {
        setModalError(msg);
      } else {
        setError(msg);
      }
      return false;
    } finally {
      setBusyMap((prev) => ({ ...prev, [user.id]: false }));
    }
  };

  const openEditModal = (user: AdminUserItem) => {
    setEditingUser(user);
    setDraftRole(user.role === 'admin' ? 'admin' : 'user');
    setDraftActive(user.is_active);
    setModalError('');
  };

  const handleSaveModal = async () => {
    if (!editingUser) return;
    const isSelf = Boolean(currentUsername && editingUser.username === currentUsername);
    const patch: AdminUserUpdateRequest = {};
    const changes: string[] = [];

    if (!isSelf && draftRole !== (editingUser.role === 'admin' ? 'admin' : 'user')) {
      patch.role = draftRole;
      changes.push(draftRole === 'admin' ? 'promoted to admin' : 'set to user');
    }
    if (!isSelf && draftActive !== editingUser.is_active) {
      patch.is_active = draftActive;
      changes.push(draftActive ? 'activated' : 'suspended');
    }

    if (changes.length === 0) {
      setEditingUser(null);
      return;
    }

    const ok = await updateUser(editingUser, patch, changes.join(', '), true);
    if (ok) {
      setEditingUser(null);
    }
  };

  const adminTotal = users.filter((u) => u.role === 'admin').length;
  const userTotal = users.length - adminTotal;
  const activeCount = users.filter((u) => u.is_active).length;

  const filteredUsers = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return users.filter((u) => {
      if (roleFilter === 'admin' && u.role !== 'admin') return false;
      if (roleFilter === 'user' && u.role === 'admin') return false;
      if (!q) return true;
      return (
        u.username.toLowerCase().includes(q) ||
        (u.email || '').toLowerCase().includes(q)
      );
    });
  }, [users, filterText, roleFilter]);

  const editingIsSelf = Boolean(editingUser && currentUsername && editingUser.username === currentUsername);
  const editingBusy = Boolean(editingUser && busyMap[editingUser.id]);

  return (
    <section className="bp-container" aria-label="Admin user management">
      <header className="ws-page-head">
        <div>
          <nav className="ws-breadcrumb" aria-label="Breadcrumb">
            <span>Muuvies</span>
            <span aria-hidden="true">/</span>
            <span>Admin</span>
          </nav>
          <h1 className="ws-page-heading">Admin &amp; Access Control</h1>
        </div>

        <SegmentedTabs
          value={section}
          onValueChange={setSection}
          items={[
            { value: 'users', label: `Users & Roles (${users.length})` },
            { value: 'config', label: 'Configuration' },
          ]}
          ariaLabel="Admin sections"
          listClassName="bp-segmented"
          tabClassName="bp-seg-btn"
        />
      </header>

      {displayError && (
        <div className="bp-alert" role="alert" style={{ marginBottom: 16 }}>
          {displayError}
        </div>
      )}

      {notice && (
        <div className="bp-card" role="status" style={{ marginBottom: 16, padding: '10px 14px', fontSize: 13.5 }}>
          {notice}
        </div>
      )}

      {section === 'users' ? (
        <>
          <div className="bp-card">
            <div className="ws-admin-toolbar">
              <div className="ws-admin-filters">
                <div className="ws-search-field ws-admin-search">
                  <label htmlFor="admin-user-filter" className="sr-only">
                    Filter users by handle or email
                  </label>
                  <input
                    id="admin-user-filter"
                    type="search"
                    className="bp-search-input"
                    placeholder="Filter users by handle or email…"
                    value={filterText}
                    onChange={(e) => setFilterText(e.target.value)}
                  />
                  {filterText ? (
                    <button
                      type="button"
                      className="ws-search-clear ws-dl-clear"
                      aria-label="Clear user filter"
                      onClick={() => setFilterText('')}
                    >
                      <CloseIcon />
                    </button>
                  ) : null}
                </div>

                <div className="ws-admin-chips" role="group" aria-label="Filter by role">
                  <button
                    type="button"
                    className={`bp-pill ${roleFilter === 'all' ? 'bp-pill-active' : 'bp-pill-ghost'}`}
                    onClick={() => setRoleFilter('all')}
                  >
                    All ({users.length})
                  </button>
                  <button
                    type="button"
                    className={`bp-pill ${roleFilter === 'admin' ? 'bp-pill-active' : 'bp-pill-ghost'}`}
                    onClick={() => setRoleFilter('admin')}
                  >
                    Admin ({adminTotal})
                  </button>
                  <button
                    type="button"
                    className={`bp-pill ${roleFilter === 'user' ? 'bp-pill-active' : 'bp-pill-ghost'}`}
                    onClick={() => setRoleFilter('user')}
                  >
                    User ({userTotal})
                  </button>
                </div>
              </div>

              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                onClick={() => void loadUsers()}
                disabled={loading}
              >
                <RefreshIcon />
                <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
              </button>
            </div>

            {loading && users.length === 0 ? (
              <p className="bp-muted" style={{ padding: '16px 0', margin: 0 }}>
                Loading accounts…
              </p>
            ) : filteredUsers.length === 0 ? (
              <p className="bp-muted" style={{ padding: '16px 0', margin: 0 }}>
                No user accounts match the current filter.
              </p>
            ) : (
              <div className="ws-admin-table" role="list">
                <div className="ws-admin-headrow" aria-hidden="true">
                  <span>Account</span>
                  <span>Role</span>
                  <span>Security</span>
                  <span>Status</span>
                  <span>Joined</span>
                  <span style={{ textAlign: 'right' }}>Action</span>
                </div>

                {filteredUsers.map((user) => {
                  const isSelf = Boolean(currentUsername && user.username === currentUsername);
                  const busy = Boolean(busyMap[user.id]);
                  const isAdminRole = user.role === 'admin';

                  return (
                    <article key={user.id} className="ws-admin-row" role="listitem">
                      <div className="ws-admin-user">
                        <span className="ws-admin-avatar" aria-hidden="true">
                          {getInitials(user.username)}
                        </span>
                        <div className="ws-admin-user-meta">
                          <p className="ws-admin-user-name">
                            <span>{user.username}</span>
                            {isSelf && <span className="ws-detail-badge">You</span>}
                          </p>
                          <p className="ws-admin-user-email">{user.email || 'No email'}</p>
                        </div>
                      </div>

                      <div>
                        <span className={`ws-detail-badge${isAdminRole ? ' is-accent' : ''}`}>
                          {isAdminRole ? 'Admin' : 'User'}
                        </span>
                      </div>

                      <div className="ws-admin-mono">
                        {user.passkey_count} {user.passkey_count === 1 ? 'passkey' : 'passkeys'} ·{' '}
                        {user.email_verified ? 'Verified' : 'Unverified'}
                      </div>

                      <div>
                        <span className={`ws-detail-badge${user.is_active ? ' is-ok' : ' is-accent'}`}>
                          {user.is_active ? 'Active' : 'Suspended'}
                        </span>
                      </div>

                      <div className="ws-admin-mono">{formatDate(user.created_at)}</div>

                      <div className="ws-admin-actions">
                        {!user.is_active && !isSelf && (
                          <button
                            type="button"
                            className="bp-pill bp-pill-ghost"
                            disabled={busy}
                            onClick={() => void updateUser(user, { is_active: true }, 'reactivated')}
                          >
                            Enable
                          </button>
                        )}
                        <button
                          type="button"
                          className="bp-pill bp-pill-ghost"
                          disabled={busy}
                          onClick={() => openEditModal(user)}
                        >
                          Edit
                        </button>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </div>

          <div className="ws-role-grid" aria-label="Role permissions reference">
            <div className="ws-role-card">
              <h3>Admin</h3>
              <p>Manage user accounts, *arr / qBittorrent / Prowlarr API settings, and system maintenance.</p>
            </div>
            <div className="ws-role-card">
              <h3>User</h3>
              <p>Search indexers, send releases to queue or *arr, manage passkeys, and stream library titles.</p>
            </div>
          </div>
        </>
      ) : (
        <div className="bp-card">
          <div className="bp-row">
            <div>
              <h2 className="bp-section-title">System &amp; Service Configuration</h2>
              <p className="bp-panel-note" style={{ margin: '4px 0 0' }}>
                {activeCount} active {activeCount === 1 ? 'account' : 'accounts'} · Edit Prowlarr, *arr, qBittorrent,
                Jellyfin, and LLM endpoints in encrypted settings.
              </p>
            </div>
            <button type="button" className="bp-pill bp-pill-accent" onClick={onOpenSettings}>
              <ShieldIcon />
              <span>Open system settings</span>
            </button>
          </div>
        </div>
      )}

      <EditUserModal
        user={editingUser}
        isSelf={editingIsSelf}
        busy={editingBusy}
        draftRole={draftRole}
        draftActive={draftActive}
        error={modalError}
        onChangeRole={setDraftRole}
        onChangeActive={setDraftActive}
        onClose={() => setEditingUser(null)}
        onRevokeSessions={async (...args) => {
          await updateUser(...args);
        }}
        onSave={handleSaveModal}
      />
    </section>
  );
}

import { useMemo, useState } from 'react';
import { useGetAdminUsersQuery, useUpdateAdminUserMutation } from '@/app/api';
import { RefreshIcon, SegmentedTabs, ShieldIcon, VirtualDataTable, type DataColumn } from '@/components/ui';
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

  const roleFilteredUsers = useMemo(() => {
    return users.filter((u) => {
      if (roleFilter === 'admin' && u.role !== 'admin') return false;
      if (roleFilter === 'user' && u.role === 'admin') return false;
      return true;
    });
  }, [users, roleFilter]);



  const adminColumns = useMemo<DataColumn<AdminUserItem>[]>(
    () => [
      {
        id: 'account',
        label: 'Account',
        primary: true,
        hideable: false,
        width: 'minmax(220px, 2fr)',
        accessor: (u) => `${u.username} ${u.email || ''}`,
        render: (u) => {
          const isSelf = Boolean(currentUsername && u.username === currentUsername);
          return (
            <div className="ws-admin-user">
              <span className="ws-admin-avatar" aria-hidden="true">
                {getInitials(u.username)}
              </span>
              <div className="ws-admin-user-meta">
                <p className="ws-admin-user-name">
                  <span>{u.username}</span>
                  {isSelf && <span className="ws-detail-badge">You</span>}
                </p>
                <p className="ws-admin-user-email">{u.email || 'No email'}</p>
              </div>
            </div>
          );
        },
      },
      {
        id: 'role',
        label: 'Role',
        width: '100px',
        accessor: (u) => (u.role === 'admin' ? 'Admin' : 'User'),
        filterKind: 'select',
        filterOptions: [
          { value: 'Admin', label: 'Admin' },
          { value: 'User', label: 'User' },
        ],
        render: (u) => (
          <span className={`ws-detail-badge${u.role === 'admin' ? ' is-accent' : ''}`}>
            {u.role === 'admin' ? 'Admin' : 'User'}
          </span>
        ),
      },
      {
        id: 'security',
        label: 'Security',
        width: '170px',
        accessor: (u) => u.passkey_count,
        sortValue: (u) => u.passkey_count,
        filterKind: 'number-min',
        filterPlaceholder: 'Min passkeys',
        render: (u) => (
          <span className="ws-admin-mono">
            {u.passkey_count} {u.passkey_count === 1 ? 'passkey' : 'passkeys'} ·{' '}
            {u.email_verified ? 'Verified' : 'Unverified'}
          </span>
        ),
      },
      {
        id: 'verified',
        label: 'Email verified',
        width: '120px',
        defaultVisible: false,
        accessor: (u) => Boolean(u.email_verified),
        filterKind: 'boolean',
        render: (u) => (u.email_verified ? 'Yes' : 'No'),
      },
      {
        id: 'status',
        label: 'Status',
        width: '120px',
        accessor: (u) => (u.is_active ? 'Active' : 'Suspended'),
        filterKind: 'select',
        filterOptions: [
          { value: 'Active', label: 'Active' },
          { value: 'Suspended', label: 'Suspended' },
        ],
        render: (u) => (
          <span className={`ws-detail-badge${u.is_active ? ' is-ok' : ' is-accent is-problem'}`}>
            {u.is_active ? 'Active' : 'Suspended'}
          </span>
        ),
      },
      {
        id: 'joined',
        label: 'Joined',
        width: '120px',
        numeric: true,
        accessor: (u) => (u.created_at ? Date.parse(u.created_at) || null : null),
        render: (u) => <span className="ws-admin-mono">{formatDate(u.created_at)}</span>,
      },
      {
        id: 'actions',
        label: 'Action',
        isActions: true,
        hideable: false,
        sortable: false,
        width: '160px',
        render: (u) => {
          const isSelf = Boolean(currentUsername && u.username === currentUsername);
          const busy = Boolean(busyMap[u.id]);
          return (
            <>
              {!u.is_active && !isSelf && (
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  disabled={busy}
                  onClick={() => void updateUser(u, { is_active: true }, 'reactivated')}
                >
                  Enable
                </button>
              )}
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={busy}
                onClick={() => openEditModal(u)}
              >
                Edit
              </button>
            </>
          );
        },
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [busyMap, currentUsername],
  );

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
        <div className="bp-card" role="status" style={{ marginBottom: 16, padding: '10px 14px' }}>
          {notice}
        </div>
      )}

      {section === 'users' ? (
        <>
          <VirtualDataTable<AdminUserItem>
            rows={roleFilteredUsers}
            getRowKey={(u) => u.id}
            ariaLabel="Admin users table"
            storageKey="booth_vdt_cols_admin"
            searchPlaceholder="Filter users by handle or email…"
            initialSort={{ columnId: 'joined', direction: 'desc' }}
            emptyMessage={loading && users.length === 0 ? 'Loading accounts…' : 'No user accounts match the current filter.'}
            columns={adminColumns}
            toolbarExtra={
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
            }
            toolbarRight={
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                onClick={() => void loadUsers()}
                disabled={loading}
              >
                <RefreshIcon />
                <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
              </button>
            }
          />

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

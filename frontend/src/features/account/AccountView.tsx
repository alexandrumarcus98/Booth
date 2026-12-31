import { useEffect, useMemo, useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { VirtualDataTable, type DataColumn } from '@/components/ui';
import { ApiError, apiFetch } from '@/lib/api';
import { passkeyRegisterFormSchema, type PasskeyRegisterFormInput } from '@/lib/schemas';
import { usePasskeyFlow } from '@/features/vault';
import type { GrabHistoryItem } from '@/types/api';

export interface AccountViewProps {
  username?: string | null;
  email?: string | null;
  isAdmin: boolean;
  vaultUnlocked: boolean;
  loggingOut: boolean;
  showTmdbCredit?: boolean;
  onOpenVault: () => void;
  onOpenAdmin: () => void;
  onLogout: () => void;
}

function formatDate(raw?: string | null): string {
  if (!raw) return '—';
  const d = new Date(raw);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function PasskeysCard() {
  const { passkeys, loading, busy, error, clearError, passkeyReady, loadPasskeys, registerPasskey, deletePasskey } =
    usePasskeyFlow();
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<PasskeyRegisterFormInput>({
    resolver: zodResolver(passkeyRegisterFormSchema),
    defaultValues: { deviceName: '' },
  });

  useEffect(() => {
    void loadPasskeys();
    return () => clearError();
  }, [loadPasskeys, clearError]);

  const onSubmit = handleSubmit(
    async ({ deviceName }) => {
      if (await registerPasskey(deviceName ?? '')) reset({ deviceName: '' });
    },
    () => clearError(),
  );
  const displayError = error || errors.deviceName?.message || null;

  return (
    <section className="bp-card ws-account-card" aria-labelledby="account-passkeys">
      <h2 id="account-passkeys" className="ws-account-h">
        Passkeys
      </h2>
      {displayError ? (
        <div className="bp-alert" role="alert">
          {displayError}
        </div>
      ) : null}
      {loading ? (
        <p className="bp-muted">Loading passkeys…</p>
      ) : passkeys.length === 0 ? (
        <p className="bp-muted">No passkeys registered yet.</p>
      ) : (
        <ul className="ws-account-list">
          {passkeys.map((pk) => (
            <li key={pk.id} className="ws-account-row">
              <div>
                <p className="ws-account-name">{pk.device_name}</p>
                <p className="ws-account-sub">
                  Added {formatDate(pk.created_at)}
                  {pk.last_used_at ? ` · Last used ${formatDate(pk.last_used_at)}` : ''}
                </p>
              </div>
              <button type="button" className="bp-pill bp-pill-ghost" disabled={busy} onClick={() => void deletePasskey(pk.id)}>
                Revoke
              </button>
            </li>
          ))}
        </ul>
      )}
      {passkeyReady ? (
        <form className="ws-account-add" onSubmit={onSubmit}>
          <input
            type="text"
            className="bp-input"
            aria-label="Device name"
            placeholder="Device name (e.g. MacBook Touch ID)"
            {...register('deviceName')}
          />
          <button type="submit" className="bp-pill bp-pill-solid" disabled={busy}>
            {busy ? 'Adding…' : 'Add passkey'}
          </button>
        </form>
      ) : (
        <p className="bp-muted">Passkeys need HTTPS (or localhost) and a WebAuthn-capable browser.</p>
      )}
    </section>
  );
}

function HistoryCard({ vaultUnlocked }: { vaultUnlocked: boolean }) {
  const [items, setItems] = useState<GrabHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // History can include adult grabs while the vault is unlocked. Every lock/unlock change drops what was shown,
  // aborts the in-flight request and fetches again, so locked sessions never keep (or receive late) adult rows.
  useEffect(() => {
    const controller = new AbortController();
    setItems([]);
    setError(null);
    setLoading(true);
    apiFetch<GrabHistoryItem[]>('/api/grab/history?limit=20', { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setItems(res || []);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof ApiError ? err.message : 'Unable to load grab history.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [vaultUnlocked]);

  const historyColumns = useMemo<DataColumn<GrabHistoryItem>[]>(
    () => [
      {
        id: 'title',
        label: 'Title',
        primary: true,
        hideable: false,
        width: 'minmax(180px, 2.2fr)',
        accessor: (it) => it.title,
        render: (it) => <span className="ws-account-name">{it.title}</span>,
      },
      {
        id: 'category',
        label: 'Category',
        width: '100px',
        accessor: (it) => it.category || '',
        filterKind: 'select',
        render: (it) => it.category || '—',
      },
      {
        id: 'indexer',
        label: 'Indexer',
        width: '100px',
        defaultVisible: false,
        accessor: (it) => it.indexer || '',
        filterKind: 'select',
        render: (it) => it.indexer || '—',
      },
      {
        id: 'target',
        label: 'Target',
        width: '100px',
        accessor: (it) => it.target || '',
        filterKind: 'select',
        render: (it) => it.target || '—',
      },
      {
        id: 'date',
        label: 'Date',
        width: '96px',
        numeric: true,
        align: 'right',
        accessor: (it) => (it.created_at ? Date.parse(it.created_at) || null : null),
        render: (it) => (it.created_at ? <span className="bp-tag">{formatDate(it.created_at)}</span> : '—'),
      },
    ],
    [],
  );

  return (
    <section className="bp-card ws-account-card" aria-labelledby="account-history">
      <h2 id="account-history" className="ws-account-h">
        Recent grabs
      </h2>
      {error ? (
        <div className="bp-alert" role="alert">
          {error}
        </div>
      ) : null}
      {loading ? (
        <p className="bp-muted">Loading…</p>
      ) : items.length === 0 ? (
        <p className="bp-muted">No grabs recorded yet.</p>
      ) : (
        <VirtualDataTable<GrabHistoryItem>
          rows={items}
          getRowKey={(item, idx) => item.id ?? `${item.title}-${idx}`}
          ariaLabel="Recent grabs table"
          storageKey="booth_vdt_cols_history"
          searchPlaceholder="Filter grabs…"
          initialSort={{ columnId: 'date', direction: 'desc' }}
          resetFiltersKey={vaultUnlocked}
          columns={historyColumns}
        />
      )}
    </section>
  );
}

export default function AccountView({
  username,
  email,
  isAdmin,
  vaultUnlocked,
  loggingOut,
  showTmdbCredit = false,
  onOpenVault,
  onOpenAdmin,
  onLogout,
}: AccountViewProps) {
  const name = username || 'Member';
  return (
    <div className="ws-account">
      <header className="ws-account-head">
        <div className="ws-account-avatar" aria-hidden="true">
          {name.charAt(0).toUpperCase()}
        </div>
        <div className="ws-account-grow">
          <h1 className="ws-account-title">{name}</h1>
          <p className="ws-account-sub">{[email, isAdmin ? 'Admin' : 'Member'].filter(Boolean).join(' • ')}</p>
        </div>
        <button type="button" className="bp-pill bp-pill-ghost" onClick={onLogout} disabled={loggingOut}>
          {loggingOut ? 'Signing out…' : 'Sign out'}
        </button>
      </header>

      <div className="ws-account-grid">
        <div className="ws-account-col">
          <PasskeysCard />
          <section className="bp-card ws-account-card" aria-labelledby="account-vault">
            <div className="ws-account-cardhead">
              <h2 id="account-vault" className="ws-account-h">
                Vault &amp; Stealth
              </h2>
              <button type="button" className="bp-pill bp-pill-solid" onClick={onOpenVault}>
                {vaultUnlocked ? 'Lock vault' : 'Unlock vault'}
              </button>
            </div>
            <p className="bp-muted">
              {vaultUnlocked
                ? 'The vault is unlocked for this session. Adult titles are visible on Home, Search and Library.'
                : 'Adult titles and categories stay hidden across Home, Search and Library until you unlock with your PIN or a passkey.'}
            </p>
          </section>
        </div>
        <HistoryCard vaultUnlocked={vaultUnlocked} />
      </div>

      {isAdmin ? (
        <section className="bp-card ws-account-card" aria-labelledby="account-admin">
          <div className="ws-account-cardhead">
            <div>
              <h2 id="account-admin" className="ws-account-h">
                Administration
              </h2>
              <p className="bp-muted">Manage member access and app settings.</p>
            </div>
            <button type="button" className="bp-pill bp-pill-ghost" onClick={onOpenAdmin}>
              Open admin
            </button>
          </div>
        </section>
      ) : null}

      {showTmdbCredit ? (
        <p className="ws-account-credit">
          This product uses the TMDB API but is not endorsed or certified by TMDB.
        </p>
      ) : null}
    </div>
  );
}

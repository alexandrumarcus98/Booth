import { useEffect, useState } from 'react';
import { Modal } from '@/components/ui';
import { ApiError, apiFetch } from '@/lib/api';
import type { AdminUserItem, AdminUsersResponse } from '@/types/api';

interface SettingsResponse {
  ai_provider: string;
  gemini_api_key_configured: boolean;
  gemini_model: string;
  github_token_configured: boolean;
  github_model: string;
  seedbox_host: string;
  seedbox_user: string;
  qbittorrent_configured: boolean;
  prowlarr_configured: boolean;
  radarr_configured: boolean;
  sonarr_configured: boolean;
  whisparr_configured: boolean;
  cross_seed_configured: boolean;
  vault_pin_configured: boolean;
  sentry_configured?: boolean;
}

interface SettingsModalProps {
  open: boolean;
  isAdmin: boolean;
  onClose: () => void;
  onSaved?: () => void;
}

const SECRET_FIELDS: Array<{ key: string; label: string; type?: 'password' | 'text' }> = [
  { key: 'vault_pin', label: 'Vault PIN (new)', type: 'password' },
  { key: 'gemini_api_key', label: 'Gemini API key', type: 'password' },
  { key: 'github_token', label: 'GitHub token', type: 'password' },
  { key: 'prowlarr_api_key', label: 'Prowlarr API key', type: 'password' },
  { key: 'radarr_api_key', label: 'Radarr API key', type: 'password' },
  { key: 'sonarr_api_key', label: 'Sonarr API key', type: 'password' },
  { key: 'whisparr_api_key', label: 'Whisparr API key', type: 'password' },
  { key: 'cross_seed_api_key', label: 'cross-seed API key', type: 'password' },
  { key: 'qbittorrent_password', label: 'qBittorrent password', type: 'password' },
  { key: 'sentry_dsn', label: 'Sentry DSN', type: 'text' },
];

export function SettingsModal({ open, isAdmin, onClose, onSaved }: SettingsModalProps) {
  const [settingsData, setSettingsData] = useState<SettingsResponse | null>(null);
  const [modalTab, setModalTab] = useState<'credentials' | 'users'>('credentials');
  const [usersList, setUsersList] = useState<AdminUserItem[]>([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [busyUserId, setBusyUserId] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  const [aiProvider, setAiProvider] = useState('');
  const [secrets, setSecrets] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open || !isAdmin) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setSavedMsg(null);
    apiFetch<SettingsResponse>('/api/settings')
      .then((res) => {
        if (!cancelled) {
          setSettingsData(res);
          setAiProvider(res.ai_provider || '');
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : 'Unable to load settings.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, isAdmin]);

  useEffect(() => {
    if (!open || !isAdmin || modalTab !== 'users') return;
    setUsersLoading(true);
    setError(null);
    apiFetch<AdminUsersResponse>('/api/admin/users')
      .then((res) => setUsersList(res.users || []))
      .catch((err) => setError(err instanceof ApiError ? err.message : 'Unable to load users.'))
      .finally(() => setUsersLoading(false));
  }, [open, isAdmin, modalTab]);

  async function updateAdminUser(
    userId: number,
    patch: { role?: 'admin' | 'user'; is_active?: boolean; revoke_sessions?: boolean },
  ) {
    setBusyUserId(userId);
    setError(null);
    setSavedMsg(null);
    try {
      const updated = await apiFetch<AdminUserItem>(`/api/admin/users/${userId}`, {
        method: 'PATCH',
        body: JSON.stringify(patch),
      });
      setUsersList((prev) => prev.map((u) => (u.id === userId ? updated : u)));
      setSavedMsg(`Updated ${updated.username}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update user.');
    } finally {
      setBusyUserId(null);
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSavedMsg(null);

    const payload: Record<string, string> = {};
    if (aiProvider.trim()) payload.ai_provider = aiProvider.trim();
    for (const field of SECRET_FIELDS) {
      const val = (secrets[field.key] || '').trim();
      if (val) payload[field.key] = val;
    }

    try {
      await apiFetch('/api/settings', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      setSecrets({});
      setSavedMsg('Settings updated.');
      onSaved?.();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to save settings.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open={open} onClose={onClose} label="Admin Settings" panelClassName="bp-modal-wide">
      <div className="bp-row">
        <div>
          <p className="bp-kicker">Administration</p>
          <h2 style={{ margin: '0.2rem 0 0' }}>Settings &amp; Credentials</h2>
        </div>
        <button type="button" className="bp-pill bp-pill-ghost" onClick={onClose}>
          Close
        </button>
      </div>

      {!isAdmin ? (
        <div className="bp-alert" style={{ marginTop: '1rem' }}>
          Administrator privileges are required to view or modify server settings.
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
            <button
              type="button"
              className={`bp-pill ${modalTab === 'credentials' ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
              onClick={() => setModalTab('credentials')}
            >
              Credentials
            </button>
            <button
              type="button"
              className={`bp-pill ${modalTab === 'users' ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
              onClick={() => setModalTab('users')}
            >
              Users &amp; Roles
            </button>
          </div>

          {error ? (
            <div className="bp-alert" role="alert" style={{ marginTop: '1rem' }}>
              {error}
            </div>
          ) : null}

          {savedMsg ? (
            <div className="bp-card" style={{ marginTop: '1rem', borderColor: 'var(--bp-ok)' }}>
              <p style={{ margin: 0 }}>{savedMsg}</p>
            </div>
          ) : null}

          {modalTab === 'users' ? (
            usersLoading ? (
              <p className="bp-muted" style={{ marginTop: '1rem' }}>Loading users…</p>
            ) : (
              <div className="bp-list" style={{ marginTop: '1rem', gap: '0.65rem' }}>
                {usersList.map((u) => (
                  <div key={u.id} className="bp-card" style={{ padding: '0.85rem 1rem' }}>
                    <div className="bp-row" style={{ gap: '0.75rem', alignItems: 'center' }}>
                      <div>
                        <strong>{u.username}</strong>{' '}
                        <span className="bp-muted">{u.email}</span>
                        <div className="bp-muted" style={{ marginTop: '0.2rem' }}>
                          Role: <strong>{u.role}</strong> · {u.is_active ? 'Active' : 'Disabled'} · Passkeys: {u.passkey_count} · Session v{u.token_version}
                        </div>
                      </div>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
                        <button
                          type="button"
                          className="bp-pill bp-pill-ghost"
                          disabled={busyUserId === u.id}
                          onClick={() => void updateAdminUser(u.id, { role: u.role === 'admin' ? 'user' : 'admin' })}
                        >
                          {u.role === 'admin' ? 'Make user' : 'Make admin'}
                        </button>
                        <button
                          type="button"
                          className="bp-pill bp-pill-ghost"
                          disabled={busyUserId === u.id}
                          onClick={() => void updateAdminUser(u.id, { is_active: !u.is_active })}
                        >
                          {u.is_active ? 'Disable' : 'Enable'}
                        </button>
                        <button
                          type="button"
                          className="bp-pill bp-pill-ghost"
                          disabled={busyUserId === u.id}
                          onClick={() => void updateAdminUser(u.id, { revoke_sessions: true })}
                        >
                          Revoke sessions
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : loading ? (
            <p className="bp-muted" style={{ marginTop: '1rem' }}>
              Loading settings…
            </p>
          ) : (
            <form className="bp-list" style={{ marginTop: '1rem' }} onSubmit={handleSave}>
              {settingsData ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
                  <span className="bp-tag">Host: {settingsData.seedbox_host || '—'}</span>
                  <span className="bp-tag">Prowlarr: {settingsData.prowlarr_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">Radarr: {settingsData.radarr_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">Sonarr: {settingsData.sonarr_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">Whisparr: {settingsData.whisparr_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">qBit: {settingsData.qbittorrent_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">Gemini: {settingsData.gemini_api_key_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">GitHub: {settingsData.github_token_configured ? 'OK' : 'Missing'}</span>
                  <span className="bp-tag">Sentry: {settingsData.sentry_configured ? 'OK' : 'Off'}</span>
                </div>
              ) : null}

              <div className="bp-grid-2">
                <label>
                  <span className="bp-kicker">AI provider</span>
                  <input
                    type="text"
                    className="bp-input"
                    style={{ marginTop: '0.35rem' }}
                    placeholder="gemini / github"
                    value={aiProvider}
                    onChange={(e) => setAiProvider(e.target.value)}
                  />
                </label>
                {SECRET_FIELDS.map((field) => (
                  <label key={field.key}>
                    <span className="bp-kicker">{field.label}</span>
                    <input
                      type={field.type ?? 'password'}
                      className="bp-input"
                      style={{ marginTop: '0.35rem' }}
                      placeholder="Leave blank to keep"
                      value={secrets[field.key] || ''}
                      onChange={(e) => setSecrets((prev) => ({ ...prev, [field.key]: e.target.value }))}
                    />
                  </label>
                ))}
              </div>

              <div className="bp-row">
                <span className="bp-muted">
                  Only non-empty fields are updated.
                </span>
                <button type="submit" className="bp-pill bp-pill-solid" disabled={saving}>
                  {saving ? 'Saving…' : 'Save Settings'}
                </button>
              </div>
            </form>
          )}
        </>
      )}
    </Modal>
  );
}

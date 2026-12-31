import { useMemo, useRef, useState } from 'react';
import { useMaintenanceRunCleanupMutation, useQueueActionMutation } from '@/app/api';
import { useStaggerIn } from '@/motion/useStaggerIn';
import { ApiError, apiFetch } from '@/lib/api';
import { AlertIcon, HardDriveIcon, RefreshIcon, SparklesIcon, TableIcon, TrashIcon, VirtualDataTable, type DataColumn } from '@/components/ui';
import type { MaintenanceReport, TelemetryResponse } from '@/types/api';
import { groupArrWarnings } from './maintenance';

interface MaintenanceViewProps {
  report: MaintenanceReport | null;
  loading: boolean;
  telemetry?: TelemetryResponse | null;
  onRefresh: (force?: boolean) => void;
}

interface AiTriageResult {
  summary?: string;
  diagnosis?: string;
  severity?: string;
  recommendations?: string[];
  actions?: string[];
  [key: string]: unknown;
}

interface MaintenanceIssueRow {
  id: string;
  kind: 'Stalled' | '*arr warning' | 'Indexer' | 'Duplicate' | 'Heavy file';
  service: string;
  title: string;
  detail: string;
  metric: number | null;
  metricLabel: string;
  torrentHash?: string;
  arrWarning?: NonNullable<MaintenanceReport['arr_warnings']>[number];
}

export default function MaintenanceView({
  report,
  loading,
  telemetry,
  onRefresh,
}: MaintenanceViewProps) {
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [triageLoading, setTriageLoading] = useState(false);
  const [triageResult, setTriageResult] = useState<AiTriageResult | string | null>(null);
  const [expandedWarningGroups, setExpandedWarningGroups] = useState<Record<string, boolean>>({});
  const [tableView, setTableView] = useState(false);
  const [queueAction] = useQueueActionMutation();
  const [runMaintenanceCleanup] = useMaintenanceRunCleanupMutation();
  const rootRef = useRef<HTMLElement | null>(null);
  useStaggerIn(rootRef, '.bp-card', [report, triageResult]);

  async function removeStalledTorrent(hash: string) {
    setBusyKey(`torrent:${hash}`);
    setError(null);
    setStatusMessage(null);
    try {
      await queueAction({
        hashes: [hash],
        action: 'delete',
        delete_files: false,
      }).unwrap();
      setStatusMessage('Removed stalled torrent from queue.');
      onRefresh(true);
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : 'Failed to remove stalled torrent.';
      setError(msg);
    } finally {
      setBusyKey(null);
    }
  }

  async function blacklistAndResearch(warning: NonNullable<MaintenanceReport['arr_warnings']>[number]) {
    if (!warning.queue_id) return;
    const key = `arr:${warning.service}:${warning.queue_id}`;
    setBusyKey(key);
    setError(null);
    setStatusMessage(null);
    try {
      const res = (await runMaintenanceCleanup({
        path: '/api/maintenance/blacklist-research',
        body: {
          service: warning.service,
          queue_id: warning.queue_id,
          remove_from_client: true,
          blocklist: true,
          search_again: true,
          media_id: warning.media_id ?? null,
          episode_ids: warning.episode_ids ?? null,
        },
      }).unwrap()) as { message?: string };
      setStatusMessage(res?.message || `Blocklisted and triggered replacement search on ${warning.service}.`);
      onRefresh(true);
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : 'Blacklist & re-search failed.';
      setError(msg);
    } finally {
      setBusyKey(null);
    }
  }

  async function runAiTriage() {
    setTriageLoading(true);
    setError(null);
    try {
      const res = await apiFetch<AiTriageResult | string>('/api/maintenance/ai-triage', {
        method: 'POST',
        body: JSON.stringify({ report }),
      });
      setTriageResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'AI Triage request failed.');
    } finally {
      setTriageLoading(false);
    }
  }

  const stalled = report?.stalled_torrents ?? [];
  const arrWarnings = report?.arr_warnings ?? [];
  const warningGroups = useMemo(
    () => groupArrWarnings(report?.arr_warnings ?? []),
    [report?.arr_warnings],
  );
  const indexerIssues = report?.indexer_issues ?? [];
  const duplicates = report?.duplicates ?? [];
  const heavyFiles = report?.heavy_files ?? [];
  const services = telemetry?.services ?? [];
  const healthyCount = services.filter((s) => s.connected).length;

  const issueRows = useMemo<MaintenanceIssueRow[]>(() => {
    const out: MaintenanceIssueRow[] = [];
    for (const t of report?.stalled_torrents ?? []) {
      out.push({
        id: `stalled:${t.hash}`,
        kind: 'Stalled',
        service: 'qBittorrent',
        title: t.name,
        detail: t.state || 'stalled',
        metric: typeof t.age_hours === 'number' ? t.age_hours : null,
        metricLabel: typeof t.age_hours === 'number' ? `${t.age_hours.toFixed(1)}h` : '—',
        torrentHash: t.hash,
      });
    }
    for (const [idx, w] of (report?.arr_warnings ?? []).entries()) {
      out.push({
        id: `arr:${w.service}:${w.queue_id ?? idx}`,
        kind: '*arr warning',
        service: w.service,
        title: w.title,
        detail: w.message || '',
        metric: null,
        metricLabel: '—',
        arrWarning: w,
      });
    }
    for (const [idx, iss] of (report?.indexer_issues ?? []).entries()) {
      out.push({
        id: `idx:${iss.name}-${idx}`,
        kind: 'Indexer',
        service: 'Prowlarr',
        title: iss.name,
        detail: iss.message || '',
        metric: null,
        metricLabel: '—',
      });
    }
    for (const [idx, dup] of (report?.duplicates ?? []).entries()) {
      out.push({
        id: `dup:${dup.title}-${idx}`,
        kind: 'Duplicate',
        service: 'Library',
        title: dup.title,
        detail: `${dup.count} copies`,
        metric: dup.count,
        metricLabel: `${dup.count}x`,
      });
    }
    for (const [idx, hf] of (report?.heavy_files ?? []).entries()) {
      out.push({
        id: `heavy:${hf.name}-${idx}`,
        kind: 'Heavy file',
        service: 'Storage',
        title: hf.name,
        detail: hf.size_formatted || '',
        metric: null,
        metricLabel: hf.size_formatted || '—',
      });
    }
    return out;
  }, [report]);

  const issueColumns = useMemo<DataColumn<MaintenanceIssueRow>[]>(
    () => [
      {
        id: 'title',
        label: 'Item',
        primary: true,
        hideable: false,
        width: 'minmax(220px, 2.2fr)',
        accessor: (r) => `${r.title} ${r.detail}`,
        render: (r) => (
          <div>
            <p className="ws-maint-item-title">{r.title}</p>
            {r.detail ? <p className="ws-maint-item-sub">{r.detail}</p> : null}
          </div>
        ),
      },
      {
        id: 'kind',
        label: 'Type',
        width: '130px',
        accessor: (r) => r.kind,
        filterKind: 'select',
        render: (r) => (
          <span
            className={`ws-detail-badge${
              r.kind === 'Stalled' || r.kind === '*arr warning' || r.kind === 'Indexer'
                ? ' is-accent is-problem'
                : ''
            }`}
          >
            {r.kind}
          </span>
        ),
      },
      {
        id: 'service',
        label: 'Service',
        width: '120px',
        accessor: (r) => r.service,
        filterKind: 'select',
        render: (r) => r.service,
      },
      {
        id: 'metric',
        label: 'Value',
        width: '100px',
        numeric: true,
        accessor: (r) => r.metricLabel,
        sortValue: (r) => r.metric,
        render: (r) => r.metricLabel,
      },
      {
        id: 'actions',
        label: 'Action',
        isActions: true,
        hideable: false,
        sortable: false,
        width: '180px',
        render: (r) => {
          if (r.torrentHash) {
            const busy = busyKey === `torrent:${r.torrentHash}`;
            return (
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={busy}
                onClick={() => void removeStalledTorrent(r.torrentHash!)}
              >
                <TrashIcon />
                <span>{busy ? 'Removing…' : 'Remove'}</span>
              </button>
            );
          }
          if (r.arrWarning?.queue_id) {
            const key = `arr:${r.arrWarning.service}:${r.arrWarning.queue_id}`;
            const busy = busyKey === key;
            return (
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={busy}
                onClick={() => void blacklistAndResearch(r.arrWarning!)}
              >
                {busy ? 'Processing…' : 'Blacklist & Re-search'}
              </button>
            );
          }
          return null;
        },
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [busyKey],
  );

  function toggleWarningGroup(key: string) {
    setExpandedWarningGroups((prev) => ({ ...prev, [key]: !prev[key] }));
  }

  return (
    <section ref={rootRef} className="bp-container" aria-label="Maintenance Watchdog">
      <header className="ws-page-head">
        <div>
          <nav className="ws-breadcrumb" aria-label="Breadcrumb">
            <span>Muuvies</span>
            <span aria-hidden="true">/</span>
            <span>Maintenance</span>
          </nav>
          <h1 className="ws-page-heading">System Health &amp; Maintenance</h1>
        </div>
        <div className="bp-nav-actions">
          {services.length > 0 && (
            <span className="ws-live-pill" role="status">
              <span
                className={`ws-sb-health-dot${healthyCount < services.length ? ' is-warn' : ''}`}
                aria-hidden="true"
              />
              <span>
                {healthyCount} / {services.length} Services online
              </span>
            </span>
          )}
          {report && report.issue_count > 0 ? (
            <span className="ws-dl-pill is-active" role="status">
              {report.issue_count} {report.issue_count === 1 ? 'issue' : 'issues'}
            </span>
          ) : null}
          <button
            type="button"
            className={`bp-pill ${tableView ? 'bp-pill-active' : 'bp-pill-ghost'}`}
            aria-pressed={tableView}
            onClick={() => setTableView((v) => !v)}
          >
            <TableIcon />
            <span>{tableView ? 'Cards' : `Table (${issueRows.length})`}</span>
          </button>
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            onClick={runAiTriage}
            disabled={triageLoading || loading}
          >
            <SparklesIcon />
            <span>{triageLoading ? 'Analyzing…' : 'AI triage'}</span>
          </button>
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            onClick={() => onRefresh(false)}
            disabled={loading}
          >
            <RefreshIcon />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            className="bp-pill bp-pill-accent"
            onClick={() => onRefresh(true)}
            disabled={loading}
          >
            {loading ? 'Scanning…' : 'Force rescan'}
          </button>
        </div>
      </header>

      {error ? (
        <div className="bp-alert" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      {statusMessage ? (
        <div className="bp-card" style={{ borderColor: 'var(--bp-ok)', marginBottom: 16 }}>
          <p style={{ margin: 0 }}>{statusMessage}</p>
        </div>
      ) : null}

      {triageResult ? (
        <div className="bp-card ws-maint-triage">
          <div className="bp-row">
            <p className="bp-kicker">AI triage plan</p>
            <button type="button" className="bp-pill bp-pill-ghost" onClick={() => setTriageResult(null)}>
              Dismiss
            </button>
          </div>
          {typeof triageResult === 'string' ? (
            <div className="ws-maint-triage-body">
              <p>{triageResult}</p>
            </div>
          ) : (
            <div className="ws-maint-triage-body">
              {triageResult.severity ? <span className="ws-detail-badge">{String(triageResult.severity)}</span> : null}
              {triageResult.summary || triageResult.diagnosis ? (
                <p>{String(triageResult.summary || triageResult.diagnosis)}</p>
              ) : null}
              {Array.isArray(triageResult.recommendations) && triageResult.recommendations.length > 0 ? (
                <ul>
                  {triageResult.recommendations.map((rec, idx) => (
                    <li key={idx}>{rec}</li>
                  ))}
                </ul>
              ) : null}
              {Array.isArray(triageResult.actions) && triageResult.actions.length > 0 ? (
                <ul>
                  {triageResult.actions.map((act, idx) => (
                    <li key={idx}>{typeof act === 'string' ? act : JSON.stringify(act)}</li>
                  ))}
                </ul>
              ) : null}
              {!triageResult.summary &&
              !triageResult.diagnosis &&
              !triageResult.recommendations &&
              !triageResult.actions ? (
                <pre>{JSON.stringify(triageResult, null, 2)}</pre>
              ) : null}
            </div>
          )}
        </div>
      ) : null}

      {loading && !report ? (
        <div className="bp-card" style={{ marginBottom: 16 }}>
          <p className="bp-muted" style={{ margin: 0 }}>
            Running maintenance diagnostics…
          </p>
        </div>
      ) : null}

      {tableView ? (
        <VirtualDataTable<MaintenanceIssueRow>
          rows={issueRows}
          getRowKey={(r) => r.id}
          ariaLabel="Maintenance issues table"
          storageKey="booth_vdt_cols_maintenance"
          searchPlaceholder="Filter issues, warnings, services…"
          emptyMessage="No issues detected."
          columns={issueColumns}
        />
      ) : (
        <div className="ws-maint-grid">
        {/* Column 1: Storage Pool & Heavy Files */}
        <div className="bp-card ws-maint-col">
          <div className="ws-maint-col-head">
            <div>
              <h2 className="ws-maint-col-title">Media Storage Pool</h2>
              <p className="ws-maint-col-sub">{telemetry?.seedbox_host || 'Seedbox volume'}</p>
            </div>
            <HardDriveIcon />
          </div>

          <div className="ws-maint-metrics">
            <div className="ws-maint-metric-row">
              <span className="ws-maint-metric-label">Disk free</span>
              <span className="ws-maint-metric-val">{report?.disk_free_formatted || telemetry?.free_disk_space_formatted || '—'}</span>
            </div>
            <div className="ws-maint-metric-row">
              <span className="ws-maint-metric-label">Reclaimable</span>
              <span className="ws-maint-metric-val">
                {typeof report?.reclaimable_gb === 'number' ? `${report.reclaimable_gb.toFixed(1)} GB` : '—'}
              </span>
            </div>
            <div className="ws-maint-metric-row">
              <span className="ws-maint-metric-label">Seeding locked</span>
              <span className="ws-maint-metric-val">
                {typeof report?.seeding_locked_gb === 'number' ? `${report.seeding_locked_gb.toFixed(1)} GB` : '—'}
              </span>
            </div>
          </div>

          {report?.low_disk_space ? (
            <span className="ws-detail-badge is-accent is-problem">Low Disk Space</span>
          ) : null}

          {heavyFiles.length > 0 && (
            <div className="ws-maint-list">
              <p className="bp-kicker" style={{ marginBottom: 6 }}>
                Heavy files ({heavyFiles.length})
              </p>
              {heavyFiles.map((hf, idx) => (
                <div key={`${hf.name}-${idx}`} className="ws-maint-item">
                  <span className="ws-maint-item-title">{hf.name}</span>
                  {hf.size_formatted ? <span className="ws-detail-badge">{hf.size_formatted}</span> : null}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Column 2: Services & Indexer Status */}
        <div className="bp-card ws-maint-col">
          <div className="ws-maint-col-head">
            <div>
              <h2 className="ws-maint-col-title">Services &amp; Indexers</h2>
              <p className="ws-maint-col-sub">
                {!report
                  ? loading
                    ? 'Scanning indexers…'
                    : 'Diagnostics pending'
                  : indexerIssues.length === 0
                    ? 'All indexers healthy'
                    : `${indexerIssues.length} indexer warning(s)`}
              </p>
            </div>
            {report ? (
              <span className={`ws-dl-pill${indexerIssues.length > 0 ? ' is-active' : ''}`}>
                {indexerIssues.length === 0
                  ? 'All clear'
                  : `${indexerIssues.length} ${indexerIssues.length === 1 ? 'warning' : 'warnings'}`}
              </span>
            ) : null}
          </div>

          {services.length > 0 && (
            <div className="ws-maint-list">
              {services.map((svc) => (
                <div key={svc.name} className="ws-maint-item">
                  <div className="ws-maint-item-main">
                    <p className="ws-maint-item-title">{svc.name}</p>
                    {svc.latency_ms != null ? (
                      <p className="ws-maint-item-sub">
                        {svc.latency_ms} ms{svc.version ? ` · v${svc.version}` : ''}
                      </p>
                    ) : null}
                  </div>
                  <span className={`ws-detail-badge${svc.connected ? ' is-ok' : ' is-accent is-problem'}`}>
                    {svc.connected ? 'Healthy' : 'Offline'}
                  </span>
                </div>
              ))}
            </div>
          )}

          {indexerIssues.length > 0 && (
            <div className="ws-maint-list">
              <p className="bp-kicker" style={{ marginBottom: 6 }}>
                Indexer issues ({indexerIssues.length})
              </p>
              {indexerIssues.map((iss, idx) => (
                <div key={`${iss.name}-${idx}`} className="ws-maint-item">
                  <div className="ws-maint-item-main">
                    <p className="ws-maint-item-title">{iss.name}</p>
                    {iss.message ? <p className="ws-maint-item-sub">{iss.message}</p> : null}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Column 3: Stalled Torrents, *arr Warnings & Duplicates */}
        <div className="bp-card ws-maint-col">
          <div className="ws-maint-col-head">
            <div>
              <h2 className="ws-maint-col-title">Queue &amp; Cleanup</h2>
              <p className="ws-maint-col-sub">
                {stalled.length} stalled · {arrWarnings.length} *arr · {duplicates.length} dupes
              </p>
            </div>
            <AlertIcon />
          </div>

          {report && stalled.length === 0 && arrWarnings.length === 0 && duplicates.length === 0 ? (
            <p className="bp-muted" style={{ margin: 0 }}>
              No stalled torrents, *arr warnings, or duplicates detected.
            </p>
          ) : null}

          {stalled.length > 0 && (
            <div className="ws-maint-list">
              <p className="bp-kicker" style={{ marginBottom: 6 }}>
                Stalled torrents ({stalled.length})
              </p>
              {stalled.map((t) => {
                const isBusy = busyKey === `torrent:${t.hash}`;
                return (
                  <div key={t.hash} className="ws-maint-item">
                    <div className="ws-maint-item-main">
                      <p className="ws-maint-item-title">{t.name}</p>
                      <p className="ws-maint-item-sub">
                        {t.state || 'stalled'}
                        {typeof t.age_hours === 'number' ? ` · ${t.age_hours.toFixed(1)}h` : ''}
                      </p>
                    </div>
                    <button
                      type="button"
                      className="bp-pill bp-pill-ghost"
                      disabled={isBusy}
                      onClick={() => removeStalledTorrent(t.hash)}
                    >
                      <TrashIcon />
                      <span>{isBusy ? 'Removing…' : 'Remove'}</span>
                    </button>
                  </div>
                );
              })}
            </div>
          )}

          {warningGroups.length > 0 && (
            <div className="ws-maint-list">
              <p className="bp-kicker" style={{ marginBottom: 6 }}>
                *arr warnings ({arrWarnings.length})
              </p>
              {warningGroups.map((group) => {
                if (group.items.length === 1) {
                  const w = group.items[0];
                  const key = `arr:${w.service}:${w.queue_id ?? group.key}`;
                  const isBusy = busyKey === key;
                  return (
                    <div key={key} className="ws-maint-item">
                      <div className="ws-maint-item-main">
                        <span className="ws-detail-badge" style={{ marginBottom: 4 }}>
                          {w.service}
                        </span>
                        <p className="ws-maint-item-title">{w.title}</p>
                        {w.message ? <p className="ws-maint-item-sub">{w.message}</p> : null}
                      </div>
                      {w.queue_id ? (
                        <button
                          type="button"
                          className="bp-pill bp-pill-ghost"
                          disabled={isBusy}
                          onClick={() => blacklistAndResearch(w)}
                        >
                          {isBusy ? 'Processing…' : 'Blacklist & Re-search'}
                        </button>
                      ) : null}
                    </div>
                  );
                }

                const isExpanded = Boolean(expandedWarningGroups[group.key]);
                return (
                  <div key={group.key} className="ws-maint-group">
                    <button
                      type="button"
                      className="ws-maint-group-toggle"
                      aria-expanded={isExpanded}
                      onClick={() => toggleWarningGroup(group.key)}
                    >
                      <div className="ws-maint-item-main">
                        <span className="ws-detail-badge" style={{ marginBottom: 4 }}>
                          {group.service}
                        </span>
                        <p className="ws-maint-item-title">{group.message}</p>
                        <p className="ws-maint-item-sub">
                          {isExpanded ? 'Hide items' : `Show ${group.items.length} items`}
                        </p>
                      </div>
                      <span className="ws-dl-pill is-active">{group.items.length}</span>
                    </button>
                    {isExpanded ? (
                      <div className="ws-maint-group-items">
                        {group.items.map((w, idx) => {
                          const key = `arr:${w.service}:${w.queue_id ?? `${group.key}-${idx}`}`;
                          const isBusy = busyKey === key;
                          return (
                            <div key={key} className="ws-maint-item">
                              <div className="ws-maint-item-main">
                                <p className="ws-maint-item-title">{w.title}</p>
                              </div>
                              {w.queue_id ? (
                                <button
                                  type="button"
                                  className="bp-pill bp-pill-ghost"
                                  disabled={isBusy}
                                  onClick={() => blacklistAndResearch(w)}
                                >
                                  {isBusy ? 'Processing…' : 'Blacklist & Re-search'}
                                </button>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}

          {duplicates.length > 0 && (
            <div className="ws-maint-list">
              <p className="bp-kicker" style={{ marginBottom: 6 }}>
                Duplicates ({duplicates.length})
              </p>
              {duplicates.map((dup, idx) => (
                <div key={`${dup.title}-${idx}`} className="ws-maint-item">
                  <span className="ws-maint-item-title">{dup.title}</span>
                  <span className="ws-detail-badge">{dup.count}x</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
      )}
    </section>
  );
}

import type {
  AdminAuditItem,
  GrabHistoryItem,
  QueueTorrentItem,
  TelemetryResponse,
} from '@/types/api';

export type ActivityFilter = 'all' | 'snatches' | 'transfers' | 'system';

export interface ActivityEvent {
  id: string;
  kind: Exclude<ActivityFilter, 'all'>;
  initials: string;
  accent?: boolean;
  actor: string;
  action: string;
  detail: string;
  meta: string;
  timestampMs: number;
  isAdult?: boolean;
  source?: 'transition' | 'grab' | 'audit';
}

export type TorrentStateBucket =
  | 'completed'
  | 'downloading'
  | 'stalled'
  | 'paused'
  | 'queued'
  | 'checking'
  | 'moving'
  | 'error'
  | 'other';

export interface TrackedTorrent {
  hash: string;
  name: string;
  category: string;
  sizeFormatted: string;
  bucket: TorrentStateBucket;
  progress: number;
  isAdult: boolean;
}

export interface ActivityTrackerState {
  telemetryInitialized: boolean;
  services: Record<string, boolean>;
  queueInitialized: boolean;
  torrents: Record<string, TrackedTorrent>;
  vaultInitialized: boolean;
  vaultUnlocked: boolean;
  suppressNextQueueAdds: boolean;
  events: ActivityEvent[];
  seq: number;
}

export interface ReconcileResult {
  state: ActivityTrackerState;
  emitted: ActivityEvent[];
}

const MAX_LIVE_EVENTS = 100;
const GRAB_AUDIT_DEDUPE_WINDOW_MS = 15_000;
const VAULT_AUDIT_DEDUPE_WINDOW_MS = 15_000;

const XXX_TOKEN_RE = /(?<![a-z0-9])xxx(?![a-z0-9])/i;
const ADULT_CATEGORY_WORDS = ['xxx', 'porn', 'whisparr'];
const ADULT_SETTING_KEYS = new Set(['vault_pin', 'whisparr_api_key', 'whisparr_url']);

const QBIT_STATE_LABELS: Record<string, string> = {
  stalledup: 'Seeding',
  uploading: 'Seeding',
  forcedup: 'Seeding',
  stoppedup: 'Paused (complete)',
  pausedup: 'Paused (complete)',
  queuedup: 'Queued',
  checkingup: 'Checking',
  checkingdl: 'Checking',
  checkingresumedata: 'Checking',
  downloading: 'Downloading',
  forceddl: 'Downloading',
  metadl: 'Downloading',
  allocating: 'Downloading',
  stalleddl: 'Stalled',
  pauseddl: 'Paused',
  stoppeddl: 'Paused',
  paused: 'Paused',
  stopped: 'Paused',
  queueddl: 'Queued',
  moving: 'Moving',
  error: 'Error',
  missingfiles: 'Error',
};

const COMPLETED_RAW_STATES = new Set([
  'stalledup',
  'uploading',
  'forcedup',
  'stoppedup',
  'pausedup',
  'queuedup',
]);

const DOWNLOADING_RAW_STATES = new Set(['downloading', 'forceddl', 'metadl', 'allocating']);
const CHECKING_RAW_STATES = new Set(['checkingup', 'checkingdl', 'checkingresumedata']);
const PAUSED_DL_RAW_STATES = new Set(['pauseddl', 'stoppeddl', 'paused', 'stopped']);
const ERROR_RAW_STATES = new Set(['error', 'missingfiles']);

export function formatQbitState(rawState?: string | null): string {
  const key = (rawState || '').trim().toLowerCase();
  if (!key) return 'Active';
  const exact = QBIT_STATE_LABELS[key];
  if (exact) return exact;
  if (key.includes('error') || key.includes('missing')) return 'Error';
  if (key.includes('stalled') && key.endsWith('dl')) return 'Stalled';
  if (key.includes('stalled') && key.endsWith('up')) return 'Seeding';
  if (key.includes('check')) return 'Checking';
  if (key.includes('move') || key.includes('moving')) return 'Moving';
  if (key.includes('queue')) return 'Queued';
  if (key.includes('pause') || key.includes('stop')) {
    return key.endsWith('up') ? 'Paused (complete)' : 'Paused';
  }
  if (key.includes('download') || key.includes('meta')) return 'Downloading';
  if (key.includes('upload') || key.includes('seed')) return 'Seeding';
  return 'Active';
}

export function normalizeProgressPct(raw?: number | null): number {
  const num = Number(raw ?? 0);
  if (!Number.isFinite(num)) return 0;
  const clamped = Math.max(0, Math.min(100, num));
  return Math.round(clamped * 10) / 10;
}

export function classifyQbitState(
  rawState?: string | null,
  progress?: number | null,
): TorrentStateBucket {
  const key = (rawState || '').trim().toLowerCase();
  const pct = normalizeProgressPct(progress);

  if (ERROR_RAW_STATES.has(key) || key.includes('error') || key.includes('missing')) {
    return 'error';
  }
  if (key === 'stalleddl') return 'stalled';
  if (CHECKING_RAW_STATES.has(key) || key.includes('check')) return 'checking';
  if (key === 'moving') return 'moving';
  if (COMPLETED_RAW_STATES.has(key)) return 'completed';
  if (DOWNLOADING_RAW_STATES.has(key)) {
    return pct >= 100 ? 'completed' : 'downloading';
  }
  if (PAUSED_DL_RAW_STATES.has(key)) {
    return pct >= 100 ? 'completed' : 'paused';
  }
  if (key === 'queueddl') return 'queued';
  return pct >= 100 ? 'completed' : 'other';
}

export function getInitials(name?: string | null, fallback = 'MV'): string {
  const clean = (name || '').trim();
  if (!clean) return fallback;
  const parts = clean.split(/[\s_.-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return clean.slice(0, 2).toUpperCase();
}

export function formatRelativeTime(timestampMs: number, nowMs = Date.now()): string {
  if (!Number.isFinite(timestampMs) || timestampMs <= 0) return 'now';
  const diffSec = Math.max(0, Math.floor((nowMs - timestampMs) / 1000));
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDays = Math.floor(diffHr / 24);
  return `${diffDays}d ago`;
}

export function parseIsoMs(raw?: string | null): number {
  if (!raw) return 0;
  const ms = Date.parse(raw);
  return Number.isFinite(ms) ? ms : 0;
}

export function isAdultCategory(category?: string | null): boolean {
  const cat = (category || '').trim().toLowerCase();
  if (!cat) return false;
  if (cat.startsWith('adult')) return true;
  return ADULT_CATEGORY_WORDS.some((word) => cat.includes(word));
}

export function isAdultTorrentItem(item: Pick<QueueTorrentItem, 'name' | 'category'>): boolean {
  if (isAdultCategory(item.category)) return true;
  return XXX_TOKEN_RE.test(item.name || '');
}

export function isAdultGrabItem(
  entry: Pick<GrabHistoryItem, 'title' | 'category' | 'target'>,
): boolean {
  if (isAdultCategory(entry.category)) return true;
  if ((entry.target || '').trim().toLowerCase() === 'whisparr') return true;
  return XXX_TOKEN_RE.test(entry.title || '');
}

export function parseAuditDetailFields(detail?: string | null): Record<string, string> {
  const out: Record<string, string> = {};
  const raw = (detail || '').trim();
  if (!raw) return out;
  for (const token of raw.split(/\s+/)) {
    const eq = token.indexOf('=');
    if (eq <= 0) continue;
    const key = token.slice(0, eq).trim().toLowerCase();
    const val = token.slice(eq + 1).trim();
    if (key) out[key] = val;
  }
  return out;
}

export function isAdultAuditItem(item: Pick<AdminAuditItem, 'event' | 'detail'>): boolean {
  const eventName = (item.event || '').trim().toLowerCase();
  if (eventName.startsWith('vault_')) return true;

  const fields = parseAuditDetailFields(item.detail);
  if (isAdultCategory(fields.category) || isAdultCategory(fields.service) || isAdultCategory(fields.target)) {
    return true;
  }
  if (eventName === 'settings_updated' && fields.keys) {
    const keys = fields.keys.split(',').map((k) => k.trim().toLowerCase());
    if (keys.some((k) => ADULT_SETTING_KEYS.has(k) || k.includes('whisparr') || k.includes('vault'))) {
      return true;
    }
  }
  const detailLower = (item.detail || '').toLowerCase();
  return detailLower.includes('whisparr') || detailLower.includes('adult vault');
}

export function createActivityTrackerState(initialVaultUnlocked = false): ActivityTrackerState {
  return {
    telemetryInitialized: false,
    services: {},
    queueInitialized: false,
    torrents: {},
    vaultInitialized: false,
    vaultUnlocked: initialVaultUnlocked,
    suppressNextQueueAdds: false,
    events: [],
    seq: 0,
  };
}

export function scrubAdultTrackerState(state: ActivityTrackerState): ActivityTrackerState {
  const cleanTorrents: Record<string, TrackedTorrent> = {};
  for (const [hash, item] of Object.entries(state.torrents)) {
    if (!item.isAdult) {
      cleanTorrents[hash] = item;
    }
  }
  const cleanEvents = state.events.filter((ev) => !ev.isAdult);
  return {
    ...state,
    torrents: cleanTorrents,
    events: cleanEvents,
    suppressNextQueueAdds: false,
  };
}

function appendEvents(
  existing: ActivityEvent[],
  emitted: ActivityEvent[],
): ActivityEvent[] {
  if (emitted.length === 0) return existing;
  return [...emitted, ...existing].slice(0, MAX_LIVE_EVENTS);
}

function formatServiceProbeDetail(svc: {
  connected: boolean;
  latency_ms?: number | null;
  status_code?: number | null;
  version?: string | null;
}): string {
  if (svc.latency_ms != null) {
    return `${svc.latency_ms} ms${svc.version ? ` · v${svc.version}` : ''}`;
  }
  if (svc.status_code) {
    return `HTTP ${svc.status_code}`;
  }
  return svc.connected ? 'Responding normally' : 'Check service configuration';
}

export function reconcileTelemetry(
  state: ActivityTrackerState,
  telemetry: TelemetryResponse | null,
  nowMs = Date.now(),
): ReconcileResult {
  if (!telemetry) {
    return { state, emitted: [] };
  }

  const services = telemetry.services ?? [];
  const nextServices: Record<string, boolean> = { ...state.services };
  const emitted: ActivityEvent[] = [];
  let seq = state.seq;

  for (const svc of services) {
    const nextConnected = Boolean(svc.connected);
    const prevConnected = state.services[svc.name];
    nextServices[svc.name] = nextConnected;

    if (!state.telemetryInitialized || prevConnected === undefined) {
      // Initial baseline: stay quiet for healthy services; only surface an active outage once.
      if (!nextConnected) {
        seq += 1;
        emitted.push({
          id: `svc-down-${svc.name}-${seq}`,
          kind: 'system',
          initials: '!',
          accent: true,
          actor: svc.name,
          action: 'service down',
          detail: formatServiceProbeDetail(svc),
          meta: 'offline · Service probe',
          timestampMs: nowMs,
          source: 'transition',
        });
      }
      continue;
    }

    if (prevConnected && !nextConnected) {
      seq += 1;
      emitted.push({
        id: `svc-down-${svc.name}-${seq}`,
        kind: 'system',
        initials: '!',
        accent: true,
        actor: svc.name,
        action: 'service down',
        detail: formatServiceProbeDetail(svc),
        meta: 'offline · Service probe',
        timestampMs: nowMs,
        source: 'transition',
      });
    } else if (!prevConnected && nextConnected) {
      seq += 1;
      emitted.push({
        id: `svc-up-${svc.name}-${seq}`,
        kind: 'system',
        initials: 'OK',
        accent: false,
        actor: svc.name,
        action: 'service recovered',
        detail: formatServiceProbeDetail(svc),
        meta: 'online · Service probe',
        timestampMs: nowMs,
        source: 'transition',
      });
    }
  }

  return {
    emitted,
    state: {
      ...state,
      telemetryInitialized: true,
      services: nextServices,
      events: appendEvents(state.events, emitted),
      seq,
    },
  };
}

export function reconcileQueue(
  state: ActivityTrackerState,
  queue: QueueTorrentItem[],
  opts: { vaultUnlocked: boolean; nowMs?: number },
): ReconcileResult {
  const nowMs = opts.nowMs ?? Date.now();
  const visible = opts.vaultUnlocked
    ? queue
    : queue.filter((item) => !isAdultTorrentItem(item));

  const nextTorrents: Record<string, TrackedTorrent> = {};
  const emitted: ActivityEvent[] = [];
  let seq = state.seq;

  for (const item of visible) {
    const hash = item.hash;
    if (!hash) continue;

    const bucket = classifyQbitState(item.state, item.progress);
    const progress = normalizeProgressPct(item.progress);
    const isAdult = isAdultTorrentItem(item);
    const friendlyState = formatQbitState(item.state);
    const category = item.category || 'transfer';
    const sizeFormatted = item.size_formatted || '';
    const meta = `${category}${sizeFormatted ? ` · ${sizeFormatted}` : ''}`;

    nextTorrents[hash] = {
      hash,
      name: item.name,
      category,
      sizeFormatted,
      bucket,
      progress,
      isAdult,
    };

    if (!state.queueInitialized) {
      continue;
    }

    const prev = state.torrents[hash];

    if (!prev) {
      // Skip pre-existing adult torrents appearing on the first poll after Vault unlock.
      if (state.suppressNextQueueAdds && isAdult) {
        continue;
      }

      if (bucket === 'error') {
        seq += 1;
        emitted.push({
          id: `tx-err-${hash}-${seq}`,
          kind: 'transfers',
          initials: '!',
          accent: true,
          actor: 'qBittorrent',
          action: `transfer error · ${friendlyState}`,
          detail: item.name,
          meta,
          timestampMs: nowMs,
          isAdult,
          source: 'transition',
        });
      } else if (bucket === 'stalled') {
        seq += 1;
        emitted.push({
          id: `tx-stalled-${hash}-${seq}`,
          kind: 'transfers',
          initials: '!',
          accent: true,
          actor: 'qBittorrent',
          action: `download stalled · ${friendlyState}`,
          detail: item.name,
          meta,
          timestampMs: nowMs,
          isAdult,
          source: 'transition',
        });
      } else if (
        bucket === 'downloading' ||
        bucket === 'queued' ||
        bucket === 'checking' ||
        bucket === 'moving'
      ) {
        seq += 1;
        emitted.push({
          id: `tx-start-${hash}-${seq}`,
          kind: 'transfers',
          initials: 'DL',
          accent: false,
          actor: 'qBittorrent',
          action: `download started · ${friendlyState}`,
          detail: item.name,
          meta,
          timestampMs: nowMs,
          isAdult,
          source: 'transition',
        });
      }
      continue;
    }

    // Meaningful transitions for an already-tracked torrent
    if (prev.bucket !== 'completed' && bucket === 'completed') {
      seq += 1;
      emitted.push({
        id: `tx-done-${hash}-${seq}`,
        kind: 'transfers',
        initials: 'OK',
        accent: false,
        actor: 'qBittorrent',
        action: `download completed · ${friendlyState}`,
        detail: item.name,
        meta,
        timestampMs: nowMs,
        isAdult,
        source: 'transition',
      });
    } else if (prev.bucket !== 'error' && bucket === 'error') {
      seq += 1;
      emitted.push({
        id: `tx-err-${hash}-${seq}`,
        kind: 'transfers',
        initials: '!',
        accent: true,
        actor: 'qBittorrent',
        action: `transfer error · ${friendlyState}`,
        detail: item.name,
        meta,
        timestampMs: nowMs,
        isAdult,
        source: 'transition',
      });
    } else if (prev.bucket !== 'stalled' && bucket === 'stalled') {
      seq += 1;
      emitted.push({
        id: `tx-stalled-${hash}-${seq}`,
        kind: 'transfers',
        initials: '!',
        accent: true,
        actor: 'qBittorrent',
        action: `download stalled · ${friendlyState}`,
        detail: item.name,
        meta,
        timestampMs: nowMs,
        isAdult,
        source: 'transition',
      });
    }
  }

  return {
    emitted,
    state: {
      ...state,
      queueInitialized: true,
      suppressNextQueueAdds: false,
      torrents: nextTorrents,
      events: appendEvents(state.events, emitted),
      seq,
    },
  };
}

export function reconcileVault(
  state: ActivityTrackerState,
  vaultUnlocked: boolean,
  opts: { username?: string | null; nowMs?: number } = {},
): ReconcileResult {
  const nowMs = opts.nowMs ?? Date.now();

  if (!state.vaultInitialized) {
    return {
      emitted: [],
      state: {
        ...state,
        vaultInitialized: true,
        vaultUnlocked,
      },
    };
  }

  if (state.vaultUnlocked === vaultUnlocked) {
    return { state, emitted: [] };
  }

  if (!vaultUnlocked) {
    // Vault locked or expired: scrub all adult/vault entries immediately for stealth.
    const scrubbed = scrubAdultTrackerState(state);
    return {
      emitted: [],
      state: {
        ...scrubbed,
        vaultUnlocked: false,
      },
    };
  }

  // Vault unlocked: emit a live session event and prevent pre-existing adult torrents from
  // firing fake "download started" events on the next queue poll.
  const actorLabel = (opts.username || 'member').trim() || 'member';
  const seq = state.seq + 1;
  const event: ActivityEvent = {
    id: `sys-vault-unlock-${seq}`,
    kind: 'system',
    initials: getInitials(opts.username, 'VL'),
    accent: true,
    actor: actorLabel,
    action: 'vault unlocked',
    detail: 'Private catalog access active for this session',
    meta: 'Vault',
    timestampMs: nowMs,
    isAdult: true,
    source: 'transition',
  };

  return {
    emitted: [event],
    state: {
      ...state,
      vaultUnlocked: true,
      suppressNextQueueAdds: true,
      events: appendEvents(state.events, [event]),
      seq,
    },
  };
}

export function formatGrabEvent(
  entry: GrabHistoryItem,
  opts: { actorOverride?: string; nowMs?: number } = {},
): ActivityEvent {
  const ts = parseIsoMs(entry.created_at);
  const nowMs = opts.nowMs ?? Date.now();
  const isAdult = isAdultGrabItem(entry);
  const actor = opts.actorOverride?.trim() || 'Snatch';
  const targetLabel = entry.target || entry.category || 'Queue';
  const sizePart = entry.size_formatted ? ` · ${entry.size_formatted}` : '';

  return {
    id: `snatch-${entry.id}`,
    kind: 'snatches',
    initials: opts.actorOverride ? getInitials(opts.actorOverride, 'SN') : 'SN',
    accent: false,
    actor,
    action: `grabbed via ${entry.indexer || 'indexer'}`,
    detail: entry.title,
    meta: `${formatRelativeTime(ts, nowMs)} · ${targetLabel}${sizePart}`,
    timestampMs: ts,
    isAdult,
    source: 'grab',
  };
}

function titleCaseWord(raw: string): string {
  const clean = raw.trim();
  if (!clean) return '';
  return clean[0].toUpperCase() + clean.slice(1);
}

export function formatAuditEvent(
  item: AdminAuditItem,
  opts: { nowMs?: number } = {},
): ActivityEvent {
  const ts = parseIsoMs(item.created_at);
  const nowMs = opts.nowMs ?? Date.now();
  const actor = (item.username || 'System').trim() || 'System';
  const initials = item.username ? getInitials(item.username, 'AD') : 'SY';
  const fields = parseAuditDetailFields(item.detail);
  const isAdult = isAdultAuditItem(item);
  const eventName = (item.event || '').trim().toLowerCase();
  const rel = formatRelativeTime(ts, nowMs);
  const ipSuffix = item.ip_address ? ` · ${item.ip_address}` : '';

  switch (eventName) {
    case 'grab': {
      const ok = fields.ok !== 'false';
      const target = fields.target || 'queue';
      const category = fields.category || 'release';
      return {
        id: `audit-${item.id}`,
        kind: 'snatches',
        initials: ok ? initials : '!',
        accent: !ok,
        actor,
        action: ok ? `grabbed to ${target}` : `grab failed (${target})`,
        detail: `${category}${fields.target ? ` · ${fields.target}` : ''}`,
        meta: `${rel} · Audit${ipSuffix}`,
        timestampMs: ts,
        isAdult,
        source: 'audit',
      };
    }
    case 'queue_action': {
      const ok = fields.ok !== 'false';
      const verb = fields.action || 'updated';
      const count = Number(fields.count || '1');
      const plural = count === 1 ? 'torrent' : 'torrents';
      const verbPast =
        verb === 'pause'
          ? 'paused'
          : verb === 'resume'
            ? 'resumed'
            : verb === 'delete'
              ? 'deleted'
              : verb;
      const withFiles = fields.delete_files === 'true' ? ' (with files)' : '';
      return {
        id: `audit-${item.id}`,
        kind: 'transfers',
        initials: ok ? 'QA' : '!',
        accent: !ok || verb === 'delete',
        actor,
        action: ok ? `${verbPast} ${count} ${plural}${withFiles}` : `queue ${verb} failed`,
        detail: `Queue action${fields.count ? ` · ${count} ${plural}` : ''}`,
        meta: `${rel} · Audit${ipSuffix}`,
        timestampMs: ts,
        isAdult,
        source: 'audit',
      };
    }
    case 'blacklist_research': {
      const ok = fields.ok !== 'false';
      const svc = titleCaseWord(fields.service || 'arr');
      return {
        id: `audit-${item.id}`,
        kind: 'transfers',
        initials: ok ? 'AR' : '!',
        accent: !ok,
        actor,
        action: ok ? `blacklisted & re-searched in ${svc}` : `import retry failed in ${svc}`,
        detail: fields.queue_id ? `Queue item #${fields.queue_id}` : svc,
        meta: `${rel} · Audit${ipSuffix}`,
        timestampMs: ts,
        isAdult,
        source: 'audit',
      };
    }
    case 'admin_user_updated': {
      const target = fields.target || 'account';
      const summary = Object.entries(fields)
        .filter(([k]) => k !== 'target')
        .map(([k, v]) => `${k}: ${v}`)
        .join(' · ');
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: `updated user ${target}`,
        detail: summary || item.detail || 'Account permissions changed',
        meta: `${rel} · Admin${ipSuffix}`,
        timestampMs: ts,
        isAdult,
        source: 'audit',
      };
    }
    case 'settings_updated': {
      const keys = fields.keys ? fields.keys.split(',').join(', ') : item.detail;
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'updated settings',
        detail: keys || 'Configuration saved',
        meta: `${rel} · Admin${ipSuffix}`,
        timestampMs: ts,
        isAdult,
        source: 'audit',
      };
    }
    case 'vault_unlock_pin':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: true,
        actor,
        action: 'unlocked Vault (PIN)',
        detail: 'Private catalog access granted',
        meta: `${rel} · Vault${ipSuffix}`,
        timestampMs: ts,
        isAdult: true,
        source: 'audit',
      };
    case 'vault_unlock_passkey':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: true,
        actor,
        action: 'unlocked Vault (passkey)',
        detail: item.detail || 'Private catalog access granted',
        meta: `${rel} · Vault${ipSuffix}`,
        timestampMs: ts,
        isAdult: true,
        source: 'audit',
      };
    case 'vault_unlock_failed':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials: '!',
        accent: true,
        actor,
        action: 'failed Vault unlock',
        detail: fields.reason ? `Reason: ${fields.reason.replace(/_/g, ' ')}` : 'Invalid credentials',
        meta: `${rel} · Vault${ipSuffix}`,
        timestampMs: ts,
        isAdult: true,
        source: 'audit',
      };
    case 'vault_lock':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'locked Vault',
        detail: 'Private catalog session closed',
        meta: `${rel} · Vault${ipSuffix}`,
        timestampMs: ts,
        isAdult: true,
        source: 'audit',
      };
    case 'vault_expired':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'Vault session expired',
        detail: 'Private catalog access timed out',
        meta: `${rel} · Vault${ipSuffix}`,
        timestampMs: ts,
        isAdult: true,
        source: 'audit',
      };
    case 'login_success':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'signed in',
        detail: fields.method ? `Method: ${fields.method}` : 'Password sign-in',
        meta: `${rel} · Security${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    case 'login_failed':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials: '!',
        accent: true,
        actor,
        action: 'sign-in failed',
        detail: fields.reason ? `Reason: ${fields.reason.replace(/_/g, ' ')}` : 'Authentication rejected',
        meta: `${rel} · Security${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    case 'logout':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'signed out',
        detail: 'Session ended',
        meta: `${rel} · Security${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    case 'passkey_login':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'signed in with passkey',
        detail: item.detail || 'WebAuthn authentication',
        meta: `${rel} · Security${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    case 'passkey_registered':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'registered passkey',
        detail: item.detail || 'New passkey added',
        meta: `${rel} · Security${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    case 'passkey_deleted':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: true,
        actor,
        action: 'revoked passkey',
        detail: item.detail || 'Passkey removed',
        meta: `${rel} · Security${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    case 'ai_triage':
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials,
        accent: false,
        actor,
        action: 'ran AI maintenance triage',
        detail: fields.refresh === 'true' ? 'Forced fresh maintenance scan' : 'Analyzed maintenance report',
        meta: `${rel} · Maintenance${ipSuffix}`,
        timestampMs: ts,
        isAdult: false,
        source: 'audit',
      };
    default: {
      const readable = eventName.replace(/_/g, ' ') || 'audit event';
      const failed = eventName.includes('failed');
      return {
        id: `audit-${item.id}`,
        kind: 'system',
        initials: failed ? '!' : initials,
        accent: failed,
        actor,
        action: readable,
        detail: item.detail || 'Recorded in audit log',
        meta: `${rel} · Audit${ipSuffix}`,
        timestampMs: ts,
        isAdult,
        source: 'audit',
      };
    }
  }
}

export function mergeActivityEvents(params: {
  liveEvents: ActivityEvent[];
  grabHistory: GrabHistoryItem[];
  auditItems: AdminAuditItem[];
  vaultUnlocked: boolean;
  nowMs?: number;
}): ActivityEvent[] {
  const { liveEvents, grabHistory, auditItems, vaultUnlocked } = params;
  const nowMs = params.nowMs ?? Date.now();

  const visibleGrabs = vaultUnlocked
    ? grabHistory
    : grabHistory.filter((entry) => !isAdultGrabItem(entry));

  const visibleAudits: AdminAuditItem[] = [];
  const seenAuditIds = new Set<number>();
  for (const row of auditItems) {
    if (seenAuditIds.has(row.id)) continue;
    if (!vaultUnlocked && isAdultAuditItem(row)) continue;
    seenAuditIds.add(row.id);
    visibleAudits.push(row);
  }

  // Match successful `grab` audit rows with GrabHistoryItem rows so admins get the actor
  // username on the real release title without duplicate rows.
  const matchedAuditIds = new Set<number>();
  const grabActorById = new Map<number, string>();

  for (const grab of visibleGrabs) {
    const grabTs = parseIsoMs(grab.created_at);
    const grabTarget = (grab.target || '').trim().toLowerCase();
    for (const audit of visibleAudits) {
      if (matchedAuditIds.has(audit.id)) continue;
      if ((audit.event || '').trim().toLowerCase() !== 'grab') continue;
      const fields = parseAuditDetailFields(audit.detail);
      if (fields.ok === 'false') continue;
      const auditTs = parseIsoMs(audit.created_at);
      if (Math.abs(auditTs - grabTs) > GRAB_AUDIT_DEDUPE_WINDOW_MS) continue;
      const auditTarget = (fields.target || '').trim().toLowerCase();
      if (grabTarget && auditTarget && grabTarget !== auditTarget) continue;
      matchedAuditIds.add(audit.id);
      if (audit.username) {
        grabActorById.set(grab.id, audit.username);
      }
      break;
    }
  }

  const vaultUnlockAuditTimestamps = visibleAudits
    .filter((row) => {
      const ev = (row.event || '').trim().toLowerCase();
      return ev === 'vault_unlock_pin' || ev === 'vault_unlock_passkey';
    })
    .map((row) => parseIsoMs(row.created_at));

  const out: ActivityEvent[] = [];

  for (const ev of liveEvents) {
    if (!vaultUnlocked && ev.isAdult) continue;
    // Avoid double-listing live "vault unlocked" when the admin audit trail already carries it.
    if (
      ev.id.startsWith('sys-vault-unlock-') &&
      vaultUnlockAuditTimestamps.some(
        (auditTs) => Math.abs(auditTs - ev.timestampMs) <= VAULT_AUDIT_DEDUPE_WINDOW_MS,
      )
    ) {
      continue;
    }
    out.push(
      ev.source === 'transition' && ev.timestampMs > 0
        ? { ...ev, meta: `${formatRelativeTime(ev.timestampMs, nowMs)} · ${ev.meta}` }
        : ev,
    );
  }

  for (const entry of visibleGrabs) {
    out.push(
      formatGrabEvent(entry, {
        actorOverride: grabActorById.get(entry.id),
        nowMs,
      }),
    );
  }

  for (const row of visibleAudits) {
    if (matchedAuditIds.has(row.id)) continue;
    out.push(formatAuditEvent(row, { nowMs }));
  }

  return out.sort((a, b) => {
    if (b.timestampMs !== a.timestampMs) return b.timestampMs - a.timestampMs;
    return a.id.localeCompare(b.id);
  });
}

export function countUnreadEvents(events: ActivityEvent[], lastSeenMs: number): number {
  return events.filter((ev) => ev.timestampMs > lastSeenMs).length;
}

export function buildActivityExportJson(events: ActivityEvent[]): string {
  const payload = events.map((ev) => ({
    id: ev.id,
    kind: ev.kind,
    actor: ev.actor,
    action: ev.action,
    detail: ev.detail,
    meta: ev.meta,
    timestamp: ev.timestampMs > 0 ? new Date(ev.timestampMs).toISOString() : null,
  }));
  return JSON.stringify(payload, null, 2);
}

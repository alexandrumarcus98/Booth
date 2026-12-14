import { describe, expect, it } from 'vitest';
import type {
  AdminAuditItem,
  GrabHistoryItem,
  QueueTorrentItem,
  TelemetryResponse,
} from '@/types/api';
import {
  buildActivityExportJson,
  countUnreadEvents,
  createActivityTrackerState,
  formatQbitState,
  mergeActivityEvents,
  reconcileQueue,
  reconcileTelemetry,
  reconcileVault,
} from './activity';

function makeTelemetry(
  services: Array<{ name: string; connected: boolean; latency_ms?: number | null; status_code?: number | null }>,
): TelemetryResponse {
  return {
    download_speed_bps: 0,
    download_speed_formatted: '0 B/s',
    upload_speed_bps: 0,
    upload_speed_formatted: '0 B/s',
    active_torrents_count: 0,
    free_disk_space_bytes: 100_000_000_000,
    free_disk_space_formatted: '100 GB',
    jellyfin_web_url: '',
    seedbox_host: 'seedbox.local',
    vault_unlocked: false,
    services: services.map((svc) => ({
      name: svc.name,
      url: `http://localhost/${svc.name.toLowerCase()}`,
      launcher_url: '',
      protected_by_vault: false,
      connected: svc.connected,
      latency_ms: svc.latency_ms ?? null,
      status_code: svc.status_code ?? null,
      version: '5.0.0',
    })),
  };
}

function makeTorrent(overrides: Partial<QueueTorrentItem> & { hash: string; name: string }): QueueTorrentItem {
  return {
    size: 4_000_000_000,
    size_formatted: '3.73 GB',
    progress: 100,
    download_speed: 0,
    download_speed_formatted: '0 B/s',
    upload_speed: 0,
    upload_speed_formatted: '0 B/s',
    eta_seconds: 8640000,
    eta_formatted: '∞',
    state: 'stalledUP',
    category: 'Movies',
    seeds: 12,
    peers: 0,
    streaming: false,
    ...overrides,
  };
}

function makeGrab(overrides: Partial<GrabHistoryItem> & { id: number; title: string }): GrabHistoryItem {
  return {
    category: 'Movies',
    indexer: 'NZBgeek',
    size: 5_000_000_000,
    size_formatted: '4.66 GB',
    target: 'qbittorrent',
    status: 'sent',
    info_hash: 'abc123',
    created_at: '2026-12-14T10:00:00Z',
    ...overrides,
  };
}

function makeAudit(overrides: Partial<AdminAuditItem> & { id: number; event: string }): AdminAuditItem {
  return {
    created_at: '2026-12-14T10:00:00Z',
    username: 'admin',
    ip_address: '127.0.0.1',
    detail: '',
    ...overrides,
  };
}

describe('formatQbitState', () => {
  it('maps every raw qBittorrent state to a friendly label', () => {
    expect(formatQbitState('stalledUP')).toBe('Seeding');
    expect(formatQbitState('uploading')).toBe('Seeding');
    expect(formatQbitState('forcedUP')).toBe('Seeding');
    expect(formatQbitState('stoppedUP')).toBe('Paused (complete)');
    expect(formatQbitState('pausedUP')).toBe('Paused (complete)');
    expect(formatQbitState('queuedUP')).toBe('Queued');
    expect(formatQbitState('checkingUP')).toBe('Checking');
    expect(formatQbitState('checkingDL')).toBe('Checking');
    expect(formatQbitState('checkingResumeData')).toBe('Checking');
    expect(formatQbitState('downloading')).toBe('Downloading');
    expect(formatQbitState('forcedDL')).toBe('Downloading');
    expect(formatQbitState('metaDL')).toBe('Downloading');
    expect(formatQbitState('stalledDL')).toBe('Stalled');
    expect(formatQbitState('pausedDL')).toBe('Paused');
    expect(formatQbitState('stoppedDL')).toBe('Paused');
    expect(formatQbitState('queuedDL')).toBe('Queued');
    expect(formatQbitState('moving')).toBe('Moving');
    expect(formatQbitState('error')).toBe('Error');
    expect(formatQbitState('missingFiles')).toBe('Error');
  });

  it('handles case variations and empty values without returning raw state strings', () => {
    expect(formatQbitState('STALLEDUP')).toBe('Seeding');
    expect(formatQbitState('  StoppedUP  ')).toBe('Paused (complete)');
    expect(formatQbitState('')).toBe('Active');
    expect(formatQbitState(null)).toBe('Active');
  });
});

describe('reconcileTelemetry (service health transitions)', () => {
  it('emits 0 unread events for baseline healthy services and steady-state repeats, then 1 on down and 1 on recovery', () => {
    const t0 = 1_700_000_000_000;
    const seenAt = t0 - 1_000;
    let tracker = createActivityTrackerState(false);

    // Poll 1: initial healthy baseline -> 0 events
    let res = reconcileTelemetry(
      tracker,
      makeTelemetry([
        { name: 'qBittorrent', connected: true, latency_ms: 14 },
        { name: 'Prowlarr', connected: true, latency_ms: 21 },
      ]),
      t0,
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(0);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(0);

    // Poll 2: steady-state healthy with latency jitter -> 0 events
    res = reconcileTelemetry(
      tracker,
      makeTelemetry([
        { name: 'qBittorrent', connected: true, latency_ms: 42 },
        { name: 'Prowlarr', connected: true, latency_ms: 9 },
      ]),
      t0 + 5_000,
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(0);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(0);

    // Poll 3: qBittorrent goes down -> 1 unread event
    res = reconcileTelemetry(
      tracker,
      makeTelemetry([
        { name: 'qBittorrent', connected: false, status_code: 503 },
        { name: 'Prowlarr', connected: true, latency_ms: 15 },
      ]),
      t0 + 10_000,
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(1);
    expect(res.emitted[0].actor).toBe('qBittorrent');
    expect(res.emitted[0].action).toBe('service down');
    expect(res.emitted[0].accent).toBe(true);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(1);

    // Poll 4: qBittorrent stays down -> 0 additional events
    res = reconcileTelemetry(
      tracker,
      makeTelemetry([
        { name: 'qBittorrent', connected: false, status_code: 503 },
        { name: 'Prowlarr', connected: true, latency_ms: 18 },
      ]),
      t0 + 15_000,
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(0);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(1);

    // Poll 5: qBittorrent recovers -> 1 new unread event (2 total)
    res = reconcileTelemetry(
      tracker,
      makeTelemetry([
        { name: 'qBittorrent', connected: true, latency_ms: 19 },
        { name: 'Prowlarr', connected: true, latency_ms: 17 },
      ]),
      t0 + 20_000,
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(1);
    expect(res.emitted[0].actor).toBe('qBittorrent');
    expect(res.emitted[0].action).toBe('service recovered');
    expect(res.emitted[0].accent).toBe(false);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(2);
  });
});

describe('reconcileQueue (torrent state transitions)', () => {
  it('suppresses steady-state seeding repeats and emits 1 unread event on downloading -> completed with friendly label', () => {
    const t0 = 1_700_000_100_000;
    const seenAt = t0 - 1_000;
    let tracker = createActivityTrackerState(false);

    const seedingTorrent = makeTorrent({
      hash: 'seed1',
      name: 'Arrival.2016.2160p.REMUX',
      progress: 100,
      state: 'stalledUP',
    });
    const activeTorrent = makeTorrent({
      hash: 'dl1',
      name: 'Dune.Part.Two.2024.1080p.WEB-DL',
      progress: 42.5,
      state: 'downloading',
    });

    // Poll 1: baseline -> 0 events
    let res = reconcileQueue(tracker, [seedingTorrent, activeTorrent], {
      vaultUnlocked: false,
      nowMs: t0,
    });
    tracker = res.state;
    expect(res.emitted).toHaveLength(0);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(0);

    // Poll 2: seeding torrent cycles stalledUP -> uploading -> stoppedUP -> queuedUP, active progresses -> 0 events
    for (const [idx, steadyState] of ['uploading', 'stoppedUP', 'pausedUP', 'queuedUP'].entries()) {
      res = reconcileQueue(
        tracker,
        [
          { ...seedingTorrent, state: steadyState },
          { ...activeTorrent, progress: 55 + idx * 10, state: 'downloading' },
        ],
        { vaultUnlocked: false, nowMs: t0 + (idx + 1) * 5_000 },
      );
      tracker = res.state;
      expect(res.emitted).toHaveLength(0);
    }
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(0);

    // Poll 6: active download finishes into stalledUP -> 1 unread completion event with friendly label
    res = reconcileQueue(
      tracker,
      [
        { ...seedingTorrent, state: 'stalledUP' },
        { ...activeTorrent, progress: 100, state: 'stalledUP' },
      ],
      { vaultUnlocked: false, nowMs: t0 + 30_000 },
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(1);
    expect(res.emitted[0].action).toBe('download completed · Seeding');
    expect(res.emitted[0].action).not.toContain('stalledUP');
    expect(res.emitted[0].detail).toBe(activeTorrent.name);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(1);

    // Poll 7: now-completed torrent stays stalledUP or changes to stoppedUP -> 0 new events
    res = reconcileQueue(
      tracker,
      [
        { ...seedingTorrent, state: 'stalledUP' },
        { ...activeTorrent, progress: 100, state: 'stoppedUP' },
      ],
      { vaultUnlocked: false, nowMs: t0 + 35_000 },
    );
    tracker = res.state;
    expect(res.emitted).toHaveLength(0);
    expect(countUnreadEvents(tracker.events, seenAt)).toBe(1);
  });

  it('emits events on new active download, stalled download warning, and torrent error without raw state strings', () => {
    const t0 = 1_700_000_200_000;
    let tracker = createActivityTrackerState(false);

    // Baseline empty queue
    tracker = reconcileQueue(tracker, [], { vaultUnlocked: false, nowMs: t0 }).state;

    // New downloading torrent appears
    const item = makeTorrent({
      hash: 'new1',
      name: 'Severance.S02E01.1080p',
      progress: 5,
      state: 'metaDL',
      category: 'TV',
    });
    let res = reconcileQueue(tracker, [item], { vaultUnlocked: false, nowMs: t0 + 5_000 });
    tracker = res.state;
    expect(res.emitted).toHaveLength(1);
    expect(res.emitted[0].action).toBe('download started · Downloading');
    expect(res.emitted[0].action).not.toContain('metaDL');

    // Transitions to stalledDL
    res = reconcileQueue(tracker, [{ ...item, state: 'stalledDL' }], {
      vaultUnlocked: false,
      nowMs: t0 + 10_000,
    });
    tracker = res.state;
    expect(res.emitted).toHaveLength(1);
    expect(res.emitted[0].action).toBe('download stalled · Stalled');
    expect(res.emitted[0].action).not.toContain('stalledDL');
    expect(res.emitted[0].accent).toBe(true);

    // Transitions to missingFiles (Error)
    res = reconcileQueue(tracker, [{ ...item, state: 'missingFiles' }], {
      vaultUnlocked: false,
      nowMs: t0 + 15_000,
    });
    expect(res.emitted).toHaveLength(1);
    expect(res.emitted[0].action).toBe('transfer error · Error');
    expect(res.emitted[0].action).not.toContain('missingFiles');
    expect(res.emitted[0].accent).toBe(true);
    expect(res.state.events).toHaveLength(3);
  });
});

describe('Vault stealth & lifecycle', () => {
  it('emits vault unlocked, suppresses fake start events for pre-existing adult torrents, and scrubs all adult entries on lock', () => {
    const t0 = 1_700_000_300_000;
    let tracker = createActivityTrackerState(false);

    // Initialize vault & queue baselines while locked
    tracker = reconcileVault(tracker, false, { username: 'alex', nowMs: t0 }).state;
    tracker = reconcileQueue(
      tracker,
      [makeTorrent({ hash: 'pub1', name: 'Public.Movie.2024', state: 'stalledUP', progress: 100 })],
      { vaultUnlocked: false, nowMs: t0 },
    ).state;

    // Unlock vault -> 1 vault event
    let vRes = reconcileVault(tracker, true, { username: 'alex', nowMs: t0 + 5_000 });
    tracker = vRes.state;
    expect(vRes.emitted).toHaveLength(1);
    expect(vRes.emitted[0].action).toBe('vault unlocked');
    expect(vRes.emitted[0].isAdult).toBe(true);

    // Next queue poll suddenly includes pre-existing adult downloading & seeding torrents -> 0 fake started events
    let qRes = reconcileQueue(
      tracker,
      [
        makeTorrent({ hash: 'pub1', name: 'Public.Movie.2024', state: 'stalledUP', progress: 100 }),
        makeTorrent({
          hash: 'priv1',
          name: 'Private.Clip.XXX.1080p',
          category: 'adult-manual',
          state: 'downloading',
          progress: 50,
        }),
      ],
      { vaultUnlocked: true, nowMs: t0 + 10_000 },
    );
    tracker = qRes.state;
    expect(qRes.emitted).toHaveLength(0);

    // Adult torrent completes while unlocked -> emits adult completion event
    qRes = reconcileQueue(
      tracker,
      [
        makeTorrent({ hash: 'pub1', name: 'Public.Movie.2024', state: 'stalledUP', progress: 100 }),
        makeTorrent({
          hash: 'priv1',
          name: 'Private.Clip.XXX.1080p',
          category: 'adult-manual',
          state: 'stalledUP',
          progress: 100,
        }),
      ],
      { vaultUnlocked: true, nowMs: t0 + 15_000 },
    );
    tracker = qRes.state;
    expect(qRes.emitted).toHaveLength(1);
    expect(qRes.emitted[0].isAdult).toBe(true);
    expect(tracker.events).toHaveLength(2);

    // Lock vault -> all adult events and tracked adult torrents are scrubbed immediately
    vRes = reconcileVault(tracker, false, { username: 'alex', nowMs: t0 + 20_000 });
    tracker = vRes.state;
    expect(tracker.events).toHaveLength(0);
    expect(tracker.torrents.priv1).toBeUndefined();
    expect(tracker.torrents.pub1).toBeDefined();
  });

  it('never leaks adult grabs or adult audit rows when vaultUnlocked is false', () => {
    const mergedLocked = mergeActivityEvents({
      liveEvents: [],
      grabHistory: [
        makeGrab({ id: 1, title: 'Normal.Film.2024', category: 'Movies', target: 'radarr' }),
        makeGrab({ id: 2, title: 'Hidden.Scene.2024', category: 'Adult', target: 'whisparr' }),
      ],
      auditItems: [
        makeAudit({ id: 10, event: 'admin_user_updated', detail: 'target=bob role=user->admin' }),
        makeAudit({ id: 11, event: 'vault_unlock_pin', detail: '' }),
        makeAudit({ id: 12, event: 'vault_expired', detail: '' }),
        makeAudit({ id: 13, event: 'blacklist_research', detail: 'service=whisparr queue_id=5 ok=true' }),
        makeAudit({ id: 14, event: 'settings_updated', detail: 'keys=vault_pin,prowlarr_url' }),
      ],
      vaultUnlocked: false,
      nowMs: Date.parse('2026-12-14T10:05:00Z'),
    });

    expect(mergedLocked.map((ev) => ev.id)).toEqual(['audit-10', 'snatch-1']);
  });
});

describe('mergeActivityEvents & Export Log', () => {
  it('merges admin audit entries, deduplicates successful grab audit against grab history, and keeps non-admin flow clean', () => {
    const nowMs = Date.parse('2026-12-14T10:05:00Z');
    const grabs: GrabHistoryItem[] = [
      makeGrab({
        id: 42,
        title: 'Oppenheimer.2023.2160p.REMUX',
        target: 'qbittorrent',
        created_at: '2026-12-14T10:01:00Z',
      }),
    ];
    const audits: AdminAuditItem[] = [
      // Matching successful grab audit -> enriches grab with actor "alex" instead of duplicating
      makeAudit({
        id: 100,
        event: 'grab',
        username: 'alex',
        detail: 'title_sha=abcdef1234567890 target=qbittorrent category=Movies ok=true',
        created_at: '2026-12-14T10:01:02Z',
      }),
      // Duplicate ID -> deduped
      makeAudit({
        id: 100,
        event: 'grab',
        username: 'alex',
        detail: 'title_sha=abcdef1234567890 target=qbittorrent category=Movies ok=true',
        created_at: '2026-12-14T10:01:02Z',
      }),
      // Failed grab audit -> kept as an accented error
      makeAudit({
        id: 101,
        event: 'grab',
        username: 'alex',
        detail: 'title_sha=9999999999999999 target=radarr category=Movies ok=false',
        created_at: '2026-12-14T10:02:00Z',
      }),
      // Real admin audit event
      makeAudit({
        id: 102,
        event: 'queue_action',
        username: 'alex',
        detail: 'action=pause count=2 delete_files=false ok=true',
        created_at: '2026-12-14T10:03:00Z',
      }),
    ];

    const adminEvents = mergeActivityEvents({
      liveEvents: [],
      grabHistory: grabs,
      auditItems: audits,
      vaultUnlocked: false,
      nowMs,
    });

    expect(adminEvents).toHaveLength(3);
    expect(adminEvents[0].id).toBe('audit-102');
    expect(adminEvents[0].action).toBe('paused 2 torrents');
    expect(adminEvents[1].id).toBe('audit-101');
    expect(adminEvents[1].accent).toBe(true);
    expect(adminEvents[1].action).toContain('grab failed');
    expect(adminEvents[2].id).toBe('snatch-42');
    expect(adminEvents[2].actor).toBe('alex');
    expect(adminEvents[2].detail).toBe('Oppenheimer.2023.2160p.REMUX');

    // Non-admin viewer receives empty auditItems -> still gets grabs cleanly without errors
    const userEvents = mergeActivityEvents({
      liveEvents: [],
      grabHistory: grabs,
      auditItems: [],
      vaultUnlocked: false,
      nowMs,
    });
    expect(userEvents).toHaveLength(1);
    expect(userEvents[0].actor).toBe('Snatch');

    // Export Log serializes cleanly into valid JSON with ISO timestamps
    const exported = buildActivityExportJson(adminEvents);
    const parsed = JSON.parse(exported) as Array<{ id: string; timestamp: string; action: string }>;
    expect(parsed).toHaveLength(3);
    expect(parsed[0].id).toBe('audit-102');
    expect(parsed[0].timestamp).toBe('2026-12-14T10:03:00.000Z');
    expect(exported).not.toContain('stalledUP');
  });

  it('deduplicates live vault unlock event when admin audit already includes vault_unlock_pin', () => {
    const t0 = Date.parse('2026-12-14T10:00:00Z');
    let tracker = createActivityTrackerState(false);
    tracker = reconcileVault(tracker, false, { username: 'admin', nowMs: t0 - 10_000 }).state;
    tracker = reconcileVault(tracker, true, { username: 'admin', nowMs: t0 }).state;

    const merged = mergeActivityEvents({
      liveEvents: tracker.events,
      grabHistory: [],
      auditItems: [
        makeAudit({
          id: 201,
          event: 'vault_unlock_pin',
          username: 'admin',
          created_at: '2026-12-14T10:00:01Z',
        }),
      ],
      vaultUnlocked: true,
      nowMs: t0 + 5_000,
    });

    expect(merged).toHaveLength(1);
    expect(merged[0].id).toBe('audit-201');
    expect(merged[0].action).toBe('unlocked Vault (PIN)');
  });
});

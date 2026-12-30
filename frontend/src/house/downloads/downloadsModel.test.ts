import { describe, expect, it } from 'vitest';
import type { LibraryResponse, QueueTorrentItem } from '@/types/api';
import {
  LOW_DISK_THRESHOLD_BYTES,
  canWatchNow,
  downloadsOfflineNotice,
  enrichQueueItems,
  filterDownloadItems,
  finishedLabel,
  isLowDiskSpace,
  splitQueueGroups,
  waitingReason,
} from './downloadsModel';

function makeItem(overrides: Partial<QueueTorrentItem> = {}): QueueTorrentItem {
  return {
    hash: 'h1',
    name: 'Metropolis.1927.1080p.BluRay.x264.mkv',
    size: 5_000_000_000,
    size_formatted: '4.66 GB',
    progress: 40,
    state: 'downloading',
    category: 'movies',
    download_speed: 12_000_000,
    download_speed_formatted: '11.44 MB/s',
    upload_speed: 0,
    upload_speed_formatted: '0 B/s',
    eta_seconds: 240,
    eta_formatted: '4m',
    seeds: 12,
    peers: 3,
    streaming: false,
    ...overrides,
  };
}

describe('isLowDiskSpace', () => {
  it('flags strictly under 50 GiB and ignores zero/unknown', () => {
    expect(isLowDiskSpace(0)).toBe(false);
    expect(isLowDiskSpace(undefined)).toBe(false);
    expect(isLowDiskSpace(LOW_DISK_THRESHOLD_BYTES)).toBe(false);
    expect(isLowDiskSpace(LOW_DISK_THRESHOLD_BYTES - 1)).toBe(true);
    expect(isLowDiskSpace(20 * 1024 ** 3)).toBe(true);
  });
});

describe('downloadsOfflineNotice', () => {
  it('reports download-affecting services and hides Whisparr when locked', () => {
    expect(
      downloadsOfflineNotice(
        [
          { name: 'qBittorrent', connected: true },
          { name: 'Prowlarr', connected: false },
          { name: 'Whisparr', connected: false },
        ],
        false,
      ),
    ).toBeNull();

    expect(
      downloadsOfflineNotice(
        [
          { name: 'qBittorrent', connected: false },
          { name: 'Sonarr', connected: false },
        ],
        false,
      ),
    ).toBe('qBittorrent and Sonarr are offline');

    expect(
      downloadsOfflineNotice([{ name: 'Whisparr', connected: false }], true),
    ).toBe('Whisparr is offline');
  });
});

describe('waitingReason and finishedLabel', () => {
  it('maps waiting states to exact plain words', () => {
    expect(waitingReason('stalledDL')).toBe('Nobody is sharing this copy');
    expect(waitingReason('pausedDL')).toBe('Paused');
    expect(waitingReason('stoppedDL')).toBe('Paused');
    expect(waitingReason('queuedDL')).toBe('In line');
    expect(waitingReason('metaDL')).toBe('Looking for people sharing');
    expect(waitingReason('forcedMetaDL')).toBe('Looking for people sharing');
    expect(waitingReason('missingFiles')).toBe('Missing files');
    expect(waitingReason('error')).toBe('Problem with this download');
  });

  it('maps finished states to Sharing or Done', () => {
    expect(finishedLabel('uploading')).toBe('Sharing');
    expect(finishedLabel('forcedUP')).toBe('Sharing');
    expect(finishedLabel('stalledUP')).toBe('Sharing');
    expect(finishedLabel('pausedUP')).toBe('Done');
    expect(finishedLabel('stoppedUP')).toBe('Done');
    expect(finishedLabel('queuedUP')).toBe('Done');
  });
});

describe('canWatchNow', () => {
  it('requires at least 1% or active streaming mode', () => {
    expect(canWatchNow({ progress: 0, streaming: false })).toBe(false);
    expect(canWatchNow({ progress: 0.9, streaming: false })).toBe(false);
    expect(canWatchNow({ progress: 1, streaming: false })).toBe(true);
    expect(canWatchNow({ progress: 0, streaming: true })).toBe(true);
  });
});

describe('enrichQueueItems, splitQueueGroups, and filterDownloadItems', () => {
  const lib: LibraryResponse = {
    movies: [],
    shows: [],
    adult: [
      {
        id: 'qb:adult1',
        title_id: 'qb:adult1',
        title: 'Secret Vault Title',
        preview_token: 'tok-123',
        download_id: 'adult1',
      },
    ],
    total_movies: 0,
    total_shows: 0,
    total_adult: 1,
  };

  const queue: QueueTorrentItem[] = [
    makeItem({
      hash: 'in1',
      title_id: 'radarr:1',
      title: 'Metropolis',
      colour: '#55b3a6',
      poster_url: '/api/media/poster/1',
      progress: 62,
      state: 'downloading',
    }),
    makeItem({
      hash: 'wait1',
      name: 'Unmatched.Film.2024.2160p.WEB-DL.mkv',
      progress: 12,
      state: 'stalledDL',
    }),
    makeItem({
      hash: 'done1',
      name: 'Severance.S02E05.1080p.WEB-DL.mkv',
      title_id: 'sonarr:2',
      title: 'Severance',
      progress: 100,
      state: 'stalledUP',
    }),
    makeItem({
      hash: 'done2',
      name: 'Nosferatu.1922.1080p.BluRay.mkv',
      title_id: 'radarr:3',
      title: 'Nosferatu',
      progress: 100,
      state: 'pausedUP',
    }),
    makeItem({
      hash: 'adult1',
      name: 'Vault.Item.1080p.mp4',
      category: 'adult-manual',
      progress: 100,
      state: 'pausedUP',
    }),
  ];

  it('drops vault items while locked and enriches preview_token when unlocked', () => {
    const locked = enrichQueueItems(queue, lib, false);
    expect(locked.some((x) => x.item.hash === 'adult1')).toBe(false);
    expect(locked).toHaveLength(4);

    const unlocked = enrichQueueItems(queue, lib, true);
    const adult = unlocked.find((x) => x.item.hash === 'adult1');
    expect(adult).toBeDefined();
    expect(adult?.isAdult).toBe(true);
    expect(adult?.previewToken).toBe('tok-123');
    expect(adult?.displayTitle).toBe('Secret Vault Title');
    expect(adult?.findAnotherTarget).toEqual({ kind: 'title', titleId: 'qb:adult1' });
  });

  it('uses raw name and deterministic set colour for unmatched torrents', () => {
    const enriched = enrichQueueItems(queue, null, false);
    const unmatched = enriched.find((x) => x.item.hash === 'wait1')!;
    expect(unmatched.isMatched).toBe(false);
    expect(unmatched.displayTitle).toBe('Unmatched.Film.2024.2160p.WEB-DL.mkv');
    expect(unmatched.colour).toMatch(/^#[0-9a-f]{6}$/);
    expect(unmatched.findAnotherTarget).toEqual({ kind: 'search', query: 'Unmatched Film' });
  });

  it('splits into incoming, waiting, and finished groups cleanly', () => {
    const groups = splitQueueGroups(enrichQueueItems(queue, null, false));
    expect(groups.incoming.map((x) => x.item.hash)).toEqual(['in1']);
    expect(groups.waiting.map((x) => x.item.hash)).toEqual(['wait1']);
    expect(groups.waiting[0].statusLabel).toBe('Nobody is sharing this copy');
    expect(groups.finished.map((x) => [x.item.hash, x.statusLabel])).toEqual([
      ['done1', 'Sharing'],
      ['done2', 'Done'],
    ]);
  });

  it('filters by clean title, plain reason, and resolution', () => {
    const enriched = enrichQueueItems(queue, null, false);
    expect(filterDownloadItems(enriched, 'metropolis', 'all').map((x) => x.item.hash)).toEqual(['in1']);
    expect(filterDownloadItems(enriched, 'nobody sharing', 'all').map((x) => x.item.hash)).toEqual(['wait1']);
    expect(filterDownloadItems(enriched, '', '2160p').map((x) => x.item.hash)).toEqual(['wait1']);
    expect(filterDownloadItems(enriched, 'sharing', 'all').map((x) => x.item.hash)).toEqual(['wait1', 'done1']);
  });
});

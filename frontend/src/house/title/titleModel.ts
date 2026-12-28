import { formatTimeLeft } from '@/house/home/homeModel';
import type { SearchResultItem, TitleCopy, TitleResponse } from '@/types/api';

export type TitleSizeBucket = 'xl' | 'lg' | 'md' | 'sm';

export interface TitlePrimaryAction {
  label: string;
  action: 'resume' | 'watch' | 'watch_now' | 'watch_first_episode' | 'get' | 'downloading';
  playId: string | null;
  meta: string | null;
}

/** Match design §3 stepped display size based on character length of the title. */
export function titleDisplaySize(title: string): TitleSizeBucket {
  const len = title.trim().length;
  if (len <= 12) return 'xl';
  if (len <= 24) return 'lg';
  if (len <= 44) return 'md';
  return 'sm';
}

/** Format runtime minutes as "2h 33m", "2h", or "45m". */
export function formatRuntime(minutes: number | null | undefined): string | null {
  if (!minutes || !Number.isFinite(minutes) || minutes <= 0) return null;
  const total = Math.round(minutes);
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (h > 0) return m > 0 ? `${h}h ${m}m` : `${h}h`;
  return `${m}m`;
}

/**
 * Format facts line above title: "1927, 2h 33m, directed by Fritz Lang".
 * Never returns TMDB facts for adult titles.
 */
export function formatTitleFacts(title: TitleResponse): string | null {
  if (title.kind === 'adult') return null;
  const parts: string[] = [];
  if (title.year && title.year > 0) parts.push(String(title.year));
  const runtime = formatRuntime(title.runtime_min);
  if (runtime) parts.push(runtime);
  const director = (title.director || '').trim();
  if (director) parts.push(`directed by ${director}`);
  return parts.length > 0 ? parts.join(', ') : null;
}

/** Format byte size into readable GB / MB. */
export function formatFileSize(bytes: number | null | undefined): string | null {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return null;
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  const mb = bytes / 1024 ** 2;
  return `${Math.max(1, Math.round(mb))} MB`;
}

/** Decide the single primary button and secondary status text for a title page. */
export function primaryActionFor(title: TitleResponse): TitlePrimaryAction {
  const readyCopy = (title.copies ?? []).find((c) => c.state === 'ready');
  const dlCopy = (title.copies ?? []).find((c) => c.state === 'downloading');
  const playId = title.play_id || readyCopy?.play_id || dlCopy?.play_id || null;

  const hasProgress =
    !title.completed &&
    typeof title.position_seconds === 'number' &&
    title.position_seconds > 0 &&
    title.state === 'ready' &&
    Boolean(playId);

  if (hasProgress) {
    const remaining =
      (title.duration_seconds || 0) > 0
        ? Math.max(0, (title.duration_seconds || 0) - title.position_seconds)
        : 0;
    return {
      label: 'Resume',
      action: 'resume',
      playId,
      meta: formatTimeLeft(remaining) || 'In progress',
    };
  }

  if (title.state === 'ready' && playId) {
    return {
      label: title.first_episode_only ? 'Watch first episode' : 'Watch',
      action: title.first_episode_only ? 'watch_first_episode' : 'watch',
      playId,
      meta: null,
    };
  }

  if (title.state === 'downloading') {
    const pct =
      typeof title.download_pct === 'number'
        ? title.download_pct
        : typeof dlCopy?.download_pct === 'number'
          ? dlCopy.download_pct
          : null;
    const meta = pct !== null ? `Downloading ${Math.round(pct)}%` : 'Downloading';
    if (playId) {
      return {
        label: 'Watch now',
        action: 'watch_now',
        playId,
        meta,
      };
    }
    return {
      label: 'Downloading',
      action: 'downloading',
      playId: null,
      meta,
    };
  }

  return {
    label: 'Get the best version',
    action: 'get',
    playId: null,
    meta: 'Not downloaded',
  };
}

/** Format a copy's metadata parts (quality, source, size). */
export function copyDetails(copy: TitleCopy): string {
  const parts: string[] = [];
  if (copy.resolution) parts.push(copy.resolution);
  if (copy.source) parts.push(copy.source);
  const size = formatFileSize(copy.size_bytes);
  if (size) parts.push(size);
  return parts.join(' · ') || 'Video file';
}

/** Pick the best recommended release from search results (prefers `ai_pick`, then score, then seeders). */
export function rankVersionReleases(releases: ReadonlyArray<SearchResultItem>): {
  bestGuid: string | null;
  sorted: SearchResultItem[];
} {
  const sorted = releases
    .slice()
    .sort((a, b) => {
      const aPick = a.ai_pick ? 1 : 0;
      const bPick = b.ai_pick ? 1 : 0;
      if (bPick !== aPick) return bPick - aPick;
      const aScore = a.muuvies_score ?? a.quality_score ?? 0;
      const bScore = b.muuvies_score ?? b.quality_score ?? 0;
      if (bScore !== aScore) return bScore - aScore;
      return (b.seeders ?? 0) - (a.seeders ?? 0);
    });
  return {
    bestGuid: sorted[0]?.guid ?? null,
    sorted,
  };
}

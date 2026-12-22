import type { SearchResultItem } from '@/types/api';

export interface SeriesSeasonView {
  season: number;
  packs: SearchResultItem[];
  episodes: SearchResultItem[];
}

export interface SeriesGroupView {
  showKey: string;
  title: string;
  bestResolution: string | null;
  total: number;
  seasons: SeriesSeasonView[];
}

const RANK: Record<string, number> = { '480p': 1, '720p': 2, '1080p': 3, '2160p': 4 };

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function seasonLabel(season: number, packs: number, episodes: number): string {
  const parts = [`Season ${season}`];
  if (packs > 0) parts.push(plural(packs, 'pack', 'packs'));
  if (episodes > 0) parts.push(plural(episodes, 'episode', 'episodes'));
  return parts.join(' · ');
}

function titleCase(key: string): string {
  return key.replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Group already-ranked rows as show -> season -> packs/episodes; rows without a season stay in `ungrouped`. */
export function groupSeries(items: SearchResultItem[]): { groups: SeriesGroupView[]; ungrouped: SearchResultItem[] } {
  const byShow = new Map<string, SearchResultItem[]>();
  const ungrouped: SearchResultItem[] = [];
  for (const item of items) {
    if (typeof item.season !== 'number' || !item.show_key) {
      ungrouped.push(item);
      continue;
    }
    const list = byShow.get(item.show_key);
    if (list) list.push(item);
    else byShow.set(item.show_key, [item]);
  }

  const groups: SeriesGroupView[] = [];
  for (const [showKey, rows] of byShow) {
    const seasons = new Map<number, SeriesSeasonView>();
    let best: string | null = null;
    for (const row of rows) {
      const n = row.season as number;
      const entry = seasons.get(n) ?? { season: n, packs: [], episodes: [] };
      (row.is_pack ? entry.packs : entry.episodes).push(row);
      seasons.set(n, entry);
      if ((RANK[row.resolution ?? ''] ?? 0) > (RANK[best ?? ''] ?? 0)) best = row.resolution ?? null;
    }
    groups.push({
      showKey,
      title: titleCase(showKey),
      bestResolution: best,
      total: rows.length,
      seasons: [...seasons.values()].sort((a, b) => a.season - b.season),
    });
  }
  return { groups, ungrouped };
}

import type { MediaPreviewInfo, SearchResultItem } from '@/types/api';

export interface SearchUrlState {
  q?: string;
  cat?: CategoryKey;
  fmt?: FormatKey;
  sort?: SortKey;
  page?: number;
}

export interface SearchViewProps {
  vaultUnlocked: boolean;
  initialQuery?: string;
  urlSearch?: SearchUrlState;
  onSyncSearchParams?: (next: SearchUrlState) => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

export type CategoryKey = 'all' | 'movies' | 'tv' | 'adult' | 'games';
export type FormatKey = 'all' | '2160p' | '1080p' | '720p' | '480p' | 'mp4' | 'hevc' | 'vr';
export type SortKey = 'smart' | 'seeders' | 'size_desc' | 'size_asc' | 'newest' | 'resolution_desc';

export interface LightboxImageItem {
  key: string;
  src: string;
  role?: string;
}

export interface LightboxState {
  kind: 'adult' | 'media';
  guid: string;
  title: string;
  images: LightboxImageItem[];
  index: number;
}

export interface HoverPreviewState {
  mode: 'adult' | 'media';
  guid: string;
  title: string;
  lookupKey?: string;
  x: number;
  y: number;
}

export interface ExpandedMediaRow {
  guid: string;
  key: string;
}

export type MediaCacheMap = Record<string, MediaPreviewInfo | null>;
export type GrabItemHandler = (item: SearchResultItem, stream?: boolean) => Promise<void>;

import { useEffect, useState } from 'react';
import { PlayIcon, SearchIcon } from '@/components/ui';
import type { LibraryItem } from '@/types/api';
import { formatLibraryResolutionLabel, formatMissingStatusLabel } from './libraryFilter';
import { resolveMissingSearchTarget } from './libraryTile';
import { useAdultCover } from './useAdultCover';

interface LibraryTileProps {
  item: LibraryItem;
  playId: string;
  vaultUnlocked?: boolean;
  source?: 'arr' | 'qb';
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
  onSearchReleases?: (query: string, category: 'movies' | 'tv') => void;
}

/** Poster tile for a library title. Missing movies/shows jump straight to release search. */
export default function LibraryTile({
  item,
  playId,
  vaultUnlocked = false,
  source,
  onOpenPlayer,
  onPrefetchManifest,
  onSearchReleases,
}: LibraryTileProps) {
  const [posterFailed, setPosterFailed] = useState(false);
  useEffect(() => {
    setPosterFailed(false);
  }, [item.poster_url]);

  const missing = item.has_file === false;
  const searchTarget = missing && onSearchReleases ? resolveMissingSearchTarget(item, playId) : null;
  const isDisabled = missing && !searchTarget;
  const usePoster = Boolean(item.poster_url) && !posterFailed;
  const adultCover = useAdultCover(
    playId,
    usePoster ? null : item.preview_token,
    vaultUnlocked,
  );
  const coverUrl = usePoster ? item.poster_url : adultCover;
  const missingLabel = formatMissingStatusLabel(item);
  const resBadge = formatLibraryResolutionLabel(item);
  const isQb = source === 'qb' || playId.startsWith('qb:');
  const meta = [item.year ? String(item.year) : '', item.type].filter(Boolean).join(' · ');

  return (
    <button
      type="button"
      className={`ws-tile${missing ? ' ws-tile--missing' : ''}${searchTarget ? ' ws-tile--searchable' : ''}`}
      disabled={isDisabled}
      aria-label={searchTarget ? `Search releases for ${item.title}` : undefined}
      onMouseEnter={missing ? undefined : () => onPrefetchManifest(playId)}
      onFocus={missing ? undefined : () => onPrefetchManifest(playId)}
      onClick={() => {
        if (searchTarget && onSearchReleases) {
          onSearchReleases(searchTarget.query, searchTarget.category);
          return;
        }
        if (!missing) {
          onOpenPlayer(playId, item.title);
        }
      }}
    >
      <div className="ws-tile-art">
        {coverUrl ? (
          <img
            src={coverUrl}
            alt={item.title}
            referrerPolicy="no-referrer"
            loading="lazy"
            onError={usePoster ? () => setPosterFailed(true) : undefined}
          />
        ) : (
          <span className="ws-tile-fallback" aria-hidden="true">
            {item.title.trim().slice(0, 1).toUpperCase() || '·'}
          </span>
        )}
        {(resBadge || isQb) && (
          <span className="ws-tile-badges" aria-hidden="true">
            {resBadge && <span className="ws-tile-badge">{resBadge}</span>}
            {isQb && <span className="ws-tile-badge ws-tile-badge--qb">qBit</span>}
          </span>
        )}
        {!missing && (
          <span className="ws-tile-play" aria-hidden="true">
            <PlayIcon />
          </span>
        )}
        {searchTarget && (
          <span className="ws-tile-play" aria-hidden="true">
            <SearchIcon />
          </span>
        )}
      </div>
      <div className="ws-tile-body">
        <h3 className="ws-tile-title">{item.title}</h3>
        {meta && <p className="ws-tile-meta">{meta}</p>}
        {missing && (
          <p className="ws-tile-missing">
            {searchTarget ? `${missingLabel} · Search` : missingLabel}
          </p>
        )}
      </div>
    </button>
  );
}

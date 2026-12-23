import { PlayIcon, SearchIcon } from '@/components/ui';
import type { LibraryItem } from '@/types/api';
import { resolveMissingSearchTarget } from './libraryTile';

interface LibraryTileProps {
  item: LibraryItem;
  playId: string;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
  onSearchReleases?: (query: string, category: 'movies' | 'tv') => void;
}

/** Poster tile for a library title. Missing movies/shows jump straight to release search. */
export default function LibraryTile({
  item,
  playId,
  onOpenPlayer,
  onPrefetchManifest,
  onSearchReleases,
}: LibraryTileProps) {
  const missing = item.has_file === false;
  const searchTarget = missing && onSearchReleases ? resolveMissingSearchTarget(item, playId) : null;
  const isDisabled = missing && !searchTarget;
  const meta = [item.year, item.resolution, item.type].filter(Boolean).join(' · ');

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
        {item.poster_url ? (
          <img src={item.poster_url} alt={item.title} referrerPolicy="no-referrer" loading="lazy" />
        ) : (
          <span className="ws-tile-fallback" aria-hidden="true">
            {item.title.trim().slice(0, 1) || '·'}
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
            {searchTarget ? 'Not downloaded · Search' : 'Not downloaded'}
          </p>
        )}
      </div>
    </button>
  );
}

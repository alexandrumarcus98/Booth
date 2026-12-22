import { PlayIcon } from '@/components/ui';
import type { LibraryItem } from '@/types/api';

interface LibraryTileProps {
  item: LibraryItem;
  playId: string;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

/** Poster tile for a library title. Titles with no file on disk can't be played. */
export default function LibraryTile({ item, playId, onOpenPlayer, onPrefetchManifest }: LibraryTileProps) {
  const missing = item.has_file === false;
  const meta = [item.year, item.resolution, item.type].filter(Boolean).join(' · ');
  return (
    <button
      type="button"
      className={`ws-tile${missing ? ' ws-tile--missing' : ''}`}
      disabled={missing}
      onMouseEnter={missing ? undefined : () => onPrefetchManifest(playId)}
      onFocus={missing ? undefined : () => onPrefetchManifest(playId)}
      onClick={missing ? undefined : () => onOpenPlayer(playId, item.title)}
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
      </div>
      <div className="ws-tile-body">
        <h3 className="ws-tile-title">{item.title}</h3>
        {meta && <p className="ws-tile-meta">{meta}</p>}
        {missing && <p className="ws-tile-missing">Not downloaded</p>}
      </div>
    </button>
  );
}

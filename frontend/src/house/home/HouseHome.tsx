import { useMemo, type CSSProperties } from 'react';
import { PlayIcon } from '@/components/ui';
import { Artwork } from '@/house/ui/Artwork';
import type { LibraryResponse, PlaybackProgressItem } from '@/types/api';
import { pickHomeLayout, type HomeCardItem } from './homeModel';

export interface HouseHomeProps {
  library: LibraryResponse | null;
  libraryLoading: boolean;
  libraryError: string | null;
  playbackItems: ReadonlyArray<PlaybackProgressItem>;
  vaultUnlocked: boolean;
  onOpenTitle: (titleId: string) => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
  onOpenLibrary: () => void;
  onOpenSearch: () => void;
}

function safePlayerTitle(card: HomeCardItem): string {
  return card.isAdult ? '' : card.title;
}

/** House lights Home view: Hero card, side stack, optional Keep watching, Added lately, empty state. */
export function HouseHome({
  library,
  libraryLoading,
  libraryError,
  playbackItems,
  vaultUnlocked,
  onOpenTitle,
  onOpenPlayer,
  onPrefetchManifest,
  onOpenLibrary,
  onOpenSearch,
}: HouseHomeProps) {
  const layout = useMemo(
    () => pickHomeLayout({ library, playbackItems, vaultUnlocked, addedLimit: 12 }),
    [library, playbackItems, vaultUnlocked],
  );

  if (libraryLoading && !library && layout.empty) {
    return (
      <section className="hl-home" aria-label="Home">
        <div className="hl-empty">
          <p className="hl-empty-body">Loading your library…</p>
        </div>
      </section>
    );
  }

  if (libraryError && !library && layout.empty) {
    return (
      <section className="hl-home" aria-label="Home">
        <div className="hl-empty" role="alert">
          <p className="hl-empty-body" style={{ color: 'var(--hl-problem)' }}>
            {libraryError}
          </p>
        </div>
      </section>
    );
  }

  if (layout.empty || !layout.hero) {
    return (
      <section className="hl-home" aria-label="Home">
        <div className="hl-empty">
          <h1 className="hl-empty-title">Nothing here yet</h1>
          <p className="hl-empty-body">
            Find a movie or show to add it to your library.
          </p>
          <button type="button" className="hl-btn-primary" onClick={onOpenSearch}>
            Find a movie
          </button>
        </div>
      </section>
    );
  }

  const { hero, side, keepWatching, addedLately, totalTitles } = layout;
  const heroStyle = hero.isAdult
    ? undefined
    : ({ '--title-colour': hero.colour } as CSSProperties);

  const playCard = (card: HomeCardItem) => {
    onOpenPlayer(card.playId, safePlayerTitle(card));
  };

  const openTitlePage = (card: HomeCardItem) => {
    onOpenTitle(card.playId);
  };

  return (
    <section className="hl-home" aria-label="Home">
      <div className={`hl-home-lead${side.length === 0 ? ' hl-home-lead--solo' : ''}`}>
        <article
          className={`hl-hero${hero.isAdult ? ' hl-hero--vault' : ' hl-on-colour'}`}
          style={heroStyle}
          onMouseEnter={() => onPrefetchManifest(hero.playId)}
          onClick={() => openTitlePage(hero)}
        >
          <Artwork
            title={hero.title}
            cacheKey={hero.playId}
            posterUrl={hero.posterUrl}
            backdropUrl={hero.backdropUrl}
            previewToken={hero.previewToken}
            colour={hero.colour}
            isAdult={hero.isAdult}
            vaultUnlocked={vaultUnlocked}
            variant="wide"
            preferWide
            className="hl-hero-media"
          />
          <div className="hl-hero-scrim">
            <h1 className="hl-hero-title" aria-label={hero.title}>
              {hero.title}
            </h1>
            <div className="hl-hero-actions">
              <button
                type="button"
                className={`hl-btn-primary${hero.isAdult ? '' : ' hl-btn-primary--on-colour'}`}
                onFocus={() => onPrefetchManifest(hero.playId)}
                onClick={(e) => {
                  e.stopPropagation();
                  playCard(hero);
                }}
              >
                <PlayIcon />
                <span>{hero.action === 'resume' ? 'Resume' : 'Watch'}</span>
              </button>
              {hero.meta && <p className="hl-hero-meta">{hero.meta}</p>}
            </div>
          </div>
        </article>

        {side.length > 0 && (
          <div className="hl-side-stack">
            {side.map((card) => (
              <article
                key={card.id}
                className={`hl-side-card${card.isAdult ? ' hl-side-card--vault' : ' hl-on-colour'}`}
                style={
                  card.isAdult ? undefined : ({ '--title-colour': card.colour } as CSSProperties)
                }
                onMouseEnter={() => onPrefetchManifest(card.playId)}
                onClick={() => openTitlePage(card)}
              >
                <Artwork
                  title={card.title}
                  cacheKey={card.playId}
                  posterUrl={card.posterUrl}
                  backdropUrl={card.backdropUrl}
                  previewToken={card.previewToken}
                  colour={card.colour}
                  isAdult={card.isAdult}
                  vaultUnlocked={vaultUnlocked}
                  variant="card"
                  preferWide
                  className="hl-side-art"
                />
                <div className="hl-side-body">
                  <h2 className="hl-side-title" aria-label={card.title}>
                    {card.title}
                  </h2>
                  <div className="hl-side-row">
                    {card.meta ? <p className="hl-side-meta">{card.meta}</p> : <span />}
                    <button
                      type="button"
                      className="hl-side-action"
                      onFocus={() => onPrefetchManifest(card.playId)}
                      onClick={(e) => {
                        e.stopPropagation();
                        playCard(card);
                      }}
                    >
                      Resume
                    </button>
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
      </div>

      {keepWatching.length > 0 && (
        <div className="hl-shelf">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Keep watching</h2>
          </div>
          <div className="hl-shelf-grid">
            {keepWatching.map((card) => (
              <button
                key={card.id}
                type="button"
                className={`hl-card${card.isAdult ? ' hl-card--vault' : ' hl-on-colour'}`}
                style={
                  card.isAdult ? undefined : ({ '--title-colour': card.colour } as CSSProperties)
                }
                onMouseEnter={() => onPrefetchManifest(card.playId)}
                onFocus={() => onPrefetchManifest(card.playId)}
                onClick={() => openTitlePage(card)}
              >
                <Artwork
                  title={card.title}
                  cacheKey={card.playId}
                  posterUrl={card.posterUrl}
                  backdropUrl={card.backdropUrl}
                  previewToken={card.previewToken}
                  colour={card.colour}
                  isAdult={card.isAdult}
                  vaultUnlocked={vaultUnlocked}
                  variant="poster"
                />
                <div className="hl-card-body">
                  <h3 className="hl-card-title">{card.title}</h3>
                  {card.meta && <p className="hl-card-meta">{card.meta}</p>}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {addedLately.length > 0 && (
        <div className="hl-shelf">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Added lately</h2>
            {totalTitles > 0 && (
              <button type="button" className="hl-shelf-link" onClick={onOpenLibrary}>
                All {totalTitles} {totalTitles === 1 ? 'title' : 'titles'}
              </button>
            )}
          </div>
          <div className="hl-shelf-grid">
            {addedLately.map((card) => (
              <button
                key={card.id}
                type="button"
                className={`hl-card${card.isAdult ? ' hl-card--vault' : ' hl-on-colour'}`}
                style={
                  card.isAdult ? undefined : ({ '--title-colour': card.colour } as CSSProperties)
                }
                onMouseEnter={() => onPrefetchManifest(card.playId)}
                onFocus={() => onPrefetchManifest(card.playId)}
                onClick={() => openTitlePage(card)}
              >
                <Artwork
                  title={card.title}
                  cacheKey={card.playId}
                  posterUrl={card.posterUrl}
                  backdropUrl={card.backdropUrl}
                  previewToken={card.previewToken}
                  colour={card.colour}
                  isAdult={card.isAdult}
                  vaultUnlocked={vaultUnlocked}
                  variant="poster"
                />
                <div className="hl-card-body">
                  <h3 className="hl-card-title">{card.title}</h3>
                  {card.meta && <p className="hl-card-meta">{card.meta}</p>}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

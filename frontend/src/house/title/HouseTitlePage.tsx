import { useCallback, useEffect, useMemo, useState, type CSSProperties } from 'react';
import {
  useArrGrabMutation,
  useGetTitleQuery,
  useQuickGrabMutation,
} from '@/app/api';
import { BackIcon, PlayIcon } from '@/components/ui';
import { LibrarySubtitles } from '@/features/search/LibrarySubtitles';
import { Artwork } from '@/house/ui/Artwork';
import { ApiError, apiFetch } from '@/lib/api';
import type { LibraryResponse, SearchResponse, SearchResultItem } from '@/types/api';
import {
  copyDetails,
  episodeMeta,
  formatFileSize,
  formatTitleFacts,
  groupEpisodesBySeason,
  groupPackFilesBySeason,
  primaryActionFor,
  rankVersionReleases,
  titleDisplaySize,
} from './titleModel';

export interface HouseTitlePageProps {
  titleId: string;
  library: LibraryResponse | null;
  vaultUnlocked: boolean;
  onBack: () => void;
  onOpenLibrary: () => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onPrefetchManifest: (itemId: string) => void;
}

type GrabStatus = { state: 'idle' | 'busy' | 'done' | 'error'; message?: string };

/** House lights Title page (`/title/$titleId`): saved facts at once, on-demand versions, subtitles. */
export function HouseTitlePage({
  titleId,
  library,
  vaultUnlocked,
  onBack,
  onOpenLibrary,
  onOpenPlayer,
  onPrefetchManifest,
}: HouseTitlePageProps) {
  const {
    data: title = null,
    error: queryError,
    isLoading,
  } = useGetTitleQuery({ titleId, vaultUnlocked });

  const [quickGrab] = useQuickGrabMutation();
  const [arrGrab] = useArrGrabMutation();

  const [versionsOpen, setVersionsOpen] = useState(false);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  const [versions, setVersions] = useState<SearchResultItem[]>([]);
  const [showAllVersions, setShowAllVersions] = useState(false);
  const [grabState, setGrabState] = useState<Record<string, GrabStatus>>({});
  const [selectedSeason, setSelectedSeason] = useState<number | null>(null);
  const [selectedPackSeason, setSelectedPackSeason] = useState<number | null>(null);

  // Reset version lookup state whenever navigating to a different title or vault state changes.
  useEffect(() => {
    setVersionsOpen(false);
    setVersionsLoading(false);
    setVersionsError(null);
    setVersions([]);
    setShowAllVersions(false);
    setGrabState({});
    setSelectedSeason(null);
    setSelectedPackSeason(null);
  }, [titleId, vaultUnlocked]);

  const isAdult = title?.kind === 'adult';

  // Never put an adult title name in the browser tab.
  useEffect(() => {
    if (!title) return;
    if (title.kind === 'adult') {
      document.title = 'Booth';
      return;
    }
    const prev = document.title;
    document.title = `${title.title} — Booth`;
    return () => {
      document.title = prev;
    };
  }, [title]);

  // Resolve vault preview_token from library cache for natural untinted adult covers.
  const adultPreviewToken = useMemo(() => {
    if (!isAdult || !vaultUnlocked || !library) return null;
    const match = (library.adult ?? []).find(
      (item) => item.title_id === titleId || String(item.id) === titleId || `whisparr:${item.id}` === titleId,
    );
    return match?.preview_token ?? null;
  }, [isAdult, library, titleId, vaultUnlocked]);

  const loadVersions = useCallback(async () => {
    if (!title) return;
    setVersionsOpen(true);
    setVersionsLoading(true);
    setVersionsError(null);
    try {
      const category =
        title.kind === 'adult' ? 'Adult' : title.kind === 'tv' ? 'TV Shows' : 'Movies';
      const query =
        title.kind === 'adult' || !title.year ? title.title : `${title.title} ${title.year}`;
      // Always POST so adult title names never appear in URLs or logs.
      const res = await apiFetch<SearchResponse>('/api/search', {
        method: 'POST',
        body: JSON.stringify({
          query,
          category,
          ai_smart_search: false,
        }),
      });
      setVersions(Array.isArray(res.results) ? res.results : []);
    } catch (err) {
      setVersionsError(
        err instanceof ApiError ? err.message : 'Could not load versions right now.',
      );
    } finally {
      setVersionsLoading(false);
    }
  }, [title]);

  // Automatically load versions only when the user does not have a copy (and never for adult items).
  useEffect(() => {
    if (!title || title.kind === 'adult' || title.state !== 'missing' || versionsOpen) return;
    void loadVersions();
  }, [loadVersions, title, versionsOpen]);

  const { bestGuid, sorted: rankedVersions } = useMemo(
    () => rankVersionReleases(versions),
    [versions],
  );
  const visibleVersions = showAllVersions ? rankedVersions : rankedVersions.slice(0, 3);

  const handleGrabRelease = useCallback(
    async (release: SearchResultItem) => {
      if (!title) return;
      setGrabState((prev) => ({ ...prev, [release.guid]: { state: 'busy' } }));
      try {
        if (title.kind === 'adult') {
          await quickGrab({
            guid: release.guid,
            title: release.title,
            download_url: release.download_url,
            magnet_url: release.magnet_url,
            info_hash: release.info_hash,
            category: 'adult',
            indexer: release.indexer,
          }).unwrap();
        } else {
          const target = title.kind === 'tv' ? 'sonarr' : 'radarr';
          const category = title.kind === 'tv' ? 'TV Shows' : 'Movies';
          await arrGrab({
            guid: release.guid,
            title: release.title,
            download_url: release.download_url,
            magnet_url: release.magnet_url,
            info_hash: release.info_hash,
            category,
            indexer: release.indexer,
            target,
          }).unwrap();
        }
        setGrabState((prev) => ({ ...prev, [release.guid]: { state: 'done' } }));
      } catch (err) {
        const msg =
          err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
            ? err.message
            : 'Could not get this version.';
        setGrabState((prev) => ({ ...prev, [release.guid]: { state: 'error', message: msg } }));
      }
    },
    [arrGrab, quickGrab, title],
  );

  if (isLoading && !title) {
    return (
      <section className="hl-title-page" aria-label="Title">
        <button type="button" className="hl-back-btn" onClick={onBack}>
          <BackIcon />
          <span>Back</span>
        </button>
        <div className="hl-empty">
          <p className="hl-empty-body">Loading…</p>
        </div>
      </section>
    );
  }

  // Locked vault and unknown title render the exact same page.
  if (queryError || !title) {
    return (
      <section className="hl-title-page" aria-label="Title not found">
        <button type="button" className="hl-back-btn" onClick={onBack}>
          <BackIcon />
          <span>Back</span>
        </button>
        <div className="hl-empty">
          <h1 className="hl-empty-title">We can&apos;t find that title.</h1>
          <p className="hl-empty-body">
            It may have been removed or isn&apos;t available right now.
          </p>
          <button type="button" className="hl-btn-primary" onClick={onOpenLibrary}>
            Go to Library
          </button>
        </div>
      </section>
    );
  }

  const sizeBucket = titleDisplaySize(title.title);
  const facts = formatTitleFacts(title);
  const primary = primaryActionFor(title);
  const safeWatchTitle = isAdult ? '' : title.title;
  const pageStyle = isAdult
    ? undefined
    : ({ '--title-colour': title.colour } as CSSProperties);

  const handlePrimaryClick = () => {
    if (primary.playId) {
      onOpenPlayer(primary.playId, safeWatchTitle);
      return;
    }
    if (primary.action === 'get') {
      const best = rankedVersions[0];
      if (best) {
        void handleGrabRelease(best);
      } else {
        void loadVersions();
      }
    }
  };

  const warnings = (title.copies ?? []).filter((c) => Boolean(c.file_warning));
  const episodeSeasons = groupEpisodesBySeason(title.episodes ?? []);
  const activeSeason =
    selectedSeason !== null && episodeSeasons.some((b) => b.season === selectedSeason)
      ? selectedSeason
      : ([...episodeSeasons].reverse().find((b) => b.readyCount > 0)?.season ??
        episodeSeasons[0]?.season ??
        null);
  const activeEpisodeBucket = episodeSeasons.find((b) => b.season === activeSeason) ?? null;

  const packFiles = title.pack_files ?? [];
  const packSeasons = packFiles.length >= 2 ? groupPackFilesBySeason(packFiles) : null;
  const activePackSeason =
    packSeasons && selectedPackSeason !== null && packSeasons.some((b) => b.season === selectedPackSeason)
      ? selectedPackSeason
      : (packSeasons?.[0]?.season ?? null);
  const visiblePackFiles = packSeasons
    ? (packSeasons.find((b) => b.season === activePackSeason)?.items ?? packFiles)
    : packFiles;

  return (
    <section
      className={`hl-title-page${isAdult ? ' hl-title-page--vault' : ''}`}
      style={pageStyle}
      aria-label={title.title}
    >
      <div className="hl-title-topbar">
        <button type="button" className="hl-back-btn" onClick={onBack}>
          <BackIcon />
          <span>Back</span>
        </button>
      </div>

      <div className={`hl-title-hero${isAdult ? '' : ' hl-on-colour'}`}>
        <div className="hl-title-copy">
          {facts && <p className="hl-title-facts">{facts}</p>}
          <h1
            className={`hl-title-name hl-title-name--${sizeBucket}`}
            aria-label={title.title}
          >
            {title.title}
          </h1>
          {!isAdult && title.overview && <p className="hl-title-overview">{title.overview}</p>}

          <div className="hl-title-actions">
            <button
              type="button"
              className={`hl-btn-primary${isAdult ? '' : ' hl-btn-primary--on-colour'}`}
              disabled={primary.action === 'downloading'}
              onMouseEnter={primary.playId ? () => onPrefetchManifest(primary.playId!) : undefined}
              onFocus={primary.playId ? () => onPrefetchManifest(primary.playId!) : undefined}
              onClick={handlePrimaryClick}
            >
              {primary.playId && <PlayIcon />}
              <span>{primary.label}</span>
            </button>
            {primary.meta && <p className="hl-hero-meta">{primary.meta}</p>}
          </div>

          {warnings.map((w) => (
            <p key={w.play_id} className="hl-title-warning" role="alert">
              {w.file_warning}
            </p>
          ))}
        </div>

        <Artwork
          title={title.title}
          cacheKey={title.play_id || title.title_id}
          posterUrl={title.poster_url}
          backdropUrl={isAdult ? null : title.backdrop_url}
          previewToken={adultPreviewToken}
          colour={title.colour}
          isAdult={isAdult}
          vaultUnlocked={vaultUnlocked}
          variant={isAdult ? 'poster' : 'wide'}
          preferWide={!isAdult}
          className="hl-title-art"
        />
      </div>

      {episodeSeasons.length > 0 && activeEpisodeBucket && (
        <div className="hl-title-section">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Episodes</h2>
            {episodeSeasons.length > 1 && (
              <div className="hl-season-tabs" role="tablist" aria-label="Seasons">
                {episodeSeasons.map((bucket) => (
                  <button
                    key={bucket.season}
                    type="button"
                    role="tab"
                    aria-selected={bucket.season === activeSeason}
                    className={`hl-season-tab${bucket.season === activeSeason ? ' is-active' : ''}`}
                    onClick={() => setSelectedSeason(bucket.season)}
                  >
                    {bucket.season === 0 ? 'Specials' : `Season ${bucket.season}`}
                    <span className="hl-season-count">
                      {bucket.readyCount}/{bucket.items.length}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <ul className="hl-rows">
            {activeEpisodeBucket.items.map((ep) => {
              const epLabel = `E${String(ep.episode_number).padStart(2, '0')} · ${ep.title}`;
              const meta = episodeMeta(ep);
              return (
                <li key={ep.episode_id} className="hl-row">
                  <div className="hl-row-main">
                    <span className="hl-row-title">{epLabel}</span>
                    {meta && <span className="hl-row-sub">{meta}</span>}
                    {ep.warning && <span className="hl-row-problem">{ep.warning}</span>}
                  </div>
                  <div className="hl-row-end">
                    <span className="hl-row-status">
                      {ep.has_file ? 'Ready' : 'Not downloaded'}
                    </span>
                    {ep.has_file && ep.play_id && (
                      <button
                        type="button"
                        className="hl-quiet-btn"
                        onMouseEnter={() => onPrefetchManifest(ep.play_id!)}
                        onClick={() =>
                          onOpenPlayer(
                            ep.play_id!,
                            `${title.title} S${String(ep.season_number).padStart(2, '0')}E${String(ep.episode_number).padStart(2, '0')}`,
                          )
                        }
                      >
                        Watch
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {packFiles.length >= 2 && (
        <div className="hl-title-section">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Files in this pack ({packFiles.length})</h2>
            {packSeasons && packSeasons.length > 1 && (
              <div className="hl-season-tabs" role="tablist" aria-label="Pack seasons">
                {packSeasons.map((bucket) => (
                  <button
                    key={bucket.season}
                    type="button"
                    role="tab"
                    aria-selected={bucket.season === activePackSeason}
                    className={`hl-season-tab${bucket.season === activePackSeason ? ' is-active' : ''}`}
                    onClick={() => setSelectedPackSeason(bucket.season)}
                  >
                    {bucket.season === 0 ? 'Other' : `Season ${bucket.season}`}
                    <span className="hl-season-count">{bucket.items.length}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <ul className="hl-rows">
            {visiblePackFiles.map((file) => {
              const sizeLabel = formatFileSize(file.size_bytes);
              const prefix =
                typeof file.season_number === 'number' &&
                file.season_number > 0 &&
                typeof file.episode_number === 'number' &&
                file.episode_number > 0
                  ? `S${String(file.season_number).padStart(2, '0')}E${String(file.episode_number).padStart(2, '0')} · `
                  : '';
              return (
                <li key={file.play_id} className="hl-row">
                  <div className="hl-row-main">
                    <span className="hl-row-title">{`${prefix}${file.name}`}</span>
                    {sizeLabel && <span className="hl-row-sub">{sizeLabel}</span>}
                  </div>
                  <div className="hl-row-end">
                    <span className="hl-row-status">
                      {file.complete ? 'Ready' : `${Math.round(file.progress_pct ?? 0)}%`}
                    </span>
                    <button
                      type="button"
                      className="hl-quiet-btn"
                      onMouseEnter={() => onPrefetchManifest(file.play_id)}
                      onClick={() => onOpenPlayer(file.play_id, safeWatchTitle)}
                    >
                      {file.complete ? 'Watch' : 'Watch now'}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="hl-title-section">
        <div className="hl-shelf-head">
          <h2 className="hl-shelf-title">
            {episodeSeasons.length > 0 ? 'Files & versions' : 'Versions'}
          </h2>
          {!versionsOpen && (
            <button type="button" className="hl-quiet-btn" onClick={() => void loadVersions()}>
              Find other versions
            </button>
          )}
        </div>

        {(title.copies ?? []).length > 0 && (
          <ul className="hl-rows">
            {(title.copies ?? []).map((copy) => (
              <li key={copy.play_id} className="hl-row">
                <div className="hl-row-main">
                  <span className="hl-row-title">{copyDetails(copy)}</span>
                  {copy.file_warning && (
                    <span className="hl-row-problem">{copy.file_warning}</span>
                  )}
                </div>
                <div className="hl-row-end">
                  <span className="hl-row-status">
                    {copy.state === 'ready'
                      ? 'Yours'
                      : typeof copy.download_pct === 'number'
                        ? `Downloading ${Math.round(copy.download_pct)}%`
                        : 'Downloading'}
                  </span>
                  <button
                    type="button"
                    className="hl-quiet-btn"
                    onMouseEnter={() => onPrefetchManifest(copy.play_id)}
                    onClick={() => onOpenPlayer(copy.play_id, safeWatchTitle)}
                  >
                    {copy.state === 'ready' ? 'Watch' : 'Watch now'}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}

        {versionsOpen && versionsLoading && (
          <p className="hl-empty-body">Looking for versions…</p>
        )}

        {versionsOpen && versionsError && (
          <div className="hl-row" role="alert">
            <span className="hl-row-problem">{versionsError}</span>
            <button type="button" className="hl-quiet-btn" onClick={() => void loadVersions()}>
              Try again
            </button>
          </div>
        )}

        {versionsOpen && !versionsLoading && !versionsError && rankedVersions.length === 0 && (
          <p className="hl-empty-body">No other versions found.</p>
        )}

        {versionsOpen && rankedVersions.length > 0 && (
          <>
            <ul className="hl-rows">
              {visibleVersions.map((rel) => {
                const status = grabState[rel.guid] ?? { state: 'idle' };
                const isBest = rel.guid === bestGuid;
                const meta = [
                  rel.resolution,
                  rel.sources?.[0],
                  rel.size_formatted,
                  typeof rel.seeders === 'number' ? `${rel.seeders} seeders` : null,
                ]
                  .filter(Boolean)
                  .join(' · ');
                return (
                  <li key={rel.guid} className="hl-row">
                    <div className="hl-row-main">
                      <span className="hl-row-title">
                        {isBest && <span className="hl-best-tag">Best pick</span>}
                        {meta || rel.title}
                      </span>
                      <span className="hl-row-sub">{rel.title}</span>
                      {status.state === 'error' && status.message && (
                        <span className="hl-row-problem">{status.message}</span>
                      )}
                    </div>
                    <div className="hl-row-end">
                      <button
                        type="button"
                        className="hl-quiet-btn"
                        disabled={status.state === 'busy' || status.state === 'done'}
                        onClick={() => void handleGrabRelease(rel)}
                      >
                        {status.state === 'busy'
                          ? 'Getting it'
                          : status.state === 'done'
                            ? 'In downloads'
                            : status.state === 'error'
                              ? 'Try again'
                              : 'Get'}
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
            {rankedVersions.length > 3 && !showAllVersions && (
              <div>
                <button
                  type="button"
                  className="hl-quiet-btn"
                  onClick={() => setShowAllVersions(true)}
                >
                  All {rankedVersions.length} files
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {!isAdult && title.play_id && (
        <div className="hl-title-section">
          <div className="hl-shelf-head">
            <h2 className="hl-shelf-title">Subtitles</h2>
            <LibrarySubtitles
              itemId={title.play_id}
              title={title.title}
              year={title.year ?? undefined}
              isShow={title.kind === 'tv'}
            />
          </div>
        </div>
      )}
    </section>
  );
}

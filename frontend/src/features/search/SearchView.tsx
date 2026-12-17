import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CloseIcon, DensityIcon, LoadingBar, VirtualWindowList } from '@/components/ui';
import { useStaggerIn } from '@/motion/useStaggerIn';
import type { SearchResultItem } from '@/types/api';
import { HoverPreviewCard } from './HoverPreviewCard';
import { PreviewLightbox } from './PreviewLightbox';
import { ReleaseDetailModal } from './ReleaseDetailModal';
import { ResultRow } from './ResultRow';
import { SubtitleFinder } from './SubtitleFinder';
import { SeriesGroupCard } from './SeriesGroupCard';
import { groupSeries } from './seriesGroups';
import { SearchFilters } from './SearchFilters';
import {
  canExpandFormat,
  formatExpandLabel,
  formatMediaSub,
  isAdultCategory,
  isEditableElement,
  mediaToLightboxImages,
  SORT_OPTIONS,
} from './release';
import type { CategoryKey, LightboxState, SearchViewProps } from './types';
import { usePreviews } from './usePreviews';
import { useSearch } from './useSearch';

export default function SearchView({
  vaultUnlocked,
  initialQuery = '',
  urlSearch,
  onSyncSearchParams,
  onOpenPlayer,
  onPrefetchManifest,
}: SearchViewProps) {
  const [lightbox, setLightbox] = useState<LightboxState | null>(null);
  const [detailItem, setDetailItem] = useState<SearchResultItem | null>(null);
  const [detailCategory, setDetailCategory] = useState<string>('all');

  const [compact, setCompact] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('muuvies.compactRows') === '1';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      window.localStorage.setItem('muuvies.compactRows', compact ? '1' : '0');
    } catch {
      /* private mode: the toggle still works for this session */
    }
  }, [compact]);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const searchRootRef = useRef<HTMLElement | null>(null);
  const resultsRef = useRef<HTMLDivElement | null>(null);

  // Use a ref for category inside usePreviews to avoid circular hook initialization order.
  const categoryRef = useRef<CategoryKey>('all');
  const previews = usePreviews(vaultUnlocked, categoryRef);
  const { clearVaultPreviews, resetOnBeforeSearch, resetOnClearSearch } = previews;

  const handleVaultLockedCleanup = useCallback(() => {
    clearVaultPreviews();
    setLightbox((prev) => (prev?.kind === 'adult' ? null : prev));
    setDetailItem((prev) =>
      prev && (prev.is_adult || isAdultCategory(prev.category) || Boolean(prev.preview_token) || categoryRef.current === 'adult')
        ? null
        : prev,
    );
  }, [clearVaultPreviews]);

  const search = useSearch({
    vaultUnlocked,
    initialQuery,
    urlSearch,
    onSyncSearchParams,
    onOpenPlayer,
    onBeforeSearch: resetOnBeforeSearch,
    onClearSearch: resetOnClearSearch,
    onVaultLockedCleanup: handleVaultLockedCleanup,
  });

  categoryRef.current = search.category;

  useStaggerIn(resultsRef, 'article', [search.results]);

  // Global `/` shortcut to focus search bar when not in an input
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === '/' && !e.metaKey && !e.ctrlKey && !e.altKey && !isEditableElement(e.target)) {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const renderResultRow = (item: SearchResultItem) => (
    <ResultRow
      item={item}
      category={search.category}
      resultsCategory={search.resultsCategory}
      vaultUnlocked={vaultUnlocked}
      compact={compact}
      isRecommended={search.aiRanking?.recommended_guid === item.guid}
      recommendationReason={search.aiRanking?.recommendation_reason ?? undefined}
      isGrabbing={Boolean(search.grabbingMap[item.guid])}
      isGrabbed={Boolean(search.grabbedMap[item.guid] || item.already_grabbed)}
      previewsByGuid={previews.previewsByGuid}
      previewLoading={previews.previewLoading}
      previewErrors={previews.previewErrors}
      expandedPreviewGuid={previews.expandedPreviewGuid}
      mediaPreviewsByKey={previews.mediaPreviewsByKey}
      mediaLoadingKeys={previews.mediaLoadingKeys}
      expandedMediaRow={previews.expandedMediaRow}
      onScheduleHoverPreview={previews.scheduleHoverPreview}
      onScheduleHoverClose={previews.scheduleHoverClose}
      onPrefetchManifest={onPrefetchManifest}
      onOpenPlayer={onOpenPlayer}
      onLoadPreview={previews.handleLoadPreview}
      onToggleMediaFrames={previews.handleToggleMediaFrames}
      onQuickGrab={search.handleQuickGrab}
      onArrGrab={search.handleArrGrab}
      onOpenDetail={(target, resultsCat) => {
        setDetailCategory(resultsCat);
        setDetailItem(target);
      }}
      onOpenLightbox={setLightbox}
    />
  );

  const seriesView = useMemo(
    () => (search.category === 'tv' ? groupSeries(search.filteredResults) : null),
    [search.category, search.filteredResults],
  );
  const showSeriesGroups = Boolean(seriesView && seriesView.groups.length > 0);

  const recommendDisabled = useMemo(
    () =>
      search.category === 'adult' || search.category === 'games' || search.results.length === 0 || search.aiLoading,
    [search.category, search.results.length, search.aiLoading],
  );

  return (
    <section ref={searchRootRef} className="bp-container" aria-label="Search">
      <LoadingBar active={search.searching || search.expandingFormat} />
      {(search.searching || search.results.length > 0) && search.query.trim() && (
        <header className="ws-page-head">
          <h1 className="ws-page-heading">Results for &ldquo;{search.query.trim()}&rdquo;</h1>
        </header>
      )}

      <SearchFilters
        vaultUnlocked={vaultUnlocked}
        query={search.query}
        category={search.category}
        formatFilter={search.formatFilter}
        sortBy={search.sortBy}
        deep={search.deep}
        searching={search.searching}
        searchError={search.searchError}
        aiError={search.aiError}
        suggestions={search.suggestions}
        suggestOpen={search.suggestOpen}
        activeSuggestIdx={search.activeSuggestIdx}
        inputRef={inputRef}
        onChangeQuery={(value) => search.dispatch({ type: 'SET_QUERY', query: value })}
        onSetSuggestOpen={search.setSuggestOpen}
        onSetActiveSuggestIdx={search.setActiveSuggestIdx}
        onSelectCategory={(cat, nextFmt) => search.selectCategory(cat, nextFmt)}
        onSelectFormat={(fmt) => search.selectFormat(fmt)}
        onSelectSort={(sort) => search.selectSort(sort)}
        onToggleDeep={(nextDeep) => search.dispatch({ type: 'SET_DEEP', deep: nextDeep })}
        onSubmitSearch={(overrideQuery) => {
          const targetQ = overrideQuery ?? search.query;
          void search.runSearch(targetQ, search.category, search.deep, 1, search.formatFilter, search.sortBy);
        }}
        onClearSearch={search.clearSearch}
      />

      {search.grabNotice && (
        <div key={search.grabNotice} role="status" className="ws-toast">
          <span>{search.grabNotice}</span>
          <button
            type="button"
            className="ws-searchbox-btn"
            aria-label="Dismiss"
            onClick={() => search.setGrabNotice(null)}
          >
            <CloseIcon />
          </button>
        </div>
      )}

      {search.hasSearched && (
        <div className="bp-card ws-results">
          <div className="bp-panel-head">
            <h2>
              {search.totalFound} result{search.totalFound === 1 ? '' : 's'}
            </h2>
            <div className="ws-results-tools">
              <span className="bp-panel-note">
                {search.totalPages > 1 ? `Page ${search.page} of ${search.totalPages} · ` : ''}
                {SORT_OPTIONS.find((o) => o.key === search.sortBy)?.label}
              </span>
              {search.pendingMoreCount > 0 && (
                <button
                  type="button"
                  className="bp-pill bp-pill-accent"
                  aria-live="polite"
                  onClick={() => search.applyPendingResults()}
                  title="Merge newly arrived indexer results and apply final ranking"
                >
                  +{search.pendingMoreCount} more
                </button>
              )}
              {canExpandFormat(search.formatFilter, vaultUnlocked) && !search.formatExpanded && (
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  disabled={search.searching || search.expandingFormat}
                  onClick={() => void search.expandFormatSearch()}
                  title={`Query indexers explicitly with ${formatExpandLabel(search.formatFilter)} terms`}
                >
                  {search.expandingFormat
                    ? `Finding ${formatExpandLabel(search.formatFilter)}…`
                    : `Find more ${formatExpandLabel(search.formatFilter)}`}
                </button>
              )}
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={recommendDisabled}
                onClick={() => void search.handleRecommendOne()}
                title={
                  search.category === 'adult'
                    ? 'AI pick is disabled for Adult category'
                    : search.category === 'games'
                      ? 'AI pick is for movies and series'
                    : 'Pick the best release from the top 15'
                }
              >
                {search.aiLoading ? 'Picking…' : 'Pick best'}
              </button>
              <button
                type="button"
                className="bp-icon-btn"
                aria-pressed={compact}
                aria-label="Compact rows"
                title="Compact rows"
                onClick={() => setCompact((v) => !v)}
              >
                <DensityIcon />
              </button>
            </div>
          </div>

          {previews.queryMediaPreview && search.results.length > 0 && search.category !== 'adult' && (() => {
            const qMedia = previews.queryMediaPreview;
            return (
            <div className="ws-media-card" aria-label={`Media details for ${qMedia.title}`}>
              <div className="ws-media-card-body">
                {qMedia.poster && (
                  <img
                    className="ws-media-poster"
                    src={`/api/media/preview/img/${encodeURIComponent(qMedia.poster)}?size=w342`}
                    alt={`${qMedia.title} poster`}
                    referrerPolicy="no-referrer"
                    loading="lazy"
                  />
                )}
                <div className="ws-media-meta">
                  <h3 className="ws-media-meta-title">{qMedia.title}</h3>
                  <p className="ws-media-meta-sub">{formatMediaSub(qMedia)}</p>
                  {qMedia.overview && (
                    <p className="ws-media-overview">{qMedia.overview}</p>
                  )}
                  <SubtitleFinder
                    title={qMedia.title}
                    year={qMedia.year ? Number(qMedia.year) : null}
                    mediaType={qMedia.media_type}
                  />
                </div>
              </div>
              {qMedia.frames.length > 0 && (
                <div className="ws-media-strip">
                  {qMedia.frames.map((frame, fIdx) => (
                    <button
                      key={frame}
                      type="button"
                      className="ws-media-frame-btn"
                      onClick={() => {
                        setLightbox({
                          kind: 'media',
                          guid: `query:${qMedia.tmdb_id}`,
                          title: qMedia.title,
                          images: mediaToLightboxImages(qMedia),
                          index: fIdx,
                        });
                      }}
                      aria-label={`View ${qMedia.title} frame ${fIdx + 1}`}
                    >
                      <img
                        src={`/api/media/preview/img/${encodeURIComponent(frame)}?size=w780`}
                        alt={`${qMedia.title} still ${fIdx + 1}`}
                        referrerPolicy="no-referrer"
                        loading="lazy"
                      />
                    </button>
                  ))}
                </div>
              )}
            </div>
            );
          })()}

          {search.results.length === 0 && !search.searching ? (
            <div className="bp-muted" style={{ margin: '4px 0 0', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' }}>
              <span>
                {search.rawResultCount > 0 && search.formatFilter !== 'all'
                  ? `No ${formatExpandLabel(search.formatFilter)} releases in the ${search.rawResultCount} cached results.`
                  : 'No results. Try Deep search in the filters, or a shorter query.'}
              </span>
              {search.formatFilter !== 'all' && (
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  onClick={() => search.selectFormat('all')}
                >
                  Show all formats
                </button>
              )}
            </div>
          ) : showSeriesGroups && seriesView ? (
            <>
              <div className="bp-series-list">
                {seriesView.groups.map((group, idx) => (
                  <SeriesGroupCard
                    key={group.showKey}
                    group={group}
                    defaultOpen={idx === 0}
                    renderRow={renderResultRow}
                  />
                ))}
              </div>
              {seriesView.ungrouped.length > 0 && (
                <>
                  <h2 className="bp-section-title" style={{ margin: '20px 0 8px' }}>
                    Other releases
                  </h2>
                  <div className={`ws-result-table${compact ? ' is-compact' : ''}`} role="list">
                    {seriesView.ungrouped.map((item) => (
                      <Fragment key={item.guid}>{renderResultRow(item)}</Fragment>
                    ))}
                  </div>
                </>
              )}
            </>
          ) : (
            <div ref={resultsRef} className={`ws-result-table${compact ? ' is-compact' : ''}`} role="list">
              <div className="ws-result-headrow" aria-hidden="true">
                <span>Release</span>
                <span className="ws-num">Size</span>
                <span className="ws-num">Seeds</span>
                <span className="ws-num ws-hide-sm">Score</span>
                <span />
              </div>
              <VirtualWindowList
                items={search.results}
                getItemKey={(item) => item.guid}
                estimateSize={compact ? 58 : 76}
                renderItem={renderResultRow}
              />
            </div>
          )}

          {search.totalPages > 1 && !showSeriesGroups && (
            <div className="ws-pager">
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={search.page <= 1 || search.searching}
                onClick={() => search.selectPage(search.page - 1)}
              >
                Previous
              </button>
              <span className="bp-panel-note">
                {search.page} of {search.totalPages}
              </span>
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={search.page >= search.totalPages || search.searching}
                onClick={() => search.selectPage(search.page + 1)}
              >
                Next
              </button>
            </div>
          )}
        </div>
      )}

      {previews.hoverPreview && !lightbox && (previews.hoverPreview.mode === 'media' || vaultUnlocked) && (
        <HoverPreviewCard
          hoverPreview={previews.hoverPreview}
          hoverFrameIdx={previews.hoverFrameIdx}
          mediaPreviewsByKey={previews.mediaPreviewsByKey}
          mediaLoadingKeys={previews.mediaLoadingKeys}
          previewsByGuid={previews.previewsByGuid}
          previewLoading={previews.previewLoading}
          previewErrors={previews.previewErrors}
          onClearTimers={previews.clearHoverTimers}
          onScheduleClose={previews.scheduleHoverClose}
          onSetFrameIdx={previews.setHoverFrameIdx}
          onSetFramePaused={previews.setHoverFramePaused}
          onDismiss={() => previews.setHoverPreview(null)}
          onOpenLightbox={setLightbox}
        />
      )}

      <PreviewLightbox
        lightbox={lightbox}
        vaultUnlocked={vaultUnlocked}
        onChange={setLightbox}
      />

      <ReleaseDetailModal
        detailItem={detailItem}
        detailCategory={detailCategory}
        aiRanking={search.aiRanking}
        grabbingMap={search.grabbingMap}
        grabbedMap={search.grabbedMap}
        grabNotice={search.grabNotice}
        onClose={() => setDetailItem(null)}
        onPrefetchManifest={onPrefetchManifest}
        onOpenPlayer={onOpenPlayer}
        onArrGrab={search.handleArrGrab}
        onQuickGrab={search.handleQuickGrab}
      />
    </section>
  );
}

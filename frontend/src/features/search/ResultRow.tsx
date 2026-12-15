import { InfoTooltip, RowActionMenu } from '@/components/ui';
import type { MediaPreviewInfo, PreviewImageItem, SearchResultItem } from '@/types/api';
import {
  adultToLightboxImages,
  formatCachedSeenAge,
  formatMediaSub,
  isEditableElement,
  isGamesRow,
  isNonAdultRow,
  mediaToLightboxImages,
  normalizeMediaLookupKey,
  releaseFacts,
  resolveArrTarget,
  seedHealth,
  splitReleaseTitle,
} from './release';
import type { CategoryKey, ExpandedMediaRow, LightboxState, MediaCacheMap } from './types';

interface ResultRowProps {
  item: SearchResultItem;
  category: CategoryKey;
  resultsCategory: string;
  vaultUnlocked: boolean;
  compact: boolean;
  isRecommended: boolean;
  recommendationReason?: string;
  isGrabbing: boolean;
  isGrabbed: boolean;
  previewsByGuid: Record<string, PreviewImageItem[]>;
  previewLoading: Record<string, boolean>;
  previewErrors: Record<string, string>;
  expandedPreviewGuid: string | null;
  mediaPreviewsByKey: MediaCacheMap;
  mediaLoadingKeys: Record<string, boolean>;
  expandedMediaRow: ExpandedMediaRow | null;
  onScheduleHoverPreview: (item: SearchResultItem, anchorEl: HTMLElement) => void;
  onScheduleHoverClose: () => void;
  onPrefetchManifest: (itemId: string) => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onLoadPreview: (item: SearchResultItem) => Promise<void>;
  onToggleMediaFrames: (item: SearchResultItem) => Promise<void>;
  onQuickGrab: (item: SearchResultItem, stream?: boolean) => Promise<void>;
  onArrGrab: (item: SearchResultItem, fallbackCategory?: string) => Promise<void>;
  onOpenDetail: (item: SearchResultItem, resultsCat: string) => void;
  onOpenLightbox: (lb: LightboxState) => void;
}

export function ResultRow({
  item,
  category,
  resultsCategory,
  vaultUnlocked,
  compact,
  isRecommended,
  recommendationReason,
  isGrabbing,
  isGrabbed,
  previewsByGuid,
  previewLoading,
  previewErrors,
  expandedPreviewGuid,
  mediaPreviewsByKey,
  mediaLoadingKeys,
  expandedMediaRow,
  onScheduleHoverPreview,
  onScheduleHoverClose,
  onPrefetchManifest,
  onOpenPlayer,
  onLoadPreview,
  onToggleMediaFrames,
  onQuickGrab,
  onArrGrab,
  onOpenDetail,
  onOpenLightbox,
}: ResultRowProps) {
  const rawRowCat = (item.category || '').trim();
  const effectiveRowCat = rawRowCat && rawRowCat.toLowerCase() !== 'other' ? rawRowCat : resultsCategory;
  const arrTarget = resolveArrTarget(effectiveRowCat);
  const arrLabel =
    arrTarget === 'sonarr'
      ? 'Sonarr'
      : arrTarget === 'whisparr'
        ? 'Whisparr'
        : 'Radarr';
  const canPlay = Boolean(item.in_library && item.library_item_id !== null && item.library_item_id !== undefined);
  const canPreview = Boolean(vaultUnlocked && item.preview_token);
  const canMediaFrames = !canPreview && isNonAdultRow(item, category);
  const isAdultRow = arrTarget === 'whisparr' || !isNonAdultRow(item, category);
  const isMagnetOnly = !item.download_url && Boolean(item.magnet_url || item.info_hash);
  const isGamesResult = isGamesRow(item) || category === 'games';
  // Games never go through Radarr/Sonarr: they are sent straight to qBittorrent.
  const useQuickGrabDefault = isAdultRow || isMagnetOnly || isGamesResult;
  const canHover = canPreview || canMediaFrames;
  const rowMediaKey = canMediaFrames ? normalizeMediaLookupKey(item.title, item.category || category) : '';
  const rowMedia: MediaPreviewInfo | null | undefined = rowMediaKey ? mediaPreviewsByKey[rowMediaKey] : undefined;
  const isMediaLoading = Boolean(rowMediaKey && mediaLoadingKeys[rowMediaKey]);
  const isMediaExpanded = Boolean(canMediaFrames && expandedMediaRow?.guid === item.guid);
  const previewImgs = previewsByGuid[item.guid] || [];
  const previewErr = previewErrors[item.guid];
  const isPreviewLoading = Boolean(previewLoading[item.guid]);
  const isPreviewExpanded = expandedPreviewGuid === item.guid;
  const facts = releaseFacts(item);
  const [titleName, titleTail] = splitReleaseTitle(item.title);
  const health = seedHealth(item.seeders);

  return (
    <article
      role="listitem"
      tabIndex={0}
      aria-label={item.title}
      onKeyDown={(e) => {
        if (isEditableElement(e.target) || e.target !== e.currentTarget) return;
        if ((e.key === 'p' || e.key === 'P') && canPreview) {
          e.preventDefault();
          void onLoadPreview(item);
        } else if ((e.key === 'p' || e.key === 'P') && canMediaFrames) {
          e.preventDefault();
          void onToggleMediaFrames(item);
        } else if ((e.key === 'g' || e.key === 'G') && !isGrabbing && !isGrabbed && item.can_grab !== false) {
          e.preventDefault();
          void (useQuickGrabDefault ? onQuickGrab(item) : onArrGrab(item));
        }
      }}
      className={`ws-result${isRecommended ? ' is-pick' : ''}`}
    >
      <div
        className={`ws-result-main${canHover ? ' has-preview-hover' : ''}`}
        onPointerEnter={(e) => {
          if (e.pointerType !== 'mouse' || !canHover || isPreviewExpanded || isMediaExpanded) return;
          onScheduleHoverPreview(item, e.currentTarget);
        }}
        onPointerLeave={(e) => {
          if (e.pointerType !== 'mouse' || !canHover) return;
          onScheduleHoverClose();
        }}
      >
        <h3 className="ws-result-title" title={compact ? item.title : undefined}>
          <span className="ws-title-name">{titleName}</span>
          {titleTail && <span className="ws-title-tail">{titleTail}</span>}
        </h3>
        <p className="ws-result-sub">
          {isRecommended && <span className="bp-accent">Best pick · </span>}
          {facts}
        </p>
        {isRecommended && recommendationReason && (
          <p className="ws-result-why">{recommendationReason}</p>
        )}
      </div>
      <span className="ws-num" data-label="Size">{item.size_formatted || '—'}</span>
      <span
        className="ws-num ws-seeds"
        data-label="Seeds"
        title={
          typeof item.cached_age_minutes === 'number'
            ? `${item.seeders ?? 0} seeders (${formatCachedSeenAge(item.cached_age_minutes)})`
            : typeof item.leechers === 'number'
              ? `${item.seeders ?? 0} seeding, ${item.leechers} leeching`
              : undefined
        }
      >
        {typeof item.cached_age_minutes === 'number' ? (
          <span className="bp-muted">{formatCachedSeenAge(item.cached_age_minutes)}</span>
        ) : (
          <>
            {typeof item.seeders === 'number' ? item.seeders : '—'}
            <span className={`ws-health${health.weak ? ' is-weak' : ''}`} aria-hidden="true">
              <span style={{ width: `${health.pct}%` }} />
            </span>
          </>
        )}
      </span>
      <span className="ws-num ws-hide-sm">{typeof item.muuvies_score === 'number' ? item.muuvies_score : '—'}</span>

      <div className="ws-result-actions">
        {canPlay && (
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            onMouseEnter={() => onPrefetchManifest(String(item.library_item_id))}
            onFocus={() => onPrefetchManifest(String(item.library_item_id))}
            onClick={() => onOpenPlayer(String(item.library_item_id), item.title)}
          >
            Play
          </button>
        )}
        {canPreview && (
          <InfoTooltip content="Toggle inline preview (P)">
            <button
              type="button"
              className="bp-pill bp-pill-ghost"
              onClick={() => void onLoadPreview(item)}
            >
              {isPreviewLoading ? 'Loading…' : isPreviewExpanded ? 'Hide' : 'Preview'}
            </button>
          </InfoTooltip>
        )}
        {canMediaFrames && (
          <InfoTooltip content="Toggle frames preview (P)">
            <button
              type="button"
              className="bp-pill bp-pill-ghost ws-media-frames-btn"
              onClick={() => void onToggleMediaFrames(item)}
            >
              {isMediaLoading ? 'Loading…' : isMediaExpanded ? 'Hide' : 'Frames'}
            </button>
          </InfoTooltip>
        )}
        <InfoTooltip content={useQuickGrabDefault ? 'Quick grab (G)' : `Send to ${arrLabel} (G)`}>
          <button
            type="button"
            className={`bp-pill ${isRecommended ? 'bp-pill-solid' : 'bp-pill-ghost'}`}
            disabled={isGrabbing || isGrabbed || item.can_grab === false}
            onClick={() => void (useQuickGrabDefault ? onQuickGrab(item) : onArrGrab(item))}
          >
            {isGrabbed ? 'Grabbed' : isGrabbing ? 'Grabbing…' : 'Grab'}
          </button>
        </InfoTooltip>
        <RowActionMenu
          label={`More actions for ${item.title}`}
          items={[
            {
              label: 'Release details',
              onSelect: () => onOpenDetail(item, resultsCategory),
            },
            {
              label: 'Stream while downloading',
              disabled: isGrabbed || isGrabbing || item.can_grab === false,
              onSelect: () => void onQuickGrab(item, true),
            },
            {
              label: 'Direct to qBittorrent',
              disabled: isGrabbing || isGrabbed || item.can_grab === false,
              onSelect: () => void onQuickGrab(item),
            },
          ]}
        />
      </div>

      {canPreview && isPreviewExpanded && (
        <div className="ws-result-preview">
          {isPreviewLoading && (
            <p className="bp-muted" style={{ margin: 0, fontSize: 13 }}>
              Loading preview frames…
            </p>
          )}
          {previewErr && (
            <div className="bp-alert" style={{ fontSize: 13 }}>
              {previewErr}
            </div>
          )}
          {!isPreviewLoading && !previewErr && previewImgs.length > 0 && (
            <div className="ws-preview-grid">
              {previewImgs.map((img, idx) => {
                const isCover = img.role === 'cover' || (idx === 0 && !img.role);
                return (
                  <button
                    key={img.id}
                    type="button"
                    className={`ws-preview-card ${isCover ? 'is-cover' : ''} ${previewImgs.length > 1 ? 'has-siblings' : ''}`}
                    onClick={() =>
                      onOpenLightbox({
                        kind: 'adult',
                        guid: item.guid,
                        title: item.title,
                        images: adultToLightboxImages(previewImgs),
                        index: idx,
                      })
                    }
                  >
                    <img
                      src={`/api/vault/x/preview/img/${encodeURIComponent(img.id)}`}
                      alt={`${item.title} preview ${idx + 1}`}
                      referrerPolicy="no-referrer"
                      loading="lazy"
                    />
                    <span className="ws-preview-badge">
                      {isCover ? 'Cover' : `Shot ${idx}`} · Expand
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      {canMediaFrames && isMediaExpanded && (
        <div className="ws-result-preview">
          {isMediaLoading && (
            <p className="bp-muted" style={{ margin: 0, fontSize: 13 }}>
              Loading preview frames…
            </p>
          )}
          {!isMediaLoading && (!rowMedia || rowMedia.frames.length === 0) && (
            <p className="bp-muted" style={{ margin: 0, fontSize: 13 }}>
              No preview frames found for this title.
            </p>
          )}
          {!isMediaLoading && rowMedia && (rowMedia.frames.length > 0 || rowMedia.poster) && (
            <div>
              <div style={{ marginBottom: 8 }}>
                <strong style={{ fontSize: 13.5 }}>{rowMedia.title}</strong>{' '}
                <span className="bp-muted" style={{ fontSize: 12.5 }}>
                  · {formatMediaSub(rowMedia)}
                </span>
                {rowMedia.overview && (
                  <p className="ws-media-overview">{rowMedia.overview}</p>
                )}
              </div>
              {rowMedia.frames.length > 0 && (
                <div className="ws-media-strip">
                  {rowMedia.frames.map((frame, fIdx) => (
                    <button
                      key={frame}
                      type="button"
                      className="ws-media-frame-btn"
                      onClick={() =>
                        onOpenLightbox({
                          kind: 'media',
                          guid: item.guid,
                          title: rowMedia.title,
                          images: mediaToLightboxImages(rowMedia),
                          index: fIdx,
                        })
                      }
                      aria-label={`View ${rowMedia.title} frame ${fIdx + 1}`}
                    >
                      <img
                        src={`/api/media/preview/img/${encodeURIComponent(frame)}?size=w780`}
                        alt={`${rowMedia.title} still ${fIdx + 1}`}
                        referrerPolicy="no-referrer"
                        loading="lazy"
                      />
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </article>
  );
}

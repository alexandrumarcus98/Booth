import { useCallback, useEffect, useRef, useState } from 'react';
import { CheckIcon, CloseIcon, CopyIcon, Modal } from '@/components/ui';
import type { AiRankingInfo, SearchResultItem } from '@/types/api';
import { resolveArrTarget, splitReleaseTitle } from './release';

interface ReleaseDetailModalProps {
  detailItem: SearchResultItem | null;
  detailCategory: string;
  aiRanking: AiRankingInfo | null;
  grabbingMap: Record<string, boolean>;
  grabbedMap: Record<string, boolean>;
  grabNotice: string | null;
  onClose: () => void;
  onPrefetchManifest: (itemId: string) => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onArrGrab: (item: SearchResultItem, fallbackCategory?: string) => Promise<void>;
  onQuickGrab: (item: SearchResultItem, stream?: boolean) => Promise<void>;
}

export function ReleaseDetailModal({
  detailItem,
  detailCategory,
  aiRanking,
  grabbingMap,
  grabbedMap,
  grabNotice,
  onClose,
  onPrefetchManifest,
  onOpenPlayer,
  onArrGrab,
  onQuickGrab,
}: ReleaseDetailModalProps) {
  const [copiedLink, setCopiedLink] = useState(false);
  const [copyError, setCopyError] = useState<string | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setCopiedLink(false);
    setCopyError(null);
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
    };
  }, [detailItem]);

  const handleCopyReleaseLink = useCallback(async (item: SearchResultItem) => {
    const link = item.magnet_url || item.download_url;
    if (!link) return;
    setCopyError(null);
    try {
      await navigator.clipboard.writeText(link);
      setCopiedLink(true);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => setCopiedLink(false), 1800);
    } catch {
      setCopiedLink(false);
      setCopyError('Could not copy link to clipboard.');
    }
  }, []);

  return (
    <Modal
      open={Boolean(detailItem)}
      onClose={onClose}
      label={detailItem ? `Release details for ${detailItem.title}` : 'Release details'}
    >
      {detailItem && (() => {
        const [detailName, detailTail] = splitReleaseTitle(detailItem.title);
        const detailCanPlay = Boolean(
          detailItem.in_library &&
            detailItem.library_item_id !== null &&
            detailItem.library_item_id !== undefined,
        );
        const detailGrabbing = Boolean(grabbingMap[detailItem.guid]);
        const detailGrabbed = Boolean(grabbedMap[detailItem.guid] || detailItem.already_grabbed);
        const detailRecommended = aiRanking?.recommended_guid === detailItem.guid;
        const detailHasLink = Boolean(detailItem.magnet_url || detailItem.download_url);
        const rawDetailCat = (detailItem.category || '').trim();
        const effectiveDetailCat =
          rawDetailCat && rawDetailCat.toLowerCase() !== 'other' ? rawDetailCat : detailCategory;
        const detailArrTarget = resolveArrTarget(effectiveDetailCat);
        const detailArrLabel =
          detailArrTarget === 'sonarr'
            ? 'Sonarr'
            : detailArrTarget === 'whisparr'
              ? 'Whisparr'
              : 'Radarr';

        return (
          <div className="ws-detail-modal">
            <div className="ws-detail-head">
              <div style={{ minWidth: 0 }}>
                <div className="ws-detail-badges">
                  {detailItem.indexer && (
                    <span className="ws-detail-badge">{detailItem.indexer}</span>
                  )}
                  {detailItem.res && (
                    <span className="ws-detail-badge">{detailItem.res}</span>
                  )}
                  {detailCanPlay && (
                    <span className="ws-detail-badge is-ok">Direct Play</span>
                  )}
                  {detailRecommended && (
                    <span className="ws-detail-badge is-accent">Best pick</span>
                  )}
                </div>
                <h2 className="ws-detail-title">{detailName || detailItem.title}</h2>
                {detailTail && <p className="ws-detail-raw">{detailItem.title}</p>}
              </div>
              <button
                type="button"
                className="bp-icon-btn"
                aria-label="Close release details"
                onClick={onClose}
              >
                <CloseIcon />
              </button>
            </div>

            <div className="ws-detail-stats">
              <div className="ws-detail-stat">
                <span className="ws-detail-stat-label">File Size</span>
                <span className="ws-detail-stat-val">{detailItem.size_formatted || '—'}</span>
              </div>
              <div className="ws-detail-stat">
                <span className="ws-detail-stat-label">Seeds / Peers</span>
                <span className="ws-detail-stat-val">
                  {typeof detailItem.seeders === 'number' ? detailItem.seeders : '—'}
                  {typeof detailItem.leechers === 'number' ? ` / ${detailItem.leechers}` : ''}
                </span>
              </div>
              {detailItem.resolution && (
                <div className="ws-detail-stat">
                  <span className="ws-detail-stat-label">Resolution</span>
                  <span className="ws-detail-stat-val bp-meta">{detailItem.resolution}</span>
                </div>
              )}
              {(detailItem.subtitle_langs ?? []).length > 0 && (
                <div className="ws-detail-stat">
                  <span className="ws-detail-stat-label">Subtitles in release</span>
                  <span className="ws-detail-stat-val bp-meta">
                    {(detailItem.subtitle_langs ?? []).map((l) => l.toUpperCase()).join(' · ')}
                  </span>
                </div>
              )}
              <div className="ws-detail-stat">
                <span className="ws-detail-stat-label">Rank Score</span>
                <span className="ws-detail-stat-val">
                  {typeof detailItem.muuvies_score === 'number' ? detailItem.muuvies_score : '—'}
                </span>
              </div>
            </div>

            {detailRecommended && aiRanking?.recommendation_reason && (
              <p className="ws-detail-note">{aiRanking.recommendation_reason}</p>
            )}

            {copyError && (
              <div className="bp-alert" role="alert">
                {copyError}
              </div>
            )}

            {grabNotice && (
              <div className="bp-alert" role="status">
                {grabNotice}
              </div>
            )}

            <div className="ws-detail-footer">
              {detailHasLink && (
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  onClick={() => void handleCopyReleaseLink(detailItem)}
                >
                  {copiedLink ? <CheckIcon /> : <CopyIcon />}
                  <span>{copiedLink ? 'Copied' : 'Copy link'}</span>
                </button>
              )}

              <div className="ws-detail-footer-actions">
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  onClick={onClose}
                >
                  Close
                </button>

                {detailCanPlay ? (
                  <button
                    type="button"
                    className="bp-pill bp-pill-accent"
                    onMouseEnter={() => onPrefetchManifest(String(detailItem.library_item_id))}
                    onFocus={() => onPrefetchManifest(String(detailItem.library_item_id))}
                    onClick={() => {
                      const id = String(detailItem.library_item_id);
                      const title = detailItem.title;
                      onClose();
                      onOpenPlayer(id, title);
                    }}
                  >
                    Play Direct
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className="bp-pill bp-pill-ghost"
                      disabled={detailGrabbing || detailGrabbed || detailItem.can_grab === false}
                      onClick={() => void onArrGrab(detailItem, detailCategory)}
                    >
                      Send to {detailArrLabel}
                    </button>
                    <button
                      type="button"
                      className="bp-pill bp-pill-accent"
                      disabled={detailGrabbing || detailGrabbed || detailItem.can_grab === false}
                      onClick={() => void onQuickGrab(detailItem, true)}
                    >
                      {detailGrabbed
                        ? 'Grabbed'
                        : detailGrabbing
                          ? 'Grabbing…'
                          : 'Stream & Grab'}
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        );
      })()}
    </Modal>
  );
}

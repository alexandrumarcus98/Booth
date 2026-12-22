import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { ApiError, apiFetch } from '@/lib/api';
import { prefersReducedMotion } from '@/motion/reducedMotion';
import type {
  MediaPreviewInfo,
  MediaPreviewResponse,
  PreviewImageItem,
  PreviewResponse,
  SearchResultItem,
} from '@/types/api';
import {
  isAdultCategory,
  isNonAdultRow,
  normalizeMediaLookupKey,
} from './release';
import type {
  CategoryKey,
  ExpandedMediaRow,
  HoverPreviewState,
  MediaCacheMap,
} from './types';

export function usePreviews(vaultUnlocked: boolean, categoryRef: RefObject<CategoryKey>) {
  // Inline Adult Preview state keyed by result guid
  const [previewsByGuid, setPreviewsByGuid] = useState<Record<string, PreviewImageItem[]>>({});
  const [previewLoading, setPreviewLoading] = useState<Record<string, boolean>>({});
  const [previewErrors, setPreviewErrors] = useState<Record<string, string>>({});
  const [expandedPreviewGuid, setExpandedPreviewGuid] = useState<string | null>(null);

  // TMDB movie/TV preview state (non-adult only)
  const [mediaPreviewsByKey, setMediaPreviewsByKey] = useState<MediaCacheMap>({});
  const [mediaLoadingKeys, setMediaLoadingKeys] = useState<Record<string, boolean>>({});
  const [expandedMediaRow, setExpandedMediaRow] = useState<ExpandedMediaRow | null>(null);
  const [queryMediaPreview, setQueryMediaPreview] = useState<MediaPreviewInfo | null>(null);

  // Floating hover preview popover state (shared by Adult Vault and TMDB stills)
  const [hoverPreview, setHoverPreview] = useState<HoverPreviewState | null>(null);
  const [hoverFrameIdx, setHoverFrameIdx] = useState(0);
  const [hoverFramePaused, setHoverFramePaused] = useState(false);

  const hoverOpenTimerRef = useRef<number | null>(null);
  const hoverCloseTimerRef = useRef<number | null>(null);
  const queryMediaAbortRef = useRef<AbortController | null>(null);
  const previewAbortMapRef = useRef<Map<string, AbortController>>(new Map());
  const mediaAbortMapRef = useRef<Map<string, AbortController>>(new Map());
  const mediaCacheRef = useRef<Map<string, MediaPreviewInfo | null>>(new Map());

  const clearHoverTimers = useCallback(() => {
    if (hoverOpenTimerRef.current !== null) {
      window.clearTimeout(hoverOpenTimerRef.current);
      hoverOpenTimerRef.current = null;
    }
    if (hoverCloseTimerRef.current !== null) {
      window.clearTimeout(hoverCloseTimerRef.current);
      hoverCloseTimerRef.current = null;
    }
  }, []);

  const resetOnBeforeSearch = useCallback((trimmedQuery: string, cat: CategoryKey) => {
    queryMediaAbortRef.current?.abort();
    setQueryMediaPreview(null);
    setExpandedMediaRow(null);
    setHoverPreview(null);

    if (cat !== 'adult' && !isAdultCategory(trimmedQuery)) {
      const mediaCtrl = new AbortController();
      queryMediaAbortRef.current = mediaCtrl;
      apiFetch<MediaPreviewResponse>(
        `/api/media/preview?title=${encodeURIComponent(trimmedQuery)}&category=${encodeURIComponent(cat)}`,
        { signal: mediaCtrl.signal },
      )
        .then((mRes) => {
          if (mediaCtrl.signal.aborted) return;
          if (mRes.found && mRes.preview) {
            setQueryMediaPreview(mRes.preview);
            const qKey = normalizeMediaLookupKey(trimmedQuery, cat);
            mediaCacheRef.current.set(qKey, mRes.preview);
            setMediaPreviewsByKey((prev) => ({ ...prev, [qKey]: mRes.preview }));
          }
        })
        .catch(() => {});
    }
  }, []);

  const resetOnClearSearch = useCallback(() => {
    queryMediaAbortRef.current?.abort();
    setQueryMediaPreview(null);
    setExpandedMediaRow(null);
    setHoverPreview(null);
  }, []);

  const clearVaultPreviews = useCallback(() => {
    previewAbortMapRef.current.forEach((ctrl) => ctrl.abort());
    previewAbortMapRef.current.clear();

    setPreviewsByGuid({});
    setPreviewLoading({});
    setPreviewErrors({});
    setExpandedPreviewGuid(null);
    setHoverPreview((prev) => (prev?.mode === 'adult' ? null : prev));
    clearHoverTimers();
  }, [clearHoverTimers]);

  // Cleanup all aborts and hover timers on unmount
  useEffect(() => {
    // The Map instances are never replaced, so capturing them here is safe.
    const previewAborts = previewAbortMapRef.current;
    const mediaAborts = mediaAbortMapRef.current;
    return () => {
      queryMediaAbortRef.current?.abort();
      previewAborts.forEach((ctrl) => ctrl.abort());
      previewAborts.clear();
      mediaAborts.forEach((ctrl) => ctrl.abort());
      mediaAborts.clear();
      clearHoverTimers();
    };
  }, [clearHoverTimers]);

  const fetchPreviewForItem = useCallback(
    async (item: SearchResultItem) => {
      if (!vaultUnlocked || !item.preview_token) return;
      if (previewsByGuid[item.guid]?.length || previewLoading[item.guid]) return;

      previewAbortMapRef.current.get(item.guid)?.abort();
      const controller = new AbortController();
      previewAbortMapRef.current.set(item.guid, controller);

      setPreviewLoading((prev) => ({ ...prev, [item.guid]: true }));
      setPreviewErrors((prev) => {
        const next = { ...prev };
        delete next[item.guid];
        return next;
      });

      try {
        const res = await apiFetch<PreviewResponse>(
          `/api/vault/x/preview/${encodeURIComponent(item.preview_token)}`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        setPreviewsByGuid((prev) => ({ ...prev, [item.guid]: res.images || [] }));
      } catch (err) {
        if (controller.signal.aborted) return;
        const msg =
          err instanceof ApiError && err.status === 429
            ? 'Preview rate limit reached (429). Please wait a moment and try again.'
            : err instanceof Error
              ? err.message
              : 'Failed to load preview.';
        setPreviewErrors((prev) => ({ ...prev, [item.guid]: msg }));
      } finally {
        if (!controller.signal.aborted) {
          setPreviewLoading((prev) => ({ ...prev, [item.guid]: false }));
        }
      }
    },
    [vaultUnlocked, previewsByGuid, previewLoading],
  );

  const fetchMediaPreviewForKey = useCallback(
    async (lookupKey: string, title: string, itemCategory: string) => {
      if (mediaCacheRef.current.has(lookupKey) || mediaAbortMapRef.current.has(lookupKey)) {
        return;
      }
      const controller = new AbortController();
      mediaAbortMapRef.current.set(lookupKey, controller);
      setMediaLoadingKeys((prev) => ({ ...prev, [lookupKey]: true }));

      try {
        const res = await apiFetch<MediaPreviewResponse>(
          `/api/media/preview?title=${encodeURIComponent(title)}&category=${encodeURIComponent(itemCategory)}`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const val = res.found && res.preview ? res.preview : null;
        mediaCacheRef.current.set(lookupKey, val);
        setMediaPreviewsByKey((prev) => ({ ...prev, [lookupKey]: val }));
      } catch {
        if (controller.signal.aborted) return;
      } finally {
        mediaAbortMapRef.current.delete(lookupKey);
        if (!controller.signal.aborted) {
          setMediaLoadingKeys((prev) => ({ ...prev, [lookupKey]: false }));
        }
      }
    },
    [],
  );

  const scheduleHoverPreview = useCallback(
    (item: SearchResultItem, anchorEl: HTMLElement) => {
      const activeCategory = categoryRef.current;
      const canAdult = Boolean(vaultUnlocked && item.preview_token);
      const canMedia = !canAdult && isNonAdultRow(item, activeCategory);
      if (!canAdult && !canMedia) return;

      clearHoverTimers();
      const rect = anchorEl.getBoundingClientRect();
      const cardWidth = 340;
      const cardHeight = canMedia ? 330 : 290;
      const x = Math.max(12, Math.min(rect.left + 24, window.innerWidth - cardWidth - 16));
      const preferBelow = rect.bottom + cardHeight + 16 <= window.innerHeight;
      const y = preferBelow
        ? rect.bottom + 8
        : Math.max(12, rect.top - cardHeight - 8);

      if (canAdult) {
        const delay = previewsByGuid[item.guid]?.length ? 120 : 320;
        hoverOpenTimerRef.current = window.setTimeout(() => {
          setHoverFrameIdx(0);
          setHoverFramePaused(false);
          setHoverPreview({ mode: 'adult', guid: item.guid, title: item.title, x, y });
          void fetchPreviewForItem(item);
        }, delay);
      } else {
        const rowCat = item.category || activeCategory;
        const lookupKey = normalizeMediaLookupKey(item.title, rowCat);
        const alreadyCached = mediaCacheRef.current.has(lookupKey);
        const delay = alreadyCached ? 120 : 320;
        hoverOpenTimerRef.current = window.setTimeout(() => {
          setHoverFrameIdx(0);
          setHoverFramePaused(false);
          setHoverPreview({ mode: 'media', guid: item.guid, title: item.title, lookupKey, x, y });
          void fetchMediaPreviewForKey(lookupKey, item.title, rowCat);
        }, delay);
      }
    },
    [vaultUnlocked, categoryRef, clearHoverTimers, previewsByGuid, fetchPreviewForItem, fetchMediaPreviewForKey],
  );

  const scheduleHoverClose = useCallback(() => {
    if (hoverOpenTimerRef.current !== null) {
      window.clearTimeout(hoverOpenTimerRef.current);
      hoverOpenTimerRef.current = null;
    }
    if (hoverCloseTimerRef.current !== null) {
      window.clearTimeout(hoverCloseTimerRef.current);
    }
    hoverCloseTimerRef.current = window.setTimeout(() => {
      setHoverPreview(null);
    }, 160);
  }, []);

  const handleLoadPreview = useCallback(
    async (item: SearchResultItem) => {
      if (!vaultUnlocked || !item.preview_token) return;
      clearHoverTimers();
      setHoverPreview(null);

      if (expandedPreviewGuid === item.guid && previewsByGuid[item.guid]) {
        setExpandedPreviewGuid(null);
        return;
      }

      setExpandedPreviewGuid(item.guid);
      await fetchPreviewForItem(item);
    },
    [vaultUnlocked, expandedPreviewGuid, previewsByGuid, clearHoverTimers, fetchPreviewForItem],
  );

  const handleToggleMediaFrames = useCallback(
    async (item: SearchResultItem) => {
      const activeCategory = categoryRef.current;
      if (!isNonAdultRow(item, activeCategory)) return;
      clearHoverTimers();
      setHoverPreview(null);
      const rowCat = item.category || activeCategory;
      const lookupKey = normalizeMediaLookupKey(item.title, rowCat);
      if (expandedMediaRow?.guid === item.guid) {
        setExpandedMediaRow(null);
        return;
      }
      setExpandedMediaRow({ guid: item.guid, key: lookupKey });
      await fetchMediaPreviewForKey(lookupKey, item.title, rowCat);
    },
    [categoryRef, expandedMediaRow, clearHoverTimers, fetchMediaPreviewForKey],
  );

  // Cycle stills automatically every ~1.1s on TMDB hover cards unless paused or reduced-motion.
  useEffect(() => {
    if (!hoverPreview || hoverPreview.mode !== 'media' || hoverFramePaused || prefersReducedMotion()) {
      return;
    }
    const media = hoverPreview.lookupKey ? mediaPreviewsByKey[hoverPreview.lookupKey] : null;
    const count = media?.frames?.length ?? 0;
    if (count <= 1) return;
    const timer = window.setInterval(() => {
      setHoverFrameIdx((prev) => (prev + 1) % count);
    }, 1100);
    return () => window.clearInterval(timer);
  }, [hoverPreview, hoverFramePaused, mediaPreviewsByKey]);

  // Dismiss hover preview on scroll or Escape
  useEffect(() => {
    if (!hoverPreview) return;
    const onScroll = () => setHoverPreview(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setHoverPreview(null);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('keydown', onKey);
    };
  }, [hoverPreview]);

  return {
    previewsByGuid,
    previewLoading,
    previewErrors,
    expandedPreviewGuid,
    mediaPreviewsByKey,
    mediaLoadingKeys,
    expandedMediaRow,
    queryMediaPreview,
    hoverPreview,
    setHoverPreview,
    hoverFrameIdx,
    setHoverFrameIdx,
    setHoverFramePaused,
    clearHoverTimers,
    resetOnBeforeSearch,
    resetOnClearSearch,
    clearVaultPreviews,
    scheduleHoverPreview,
    scheduleHoverClose,
    handleLoadPreview,
    handleToggleMediaFrames,
  };
}

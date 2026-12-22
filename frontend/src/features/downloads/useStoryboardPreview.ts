import { useCallback, useEffect, useRef, useState } from 'react';
import { prefersReducedMotion } from '@/motion/reducedMotion';
import { ApiError, apiFetch } from '@/lib/api';
import type { QueueTorrentItem, StreamManifestResponse } from '@/types/api';
import {
  STORYBOARD_SLICE_COUNT,
  STORYBOARD_SLICE_MS,
  type StoryboardState,
} from './queue';
import { captureStoryboardFromVideoUrl } from './storyboardCapture';

export function useStoryboardPreview(vaultUnlocked: boolean) {
  const [activePreviewHash, setActivePreviewHash] = useState<string | null>(null);
  const [storyboards, setStoryboards] = useState<Record<string, StoryboardState>>({});
  const [activeSliceIdx, setActiveSliceIdx] = useState(0);
  const [hoveredSliceIdx, setHoveredSliceIdx] = useState<number | null>(null);
  const [previewPaused, setPreviewPaused] = useState(false);

  const previewAbortRef = useRef<AbortController | null>(null);

  // Security & hygiene: wipe cached preview storyboards when Vault locks, and abort on unmount.
  useEffect(() => {
    if (vaultUnlocked) return;
    previewAbortRef.current?.abort();
    previewAbortRef.current = null;
    setActivePreviewHash(null);
    setStoryboards({});
  }, [vaultUnlocked]);

  useEffect(() => {
    return () => {
      previewAbortRef.current?.abort();
    };
  }, []);

  // Auto-cycle 1s per cut (5 seconds total across the full movie) unless paused, hovering a slot, or reduced motion.
  useEffect(() => {
    if (!activePreviewHash || previewPaused || hoveredSliceIdx !== null || prefersReducedMotion()) {
      return;
    }
    const board = storyboards[activePreviewHash];
    if (!board) return;
    const readyCount = board.frames.filter(Boolean).length;
    if (readyCount <= 1) return;

    const timer = window.setInterval(() => {
      setActiveSliceIdx((prev) => {
        for (let step = 1; step <= STORYBOARD_SLICE_COUNT; step += 1) {
          const candidate = (prev + step) % STORYBOARD_SLICE_COUNT;
          if (board.frames[candidate]) {
            return candidate;
          }
        }
        return prev;
      });
    }, STORYBOARD_SLICE_MS);
    return () => window.clearInterval(timer);
  }, [activePreviewHash, previewPaused, hoveredSliceIdx, storyboards]);

  const togglePreview = useCallback(
    async (item: QueueTorrentItem) => {
      if (activePreviewHash === item.hash) {
        previewAbortRef.current?.abort();
        previewAbortRef.current = null;
        setActivePreviewHash(null);
        return;
      }

      previewAbortRef.current?.abort();
      const controller = new AbortController();
      previewAbortRef.current = controller;

      setActivePreviewHash(item.hash);
      setActiveSliceIdx(0);
      setHoveredSliceIdx(null);
      setPreviewPaused(false);

      const existing = storyboards[item.hash];
      const existingReady = existing ? existing.frames.filter(Boolean).length : 0;
      const itemProgress = Number(item.progress || 0);
      // Reuse already-captured full-movie preview unless the movie was partial before and finished since.
      if (existing && !existing.error && existingReady === STORYBOARD_SLICE_COUNT && (!existing.partial || itemProgress < 100)) {
        return;
      }

      const isPartial = itemProgress < 100;
      setStoryboards((prev) => ({
        ...prev,
        [item.hash]: {
          frames: Array(STORYBOARD_SLICE_COUNT).fill(null),
          durationSeconds: 0,
          loading: true,
          error: null,
          partial: isPartial,
        },
      }));

      try {
        const manifest = await apiFetch<StreamManifestResponse>(
          `/api/stream/${encodeURIComponent(`qb:${item.hash}`)}/manifest`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if (!manifest.direct_url) {
          throw new Error('Direct video stream is not ready for preview yet.');
        }

        const rawPct = manifest.downloading
          ? Number(manifest.playable_progress ?? manifest.download_progress ?? itemProgress)
          : 100;
        const downloadablePct = Number.isFinite(rawPct) ? Math.max(0, Math.min(100, rawPct)) : 0;
        if (manifest.downloading && downloadablePct < 1) {
          throw new Error('Wait until at least 1% has downloaded before previewing.');
        }
        const maxRatio = downloadablePct >= 95 ? 1 : downloadablePct / 100;

        await captureStoryboardFromVideoUrl(
          manifest.direct_url,
          maxRatio,
          controller.signal,
          (durationSeconds) => {
            if (controller.signal.aborted) return;
            setStoryboards((prev) => {
              const cur = prev[item.hash];
              if (!cur) return prev;
              return { ...prev, [item.hash]: { ...cur, durationSeconds } };
            });
          },
          (idx, frame) => {
            if (controller.signal.aborted) return;
            setStoryboards((prev) => {
              const cur = prev[item.hash];
              if (!cur) return prev;
              const nextFrames = [...cur.frames];
              nextFrames[idx] = frame;
              return { ...prev, [item.hash]: { ...cur, frames: nextFrames } };
            });
          },
        );

        if (!controller.signal.aborted) {
          setStoryboards((prev) => {
            const cur = prev[item.hash];
            if (!cur) return prev;
            const captured = cur.frames.filter(Boolean).length;
            return {
              ...prev,
              [item.hash]: {
                ...cur,
                loading: false,
                error: captured === 0 ? 'No decodable video frames returned for preview.' : null,
              },
            };
          });
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        const msg =
          err instanceof ApiError || err instanceof Error
            ? err.message
            : 'Could not generate 5-second preview.';
        setStoryboards((prev) => {
          const cur = prev[item.hash];
          return {
            ...prev,
            [item.hash]: {
              frames: cur?.frames ?? Array(STORYBOARD_SLICE_COUNT).fill(null),
              durationSeconds: cur?.durationSeconds ?? 0,
              loading: false,
              error: msg,
              partial: isPartial,
            },
          };
        });
      }
    },
    [activePreviewHash, storyboards],
  );

  return {
    activePreviewHash,
    storyboards,
    activeSliceIdx,
    hoveredSliceIdx,
    previewPaused,
    setActiveSliceIdx,
    setHoveredSliceIdx,
    setPreviewPaused,
    togglePreview,
  };
}

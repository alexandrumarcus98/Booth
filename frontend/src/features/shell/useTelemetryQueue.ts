import { useCallback, useEffect, useRef } from 'react';
import {
  clearMaintenanceDraft,
  muuviesApi,
  useGetPlaybackProgressQuery,
  useGetQueueQuery,
  useGetTelemetryQuery,
  useLazyGetMaintenanceStatusQuery,
} from '@/app/api';
import { useAppDispatch, useAppSelector } from '@/app/hooks';
import { store } from '@/app/store';
import {
  ensureVaultExpiry,
  resetVaultState,
  setVaultState,
  syncVaultStatusThunk,
  tickVaultCountdown,
} from '@/app/vaultSlice';
import type { QueueTorrentItem, WorkspaceTab } from '@/types/api';
import { POLL_INTERVAL_MS } from './shell';

const EMPTY_QUEUE: QueueTorrentItem[] = [];

function isKnownNonAdultQb(itemId: string): boolean {
  if (!itemId.startsWith('qb:')) return false;
  const cached = muuviesApi.endpoints.getStreamManifest.select({ itemId })(store.getState())?.data;
  return cached?.is_adult === false;
}

interface UseTelemetryQueueOptions {
  initialVaultUnlocked: boolean;
  vaultTimeoutMinutes: number;
  activeTab: Exclude<WorkspaceTab, 'settings'>;
  onVaultLocked: () => void;
}

export function useTelemetryQueue({
  initialVaultUnlocked,
  vaultTimeoutMinutes,
  activeTab,
  onVaultLocked,
}: UseTelemetryQueueOptions) {
  const dispatch = useAppDispatch();
  const vaultUnlocked = useAppSelector((state) => state.vault.unlocked);
  const vaultExpiresIn = useAppSelector((state) => state.vault.expiresIn);
  const playbackSafe = useAppSelector((state) => state.vault.playbackSafe);
  const maintenanceSafe = useAppSelector((state) => state.vault.maintenanceSafe);

  const {
    data: telemetry = null,
    refetch: refetchTelemetry,
  } = useGetTelemetryQuery(undefined, {
    pollingInterval: POLL_INTERVAL_MS,
    skipPollingIfUnfocused: true,
  });

  const {
    data: queueData,
    isLoading: queueLoading,
    refetch: refetchQueue,
  } = useGetQueueQuery(undefined, {
    pollingInterval: POLL_INTERVAL_MS,
    skipPollingIfUnfocused: true,
  });
  const queueReady = queueData !== undefined;
  const queue = queueData ?? EMPTY_QUEUE;

  const { data: playbackItems = [] } = useGetPlaybackProgressQuery();

  const [
    triggerMaintenance,
    { data: maintenanceReport = null, isFetching: maintenanceLoading },
  ] = useLazyGetMaintenanceStatusQuery();

  // Initialize vault state from initial auth payload and sync status once on mount
  useEffect(() => {
    if (initialVaultUnlocked) {
      dispatch(setVaultState({ unlocked: true }));
    }
    const statusPromise = dispatch(syncVaultStatusThunk(undefined));
    return () => {
      statusPromise.abort();
    };
  }, [dispatch, initialVaultUnlocked]);

  // Keep vaultUnlocked in sync with telemetry responses
  useEffect(() => {
    if (telemetry && typeof telemetry.vault_unlocked === 'boolean') {
      dispatch(setVaultState({ unlocked: telemetry.vault_unlocked }));
    }
  }, [dispatch, telemetry]);

  const fetchTelemetryAndQueue = useCallback(() => {
    void refetchTelemetry();
    void refetchQueue();
  }, [refetchQueue, refetchTelemetry]);

  const fetchMaintenanceReport = useCallback(
    async (force = false) => {
      await triggerMaintenance(force, !force);
    },
    [triggerMaintenance],
  );

  // Fetch maintenance report when switching to maintenance tab if not loaded yet
  useEffect(() => {
    if (activeTab === 'maintenance' && !maintenanceReport && !maintenanceLoading) {
      void fetchMaintenanceReport(false);
    }
  }, [activeTab, maintenanceReport, maintenanceLoading, fetchMaintenanceReport]);

  // Vault countdown timer: restart only when the countdown starts or stops, not on every tick.
  const vaultCountingDown = vaultExpiresIn > 0;
  useEffect(() => {
    if (!vaultUnlocked || !vaultCountingDown) return;
    const timerId = window.setInterval(() => {
      dispatch(tickVaultCountdown());
    }, 1000);
    return () => window.clearInterval(timerId);
  }, [dispatch, vaultUnlocked, vaultCountingDown]);

  const handlePrefetchManifest = useCallback(
    (itemId: string) => {
      if (!itemId) return;
      dispatch(muuviesApi.util.prefetch('getStreamManifest', { itemId }, { ifOlderThan: 60 }));
    },
    [dispatch],
  );

  // Whenever the vault opens or closes, invalidate everything that depends on it.
  // On lock, adult rows/caches are scrubbed synchronously before refetching.
  const prevVaultRef = useRef(vaultUnlocked);
  const wasVaultUnlocked = prevVaultRef.current;

  useEffect(() => {
    const was = prevVaultRef.current;
    prevVaultRef.current = vaultUnlocked;
    if (was === vaultUnlocked) return;

    if (!vaultUnlocked) {
      onVaultLocked();
      dispatch(
        muuviesApi.util.updateQueryData('getPlaybackProgress', undefined, (draft) =>
          draft.filter(
            (p) =>
              !p.item_id.startsWith('whisparr:') &&
              (!p.item_id.startsWith('qb:') || isKnownNonAdultQb(p.item_id)),
          ),
        ),
      );
      for (const arg of [false, true, undefined] as const) {
        dispatch(
          muuviesApi.util.updateQueryData('getMaintenanceStatus', arg, clearMaintenanceDraft),
        );
      }
      for (const flag of [true, false] as const) {
        dispatch(
          muuviesApi.util.updateQueryData('getLibrary', flag, (draft) => {
            draft.adult = [];
            draft.total_adult = 0;
          }),
        );
      }
      for (const limit of [25, undefined] as const) {
        dispatch(muuviesApi.util.updateQueryData('getGrabHistory', limit, () => []));
      }
      for (const limit of [50, undefined] as const) {
        dispatch(
          muuviesApi.util.updateQueryData('getAdminAudit', limit, (draft) => {
            draft.items = [];
            draft.next_before_id = null;
          }),
        );
      }
    }
    dispatch(
      muuviesApi.util.invalidateTags([
        'Manifest',
        'Playback',
        'Maintenance',
        'Telemetry',
        'Queue',
        'Search',
        'Activity',
        'Library',
      ]),
    );
  }, [dispatch, vaultUnlocked, onVaultLocked]);

  const handleVaultChanged = useCallback(async () => {
    if (vaultTimeoutMinutes > 0) {
      dispatch(ensureVaultExpiry(vaultTimeoutMinutes * 60));
    }
    await dispatch(syncVaultStatusThunk(undefined));
    fetchTelemetryAndQueue();
  }, [dispatch, fetchTelemetryAndQueue, vaultTimeoutMinutes]);

  const resetSessionState = useCallback(() => {
    dispatch(resetVaultState());
    dispatch(muuviesApi.util.resetApiState());
  }, [dispatch]);

  const playbackIsFromUnlockedSession = !vaultUnlocked && (wasVaultUnlocked || !playbackSafe);

  const safePlaybackItems = vaultUnlocked
    ? playbackItems
    : playbackIsFromUnlockedSession
      ? playbackItems.filter(
          (p) =>
            !p.item_id.startsWith('whisparr:') &&
            (!p.item_id.startsWith('qb:') || isKnownNonAdultQb(p.item_id)),
        )
      : playbackItems.filter((p) => !p.item_id.startsWith('whisparr:'));

  const maintenanceIsFromUnlockedSession = !vaultUnlocked && (wasVaultUnlocked || !maintenanceSafe);

  const safeMaintenanceReport = maintenanceIsFromUnlockedSession ? null : maintenanceReport;

  return {
    telemetry,
    queue,
    queueReady,
    queueLoading,
    playbackItems: safePlaybackItems,
    maintenanceReport: safeMaintenanceReport,
    maintenanceLoading,
    vaultUnlocked,
    vaultExpiresIn,
    fetchTelemetryAndQueue,
    fetchMaintenanceReport,
    handlePrefetchManifest,
    handleVaultChanged,
    resetSessionState,
  };
}

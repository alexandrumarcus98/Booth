import { useEffect, useMemo, useRef, useState } from 'react';
import {
  type ApiBaseError,
  useGetAdminAuditQuery,
  useGetGrabHistoryQuery,
} from '@/app/api';
import { useAppSelector } from '@/app/hooks';
import type {
  AdminAuditItem,
  GrabHistoryItem,
  QueueTorrentItem,
  TelemetryResponse,
} from '@/types/api';
import {
  type ActivityEvent,
  type ActivityTrackerState,
  countUnreadEvents,
  createActivityTrackerState,
  mergeActivityEvents,
  reconcileQueue,
  reconcileTelemetry,
  reconcileVault,
} from './activity';

const ACTIVITY_POLL_MS = 30_000;
const EMPTY_GRABS: GrabHistoryItem[] = [];
const EMPTY_AUDITS: AdminAuditItem[] = [];

function getErrorMessage(err: unknown): string | null {
  if (!err || typeof err !== 'object') return null;
  const apiErr = err as Partial<ApiBaseError>;
  if (apiErr.status === 403 || apiErr.status === 404) return null;
  if (typeof apiErr.message === 'string' && apiErr.message.trim()) {
    return apiErr.message;
  }
  return 'Unable to load activity log';
}

export interface UseActivityFeedOptions {
  open: boolean;
  isAdmin: boolean;
  username?: string | null;
  queue: QueueTorrentItem[];
  queueReady: boolean;
  telemetry: TelemetryResponse | null;
  vaultUnlocked: boolean;
  initialVaultUnlocked: boolean;
  lastSeenMs: number;
}

export interface UseActivityFeedResult {
  events: ActivityEvent[];
  unreadCount: number;
  latestTimestampMs: number;
  loading: boolean;
  error: string | null;
}

export function useActivityFeed({
  open,
  isAdmin,
  username,
  queue,
  queueReady,
  telemetry,
  vaultUnlocked,
  initialVaultUnlocked,
  lastSeenMs,
}: UseActivityFeedOptions): UseActivityFeedResult {
  const activitySafe = useAppSelector((state) => state.vault.activitySafe);
  const [tracker, setTracker] = useState<ActivityTrackerState>(() =>
    createActivityTrackerState(initialVaultUnlocked),
  );
  const prevOpenRef = useRef(open);
  const vaultHydratedRef = useRef(!initialVaultUnlocked);

  const {
    data: grabHistoryData,
    isFetching: historyFetching,
    isLoading: historyLoading,
    error: historyError,
    refetch: refetchHistory,
  } = useGetGrabHistoryQuery(25, {
    pollingInterval: ACTIVITY_POLL_MS,
    skipPollingIfUnfocused: true,
  });

  const {
    data: auditData,
    isFetching: auditFetching,
    isLoading: auditLoading,
    error: auditError,
    refetch: refetchAudit,
  } = useGetAdminAuditQuery(50, {
    skip: !isAdmin,
    pollingInterval: ACTIVITY_POLL_MS,
    skipPollingIfUnfocused: true,
  });

  // Refresh server-backed history & audit entries whenever the drawer opens.
  useEffect(() => {
    const wasOpen = prevOpenRef.current;
    prevOpenRef.current = open;
    if (open && !wasOpen) {
      void refetchHistory();
      if (isAdmin) {
        void refetchAudit();
      }
    }
  }, [open, isAdmin, refetchHistory, refetchAudit]);

  // Reconcile Vault transitions (unlock / lock / expiry), skipping the initial Redux hydration
  // frame when the session was already unlocked on page load.
  useEffect(() => {
    if (!vaultHydratedRef.current) {
      if (vaultUnlocked) {
        vaultHydratedRef.current = true;
        setTracker((prev) => ({
          ...prev,
          vaultInitialized: true,
          vaultUnlocked: true,
        }));
      }
      return;
    }
    setTracker((prev) => reconcileVault(prev, vaultUnlocked, { username }).state);
  }, [vaultUnlocked, username]);

  // Reconcile service health transitions (healthy <-> down only).
  useEffect(() => {
    if (!telemetry) return;
    setTracker((prev) => reconcileTelemetry(prev, telemetry).state);
  }, [telemetry]);

  // Reconcile torrent queue transitions once the initial queue snapshot has loaded.
  useEffect(() => {
    if (!queueReady) return;
    setTracker((prev) => reconcileQueue(prev, queue, { vaultUnlocked }).state);
  }, [queue, queueReady, vaultUnlocked]);

  const hideStaleUnlockedCache = !vaultUnlocked && !activitySafe;
  const safeGrabHistory = hideStaleUnlockedCache ? EMPTY_GRABS : (grabHistoryData ?? EMPTY_GRABS);
  const safeAuditItems =
    !isAdmin || hideStaleUnlockedCache ? EMPTY_AUDITS : (auditData?.items ?? EMPTY_AUDITS);

  const events = useMemo(
    () =>
      mergeActivityEvents({
        liveEvents: tracker.events,
        grabHistory: safeGrabHistory,
        auditItems: safeAuditItems,
        vaultUnlocked,
      }),
    [tracker.events, safeGrabHistory, safeAuditItems, vaultUnlocked],
  );

  const unreadCount = useMemo(
    () => countUnreadEvents(events, lastSeenMs),
    [events, lastSeenMs],
  );

  const latestTimestampMs = events[0]?.timestampMs ?? 0;
  const loading = historyLoading || (isAdmin && auditLoading) || (open && (historyFetching || (isAdmin && auditFetching)) && events.length === 0);
  const error = getErrorMessage(historyError) ?? (isAdmin ? getErrorMessage(auditError) : null);

  return {
    events,
    unreadCount,
    latestTimestampMs,
    loading,
    error,
  };
}

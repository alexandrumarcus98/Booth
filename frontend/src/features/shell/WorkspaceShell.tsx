import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearch } from '@tanstack/react-router';
import { muuviesApi, useGetLibraryQuery } from '@/app/api';
import { logoutThunk } from '@/app/authSlice';
import { useAppDispatch, useAppSelector } from '@/app/hooks';
import { store } from '@/app/store';
import { lockVaultThunk } from '@/app/vaultSlice';
import type {
  AuthConfigResponse,
  AuthMeResponse,
  WorkspaceTab,
} from '@/types/api';
import { MaintenanceView } from '@/features/maintenance';
import { AdminView } from '@/features/admin';
import { SettingsModal, VaultModal } from '@/features/vault';
import AccountView from '@/features/account/AccountView';
import { HouseDownloads } from '@/house/downloads/HouseDownloads';
import { HouseHome } from '@/house/home/HouseHome';
import { titleColourFor } from '@/house/home/homeModel';
import { HouseLibrary } from '@/house/library/HouseLibrary';
import { HousePlayer } from '@/house/player/HousePlayer';
import { HouseSearch } from '@/house/search/HouseSearch';
import { HouseAccountMenu } from '@/house/shell/HouseAccountMenu';
import { HouseShell } from '@/house/shell/HouseShell';
import { offlineNotice, type LocalLibrarySuggestionSource } from '@/house/shell/shellModel';
import { HouseTitlePage } from '@/house/title/HouseTitlePage';
import '@/styles/motion.scss';
import '@/styles/workspace.scss';
import ActivityDrawer from './ActivityDrawer';
import {
  readActivitySeenMs,
  readInitialQuery,
  saveActivitySeenMs,
} from './shell';
import { useActivityFeed } from './useActivityFeed';
import { useTelemetryQueue } from './useTelemetryQueue';
import type { SearchRouteParams } from '@/router';

interface WorkspaceShellProps {
  activeTab: Exclude<WorkspaceTab, 'settings'>;
  isHome?: boolean;
  titleId?: string;
  initialSettingsOpen?: boolean;
  auth: AuthMeResponse;
  authConfig: AuthConfigResponse;
  onLoggedOut: () => void;
}

export default function WorkspaceShell({
  activeTab,
  isHome = false,
  titleId,
  initialSettingsOpen = false,
  auth,
  authConfig,
  onLoggedOut,
}: WorkspaceShellProps) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const routeSearch = useSearch({ strict: false }) as SearchRouteParams;
  const isAdmin = auth.role === 'admin';
  const loggingOut = useAppSelector((state) => state.auth.loggingOut);

  const [pendingQuery] = useState<string>(readInitialQuery);
  const theaterWatch = routeSearch.watch;
  const theaterWatchTitle = routeSearch.watchTitle;
  const theaterTarget = useMemo(
    () => (theaterWatch ? { itemId: theaterWatch, title: theaterWatchTitle || theaterWatch } : null),
    [theaterWatch, theaterWatchTitle],
  );

  const [vaultModalOpen, setVaultModalOpen] = useState(false);
  const [activityDrawerOpen, setActivityDrawerOpen] = useState(false);
  const [activitySeenMs, setActivitySeenMs] = useState<number>(readActivitySeenMs);
  const [settingsModalOpen, setSettingsModalOpen] = useState(initialSettingsOpen);

  // Apply html.house strictly while the signed-in shell is mounted so Landing and Auth stay untouched.
  useEffect(() => {
    document.documentElement.classList.add('house');
    return () => {
      document.documentElement.classList.remove('house');
    };
  }, []);

  // Redirect /?q=... or pending landing search straight to /search.
  useEffect(() => {
    if (!isHome) return;
    const redirectQ = routeSearch.q || pendingQuery;
    if (!redirectQ) return;
    void navigate({
      to: '/search',
      search: ((prev: SearchRouteParams) => ({
        ...prev,
        q: redirectQ,
        page: undefined,
      })) as never,
      replace: true,
    });
  }, [isHome, navigate, pendingQuery, routeSearch.q]);

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }, [activeTab, isHome]);

  const handleGoHome = useCallback(() => {
    void navigate({ to: '/' });
  }, [navigate]);

  const handleOpenTitle = useCallback(
    (nextTitleId: string) => {
      void navigate({
        to: '/title/$titleId',
        params: { titleId: nextTitleId },
      });
    },
    [navigate],
  );

  const handleGoBack = useCallback(() => {
    if (window.history.length > 1) {
      window.history.back();
    } else {
      void navigate({ to: '/library' });
    }
  }, [navigate]);

  const handleSelectTab = useCallback(
    (tab: Exclude<WorkspaceTab, 'settings'>) => {
      const target =
        tab === 'downloads'
          ? '/downloads'
          : tab === 'library'
            ? '/library'
            : tab === 'maintenance'
              ? '/maintenance'
              : tab === 'admin'
                ? '/admin'
                : tab === 'account'
                  ? '/account'
                  : '/search';
      void navigate({ to: target });
    },
    [navigate],
  );

  const handleCloseActivityDrawer = useCallback(() => {
    setActivityDrawerOpen(false);
  }, []);

  const handleVaultLocked = useCallback(() => {
    if (theaterWatch) {
      const cached = muuviesApi.endpoints.getStreamManifest.select({
        itemId: theaterWatch,
      })(store.getState())?.data;
      const adultOrUnknown =
        theaterWatch.startsWith('whisparr:') ||
        (theaterWatch.startsWith('qb:') && cached?.is_adult !== false);
      if (adultOrUnknown) {
        void navigate({
          search: ((prev: SearchRouteParams) => ({
            ...prev,
            watch: undefined,
            watchTitle: undefined,
          })) as never,
          replace: true,
        });
      }
    }
    setActivityDrawerOpen(false);
  }, [navigate, theaterWatch]);

  const {
    telemetry,
    queue,
    queueReady,
    queueLoading,
    playbackItems,
    maintenanceReport,
    maintenanceLoading,
    vaultUnlocked,
    vaultExpiresIn,
    fetchTelemetryAndQueue,
    fetchMaintenanceReport,
    handlePrefetchManifest,
    handleVaultChanged,
    resetSessionState,
  } = useTelemetryQueue({
    initialVaultUnlocked: Boolean(auth.vault_unlocked),
    vaultTimeoutMinutes: authConfig.vault_timeout_minutes,
    activeTab,
    onVaultLocked: handleVaultLocked,
  });

  const {
    events: activityEvents,
    unreadCount: activityUnreadCount,
    latestTimestampMs: latestActivityTs,
    loading: activityLoading,
    error: activityError,
  } = useActivityFeed({
    open: activityDrawerOpen,
    isAdmin,
    username: auth.username,
    queue,
    queueReady,
    telemetry,
    vaultUnlocked,
    initialVaultUnlocked: Boolean(auth.vault_unlocked),
    lastSeenMs: activitySeenMs,
  });

  const handleMarkActivityRead = useCallback(() => {
    const seenAtMs = Math.max(Date.now(), latestActivityTs);
    setActivitySeenMs(seenAtMs);
    saveActivitySeenMs(seenAtMs);
  }, [latestActivityTs]);

  const handleOpenPlayer = useCallback(
    (itemId: string, title: string) => {
      handlePrefetchManifest(itemId);
      void navigate({
        search: ((prev: SearchRouteParams) => ({
          ...prev,
          watch: itemId,
          watchTitle: title,
        })) as never,
      });
    },
    [handlePrefetchManifest, navigate],
  );

  const handleClosePlayer = useCallback(() => {
    void navigate({
      search: ((prev: SearchRouteParams) => ({
        ...prev,
        watch: undefined,
        watchTitle: undefined,
      })) as never,
    });
  }, [navigate]);

  const handleRunSearch = useCallback(
    (q: string) => {
      void navigate({
        to: '/search',
        search: ((prev: SearchRouteParams) => ({
          ...prev,
          q,
          page: undefined,
        })) as never,
      });
    },
    [navigate],
  );

  const handleSyncSearchParams = useCallback(
    (next: {
      q?: string;
      cat?: SearchRouteParams['cat'];
      fmt?: SearchRouteParams['fmt'];
      sort?: SearchRouteParams['sort'];
      page?: number;
    }) => {
      void navigate({
        to: '/search',
        search: ((prev: SearchRouteParams) => ({
          ...(prev.watch ? { watch: prev.watch } : {}),
          ...(prev.watchTitle ? { watchTitle: prev.watchTitle } : {}),
          ...(next.q ? { q: next.q } : {}),
          ...(next.cat && next.cat !== 'all' ? { cat: next.cat } : {}),
          ...(next.fmt && next.fmt !== 'all' ? { fmt: next.fmt } : {}),
          ...(next.sort && next.sort !== 'smart' ? { sort: next.sort } : {}),
          ...(next.page && next.page > 1 ? { page: next.page } : {}),
        })) as never,
      });
    },
    [navigate],
  );

  const handleLogout = useCallback(async () => {
    if (loggingOut) return;
    await dispatch(logoutThunk());
    resetSessionState();
    setVaultModalOpen(false);
    setSettingsModalOpen(false);
    try {
      sessionStorage.removeItem('muuvies_pending_q');
    } catch {
      // ignore storage errors
    }
    onLoggedOut();
  }, [dispatch, loggingOut, onLoggedOut, resetSessionState]);

  const {
    data: houseLibrary = null,
    error: houseLibraryErrorObj,
    isLoading: houseLibraryLoading,
  } = useGetLibraryQuery(vaultUnlocked);

  const houseLibraryError =
    houseLibraryErrorObj &&
    'message' in houseLibraryErrorObj &&
    typeof houseLibraryErrorObj.message === 'string'
      ? houseLibraryErrorObj.message
      : houseLibraryErrorObj
        ? 'Failed to load library.'
        : null;

  const libraryTitles = useMemo<LocalLibrarySuggestionSource[]>(() => {
    if (!houseLibrary) return [];
    const list: LocalLibrarySuggestionSource[] = [];
    for (const item of houseLibrary.movies ?? []) {
      list.push({ title: item.title, year: item.year, isAdult: false });
    }
    for (const item of houseLibrary.shows ?? []) {
      list.push({ title: item.title, year: item.year, isAdult: false });
    }
    if (vaultUnlocked) {
      for (const item of houseLibrary.adult ?? []) {
        list.push({ title: item.title, year: item.year, isAdult: true });
      }
    }
    return list;
  }, [houseLibrary, vaultUnlocked]);

  const handleLockVault = useCallback(() => {
    void dispatch(lockVaultThunk());
  }, [dispatch]);

  const activeDownloadsCount = telemetry?.active_torrents_count ?? queue.length;
  const offlineMessage = useMemo(() => offlineNotice(telemetry?.services), [telemetry?.services]);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Element;
      if (!menuRef.current?.contains(target) && !target.closest?.('.hl-bottombar')) {
        setMenuOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('pointerdown', onPointer);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onPointer);
    };
  }, [menuOpen]);

  const activePlayerColour = useMemo(() => {
    const fallback = titleColourFor(theaterTarget?.title ?? '', null);
    if (!theaterTarget) return fallback;
    const targetId = theaterTarget.itemId;
    if (targetId.startsWith('whisparr:')) return fallback;
    if (houseLibrary) {
      const groups: Array<['radarr' | 'sonarr', typeof houseLibrary.movies]> = [
        ['radarr', houseLibrary.movies ?? []],
        ['sonarr', houseLibrary.shows ?? []],
      ];
      for (const [service, items] of groups) {
        for (const item of items) {
          const qualified =
            item.title_id ?? (String(item.id).startsWith('qb:') ? String(item.id) : `${service}:${item.id}`);
          if (
            qualified === targetId ||
            String(item.id) === targetId ||
            (item.download_id && item.download_id === targetId)
          ) {
            return titleColourFor(item.title, item.colour);
          }
        }
      }
    }
    return fallback;
  }, [houseLibrary, theaterTarget]);

  const sharedModals = (
    <>
      <HousePlayer
        itemId={theaterTarget?.itemId ?? null}
        title={theaterTarget?.title ?? ''}
        titleColour={activePlayerColour}
        onClose={handleClosePlayer}
      />

      <VaultModal
        open={vaultModalOpen}
        unlocked={vaultUnlocked}
        onClose={() => setVaultModalOpen(false)}
        onChanged={handleVaultChanged}
      />

      <ActivityDrawer
        open={activityDrawerOpen}
        onClose={handleCloseActivityDrawer}
        events={activityEvents}
        unreadCount={activityUnreadCount}
        loading={activityLoading}
        error={activityError}
        lastSeenMs={activitySeenMs}
        onMarkAllRead={handleMarkActivityRead}
      />

      {isAdmin && (
        <SettingsModal
          open={settingsModalOpen}
          isAdmin={isAdmin}
          onClose={() => setSettingsModalOpen(false)}
          onSaved={() => void fetchTelemetryAndQueue()}
        />
      )}
    </>
  );

  const accountMenu = (
    <HouseAccountMenu
      id="hl-account-menu"
      menuOpen={menuOpen}
      username={auth.username}
      email={auth.email}
      isAdmin={isAdmin}
      activityUnreadCount={activityUnreadCount}
      offlineMessage={offlineMessage}
      jellyfinUrl={telemetry?.jellyfin_web_url}
      loggingOut={loggingOut}
      onCloseMenu={() => setMenuOpen(false)}
      onOpenActivity={() => setActivityDrawerOpen(true)}
      onOpenSettings={() => setSettingsModalOpen(true)}
      onNavigate={(tab) => handleSelectTab(tab)}
      onLogout={() => void handleLogout()}
    />
  );

  return (
    <HouseShell
      isHome={isHome}
      activeTab={activeTab}
      vaultUnlocked={vaultUnlocked}
      vaultExpiresIn={vaultExpiresIn}
      username={auth.username}
      activeDownloadsCount={activeDownloadsCount}
      offlineMessage={offlineMessage}
      loading={activeTab === 'maintenance' && maintenanceLoading}
      libraryTitles={libraryTitles}
      menuOpen={menuOpen}
      menuRef={menuRef}
      accountMenu={accountMenu}
      onGoHome={handleGoHome}
      onSelectTab={handleSelectTab}
      onSubmitSearch={handleRunSearch}
      onOpenVault={() => setVaultModalOpen(true)}
      onLockVault={handleLockVault}
      onToggleMenu={() => setMenuOpen((v) => !v)}
      modals={sharedModals}
    >
      {isHome ? (
        <HouseHome
          library={houseLibrary}
          libraryLoading={houseLibraryLoading}
          libraryError={houseLibraryError}
          playbackItems={playbackItems}
          vaultUnlocked={vaultUnlocked}
          onOpenTitle={handleOpenTitle}
          onOpenPlayer={handleOpenPlayer}
          onPrefetchManifest={handlePrefetchManifest}
          onOpenLibrary={() => handleSelectTab('library')}
          onOpenSearch={() => handleSelectTab('search')}
        />
      ) : (
        <>
          {activeTab === 'search' && (
            <HouseSearch
              library={houseLibrary}
              vaultUnlocked={vaultUnlocked}
              initialQuery={routeSearch.q ? undefined : pendingQuery}
              urlSearch={{
                q: routeSearch.q,
                cat: routeSearch.cat,
                fmt: routeSearch.fmt,
                sort: routeSearch.sort,
                page: routeSearch.page,
              }}
              onSyncSearchParams={handleSyncSearchParams}
              onOpenTitle={handleOpenTitle}
              onOpenPlayer={handleOpenPlayer}
              onPrefetchManifest={handlePrefetchManifest}
            />
          )}

          {activeTab === 'library' && (
            <HouseLibrary
              library={houseLibrary}
              libraryLoading={houseLibraryLoading}
              libraryError={houseLibraryError}
              playbackItems={playbackItems}
              vaultUnlocked={vaultUnlocked}
              onOpenTitle={handleOpenTitle}
            />
          )}

          {activeTab === 'title' && titleId && (
            <HouseTitlePage
              titleId={titleId}
              library={houseLibrary}
              vaultUnlocked={vaultUnlocked}
              onBack={handleGoBack}
              onOpenLibrary={() => handleSelectTab('library')}
              onOpenPlayer={handleOpenPlayer}
              onPrefetchManifest={handlePrefetchManifest}
            />
          )}

          {activeTab === 'downloads' && (
            <HouseDownloads
              queue={queue}
              loading={queueLoading}
              telemetry={telemetry}
              library={houseLibrary}
              vaultUnlocked={vaultUnlocked}
              onRefresh={() => void fetchTelemetryAndQueue()}
              onOpenPlayer={handleOpenPlayer}
              onOpenTitle={handleOpenTitle}
              onOpenSearch={(q) => handleRunSearch(q ?? '')}
            />
          )}

          {activeTab === 'maintenance' && (
            <MaintenanceView
              report={maintenanceReport}
              loading={maintenanceLoading}
              telemetry={telemetry}
              onRefresh={(force) => void fetchMaintenanceReport(Boolean(force))}
            />
          )}

          {activeTab === 'account' && (
            <AccountView
              username={auth.username}
              email={auth.email}
              isAdmin={isAdmin}
              vaultUnlocked={vaultUnlocked}
              loggingOut={loggingOut}
              onOpenVault={() => setVaultModalOpen(true)}
              onOpenAdmin={() => handleSelectTab('admin')}
              onLogout={() => void handleLogout()}
            />
          )}

          {activeTab === 'admin' && isAdmin && (
            <AdminView
              currentUsername={auth.username}
              onOpenSettings={() => setSettingsModalOpen(true)}
            />
          )}
        </>
      )}
    </HouseShell>
  );
}

import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useSearch } from '@tanstack/react-router';
import { muuviesApi } from '@/app/api';
import { logoutThunk } from '@/app/authSlice';
import { useAppDispatch, useAppSelector } from '@/app/hooks';
import { store } from '@/app/store';
import type {
  AuthConfigResponse,
  AuthMeResponse,
  ThemeMode,
  WorkspaceTab,
} from '@/types/api';
import { DownloadsView } from '@/features/downloads';
import { IdleLibraryView, SearchView } from '@/features/search';
import { MaintenanceView } from '@/features/maintenance';
import { AdminView } from '@/features/admin';
import { TheaterModal } from '@/features/player';
import {
  HistoryModal,
  PasskeysModal,
  SettingsModal,
  VaultModal,
} from '@/features/vault';
import { LoadingBar } from '@/components/ui';
import { gsap, useGSAP, prefersReducedMotion } from '@/motion/gsap';
import '@/styles/motion.scss';
import '@/styles/workspace.scss';
import ActivityDrawer from './ActivityDrawer';
import { AccountMenu } from './AccountMenu';
import { MobileHeader, MobileNav } from './MobileNav';
import { Sidebar } from './Sidebar';
import {
  readActivitySeenMs,
  readInitialQuery,
  readSidebarCollapsed,
  saveActivitySeenMs,
  saveSidebarCollapsed,
} from './shell';
import { useActivityFeed } from './useActivityFeed';
import { useTelemetryQueue } from './useTelemetryQueue';
import type { SearchRouteParams } from '@/router';

interface WorkspaceShellProps {
  activeTab: Exclude<WorkspaceTab, 'settings'>;
  initialSettingsOpen?: boolean;
  auth: AuthMeResponse;
  authConfig: AuthConfigResponse;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onLoggedOut: () => void;
}

export default function WorkspaceShell({
  activeTab,
  initialSettingsOpen = false,
  auth,
  authConfig,
  theme,
  onToggleTheme,
  onLoggedOut,
}: WorkspaceShellProps) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const routeSearch = useSearch({ strict: false }) as SearchRouteParams;
  const isAdmin = auth.role === 'admin';
  const loggingOut = useAppSelector((state) => state.auth.loggingOut);

  const [pendingQuery] = useState<string>(readInitialQuery);
  const theaterWatch = routeSearch.watch;
  const theaterTarget = theaterWatch
    ? { itemId: theaterWatch, title: routeSearch.watchTitle || theaterWatch }
    : null;

  const [vaultModalOpen, setVaultModalOpen] = useState(false);
  const [passkeysModalOpen, setPasskeysModalOpen] = useState(false);
  const [historyModalOpen, setHistoryModalOpen] = useState(false);
  const [activityDrawerOpen, setActivityDrawerOpen] = useState(false);
  const [activitySeenMs, setActivitySeenMs] = useState<number>(readActivitySeenMs);
  const [settingsModalOpen, setSettingsModalOpen] = useState(initialSettingsOpen);

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }, [activeTab]);

  const handleSelectTab = useCallback(
    (tab: Exclude<WorkspaceTab, 'settings'>) => {
      const target =
        tab === 'downloads'
          ? '/downloads'
          : tab === 'maintenance'
            ? '/maintenance'
            : tab === 'admin'
              ? '/admin'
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
    setHistoryModalOpen(false);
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
    setPasskeysModalOpen(false);
    setHistoryModalOpen(false);
    setSettingsModalOpen(false);
    try {
      sessionStorage.removeItem('muuvies_pending_q');
    } catch {
      // ignore storage errors
    }
    onLoggedOut();
  }, [dispatch, loggingOut, onLoggedOut, resetSessionState]);

  const activeDownloadsCount = telemetry?.active_torrents_count ?? queue.length;
  const offlineServices = (telemetry?.services || []).filter((svc) => !svc.connected);
  const continueWatching = playbackItems.filter((p) => !p.completed).slice(0, 4);
  const hostLabel = telemetry?.seedbox_host || (typeof window !== 'undefined' ? window.location.hostname : 'Seedbox');

  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(readSidebarCollapsed);
  const [cwExpanded, setCwExpanded] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  const desktopMenuRef = useRef<HTMLDivElement>(null);
  const mobileMenuRef = useRef<HTMLDivElement>(null);

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      saveSidebarCollapsed(next);
      return next;
    });
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!desktopMenuRef.current?.contains(target) && !mobileMenuRef.current?.contains(target)) {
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

  // Short fade-and-rise when switching sections.
  const mainRef = useRef<HTMLElement>(null);
  useGSAP(
    () => {
      if (!mainRef.current || prefersReducedMotion()) return;
      gsap.fromTo(
        mainRef.current.children,
        { autoAlpha: 0, y: 16 },
        { autoAlpha: 1, y: 0, duration: 0.5, ease: 'expo.out', stagger: 0.06, clearProps: 'transform,opacity,visibility' },
      );
    },
    { dependencies: [activeTab], scope: mainRef },
  );

  const renderAccountMenu = (id: string, upward = false) => (
    <AccountMenu
      id={id}
      upward={upward}
      menuOpen={menuOpen}
      username={auth.username}
      email={auth.email}
      isAdmin={isAdmin}
      vaultUnlocked={vaultUnlocked}
      loggingOut={loggingOut}
      onCloseMenu={() => setMenuOpen(false)}
      onOpenVault={() => setVaultModalOpen(true)}
      onOpenHistory={() => setHistoryModalOpen(true)}
      onOpenPasskeys={() => setPasskeysModalOpen(true)}
      onOpenSettings={() => setSettingsModalOpen(true)}
      onLogout={() => void handleLogout()}
    />
  );

  return (
    <div className="bp-shell ws-layout">
      <Sidebar
        collapsed={sidebarCollapsed}
        activeTab={activeTab}
        isAdmin={isAdmin}
        vaultUnlocked={vaultUnlocked}
        vaultExpiresIn={vaultExpiresIn}
        activityCount={activityUnreadCount}
        activityDrawerOpen={activityDrawerOpen}
        activeDownloadsCount={activeDownloadsCount}
        downloadSpeedFormatted={telemetry?.download_speed_formatted}
        continueWatching={continueWatching}
        cwExpanded={cwExpanded}
        username={auth.username}
        hostLabel={hostLabel}
        offlineCount={offlineServices.length}
        theme={theme}
        menuOpen={menuOpen}
        desktopMenuRef={desktopMenuRef}
        accountMenu={renderAccountMenu('ws-account-actions-desktop', true)}
        onToggleSidebar={toggleSidebar}
        onSelectTab={handleSelectTab}
        onOpenActivity={() => setActivityDrawerOpen(true)}
        onOpenVault={() => setVaultModalOpen(true)}
        onToggleCwExpanded={() => setCwExpanded((v) => !v)}
        onPrefetchManifest={handlePrefetchManifest}
        onOpenPlayer={handleOpenPlayer}
        onToggleMenu={() => setMenuOpen((v) => !v)}
        onToggleTheme={onToggleTheme}
      />

      <MobileHeader
        vaultUnlocked={vaultUnlocked}
        vaultExpiresIn={vaultExpiresIn}
        username={auth.username}
        email={auth.email}
        activityCount={activityUnreadCount}
        activityDrawerOpen={activityDrawerOpen}
        theme={theme}
        menuOpen={menuOpen}
        mobileMenuRef={mobileMenuRef}
        accountMenu={renderAccountMenu('ws-account-actions-mobile', false)}
        onSelectSearch={() => handleSelectTab('search')}
        onOpenVault={() => setVaultModalOpen(true)}
        onOpenActivity={() => setActivityDrawerOpen(true)}
        onToggleTheme={onToggleTheme}
        onToggleMenu={() => setMenuOpen((v) => !v)}
      />

      {/* Main Workspace Column */}
      <div className="ws-main-col">
        <LoadingBar active={activeTab === 'maintenance' && maintenanceLoading} />

        <main ref={mainRef} className="ws-main">
          {activeTab === 'search' && (
            <div className="bp-list" style={{ gap: '16px' }}>
              <SearchView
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
                onOpenPlayer={handleOpenPlayer}
                onPrefetchManifest={handlePrefetchManifest}
              />
              <IdleLibraryView
                vaultUnlocked={vaultUnlocked}
                playbackItems={playbackItems}
                onOpenPlayer={handleOpenPlayer}
                onPrefetchManifest={handlePrefetchManifest}
                onRunSearch={handleRunSearch}
              />
            </div>
          )}

          {activeTab === 'downloads' && (
            <DownloadsView
              queue={queue}
              loading={queueLoading}
              telemetry={telemetry}
              vaultUnlocked={vaultUnlocked}
              onRefresh={() => void fetchTelemetryAndQueue()}
              onOpenPlayer={handleOpenPlayer}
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

          {activeTab === 'admin' && isAdmin && (
            <AdminView
              currentUsername={auth.username}
              onOpenSettings={() => setSettingsModalOpen(true)}
            />
          )}
        </main>

        {/* Status line (dashboard .status-meta): seedbox facts, and services only when one is down. */}
        <footer className="ws-footer">
          <span>{telemetry?.seedbox_host || 'Seedbox'}</span>
          <span>DL {telemetry?.download_speed_formatted ?? '0 B/s'}</span>
          <span>UL {telemetry?.upload_speed_formatted ?? '0 B/s'}</span>
          <span>{telemetry?.free_disk_space_formatted ?? '—'} free</span>
          {telemetry?.services && telemetry.services.length > 0 && (
            offlineServices.length === 0 ? (
              <span>All services up</span>
            ) : (
              offlineServices.map((svc) => (
                <span key={svc.name} className="bp-accent" title={svc.status_code ? `HTTP ${svc.status_code}` : 'Offline'}>
                  {svc.name} offline
                </span>
              ))
            )
          )}
          {telemetry?.jellyfin_web_url && (
            <a href={telemetry.jellyfin_web_url} target="_blank" rel="noopener noreferrer" className="ws-footer-link">
              Jellyfin
            </a>
          )}
        </footer>
      </div>

      <MobileNav
        activeTab={activeTab}
        isAdmin={isAdmin}
        activeDownloadsCount={activeDownloadsCount}
        onSelectTab={handleSelectTab}
      />

      {/* Modals */}
      <TheaterModal
        itemId={theaterTarget?.itemId ?? null}
        title={theaterTarget?.title ?? ''}
        onClose={handleClosePlayer}
      />

      <VaultModal
        open={vaultModalOpen}
        unlocked={vaultUnlocked}
        onClose={() => setVaultModalOpen(false)}
        onChanged={handleVaultChanged}
      />

      <PasskeysModal open={passkeysModalOpen} onClose={() => setPasskeysModalOpen(false)} />

      <HistoryModal open={historyModalOpen} onClose={() => setHistoryModalOpen(false)} />

      <ActivityDrawer
        open={activityDrawerOpen}
        onClose={handleCloseActivityDrawer}
        events={activityEvents}
        unreadCount={activityUnreadCount}
        loading={activityLoading}
        error={activityError}
        theme={theme}
        onToggleTheme={onToggleTheme}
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
    </div>
  );
}

import { Suspense, lazy, useCallback, useEffect, useRef } from 'react';
import { Navigate, Outlet, useNavigate, useParams } from '@tanstack/react-router';
import {
  clearSession,
  loadAuthConfigThunk,
  loadSessionThunk,
} from '@/app/authSlice';
import { useAppDispatch, useAppSelector } from '@/app/hooks';
import { applyLook } from '@/app/lookSlice';
import { toggleTheme } from '@/app/themeSlice';
import { applyTheme } from '@/lib/theme';
import type { WorkspaceTab } from '@/types/api';

const AuthPage = lazy(() => import('@/features/auth'));
const LandingPage = lazy(() => import('@/features/landing'));
const WorkspaceShell = lazy(() => import('@/features/shell'));

export function RootLayout() {
  const dispatch = useAppDispatch();
  const auth = useAppSelector((state) => state.auth.session);
  const theme = useAppSelector((state) => state.theme.mode);
  const isInitialTheme = useRef(true);

  useEffect(() => {
    const animate = !isInitialTheme.current;
    isInitialTheme.current = false;
    applyTheme(theme, animate);
  }, [theme]);

  useEffect(() => {
    if (!auth?.authenticated) {
      applyLook('classic', false, false);
    }
  }, [auth?.authenticated]);

  useEffect(() => {
    const sessionPromise = dispatch(loadSessionThunk());
    const configPromise = dispatch(loadAuthConfigThunk());
    return () => {
      sessionPromise.abort();
      configPromise.abort();
    };
  }, [dispatch]);

  if (!auth) {
    return <div className="bp-shell" aria-busy="true" />;
  }

  return (
    <Suspense fallback={<div className="bp-shell" aria-busy="true" />}>
      <Outlet />
    </Suspense>
  );
}

export function IndexView() {
  const dispatch = useAppDispatch();
  const auth = useAppSelector((state) => state.auth.session);
  const authConfig = useAppSelector((state) => state.auth.config);
  const theme = useAppSelector((state) => state.theme.mode);
  const navigate = useNavigate();

  const handleToggleTheme = useCallback(() => {
    dispatch(toggleTheme());
  }, [dispatch]);

  const handleLoggedOut = useCallback(() => {
    dispatch(clearSession());
    void navigate({ to: '/', replace: true });
  }, [dispatch, navigate]);

  if (!auth) return null;

  if (auth.authenticated) {
    return (
      <WorkspaceShell
        activeTab="search"
        isHome
        auth={auth}
        authConfig={authConfig}
        theme={theme}
        onToggleTheme={handleToggleTheme}
        onLoggedOut={handleLoggedOut}
      />
    );
  }

  return (
    <LandingPage
      allowRegistration={authConfig.allow_registration}
      theme={theme}
      onToggleTheme={handleToggleTheme}
    />
  );
}

export function AuthRouteView({ allowAuthenticated = false }: { allowAuthenticated?: boolean }) {
  const dispatch = useAppDispatch();
  const auth = useAppSelector((state) => state.auth.session);
  const authConfig = useAppSelector((state) => state.auth.config);
  const theme = useAppSelector((state) => state.theme.mode);
  const navigate = useNavigate();

  const handleToggleTheme = useCallback(() => {
    dispatch(toggleTheme());
  }, [dispatch]);

  const handleAuthenticated = useCallback(async () => {
    await dispatch(loadSessionThunk());
    void navigate({ to: '/', replace: true });
  }, [dispatch, navigate]);

  if (!auth) return null;

  if (auth.authenticated && !allowAuthenticated) {
    return <Navigate to="/" replace />;
  }

  return (
    <AuthPage
      allowRegistration={authConfig.allow_registration}
      inviteRequired={authConfig.invite_required}
      theme={theme}
      onToggleTheme={handleToggleTheme}
      onAuthenticated={handleAuthenticated}
    />
  );
}

export function WorkspaceRouteView({
  tab,
  initialSettingsOpen = false,
}: {
  tab: Exclude<WorkspaceTab, 'settings'>;
  initialSettingsOpen?: boolean;
}) {
  const dispatch = useAppDispatch();
  const auth = useAppSelector((state) => state.auth.session);
  const authConfig = useAppSelector((state) => state.auth.config);
  const theme = useAppSelector((state) => state.theme.mode);
  const navigate = useNavigate();

  const handleToggleTheme = useCallback(() => {
    dispatch(toggleTheme());
  }, [dispatch]);

  const handleLoggedOut = useCallback(() => {
    dispatch(clearSession());
    void navigate({ to: '/', replace: true });
  }, [dispatch, navigate]);

  if (!auth) return null;

  if (!auth.authenticated) {
    return <Navigate to="/login" replace />;
  }

  if (tab === 'admin' && auth.role !== 'admin') {
    return <Navigate to="/" replace />;
  }

  return (
    <WorkspaceShell
      activeTab={tab}
      initialSettingsOpen={initialSettingsOpen}
      auth={auth}
      authConfig={authConfig}
      theme={theme}
      onToggleTheme={handleToggleTheme}
      onLoggedOut={handleLoggedOut}
    />
  );
}

export function TitleRouteView() {
  const { titleId: rawTitleId } = useParams({ strict: false }) as { titleId?: string };
  const titleId = rawTitleId
    ? (() => {
        try {
          return decodeURIComponent(rawTitleId);
        } catch {
          return rawTitleId;
        }
      })()
    : undefined;
  const dispatch = useAppDispatch();
  const auth = useAppSelector((state) => state.auth.session);
  const authConfig = useAppSelector((state) => state.auth.config);
  const theme = useAppSelector((state) => state.theme.mode);
  const navigate = useNavigate();

  const handleToggleTheme = useCallback(() => {
    dispatch(toggleTheme());
  }, [dispatch]);

  const handleLoggedOut = useCallback(() => {
    dispatch(clearSession());
    void navigate({ to: '/', replace: true });
  }, [dispatch, navigate]);

  if (!auth) return null;

  if (!auth.authenticated) {
    return <Navigate to="/login" replace />;
  }

  return (
    <WorkspaceShell
      activeTab="title"
      titleId={titleId}
      auth={auth}
      authConfig={authConfig}
      theme={theme}
      onToggleTheme={handleToggleTheme}
      onLoggedOut={handleLoggedOut}
    />
  );
}

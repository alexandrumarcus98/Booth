import {
  createRootRoute,
  createRoute,
  createRouter,
} from '@tanstack/react-router';
import type { CategoryKey, FormatKey, SortKey } from '@/features/search/types';
import {
  AuthRouteView,
  IndexView,
  RootLayout,
  TitleRouteView,
  WorkspaceRouteView,
} from './routerViews';

export interface WatchSearchParams {
  watch?: string;
  watchTitle?: string;
}

export interface SearchRouteParams extends WatchSearchParams {
  q?: string;
  cat?: CategoryKey;
  fmt?: FormatKey;
  sort?: SortKey;
  page?: number;
}

const VALID_CATEGORIES = new Set<CategoryKey>(['all', 'movies', 'tv', 'adult', 'games']);
const VALID_FORMATS = new Set<FormatKey>([
  'all',
  '2160p',
  '1080p',
  '720p',
  '480p',
  'mp4',
  'hevc',
  'vr',
]);
const VALID_SORTS = new Set<SortKey>(['smart', 'seeders', 'size_desc', 'size_asc', 'newest', 'resolution_desc']);

function validateWatchParams(search: Record<string, unknown>): WatchSearchParams {
  const watch = typeof search.watch === 'string' && search.watch.trim() ? search.watch : undefined;
  const watchTitle =
    watch && typeof search.watchTitle === 'string' && search.watchTitle.trim()
      ? search.watchTitle
      : undefined;
  return {
    ...(watch ? { watch } : {}),
    ...(watchTitle ? { watchTitle } : {}),
  };
}

function validateSearchParams(search: Record<string, unknown>): SearchRouteParams {
  const q = typeof search.q === 'string' && search.q.trim() ? search.q : undefined;
  const cat =
    typeof search.cat === 'string' && VALID_CATEGORIES.has(search.cat as CategoryKey)
      ? (search.cat as CategoryKey)
      : undefined;
  const fmt =
    typeof search.fmt === 'string' && VALID_FORMATS.has(search.fmt as FormatKey)
      ? (search.fmt as FormatKey)
      : undefined;
  const sort =
    typeof search.sort === 'string' && VALID_SORTS.has(search.sort as SortKey)
      ? (search.sort as SortKey)
      : undefined;
  const rawPage = Number(search.page);
  const page = Number.isInteger(rawPage) && rawPage > 1 ? rawPage : undefined;

  return {
    ...validateWatchParams(search),
    ...(q ? { q } : {}),
    ...(cat && cat !== 'all' ? { cat } : {}),
    ...(fmt && fmt !== 'all' ? { fmt } : {}),
    ...(sort && sort !== 'smart' ? { sort } : {}),
    ...(page ? { page } : {}),
  };
}

const rootRoute = createRootRoute({
  component: RootLayout,
  validateSearch: validateWatchParams,
});

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  validateSearch: validateSearchParams,
  component: IndexView,
});

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  component: () => <AuthRouteView />,
});

const registerRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/register',
  component: () => <AuthRouteView />,
});

const resetPasswordRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reset-password',
  component: () => <AuthRouteView allowAuthenticated />,
});

const searchRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/search',
  validateSearch: validateSearchParams,
  component: () => <WorkspaceRouteView tab="search" />,
});

const libraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/library',
  validateSearch: validateWatchParams,
  component: () => <WorkspaceRouteView tab="library" />,
});

const titleRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/title/$titleId',
  validateSearch: validateWatchParams,
  component: TitleRouteView,
});

const accountRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/account',
  validateSearch: validateWatchParams,
  component: () => <WorkspaceRouteView tab="account" />,
});

const downloadsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/downloads',
  validateSearch: validateWatchParams,
  component: () => <WorkspaceRouteView tab="downloads" />,
});

const maintenanceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/maintenance',
  validateSearch: validateWatchParams,
  component: () => <WorkspaceRouteView tab="maintenance" />,
});

const adminRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/admin',
  validateSearch: validateWatchParams,
  component: () => <WorkspaceRouteView tab="admin" />,
});

const settingsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings',
  validateSearch: validateWatchParams,
  component: () => <WorkspaceRouteView tab="search" initialSettingsOpen />,
});

const routeTree = rootRoute.addChildren([
  indexRoute,
  loginRoute,
  registerRoute,
  resetPasswordRoute,
  searchRoute,
  libraryRoute,
  titleRoute,
  accountRoute,
  downloadsRoute,
  maintenanceRoute,
  adminRoute,
  settingsRoute,
]);

export const router = createRouter({
  routeTree,
  scrollRestoration: true,
});

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}

import { createApi, type BaseQueryFn } from '@reduxjs/toolkit/query/react';
import { markActivitySafe, markMaintenanceSafe, markPlaybackSafe } from '@/app/vaultSlice';
import { ApiError, apiFetch } from '@/lib/api';

export function clearMaintenanceDraft(draft: MaintenanceReport) {
  draft.stalled_torrents = [];
  draft.arr_warnings = [];
  draft.indexer_issues = [];
  draft.duplicates = [];
  draft.heavy_files = [];
  draft.reclaimable_gb = 0;
  draft.seeding_locked_gb = 0;
  draft.issue_count = 0;
}
import type {
  AdminAuditResponse,
  AdminUserItem,
  AdminUsersResponse,
  AdminUserUpdateRequest,
  AiRankingInfo,
  GrabHistoryItem,
  LibraryResponse,
  MaintenanceReport,
  PlaybackProgressItem,
  QueueTorrentItem,
  SearchResponse,
  SearchResultItem,
  StreamManifestResponse,
  SubtitleListResponse,
  SuggestionItem,
  TelemetryResponse,
  TitleResponse,
} from '@/types/api';

export interface ApiFetchArgs {
  url: string;
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
}

export interface ApiBaseError {
  status: number;
  message: string;
}

const apiFetchBaseQuery: BaseQueryFn<ApiFetchArgs, unknown, ApiBaseError> = async (
  { url, method, body, headers },
  api,
) => {
  try {
    const data = await apiFetch<unknown>(url, {
      method,
      signal: api.signal,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    return { data };
  } catch (err) {
    if (err instanceof ApiError) {
      return { error: { status: err.status, message: err.message } };
    }
    return {
      error: {
        status: 0,
        message: err instanceof Error ? err.message : 'Request failed.',
      },
    };
  }
};

export interface SearchMediaArgs {
  query: string;
  category: string;
  format_filter: string;
  expand_format?: boolean;
  sort_by: string;
  deep: boolean;
  page?: number;
  page_size?: number;
  limit?: number;
  prefetch?: boolean;
}

export const muuviesApi = createApi({
  reducerPath: 'muuviesApi',
  baseQuery: apiFetchBaseQuery,
  tagTypes: ['Telemetry', 'Queue', 'Maintenance', 'Users', 'Playback', 'Manifest', 'Search', 'Activity', 'Library'],
  endpoints: (builder) => ({
    getTelemetry: builder.query<TelemetryResponse, void>({
      query: () => ({ url: '/api/telemetry' }),
      providesTags: ['Telemetry'],
    }),
    getQueue: builder.query<QueueTorrentItem[], void>({
      query: () => ({ url: '/api/queue' }),
      transformResponse: (res: QueueTorrentItem[]) => (Array.isArray(res) ? res : []),
      providesTags: ['Queue'],
    }),
    getLibrary: builder.query<LibraryResponse, boolean>({
      query: () => ({ url: '/api/library' }),
      keepUnusedDataFor: 120,
      providesTags: ['Library'],
    }),
    getTitle: builder.query<TitleResponse, { titleId: string; vaultUnlocked: boolean }>({
      query: ({ titleId }) => ({ url: `/api/title/${encodeURIComponent(titleId)}` }),
      keepUnusedDataFor: 60,
      providesTags: (_result, _error, { titleId }) => [
        'Library',
        'Playback',
        'Queue',
        { type: 'Library', id: titleId },
      ],
    }),
    refreshLibrary: builder.mutation<LibraryResponse, boolean>({
      query: () => ({ url: '/api/library?refresh=1' }),
      async onQueryStarted(vaultUnlocked, { dispatch, queryFulfilled }) {
        try {
          const { data } = await queryFulfilled;
          dispatch(
            muuviesApi.util.updateQueryData('getLibrary', vaultUnlocked, () => data),
          );
        } catch {
          // Keep existing cached library on refresh failure.
        }
      },
    }),
    queueAction: builder.mutation<unknown, { hashes: string[]; action: 'pause' | 'resume' | 'delete'; delete_files?: boolean }>({
      query: (body) => ({ url: '/api/queue/action', method: 'POST', body }),
      invalidatesTags: ['Queue', 'Telemetry', 'Activity', 'Library'],
    }),
    startStreamMode: builder.mutation<unknown, string>({
      query: (hash) => ({
        url: `/api/stream/qb/${encodeURIComponent(hash)}/stream-mode`,
        method: 'POST',
      }),
      invalidatesTags: ['Queue'],
    }),
    quickGrab: builder.mutation<{ info_hash?: string | null }, Record<string, unknown>>({
      query: (body) => ({ url: '/api/grab/quick', method: 'POST', body }),
      invalidatesTags: ['Queue', 'Telemetry', 'Activity', 'Library'],
    }),
    arrGrab: builder.mutation<unknown, Record<string, unknown>>({
      query: (body) => ({ url: '/api/grab/arr', method: 'POST', body }),
      invalidatesTags: ['Queue', 'Telemetry', 'Activity', 'Library'],
    }),
    getStreamManifest: builder.query<StreamManifestResponse, { itemId: string; title?: string }>({
      query: ({ itemId, title }) => ({
        url: title
          ? `/api/stream/${encodeURIComponent(itemId)}/manifest?title=${encodeURIComponent(title)}`
          : `/api/stream/${encodeURIComponent(itemId)}/manifest`,
      }),
      serializeQueryArgs: ({ queryArgs }) => queryArgs.itemId,
      keepUnusedDataFor: 60,
      providesTags: (_res, _err, { itemId }) => [{ type: 'Manifest', id: itemId }],
    }),
    // Subtitle tracks for the open stream; the URL carries the stream token.
    getSubtitleTracks: builder.query<SubtitleListResponse, string>({
      query: (url) => ({ url }),
      keepUnusedDataFor: 30,
    }),
    getPlaybackProgress: builder.query<PlaybackProgressItem[], void>({
      query: () => ({ url: '/api/playback/progress' }),
      transformResponse: (res: PlaybackProgressItem[] | { items?: PlaybackProgressItem[] }) =>
        Array.isArray(res) ? res : res.items || [],
      providesTags: ['Playback'],
      async onQueryStarted(_arg, { getState, queryFulfilled, dispatch }) {
        const stateAtStart = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        const unlockedAtStart = stateAtStart?.unlocked ?? false;
        const genAtStart = stateAtStart?.generation ?? 0;
        try {
          await queryFulfilled;
        } catch {
          return;
        }
        const stateNow = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        if (!stateNow?.unlocked) {
          if (!unlockedAtStart && stateNow?.generation === genAtStart) {
            dispatch(markPlaybackSafe(genAtStart));
          } else {
            dispatch(
              muuviesApi.util.updateQueryData('getPlaybackProgress', undefined, (draft) =>
                draft.filter(
                  (p) =>
                    !p.item_id.startsWith('whisparr:') &&
                    (!p.item_id.startsWith('qb:') ||
                      muuviesApi.endpoints.getStreamManifest.select({ itemId: p.item_id })(
                        getState() as never,
                      )?.data?.is_adult === false),
                ),
              ),
            );
          }
        }
      },
    }),
    savePlaybackProgress: builder.mutation<
      unknown,
      { item_id: string; title: string; position_seconds: number; duration_seconds: number; completed?: boolean }
    >({
      query: (body) => ({ url: '/api/playback/progress', method: 'POST', body }),
      // Don't invalidate the manifest: the player saves every 10 s and on every
      // pause/seek, and each refetch re-asks qBittorrent and Jellyfin. Patch the
      // cached resume point instead so reopening the item resumes correctly.
      invalidatesTags: ['Playback'],
      async onQueryStarted({ item_id, position_seconds }, { dispatch, queryFulfilled }) {
        try {
          await queryFulfilled;
        } catch {
          return;
        }
        dispatch(
          muuviesApi.util.updateQueryData('getStreamManifest', { itemId: item_id }, (draft) => {
            draft.resume_seconds = position_seconds;
          }),
        );
      },
    }),
    getMaintenanceStatus: builder.query<MaintenanceReport, boolean | void>({
      query: (refresh) => ({
        url: refresh ? '/api/maintenance/status?refresh=true' : '/api/maintenance/status',
      }),
      providesTags: ['Maintenance'],
      async onQueryStarted(arg, { getState, queryFulfilled, dispatch }) {
        const stateAtStart = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        const unlockedAtStart = stateAtStart?.unlocked ?? false;
        const genAtStart = stateAtStart?.generation ?? 0;
        try {
          await queryFulfilled;
        } catch {
          return;
        }
        const stateNow = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        if (!stateNow?.unlocked) {
          if (!unlockedAtStart && stateNow?.generation === genAtStart) {
            dispatch(markMaintenanceSafe(genAtStart));
          } else {
            dispatch(muuviesApi.util.updateQueryData('getMaintenanceStatus', arg, clearMaintenanceDraft));
          }
        }
      },
    }),
    maintenanceRunCleanup: builder.mutation<unknown, { path: string; body?: unknown }>({
      query: ({ path, body }) => ({ url: path, method: 'POST', body }),
      invalidatesTags: ['Maintenance', 'Queue', 'Activity'],
    }),
    getAdminUsers: builder.query<AdminUsersResponse, void>({
      query: () => ({ url: '/api/admin/users' }),
      providesTags: ['Users'],
    }),
    updateAdminUser: builder.mutation<AdminUserItem, { userId: number; patch: AdminUserUpdateRequest }>({
      query: ({ userId, patch }) => ({
        url: `/api/admin/users/${userId}`,
        method: 'PATCH',
        body: patch,
      }),
      invalidatesTags: ['Users', 'Activity'],
    }),
    getGrabHistory: builder.query<GrabHistoryItem[], number | void>({
      query: (limit) => ({ url: `/api/grab/history?limit=${limit ?? 25}` }),
      transformResponse: (res: GrabHistoryItem[]) => (Array.isArray(res) ? res : []),
      providesTags: ['Activity'],
      async onQueryStarted(arg, { getState, queryFulfilled, dispatch }) {
        const stateAtStart = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        const unlockedAtStart = stateAtStart?.unlocked ?? false;
        const genAtStart = stateAtStart?.generation ?? 0;
        try {
          await queryFulfilled;
        } catch {
          return;
        }
        const stateNow = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        if (!stateNow?.unlocked) {
          if (!unlockedAtStart && stateNow?.generation === genAtStart) {
            dispatch(markActivitySafe(genAtStart));
          } else {
            dispatch(muuviesApi.util.updateQueryData('getGrabHistory', arg, () => []));
          }
        }
      },
    }),
    getAdminAudit: builder.query<AdminAuditResponse, number | void>({
      query: (limit) => ({ url: `/api/admin/audit?limit=${limit ?? 50}` }),
      transformResponse: (res: AdminAuditResponse) => ({
        items: Array.isArray(res?.items) ? res.items : [],
        next_before_id: res?.next_before_id ?? null,
      }),
      providesTags: ['Activity'],
      async onQueryStarted(arg, { getState, queryFulfilled, dispatch }) {
        const stateAtStart = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        const unlockedAtStart = stateAtStart?.unlocked ?? false;
        const genAtStart = stateAtStart?.generation ?? 0;
        try {
          await queryFulfilled;
        } catch {
          return;
        }
        const stateNow = (getState() as { vault?: { unlocked?: boolean; generation?: number } })
          .vault;
        if (!stateNow?.unlocked) {
          if (!unlockedAtStart && stateNow?.generation === genAtStart) {
            dispatch(markActivitySafe(genAtStart));
          } else {
            dispatch(
              muuviesApi.util.updateQueryData('getAdminAudit', arg, (draft) => {
                draft.items = [];
                draft.next_before_id = null;
              }),
            );
          }
        }
      },
    }),
    searchMedia: builder.query<SearchResponse, SearchMediaArgs>({
      query: ({ prefetch, ...body }) => ({
        url: '/api/search',
        method: 'POST',
        body,
        headers: prefetch ? { 'X-Prefetch': '1' } : undefined,
      }),
      providesTags: ['Search'],
    }),
    suggestMedia: builder.query<SuggestionItem[], string>({
      query: (q) => ({ url: `/api/suggest?q=${encodeURIComponent(q)}` }),
      transformResponse: (data: SuggestionItem[] | { suggestions?: SuggestionItem[] }) =>
        Array.isArray(data) ? data : data.suggestions || [],
      providesTags: ['Search'],
    }),
    aiPick: builder.mutation<
      AiRankingInfo,
      { query: string; category: string; format_filter: string; candidates: SearchResultItem[] }
    >({
      query: (body) => ({ url: '/api/search/ai-pick', method: 'POST', body }),
    }),
  }),
});

export const {
  useGetTelemetryQuery,
  useGetQueueQuery,
  useGetLibraryQuery,
  useGetTitleQuery,
  useRefreshLibraryMutation,
  useQueueActionMutation,
  useStartStreamModeMutation,
  useQuickGrabMutation,
  useArrGrabMutation,
  useGetStreamManifestQuery,
  useGetSubtitleTracksQuery,
  useGetPlaybackProgressQuery,
  useSavePlaybackProgressMutation,
  useGetMaintenanceStatusQuery,
  useLazyGetMaintenanceStatusQuery,
  useMaintenanceRunCleanupMutation,
  useGetAdminUsersQuery,
  useUpdateAdminUserMutation,
  useGetGrabHistoryQuery,
  useGetAdminAuditQuery,
  useAiPickMutation,
} = muuviesApi;

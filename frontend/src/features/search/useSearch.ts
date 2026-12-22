import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import {
  muuviesApi,
  useAiPickMutation,
  useArrGrabMutation,
  useQuickGrabMutation,
} from '@/app/api';
import { useAppDispatch } from '@/app/hooks';
import type {
  AiRankingInfo,
  SearchResultItem,
  SuggestionItem,
} from '@/types/api';
import {
  canExpandFormat,
  collectNewPendingResults,
  formatExpandLabel,
  isAdultCategory,
  isAdultResultRow,
  itemMergeKey,
  matchesClientCategory,
  matchesFormatFilter,
  MAX_CLIENT_RESULTS,
  mergeSearchResults,
  PAGE_SIZE,
  refreshCachedRowsInPlace,
  resolveArrTarget,
  sortWithDisplayLock,
} from './release';
import {
  canCommitLiveSearch,
  LIVE_SEARCH_DEBOUNCE_MS,
  shouldSkipLiveSearchForNetwork,
  shouldTriggerLiveSearch,
} from './liveSearch';
import type { CategoryKey, FormatKey, SearchUrlState, SortKey } from './types';

interface SseLocalPayload {
  query?: string;
  category?: string;
  cached?: boolean;
  results?: SearchResultItem[];
  ai_ranking?: AiRankingInfo | null;
}

interface SseBatchPayload {
  indexer?: string;
  duration_ms?: number;
  results?: SearchResultItem[];
}

interface SseDonePayload {
  ranking?: string[];
  ai_ranking?: AiRankingInfo | null;
}

function buildUrlKey(state: SearchUrlState): string {
  return JSON.stringify({
    q: (state.q ?? '').trim(),
    cat: state.cat ?? 'all',
    fmt: state.fmt ?? 'all',
    sort: state.sort ?? 'smart',
    page: state.page && state.page > 1 ? state.page : 1,
  });
}

interface FetchedSetMeta {
  query: string;
  rawQuery: string;
  category: CategoryKey;
  deep: boolean;
  vaultUnlocked: boolean;
}

function canReuseFetchedSet(
  meta: FetchedSetMeta | null,
  qText: string,
  targetCat: CategoryKey,
  deepFlag: boolean,
  isVaultOpen: boolean,
): boolean {
  if (!meta) return false;
  if (meta.query !== qText.trim().toLowerCase()) return false;
  if (meta.deep !== deepFlag) return false;
  if (meta.vaultUnlocked !== isVaultOpen) return false;
  if (meta.category === targetCat) return true;
  return meta.category === 'all' && (targetCat === 'movies' || targetCat === 'tv');
}

interface SearchQueryState {
  query: string;
  category: CategoryKey;
  formatFilter: FormatKey;
  sortBy: SortKey;
  deep: boolean;
  page: number;
}

type SearchQueryAction =
  | { type: 'SET_QUERY'; query: string }
  | { type: 'SET_CATEGORY'; category: CategoryKey; formatFilter?: FormatKey }
  | { type: 'SET_FORMAT'; formatFilter: FormatKey }
  | { type: 'SET_SORT'; sortBy: SortKey }
  | { type: 'SET_DEEP'; deep: boolean }
  | { type: 'SET_PAGE'; page: number }
  | {
      type: 'SET_FROM_URL';
      query: string;
      category: CategoryKey;
      formatFilter: FormatKey;
      sortBy: SortKey;
      page: number;
    }
  | { type: 'VAULT_LOCKED' };

function searchQueryReducer(state: SearchQueryState, action: SearchQueryAction): SearchQueryState {
  switch (action.type) {
    case 'SET_QUERY':
      return { ...state, query: action.query };
    case 'SET_CATEGORY':
      return {
        ...state,
        category: action.category,
        formatFilter: action.formatFilter ?? state.formatFilter,
        page: 1,
      };
    case 'SET_FORMAT':
      return { ...state, formatFilter: action.formatFilter, page: 1 };
    case 'SET_SORT':
      return { ...state, sortBy: action.sortBy, page: 1 };
    case 'SET_DEEP':
      return { ...state, deep: action.deep };
    case 'SET_PAGE':
      return { ...state, page: action.page };
    case 'SET_FROM_URL':
      return {
        ...state,
        query: action.query,
        category: action.category,
        formatFilter: action.formatFilter,
        sortBy: action.sortBy,
        page: action.page,
      };
    case 'VAULT_LOCKED':
      return {
        ...state,
        formatFilter: state.formatFilter === 'vr' ? 'all' : state.formatFilter,
        category: state.category === 'adult' ? 'all' : state.category,
        page: 1,
      };
    default:
      return state;
  }
}

interface AbortHandle {
  abort: () => void;
  isAborted: () => boolean;
  settled?: Promise<void>;
}

interface UseSearchOptions {
  vaultUnlocked: boolean;
  initialQuery: string;
  urlSearch?: SearchUrlState;
  onSyncSearchParams?: (next: SearchUrlState) => void;
  onOpenPlayer: (itemId: string, title: string) => void;
  onBeforeSearch?: (query: string, category: CategoryKey) => void;
  onClearSearch?: () => void;
  onVaultLockedCleanup?: (isAdultTab: boolean) => void;
}

export function useSearch({
  vaultUnlocked,
  initialQuery,
  urlSearch,
  onSyncSearchParams,
  onOpenPlayer,
  onBeforeSearch,
  onClearSearch,
  onVaultLockedCleanup,
}: UseSearchOptions) {
  const dispatchReq = useAppDispatch();
  const [aiPickMutation] = useAiPickMutation();
  const [quickGrabMutation] = useQuickGrabMutation();
  const [arrGrabMutation] = useArrGrabMutation();

  const [filterState, dispatch] = useReducer(searchQueryReducer, {
    query: urlSearch?.q ?? initialQuery,
    category: urlSearch?.cat ?? 'all',
    formatFilter: urlSearch?.fmt ?? 'all',
    sortBy: urlSearch?.sort ?? 'smart',
    deep: false,
    page: urlSearch?.page ?? 1,
  });

  const { query, category, formatFilter, sortBy, deep, page } = filterState;

  const [suggestions, setSuggestions] = useState<SuggestionItem[]>([]);
  const [suggestOpen, setSuggestOpen] = useState(false);
  const [activeSuggestIdx, setActiveSuggestIdx] = useState(-1);

  const [rawResults, setRawResults] = useState<SearchResultItem[]>([]);
  const [appliedRanking, setAppliedRanking] = useState<string[] | null>(null);
  const [lockedOrder, setLockedOrder] = useState<string[] | null>(null);
  const [pendingMoreCount, setPendingMoreCount] = useState(0);
  const [fetchedMeta, setFetchedMeta] = useState<FetchedSetMeta | null>(null);
  const [resultsCategory, setResultsCategory] = useState<string>('all');
  const [hasSearched, setHasSearched] = useState(false);
  const [searching, setSearching] = useState(false);
  // The running search was started by typing, not submitted.
  const [liveSearching, setLiveSearching] = useState(false);
  const [expandingFormat, setExpandingFormat] = useState(false);
  const [expandedFormats, setExpandedFormats] = useState<FormatKey[]>([]);
  const [searchError, setSearchError] = useState<string | null>(null);

  const [aiRanking, setAiRanking] = useState<AiRankingInfo | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);

  const [grabbingMap, setGrabbingMap] = useState<Record<string, boolean>>({});
  const [grabbedMap, setGrabbedMap] = useState<Record<string, boolean>>({});
  const [grabNotice, setGrabNotice] = useState<string | null>(null);

  const searchAbortRef = useRef<AbortHandle | null>(null);
  const expandAbortRef = useRef<AbortHandle | null>(null);
  const searchSeqRef = useRef(0);
  const suggestAbortRef = useRef<AbortHandle | null>(null);
  const prefetchAbortRef = useRef<AbortHandle | null>(null);
  const activeTypePrefetchRef = useRef(false);
  const latestRawResultsRef = useRef<SearchResultItem[]>([]);
  latestRawResultsRef.current = rawResults;
  const pendingResultsRef = useRef<SearchResultItem[]>([]);
  const pendingRankingRef = useRef<string[] | null>(null);
  const pendingAiRankingRef = useRef<AiRankingInfo | null>(null);
  const userPickedAiRef = useRef(false);
  const userAcceptedUpdateRef = useRef(false);
  const fetchedMetaRef = useRef<FetchedSetMeta | null>(null);
  fetchedMetaRef.current = fetchedMeta;
  const inFlightMetaRef = useRef<FetchedSetMeta | null>(null);
  const vaultUnlockedRef = useRef(vaultUnlocked);
  vaultUnlockedRef.current = vaultUnlocked;
  const activeFilterRef = useRef<{ category: CategoryKey; formatFilter: FormatKey }>({
    category,
    formatFilter,
  });
  activeFilterRef.current = { category, formatFilter };
  const lastInitialQueryRef = useRef<string>('');
  const lastUrlKeyRef = useRef<string>(buildUrlKey({}));

  const fetchedCategory: CategoryKey = fetchedMeta?.category ?? 'all';
  const effectiveFormat: FormatKey = formatFilter === 'vr' && !vaultUnlocked ? 'all' : formatFilter;

  const rankingOrder = useMemo(() => {
    if (!appliedRanking || appliedRanking.length === 0) return null;
    const map = new Map<string, number>();
    appliedRanking.forEach((guid, idx) => map.set(guid, idx));
    return map;
  }, [appliedRanking]);

  const filteredSortedResults = useMemo(() => {
    const filtered = rawResults.filter(
      (item) =>
        matchesClientCategory(item, category, fetchedCategory) &&
        matchesFormatFilter(item, effectiveFormat),
    );
    return sortWithDisplayLock(filtered, sortBy, rankingOrder, lockedOrder);
  }, [rawResults, category, fetchedCategory, effectiveFormat, sortBy, rankingOrder, lockedOrder]);

  const displayedKeysRef = useRef<string[]>([]);
  displayedKeysRef.current = filteredSortedResults.map(itemMergeKey);

  const totalFound = filteredSortedResults.length;
  const totalPages = totalFound > 0 ? Math.max(1, Math.ceil(totalFound / PAGE_SIZE)) : 1;
  const effectivePage = Math.max(1, Math.min(page, totalPages));

  const results = useMemo(() => {
    const startIdx = (effectivePage - 1) * PAGE_SIZE;
    return filteredSortedResults.slice(startIdx, startIdx + PAGE_SIZE);
  }, [filteredSortedResults, effectivePage]);

  const visibleAiRanking = useMemo(() => {
    if (!aiRanking) return null;
    if (!aiRanking.recommended_guid) return aiRanking;
    const stillVisible = filteredSortedResults.some((item) => item.guid === aiRanking.recommended_guid);
    return stillVisible ? aiRanking : null;
  }, [aiRanking, filteredSortedResults]);

  const syncUrlParams = useCallback(
    (next: SearchUrlState) => {
      lastUrlKeyRef.current = buildUrlKey(next);
      onSyncSearchParams?.(next);
    },
    [onSyncSearchParams],
  );

  const abortInFlightSearches = useCallback(() => {
    searchSeqRef.current += 1;
    searchAbortRef.current?.abort();
    expandAbortRef.current?.abort();
    inFlightMetaRef.current = null;
    pendingResultsRef.current = [];
    pendingRankingRef.current = null;
    pendingAiRankingRef.current = null;
    setPendingMoreCount(0);
    setSearching(false);
    setExpandingFormat(false);
  }, []);

  const abortIncompatibleSearch = useCallback(
    (qText: string, targetCat: CategoryKey, deepFlag: boolean, isVaultOpen: boolean) => {
      if (
        inFlightMetaRef.current &&
        !canReuseFetchedSet(inFlightMetaRef.current, qText, targetCat, deepFlag, isVaultOpen)
      ) {
        abortInFlightSearches();
      }
    },
    [abortInFlightSearches],
  );

  const applyPendingResults = useCallback(() => {
    const queued = pendingResultsRef.current;
    const nextRanking = pendingRankingRef.current;
    const nextAi = pendingAiRankingRef.current;
    if (queued.length === 0 && !nextRanking) return;

    userAcceptedUpdateRef.current = true;
    const isVaultOpen = vaultUnlockedRef.current;
    const safeQueued = isVaultOpen ? queued : queued.filter((r) => !isAdultResultRow(r));
    const { merged } = mergeSearchResults(latestRawResultsRef.current, safeQueued);
    latestRawResultsRef.current = merged;
    setLockedOrder(null);
    setRawResults(merged);
    if (nextRanking && nextRanking.length > 0) {
      setAppliedRanking(nextRanking);
    }
    if (nextAi && !userPickedAiRef.current) {
      setAiRanking(nextAi);
    }
    pendingResultsRef.current = [];
    pendingRankingRef.current = null;
    pendingAiRankingRef.current = null;
    setPendingMoreCount(0);
  }, []);

  // The grab toast clears itself; errors stay until dismissed.
  useEffect(() => {
    if (!grabNotice || /fail|error/i.test(grabNotice)) return;
    const t = window.setTimeout(() => setGrabNotice(null), 6000);
    return () => window.clearTimeout(t);
  }, [grabNotice]);

  const runPostSearchFallback = useCallback(
    async (
      trimmed: string,
      cat: CategoryKey,
      deepFlag: boolean,
      seq: number,
      isPrefetch = false,
    ) => {
      let aborted = false;
      const req = dispatchReq(
        muuviesApi.endpoints.searchMedia.initiate(
          {
            query: trimmed,
            category: cat,
            format_filter: 'all',
            sort_by: 'smart',
            deep: deepFlag,
            page: 1,
            page_size: MAX_CLIENT_RESULTS,
            ...(isPrefetch ? { prefetch: true } : {}),
          },
          { forceRefetch: true, subscribe: false },
        ),
      );
      const settled = req.then(
        () => {},
        () => {},
      );
      const handle: AbortHandle = {
        abort: () => {
          aborted = true;
          req.abort();
        },
        isAborted: () => aborted || seq !== searchSeqRef.current,
        settled,
      };
      searchAbortRef.current = handle;

      try {
        const res = await req.unwrap();
        if (handle.isAborted()) return;

        const isVaultOpen = vaultUnlockedRef.current;
        if (!isVaultOpen && cat === 'adult') return;

        const safeItems = isVaultOpen
          ? res.results || []
          : (res.results || []).filter((r) => !isAdultResultRow(r));

        const nextMeta: FetchedSetMeta = {
          query: trimmed.toLowerCase(),
          rawQuery: trimmed,
          category: cat,
          deep: deepFlag,
          vaultUnlocked: isVaultOpen,
        };
        fetchedMetaRef.current = nextMeta;
        latestRawResultsRef.current = safeItems;
        setFetchedMeta(nextMeta);
        setRawResults(safeItems);
        setAppliedRanking(null);
        setLockedOrder(null);
        setExpandedFormats([]);
        setResultsCategory((res.category || cat).toLowerCase());
        setAiRanking(res.ai_ranking ?? null);
        setHasSearched(true);
      } catch (err) {
        if (handle.isAborted()) return;
        const msg =
          err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
            ? err.message
            : 'Search failed.';
        setSearchError(msg);
      } finally {
        if (!handle.isAborted()) {
          inFlightMetaRef.current = null;
          setSearching(false);
        }
      }
    },
    [dispatchReq],
  );

  const runSearch = useCallback(
    async (
      qText: string,
      cat: CategoryKey,
      deepFlag: boolean,
      targetPage = 1,
      fmt: FormatKey = formatFilter,
      sort: SortKey = sortBy,
      syncUrl = true,
      isPrefetch = false,
    ) => {
      const trimmed = qText.trim();
      if (!trimmed) return;

      if (syncUrl && !isPrefetch) {
        syncUrlParams({ q: trimmed, cat, fmt, sort, page: targetPage });
      }
      dispatch({ type: 'SET_PAGE', page: targetPage });

      const prevSearch = searchAbortRef.current;
      prevSearch?.abort();
      expandAbortRef.current?.abort();
      setExpandingFormat(false);
      pendingResultsRef.current = [];
      pendingRankingRef.current = null;
      pendingAiRankingRef.current = null;
      userPickedAiRef.current = false;
      userAcceptedUpdateRef.current = false;
      setPendingMoreCount(0);
      setAppliedRanking(null);
      setLockedOrder(null);
      const seq = ++searchSeqRef.current;

      // Set before any await so an edit can tell which search is running.
      inFlightMetaRef.current = {
        query: trimmed.toLowerCase(),
        rawQuery: trimmed,
        category: cat,
        deep: deepFlag,
        vaultUnlocked: vaultUnlockedRef.current,
      };
      activeTypePrefetchRef.current = isPrefetch;
      setLiveSearching(isPrefetch);

      onBeforeSearch?.(trimmed, cat);
      if (!isPrefetch) {
        setSuggestOpen(false);
        setActiveSuggestIdx(-1);
      }
      setSearching(true);
      setSearchError(null);
      setAiRanking(null);
      setAiError(null);
      setGrabNotice(null);

      if (prevSearch?.settled) {
        await prevSearch.settled;
        if (seq !== searchSeqRef.current) return;
      }

      // Use POST /api/search when EventSource is unavailable or for vault-scoped Adult searches
      // so Adult queries stay in the JSON body and never appear in GET query strings.
      const supportsEventSource =
        typeof window !== 'undefined' && typeof window.EventSource === 'function' && cat !== 'adult';
      if (!supportsEventSource) {
        await runPostSearchFallback(trimmed, cat, deepFlag, seq, isPrefetch);
        return;
      }

      const streamParams = new URLSearchParams({
        q: trimmed,
        cat,
        deep: deepFlag ? 'true' : 'false',
        ...(isPrefetch ? { prefetch: '1' } : {}),
      });
      const es = new window.EventSource(`/api/search/stream?${streamParams.toString()}`);

      let aborted = false;
      let receivedAnyEvent = false;
      let hasPaintedRows = false;
      let rafId: number | null = null;

      const cancelPaintTimer = () => {
        if (rafId !== null && typeof window !== 'undefined') {
          window.cancelAnimationFrame(rafId);
          rafId = null;
        }
      };

      const hasVisibleMatch = (items: SearchResultItem[]): boolean => {
        const { category: curCat, formatFilter: curFmt } = activeFilterRef.current;
        const safeFmt: FormatKey = curFmt === 'vr' && !vaultUnlockedRef.current ? 'all' : curFmt;
        return items.some(
          (item) => matchesClientCategory(item, curCat, cat) && matchesFormatFilter(item, safeFmt),
        );
      };

      const markPaintedAfterFrame = () => {
        if (hasPaintedRows || rafId !== null) return;
        if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
          rafId = window.requestAnimationFrame(() => {
            rafId = null;
            hasPaintedRows = true;
          });
        } else {
          hasPaintedRows = true;
        }
      };

      const closeStream = () => {
        cancelPaintTimer();
        es.close();
      };

      const handle: AbortHandle = {
        abort: () => {
          aborted = true;
          closeStream();
        },
        isAborted: () => aborted || seq !== searchSeqRef.current,
      };
      searchAbortRef.current = handle;

      es.addEventListener('local', (evt: MessageEvent<string>) => {
        if (handle.isAborted()) return;
        receivedAnyEvent = true;
        let payload: SseLocalPayload;
        try {
          payload = JSON.parse(evt.data) as SseLocalPayload;
        } catch {
          return;
        }
        const isVaultOpen = vaultUnlockedRef.current;
        const safeItems = isVaultOpen
          ? payload.results || []
          : (payload.results || []).filter((r) => !isAdultResultRow(r));

        const nextMeta: FetchedSetMeta = {
          query: trimmed.toLowerCase(),
          rawQuery: trimmed,
          category: cat,
          deep: deepFlag,
          vaultUnlocked: isVaultOpen,
        };
        fetchedMetaRef.current = nextMeta;
        latestRawResultsRef.current = safeItems;
        setFetchedMeta(nextMeta);
        setRawResults(safeItems);
        setExpandedFormats([]);
        setResultsCategory((payload.category || cat).toLowerCase());
        setAiRanking(payload.ai_ranking ?? null);
        setHasSearched(true);
        if (hasVisibleMatch(safeItems)) {
          markPaintedAfterFrame();
        }
      });

      es.addEventListener('batch', (evt: MessageEvent<string>) => {
        if (handle.isAborted()) return;
        receivedAnyEvent = true;
        let payload: SseBatchPayload;
        try {
          payload = JSON.parse(evt.data) as SseBatchPayload;
        } catch {
          return;
        }
        const isVaultOpen = vaultUnlockedRef.current;

        const batchItems = isVaultOpen
          ? payload.results || []
          : (payload.results || []).filter((r) => !isAdultResultRow(r));
        if (batchItems.length === 0) return;

        if (!hasPaintedRows) {
          const { merged } = mergeSearchResults(latestRawResultsRef.current, batchItems);
          latestRawResultsRef.current = merged;
          setRawResults(merged);
          setHasSearched(true);
          if (hasVisibleMatch(merged)) {
            markPaintedAfterFrame();
          }
        } else {
          // Refresh already-rendered cached rows in place (clearing "last seen N min ago") without shifting order.
          const { nextRendered, refreshed, remainingIncoming } = refreshCachedRowsInPlace(
            latestRawResultsRef.current,
            batchItems,
          );
          if (refreshed) {
            setLockedOrder((prev) => prev ?? displayedKeysRef.current);
            latestRawResultsRef.current = nextRendered;
            setRawResults(nextRendered);
          }
          if (remainingIncoming.length > 0) {
            const nextPending = collectNewPendingResults(
              latestRawResultsRef.current,
              pendingResultsRef.current,
              remainingIncoming,
            );
            pendingResultsRef.current = nextPending;
            setPendingMoreCount(nextPending.length);
          }
        }
      });

      es.addEventListener('done', (evt: MessageEvent<string>) => {
        if (handle.isAborted()) return;
        receivedAnyEvent = true;
        closeStream();
        let payload: SseDonePayload;
        try {
          payload = JSON.parse(evt.data) as SseDonePayload;
        } catch {
          payload = {};
        }
        const ranking = Array.isArray(payload.ranking) ? payload.ranking : null;
        const doneAi = payload.ai_ranking ?? null;

        if (pendingResultsRef.current.length > 0) {
          pendingRankingRef.current = ranking;
          pendingAiRankingRef.current = doneAi;
        } else {
          if ((!hasPaintedRows || userAcceptedUpdateRef.current) && ranking && ranking.length > 0) {
            setLockedOrder(null);
            setAppliedRanking(ranking);
          }
          if (doneAi && !userPickedAiRef.current) {
            setAiRanking((prev) => prev ?? doneAi);
          }
        }
        setHasSearched(true);
        inFlightMetaRef.current = null;
        setSearching(false);
      });

      es.onerror = () => {
        if (handle.isAborted()) return;
        closeStream();
        if (!receivedAnyEvent) {
          // A live search the user has since submitted no longer counts as a prefetch.
          void runPostSearchFallback(trimmed, cat, deepFlag, seq, isPrefetch && activeTypePrefetchRef.current);
          return;
        }
        inFlightMetaRef.current = null;
        setSearchError('Search stream interrupted — results may be incomplete.');
        setSearching(false);
      };
    },
    [formatFilter, sortBy, onBeforeSearch, syncUrlParams, runPostSearchFallback],
  );

  // Submit from the search box. If the same search is already streaming from typing, keep it
  // and commit it to the URL instead of asking every indexer again.
  const submitSearch = useCallback(
    (qText: string) => {
      const target = { query: qText, category, deep, vaultUnlocked: vaultUnlockedRef.current };
      if (activeTypePrefetchRef.current && canCommitLiveSearch(inFlightMetaRef.current, target)) {
        activeTypePrefetchRef.current = false;
        setLiveSearching(false);
        setSuggestOpen(false);
        setActiveSuggestIdx(-1);
        syncUrlParams({ q: qText.trim(), cat: category, fmt: formatFilter, sort: sortBy, page: 1 });
        return;
      }
      void runSearch(qText, category, deep, 1, formatFilter, sortBy);
    },
    [category, deep, formatFilter, sortBy, runSearch, syncUrlParams],
  );

  // Instant client-side category, format, sort, and page controls
  const selectCategory = useCallback(
    (nextCat: CategoryKey, nextFmt: FormatKey) => {
      setLockedOrder(null);
      dispatch({ type: 'SET_CATEGORY', category: nextCat, formatFilter: nextFmt });
      const trimmed = query.trim();
      if (!trimmed) return;
      if (canReuseFetchedSet(fetchedMetaRef.current, trimmed, nextCat, deep, vaultUnlocked)) {
        abortIncompatibleSearch(trimmed, nextCat, deep, vaultUnlocked);
        syncUrlParams({ q: trimmed, cat: nextCat, fmt: nextFmt, sort: sortBy, page: 1 });
        return;
      }
      void runSearch(trimmed, nextCat, deep, 1, nextFmt, sortBy);
    },
    [query, deep, vaultUnlocked, sortBy, abortIncompatibleSearch, syncUrlParams, runSearch],
  );

  const selectFormat = useCallback(
    (nextFmt: FormatKey) => {
      setLockedOrder(null);
      dispatch({ type: 'SET_FORMAT', formatFilter: nextFmt });
      const trimmed = query.trim();
      if (!trimmed) return;
      if (canReuseFetchedSet(fetchedMetaRef.current, trimmed, category, deep, vaultUnlocked)) {
        abortIncompatibleSearch(trimmed, category, deep, vaultUnlocked);
        syncUrlParams({ q: trimmed, cat: category, fmt: nextFmt, sort: sortBy, page: 1 });
        return;
      }
      void runSearch(trimmed, category, deep, 1, nextFmt, sortBy);
    },
    [query, category, deep, vaultUnlocked, sortBy, abortIncompatibleSearch, syncUrlParams, runSearch],
  );

  const selectSort = useCallback(
    (nextSort: SortKey) => {
      setLockedOrder(null);
      dispatch({ type: 'SET_SORT', sortBy: nextSort });
      const trimmed = query.trim();
      if (!trimmed) return;
      if (canReuseFetchedSet(fetchedMetaRef.current, trimmed, category, deep, vaultUnlocked)) {
        abortIncompatibleSearch(trimmed, category, deep, vaultUnlocked);
        syncUrlParams({ q: trimmed, cat: category, fmt: formatFilter, sort: nextSort, page: 1 });
        return;
      }
      void runSearch(trimmed, category, deep, 1, formatFilter, nextSort);
    },
    [query, category, deep, vaultUnlocked, formatFilter, abortIncompatibleSearch, syncUrlParams, runSearch],
  );

  const selectPage = useCallback(
    (nextPage: number) => {
      const clamped = Math.max(1, Math.min(nextPage, totalPages));
      dispatch({ type: 'SET_PAGE', page: clamped });
      const trimmed = query.trim();
      if (trimmed) {
        syncUrlParams({ q: trimmed, cat: category, fmt: formatFilter, sort: sortBy, page: clamped });
      }
    },
    [totalPages, query, category, formatFilter, sortBy, syncUrlParams],
  );

  const expandFormatSearch = useCallback(async () => {
    const baseMeta = fetchedMetaRef.current;
    const isVaultOpen = vaultUnlockedRef.current;
    if (
      !baseMeta ||
      searching ||
      expandingFormat ||
      !canExpandFormat(effectiveFormat, isVaultOpen)
    ) {
      return;
    }

    expandAbortRef.current?.abort();
    let aborted = false;
    setExpandingFormat(true);
    setSearchError(null);

    const req = dispatchReq(
      muuviesApi.endpoints.searchMedia.initiate(
        {
          query: baseMeta.rawQuery,
          category: baseMeta.category,
          format_filter: effectiveFormat,
          expand_format: true,
          sort_by: 'smart',
          deep: baseMeta.deep,
          page: 1,
          page_size: MAX_CLIENT_RESULTS,
        },
        { forceRefetch: true, subscribe: false },
      ),
    );
    const handle: AbortHandle = {
      abort: () => {
        aborted = true;
        req.abort();
      },
      isAborted: () => aborted,
    };
    expandAbortRef.current = handle;

    try {
      const res = await req.unwrap();
      if (handle.isAborted()) return;
      const currentMeta = fetchedMetaRef.current;
      if (
        !currentMeta ||
        currentMeta.query !== baseMeta.query ||
        currentMeta.category !== baseMeta.category ||
        currentMeta.deep !== baseMeta.deep
      ) {
        return;
      }
      const stillVaultOpen = vaultUnlockedRef.current;
      if (!stillVaultOpen && (baseMeta.category === 'adult' || effectiveFormat === 'vr')) return;

      const incoming = stillVaultOpen
        ? res.results || []
        : (res.results || []).filter((r) => !isAdultResultRow(r));

      const { merged, added } = mergeSearchResults(latestRawResultsRef.current, incoming);
      latestRawResultsRef.current = merged;
      setLockedOrder(null);
      setRawResults(merged);
      if (pendingResultsRef.current.length > 0) {
        const remainingPending = collectNewPendingResults(merged, [], pendingResultsRef.current);
        pendingResultsRef.current = remainingPending;
        setPendingMoreCount(remainingPending.length);
      }
      setExpandedFormats((prev) => (prev.includes(effectiveFormat) ? prev : [...prev, effectiveFormat]));
      const label = formatExpandLabel(effectiveFormat);
      if (added > 0) {
        dispatch({ type: 'SET_PAGE', page: 1 });
        syncUrlParams({
          q: baseMeta.rawQuery,
          cat: category,
          fmt: effectiveFormat,
          sort: sortBy,
          page: 1,
        });
        setGrabNotice(`Added ${added} more ${label} release${added === 1 ? '' : 's'}.`);
      } else {
        setGrabNotice(`No additional ${label} releases found.`);
      }
    } catch (err) {
      if (handle.isAborted()) return;
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : 'Expanded search failed.';
      setSearchError(msg);
    } finally {
      if (!handle.isAborted()) {
        setExpandingFormat(false);
      }
    }
  }, [searching, expandingFormat, effectiveFormat, category, sortBy, dispatchReq, syncUrlParams]);

  // Sync URL search params (initial load on /search?q=..., refresh, and Back/Forward)
  useEffect(() => {
    const incomingQ = (urlSearch?.q ?? '').trim();
    const incomingCat = urlSearch?.cat ?? 'all';
    const incomingFmt = urlSearch?.fmt ?? 'all';
    const incomingSort = urlSearch?.sort ?? 'smart';
    const incomingPage = urlSearch?.page && urlSearch.page > 1 ? urlSearch.page : 1;
    const incomingKey = buildUrlKey({
      q: incomingQ,
      cat: incomingCat,
      fmt: incomingFmt,
      sort: incomingSort,
      page: incomingPage,
    });
    if (incomingKey === lastUrlKeyRef.current) return;
    lastUrlKeyRef.current = incomingKey;

    dispatch({
      type: 'SET_FROM_URL',
      query: incomingQ,
      category: incomingCat,
      formatFilter: incomingFmt,
      sortBy: incomingSort,
      page: incomingPage,
    });

    if (incomingQ) {
      if (canReuseFetchedSet(fetchedMetaRef.current, incomingQ, incomingCat, deep, vaultUnlockedRef.current)) {
        setLockedOrder(null);
        abortIncompatibleSearch(incomingQ, incomingCat, deep, vaultUnlockedRef.current);
        return;
      }
      void runSearch(incomingQ, incomingCat, deep, incomingPage, incomingFmt, incomingSort, false);
    } else {
      abortInFlightSearches();
      setRawResults([]);
      setAppliedRanking(null);
      setLockedOrder(null);
      fetchedMetaRef.current = null;
      setFetchedMeta(null);
      setExpandedFormats([]);
      setHasSearched(false);
      setAiRanking(null);
      setSearchError(null);
    }
  }, [urlSearch?.q, urlSearch?.cat, urlSearch?.fmt, urlSearch?.sort, urlSearch?.page, deep, abortIncompatibleSearch, abortInFlightSearches, runSearch]);

  // Run search automatically when initialQuery prop updates to a new non-empty value
  useEffect(() => {
    const trimmed = initialQuery.trim();
    if (trimmed && trimmed !== lastInitialQueryRef.current) {
      lastInitialQueryRef.current = trimmed;
      dispatch({ type: 'SET_QUERY', query: trimmed });
      void runSearch(trimmed, category, deep, 1);
    }
  }, [initialQuery, category, deep, runSearch]);

  // Security: when vaultUnlocked transitions to false, drop adult suggestions/results immediately.
  const prevVaultUnlockedRef = useRef(vaultUnlocked);
  useEffect(() => {
    const wasUnlocked = prevVaultUnlockedRef.current;
    prevVaultUnlockedRef.current = vaultUnlocked;
    if (vaultUnlocked) return;

    if (wasUnlocked && (category === 'adult' || formatFilter === 'vr')) {
      searchAbortRef.current?.abort();
      expandAbortRef.current?.abort();
      setSearching(false);
      setExpandingFormat(false);
    }
    onVaultLockedCleanup?.(category === 'adult');
    setSuggestions((prev) => (prev.length === 0 ? prev : []));
    setExpandedFormats((prev) => (prev.includes('vr') ? prev.filter((f) => f !== 'vr') : prev));
    if (formatFilter === 'vr' || category === 'adult') {
      dispatch({ type: 'VAULT_LOCKED' });
    }
    if (category === 'adult' || fetchedMetaRef.current?.category === 'adult') {
      setRawResults([]);
      pendingResultsRef.current = [];
      pendingRankingRef.current = null;
      pendingAiRankingRef.current = null;
      setPendingMoreCount(0);
      setAppliedRanking(null);
      fetchedMetaRef.current = null;
      setFetchedMeta(null);
      setAiRanking(null);
    } else {
      const current = latestRawResultsRef.current;
      const kept = current.filter((r) => !isAdultResultRow(r));
      if (kept.length !== current.length) {
        setRawResults(kept);
      }
      const keptPending = pendingResultsRef.current.filter((r) => !isAdultResultRow(r));
      if (keptPending.length !== pendingResultsRef.current.length) {
        pendingResultsRef.current = keptPending;
        setPendingMoreCount(keptPending.length);
      }
      if (fetchedMetaRef.current?.vaultUnlocked) {
        const updatedMeta = { ...fetchedMetaRef.current, vaultUnlocked: false };
        fetchedMetaRef.current = updatedMeta;
        setFetchedMeta(updatedMeta);
      }
    }
  }, [vaultUnlocked, category, formatFilter, onVaultLockedCleanup]);

  // Suggestions fetch with AbortController for q.length >= 2
  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      suggestAbortRef.current?.abort();
      setSuggestions([]);
      setActiveSuggestIdx(-1);
      return;
    }

    const timer = window.setTimeout(() => {
      suggestAbortRef.current?.abort();
      let aborted = false;
      const req = dispatchReq(
        muuviesApi.endpoints.suggestMedia.initiate(trimmed, {
          forceRefetch: true,
          subscribe: false,
        }),
      );
      const handle: AbortHandle = {
        abort: () => {
          aborted = true;
          req.abort();
        },
        isAborted: () => aborted,
      };
      suggestAbortRef.current = handle;

      req
        .unwrap()
        .then((items) => {
          if (handle.isAborted()) return;
          const safeItems = vaultUnlockedRef.current
            ? items
            : items.filter((s) => !isAdultCategory(s.category));
          setSuggestions(safeItems);
          setActiveSuggestIdx(-1);
        })
        .catch(() => {
          if (!handle.isAborted()) {
            setSuggestions([]);
          }
        });
    }, 150);

    return () => {
      window.clearTimeout(timer);
      suggestAbortRef.current?.abort();
    };
  }, [dispatchReq, query, vaultUnlocked]);

  // Cancel a running live search only when the user changes what is being searched. Suggestion,
  // focus and filter changes must not touch it. Runs before the trigger below.
  useEffect(() => {
    if (activeTypePrefetchRef.current) {
      abortIncompatibleSearch(query, category, deep, vaultUnlockedRef.current);
    }
  }, [query, category, deep, abortIncompatibleSearch]);

  // P14 Step 4: debounced search while typing (400ms, prefetch=1 so it stays out of search_logs).
  // Respects save-data/slow connections, Adult GET isolation, and active suggestion navigation.
  useEffect(() => {
    const canLiveSearch = shouldTriggerLiveSearch({
      query,
      category,
      suggestOpen,
      activeSuggestIdx,
      suggestions,
      lastFetchedQuery: fetchedMetaRef.current?.query ?? null,
      lastInFlightQuery: inFlightMetaRef.current?.query ?? null,
      skipForNetwork: shouldSkipLiveSearchForNetwork(),
    });
    if (!canLiveSearch) {
      return;
    }

    const timer = window.setTimeout(() => {
      const { formatFilter: curFmt } = activeFilterRef.current;
      void runSearch(query, category, deep, 1, curFmt, 'smart', false, true);
    }, LIVE_SEARCH_DEBOUNCE_MS);

    return () => window.clearTimeout(timer);
  }, [
    query,
    category,
    deep,
    suggestOpen,
    activeSuggestIdx,
    suggestions,
    runSearch,
  ]);

  // 180ms prefetch when navigating suggestions via arrow keys
  useEffect(() => {
    if (!suggestOpen || activeSuggestIdx < 0 || activeSuggestIdx >= suggestions.length) {
      return;
    }
    const target = suggestions[activeSuggestIdx];
    if (!target?.title) return;

    const timer = window.setTimeout(() => {
      prefetchAbortRef.current?.abort();
      const req = dispatchReq(
        muuviesApi.endpoints.searchMedia.initiate(
          {
            query: target.title,
            category,
            format_filter: 'all',
            sort_by: 'smart',
            deep,
            limit: 60,
            page: 1,
            page_size: MAX_CLIENT_RESULTS,
            prefetch: true,
          },
          { subscribe: false },
        ),
      );
      prefetchAbortRef.current = {
        abort: () => req.abort(),
        isAborted: () => false,
      };
    }, 180);

    return () => {
      window.clearTimeout(timer);
      prefetchAbortRef.current?.abort();
    };
  }, [dispatchReq, activeSuggestIdx, suggestOpen, suggestions, category, deep]);

  useEffect(() => {
    return () => {
      searchSeqRef.current += 1;
      searchAbortRef.current?.abort();
      expandAbortRef.current?.abort();
      suggestAbortRef.current?.abort();
      prefetchAbortRef.current?.abort();
    };
  }, []);

  const clearSearch = useCallback(() => {
    abortInFlightSearches();
    syncUrlParams({});
    onClearSearch?.();
    setRawResults([]);
    setAppliedRanking(null);
    fetchedMetaRef.current = null;
    setFetchedMeta(null);
    setExpandedFormats([]);
    setHasSearched(false);
    dispatch({ type: 'SET_QUERY', query: '' });
    setSuggestions([]);
    setSuggestOpen(false);
  }, [abortInFlightSearches, onClearSearch, syncUrlParams]);

  const handleRecommendOne = useCallback(async () => {
    if (category.toLowerCase() === 'adult' || filteredSortedResults.length === 0 || aiLoading) return;
    setAiLoading(true);
    setAiError(null);
    try {
      const res = await aiPickMutation({
        query: query.trim(),
        category,
        format_filter: effectiveFormat,
        candidates: filteredSortedResults.slice(0, 15),
      }).unwrap();
      userPickedAiRef.current = true;
      setAiRanking(res);
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
          ? err.message
          : 'AI recommendation failed.';
      setAiError(msg);
    } finally {
      setAiLoading(false);
    }
  }, [aiPickMutation, category, filteredSortedResults, aiLoading, query, effectiveFormat]);

  const handleQuickGrab = useCallback(
    async (item: SearchResultItem, stream = false) => {
      setGrabbingMap((prev) => ({ ...prev, [item.guid]: true }));
      setGrabNotice(null);
      try {
        const res = await quickGrabMutation({
          guid: item.guid,
          title: item.title,
          download_url: item.download_url,
          magnet_url: item.magnet_url,
          info_hash: item.info_hash,
          category: item.category || category,
          indexer: item.indexer,
          stream,
        }).unwrap();
        setGrabbedMap((prev) => ({ ...prev, [item.guid]: true }));
        if (stream && res.info_hash) {
          setGrabNotice(`Streaming "${item.title}". It downloads in order, so playback can start in a moment.`);
          onOpenPlayer(`qb:${res.info_hash.toLowerCase()}`, item.title);
        } else if (stream) {
          setGrabNotice(`Queued "${item.title}" in streaming mode. Open it from Downloads once it starts.`);
        } else {
          setGrabNotice(`Queued "${item.title}" via Quick Grab.`);
        }
      } catch (err) {
        const msg =
          err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
            ? err.message
            : 'Quick Grab failed.';
        setGrabNotice(msg);
      } finally {
        setGrabbingMap((prev) => ({ ...prev, [item.guid]: false }));
      }
    },
    [category, onOpenPlayer, quickGrabMutation],
  );

  const handleArrGrab = useCallback(
    async (item: SearchResultItem, fallbackCategory: string = resultsCategory) => {
      const rawCat = (item.category || '').trim();
      const effectiveCat = rawCat && rawCat.toLowerCase() !== 'other' ? rawCat : fallbackCategory;
      const target = resolveArrTarget(effectiveCat);
      const arrCategory = target === 'sonarr' ? 'TV Shows' : effectiveCat;
      setGrabbingMap((prev) => ({ ...prev, [item.guid]: true }));
      setGrabNotice(null);
      try {
        const res = await arrGrabMutation({
          guid: item.guid,
          title: item.title,
          download_url: item.download_url,
          magnet_url: item.magnet_url,
          info_hash: item.info_hash,
          category: arrCategory,
          indexer: item.indexer,
          target,
        }).unwrap();
        setGrabbedMap((prev) => ({ ...prev, [item.guid]: true }));
        // The server's message says whether the *arr app actually took the release.
        const serverMsg =
          res && typeof res === 'object' && 'message' in res && typeof res.message === 'string'
            ? res.message
            : '';
        setGrabNotice(serverMsg || `Sent "${item.title}" to ${target}.`);
      } catch (err) {
        const msg =
          err && typeof err === 'object' && 'message' in err && typeof err.message === 'string'
            ? err.message
            : 'Arr Grab failed.';
        setGrabNotice(msg);
      } finally {
        setGrabbingMap((prev) => ({ ...prev, [item.guid]: false }));
      }
    },
    [arrGrabMutation, resultsCategory],
  );

  return {
    query,
    category,
    formatFilter: effectiveFormat,
    sortBy,
    deep,
    page: effectivePage,
    dispatch,
    suggestions,
    suggestOpen,
    setSuggestOpen,
    activeSuggestIdx,
    setActiveSuggestIdx,
    results,
    filteredResults: filteredSortedResults,
    rawResultCount: rawResults.length,
    pendingMoreCount,
    resultsCategory,
    totalPages,
    totalFound,
    hasSearched,
    searching,
    liveSearching: searching && liveSearching,
    submitSearch,
    expandingFormat,
    formatExpanded: expandedFormats.includes(effectiveFormat),
    searchError,
    aiRanking: visibleAiRanking,
    aiLoading,
    aiError,
    grabbingMap,
    grabbedMap,
    grabNotice,
    setGrabNotice,
    runSearch,
    selectCategory,
    selectFormat,
    selectSort,
    selectPage,
    expandFormatSearch,
    applyPendingResults,
    clearSearch,
    handleRecommendOne,
    handleQuickGrab,
    handleArrGrab,
  };
}

import { useEffect, useState } from 'react';
import type { OnlineSubtitleHit } from '@/types/api';
import { onlineSubtitleQuery } from './subtitles';
import { getPreferredSubtitleLang } from './subtitlePrefs';

export interface OpenSubtitlesState {
  enabled: boolean;
  hits: OnlineSubtitleHit[];
  loading: boolean;
  error: string | null;
}

const IDLE: OpenSubtitlesState = { enabled: false, hits: [], loading: false, error: null };

/**
 * Online subtitle suggestions for the playing title. Never requests anything for adult titles (the server
 * decides this itself from the item id and refuses them too), and stays idle until `active` so the lookup only happens when the player is open.
 */
export function useOpenSubtitles(
  itemId: string | null,
  title: string,
  isAdult: boolean,
  active: boolean,
  lang?: string,
): OpenSubtitlesState {
  const effectiveLang = lang ?? getPreferredSubtitleLang();
  const [state, setState] = useState<OpenSubtitlesState>(IDLE);

  useEffect(() => {
    const query = isAdult || !active || !itemId ? null : onlineSubtitleQuery(title);
    if (!query) {
      setState(IDLE);
      return;
    }
    const params = new URLSearchParams({ item_id: itemId as string, q: query.q, lang: effectiveLang });
    if (query.season !== undefined) params.set('season', String(query.season));
    if (query.episode !== undefined) params.set('episode', String(query.episode));
    if (query.year !== undefined) params.set('year', String(query.year));

    const ctrl = new AbortController();
    setState({ enabled: true, hits: [], loading: true, error: null });
    fetch(`/api/subtitles/search?${params.toString()}`, { credentials: 'same-origin', signal: ctrl.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return (await res.json()) as { enabled: boolean; hits: OnlineSubtitleHit[] };
      })
      .then((data) => setState({ enabled: data.enabled, hits: data.hits, loading: false, error: null }))
      .catch((err: unknown) => {
        if (ctrl.signal.aborted) return;
        setState({ enabled: true, hits: [], loading: false, error: err instanceof Error ? err.message : 'failed' });
      });
    return () => ctrl.abort();
  }, [itemId, title, isAdult, active, effectiveLang]);

  return state;
}

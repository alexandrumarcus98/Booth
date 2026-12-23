import { useEffect, useState } from 'react';
import {
  SUBTITLE_LANGS,
  getPreferredSubtitleLang,
  setPreferredSubtitleLang,
} from '@/features/player/subtitlePrefs';
import type { OnlineSubtitleHit } from '@/types/api';

interface SubtitleFinderProps {
  title: string;
  year?: number | null;
  mediaType: string;
}

type Status = 'idle' | 'loading' | 'done' | 'off' | 'error';

/**
 * Subtitle lookup for the title shown in the search media card. The server resolves the title on TMDB itself
 * (adult titles are refused there), so this only sends the title text and the chosen language.
 */
export function SubtitleFinder({ title, year, mediaType }: SubtitleFinderProps) {
  const [open, setOpen] = useState(false);
  const [lang, setLang] = useState(getPreferredSubtitleLang);
  const [season, setSeason] = useState('');
  const [episode, setEpisode] = useState('');
  const [status, setStatus] = useState<Status>('idle');
  const [hits, setHits] = useState<OnlineSubtitleHit[]>([]);
  const isTv = mediaType === 'tv';

  useEffect(() => {
    if (!open) return;
    const params = new URLSearchParams({ item_id: `search:${title}`, q: title, lang });
    if (year) params.set('year', String(year));
    if (isTv && season) params.set('season', season);
    if (isTv && season && episode) params.set('episode', episode);
    const ctrl = new AbortController();
    setStatus('loading');
    fetch(`/api/subtitles/search?${params.toString()}`, {
      credentials: 'same-origin',
      signal: ctrl.signal,
    })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return (await res.json()) as { enabled: boolean; hits: OnlineSubtitleHit[] };
      })
      .then((data) => {
        setHits(data.hits);
        setStatus(data.enabled ? 'done' : 'off');
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setStatus('error');
      });
    return () => ctrl.abort();
  }, [open, title, year, lang, isTv, season, episode]);

  return (
    <div className="ws-subfind">
      <button
        type="button"
        className="bp-pill bp-pill-ghost"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        Subtitles
      </button>
      {open && (
        <div className="ws-subfind-panel">
          <div className="ws-subfind-controls">
            <label>
              <span className="bp-muted">Language</span>
              <select
                value={lang}
                onChange={(e) => {
                  const next = e.target.value;
                  setLang(next);
                  setPreferredSubtitleLang(next);
                }}
              >
                {SUBTITLE_LANGS.map(([code, name]) => (
                  <option key={code} value={code}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            {isTv && (
              <>
                <label>
                  <span className="bp-muted">Season</span>
                  <input
                    inputMode="numeric"
                    value={season}
                    onChange={(e) => setSeason(e.target.value.replace(/\D/g, '').slice(0, 2))}
                  />
                </label>
                <label>
                  <span className="bp-muted">Episode</span>
                  <input
                    inputMode="numeric"
                    value={episode}
                    onChange={(e) => setEpisode(e.target.value.replace(/\D/g, '').slice(0, 3))}
                  />
                </label>
              </>
            )}
          </div>
          {status === 'loading' && <p className="bp-muted">Searching subtitles…</p>}
          {status === 'off' && (
            <p className="bp-muted">Online subtitles are not set up on this server.</p>
          )}
          {status === 'error' && (
            <p className="bp-muted">Subtitle search is unavailable right now.</p>
          )}
          {status === 'done' && hits.length === 0 && (
            <p className="bp-muted">No subtitles found for this language.</p>
          )}
          {status === 'done' && hits.length > 0 && (
            <ul className="ws-subfind-list">
              {hits.slice(0, 12).map((h) => (
                <li key={h.file_id}>
                  <span className="ws-subfind-name" title={h.release}>
                    {h.release}
                    {h.hearing_impaired ? ' · SDH' : ''}
                    {h.ai_translated ? ' · AI' : ''}
                  </span>
                  <span className="ws-subfind-actions">
                    <a
                      className="bp-pill bp-pill-ghost"
                      href={h.url.replace('.vtt?', '.srt?')}
                      download={`${title}.${h.language || lang}.srt`}
                    >
                      .srt
                    </a>
                    <a
                      className="bp-pill bp-pill-ghost"
                      href={h.url}
                      download={`${title}.${h.language || lang}.vtt`}
                    >
                      .vtt
                    </a>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="bp-muted ws-subfind-note">
            Downloads count toward a daily limit (.srt and .vtt of the same file count once); searching does not.
          </p>
        </div>
      )}
    </div>
  );
}

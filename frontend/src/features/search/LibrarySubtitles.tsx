import { useCallback, useEffect, useState } from 'react';
import { apiFetch, ApiError } from '@/lib/api';
import { Modal } from '@/components/ui';
import {
  SUBTITLE_LANGS,
  getPreferredSubtitleLang,
  setPreferredSubtitleLang,
} from '@/features/player/subtitlePrefs';
import type { LibrarySubtitle, LibrarySubtitlesResponse } from '@/types/api';

interface LibrarySubtitlesProps {
  /** Service-qualified id such as `radarr:12`. Adult items never get this action. */
  itemId: string;
  title: string;
  year?: number | null;
  isShow: boolean;
}

type Status = 'loading' | 'done' | 'error';

/**
 * Per-file subtitle picker for a library item. Hits are ranked by how closely their release name matches the file,
 * and a pick is saved on the server so it is downloaded from the upstream only once.
 */
export function LibrarySubtitles({ itemId, title, year, isShow }: LibrarySubtitlesProps) {
  const [open, setOpen] = useState(false);
  const [lang, setLang] = useState(getPreferredSubtitleLang);
  const [season, setSeason] = useState('');
  const [episode, setEpisode] = useState('');
  const [status, setStatus] = useState<Status>('loading');
  const [data, setData] = useState<LibrarySubtitlesResponse | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [loose, setLoose] = useState(false);

  useEffect(() => {
    if (!open) return;
    const params = new URLSearchParams({ lang });
    if (loose) params.set('loose', 'true');
    if (year) params.set('year', String(year));
    if (isShow && season) params.set('season', season);
    if (isShow && season && episode) params.set('episode', episode);
    const ctrl = new AbortController();
    setStatus('loading');
    apiFetch<LibrarySubtitlesResponse>(`/api/subtitles/library/${itemId}?${params.toString()}`, {
      signal: ctrl.signal,
    })
      .then((res) => {
        setData(res);
        setStatus('done');
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setStatus('error');
      });
    return () => ctrl.abort();
  }, [open, itemId, year, lang, isShow, season, episode, reload, loose]);

  const save = useCallback(
    async (hit: LibrarySubtitle) => {
      if (!hit.token) return;
      setBusy(hit.file_id);
      setNotice(null);
      try {
        await apiFetch<LibrarySubtitle>(`/api/subtitles/library/${itemId}/save`, {
          method: 'POST',
          body: JSON.stringify({
            file_id: hit.file_id,
            token: hit.token,
            language: hit.language,
            release: hit.release,
            fps: hit.fps,
          }),
        });
        setReload((n) => n + 1);
      } catch (err) {
        setNotice(
          err instanceof ApiError && err.status === 429
            ? 'Daily subtitle limit reached. Try again tomorrow.'
            : 'Could not save that subtitle.',
        );
      } finally {
        setBusy(null);
      }
    },
    [itemId],
  );

  const fileBase = `${title}${year ? ` (${year})` : ''}`;
  const meta = (s: LibrarySubtitle) =>
    [s.fps ? `${s.fps} fps` : null, s.match > 0 ? `${s.match}% match` : null]
      .filter(Boolean)
      .join(' · ');

  return (
    <>
      <button
        type="button"
        className="bp-pill bp-pill-ghost ws-lib-subbtn"
        onClick={() => setOpen(true)}
        aria-label={`Subtitles for ${title}`}
      >
        Subtitles
      </button>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        label={`Subtitles for ${title}`}
        panelClassName="bp-modal-wide"
      >
        <div className="ws-subfind-panel ws-libsub">
          <h2 className="ws-libsub-title">{title}</h2>
          {data?.file_name ? (
            <p className="bp-muted ws-libsub-file" title={data.file_name}>
              Your file: {data.file_name}
            </p>
          ) : (
            <p className="bp-muted ws-libsub-file">
              File name unknown, so hits are not ranked by release.
            </p>
          )}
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
            {isShow && (
              <>
                <label>
                  <span className="bp-muted">Season</span>
                  <input
                    inputMode="numeric"
                    value={season}
                    placeholder={data?.season != null ? String(data.season) : ''}
                    onChange={(e) => setSeason(e.target.value.replace(/\D/g, '').slice(0, 2))}
                  />
                </label>
                <label>
                  <span className="bp-muted">Episode</span>
                  <input
                    inputMode="numeric"
                    value={episode}
                    placeholder={data?.episode != null ? String(data.episode) : ''}
                    onChange={(e) => setEpisode(e.target.value.replace(/\D/g, '').slice(0, 3))}
                  />
                </label>
              </>
            )}
          </div>

          {status === 'loading' && <p className="bp-muted">Loading subtitles…</p>}
          {status === 'error' && <p className="bp-muted">Subtitles are unavailable right now.</p>}
          {notice && <p className="bp-alert">{notice}</p>}

          {status === 'done' && data && (
            <>
              {(data.saved ?? []).length > 0 && (
                <>
                  <h3 className="ws-libsub-h">Saved on the server</h3>
                  <ul className="ws-subfind-list">
                    {(data.saved ?? []).map((s) => (
                      <li key={s.file_id}>
                        <span className="ws-subfind-name" title={s.release}>
                          {s.release || `Subtitle ${s.file_id}`}
                          <span className="bp-muted ws-libsub-meta">{meta(s)}</span>
                        </span>
                        <span className="ws-subfind-actions">
                          <a
                            className="bp-pill bp-pill-ghost"
                            href={s.srt_url ?? '#'}
                            download={`${fileBase}.${s.language || lang}.srt`}
                          >
                            .srt
                          </a>
                          <a
                            className="bp-pill bp-pill-ghost"
                            href={s.vtt_url ?? '#'}
                            download={`${fileBase}.${s.language || lang}.vtt`}
                          >
                            .vtt
                          </a>
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              )}

              <h3 className="ws-libsub-h">Online</h3>
              {!data.enabled && (
                <p className="bp-muted">Online subtitles are not set up on this server.</p>
              )}
              {data.enabled && data.online_error && (
                <p className="bp-muted">
                  Online search is unavailable right now. Saved subtitles still work.
                </p>
              )}
              {data.enabled && !data.online_error && (data.hits ?? []).length === 0 && (
                <p className="bp-muted">
                  No subtitles found whose release name contains this title.
                </p>
              )}
              {data.enabled && !data.online_error && !loose && (data.hidden ?? 0) > 0 && (
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  onClick={() => setLoose(true)}
                >
                  Show {data.hidden} unrelated result{data.hidden === 1 ? '' : 's'}
                </button>
              )}
              {(data.hits ?? []).length > 0 && (
                <ul className="ws-subfind-list">
                  {(data.hits ?? []).map((h) => (
                    <li key={h.file_id}>
                      <span className="ws-subfind-name" title={h.release}>
                        {h.release}
                        <span className="bp-muted ws-libsub-meta">{meta(h)}</span>
                      </span>
                      <button
                        type="button"
                        className="bp-pill bp-pill-ghost"
                        disabled={busy !== null}
                        onClick={() => void save(h)}
                      >
                        {busy === h.file_id ? 'Saving…' : 'Save'}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <p className="bp-muted ws-subfind-note">
                Saving uses one download from a shared daily allowance
                {data.daily_left != null ? ` (you have ${data.daily_left} left today)` : ''}. Saved
                subtitles are served from this server and cost nothing to download again.
              </p>
            </>
          )}
        </div>
      </Modal>
    </>
  );
}

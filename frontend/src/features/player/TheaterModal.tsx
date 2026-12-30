import { useEffect, useRef } from 'react';
import { BackIcon, useBackdropDismiss, useDialogEnter } from '@/components/ui';
import { onlineSubtitleLabel, subtitleOptionLabel } from './subtitles';
import { usePlayback } from './usePlayback';

interface TheaterModalProps {
  itemId: string | null;
  title: string;
  onClose: () => void;
}

export default function TheaterModal({
  itemId,
  title,
  onClose,
}: TheaterModalProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);

  const {
    videoRef,
    manifest,
    loading,
    error,
    usingDirectFallback,
    silentAudio,
    waitingNote,
    audioTracks,
    activeAudioTrack,
    selectAudioTrack,
    subtitleTracks,
    subtitleChoice,
    subtitleLabel,
    subtitleRaw,
    subtitleOffset,
    subtitleUrl,
    subtitleNotice,
    online,
    handleSubtitleChoice,
    handleSubtitleFile,
    shiftSubtitleOffset,
    saveProgress,
    handleClose,
    retryJellyfinHls,
  } = usePlayback({ itemId, title, onClose });

  // Keyboard shortcuts
  useEffect(() => {
    if (!itemId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') {
        if (e.key === 'Escape') {
          handleClose();
        }
        return;
      }

      const video = videoRef.current;
      switch (e.key) {
        case 'Escape':
          e.preventDefault();
          handleClose();
          break;
        case ' ':
          e.preventDefault();
          if (video) {
            if (video.paused) void video.play();
            else video.pause();
          }
          break;
        case 'ArrowLeft':
          e.preventDefault();
          if (video) video.currentTime = Math.max(0, video.currentTime - 10);
          break;
        case 'ArrowRight':
          e.preventDefault();
          if (video) video.currentTime = Math.min(video.duration || Infinity, video.currentTime + 10);
          break;
        case 'j':
        case 'J':
          e.preventDefault();
          if (video) video.currentTime = Math.max(0, video.currentTime - 30);
          break;
        case 'l':
        case 'L':
          e.preventDefault();
          if (video) video.currentTime = Math.min(video.duration || Infinity, video.currentTime + 30);
          break;
        case 'm':
        case 'M':
          e.preventDefault();
          if (video) video.muted = !video.muted;
          break;
        case 'f':
        case 'F':
          e.preventDefault();
          if (document.fullscreenElement) {
            void document.exitFullscreen();
          } else {
            void containerRef.current?.requestFullscreen?.();
          }
          break;
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [handleClose, itemId, videoRef]);

  const backdropDismiss = useBackdropDismiss(handleClose);
  useDialogEnter(backdropRef, containerRef, Boolean(itemId));

  if (!itemId) return null;

  return (
    <div
      ref={backdropRef}
      className="bp-theater-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`Theater Player: ${manifest?.title || title}`}
      onPointerDown={backdropDismiss.onPointerDown}
      onClick={backdropDismiss.onClick}
    >
      <div ref={containerRef} className="bp-theater">
        <header className="bp-theater-bar">
          <button type="button" className="bp-pill bp-pill-ghost" onClick={handleClose}>
            <BackIcon />
            <span>Back</span>
          </button>
          <div className="bp-theater-title">
            <h2>{manifest?.title || title}</h2>
            <p>
              {[manifest?.resolution, manifest?.hdr_format, usingDirectFallback ? 'Direct fallback' : null]
                .filter(Boolean)
                .join(' · ')}
            </p>
          </div>
        </header>

        {manifest?.dv_profile_notice ? (
          <div className="bp-alert" style={{ marginTop: '0.9rem' }}>
            Dolby Vision release detected. If colors look green/purple in browser playback, open in an external player
            (MPV / VLC / Infuse).
          </div>
        ) : null}

        {error ? (
          <div className="bp-alert" role="alert" style={{ marginTop: '0.9rem' }}>
            {error}
          </div>
        ) : null}

        {manifest?.downloading ? (
          <p className="bp-muted" role="status" style={{ marginTop: '0.9rem', fontSize: 14 }}>
            Still downloading ({manifest.download_progress ?? 0}% done,{' '}
            {manifest.playable_progress ?? 0}% playable from the start). It downloads in order, so playback
            pauses only if you catch up with it.
          </p>
        ) : null}

        {waitingNote ? (
          <p className="bp-muted" role="status" style={{ marginTop: '0.6rem', fontSize: 14 }}>
            {waitingNote}
          </p>
        ) : null}

        {silentAudio ? (
          <div className="bp-alert" role="alert" style={{ marginTop: '0.9rem' }}>
            No sound: this file's audio is probably Dolby or DTS, which browsers can't decode.{' '}
            {manifest?.hls_configured && usingDirectFallback ? (
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                style={{ marginLeft: '0.4rem' }}
                onClick={retryJellyfinHls}
              >
                Try Jellyfin's converted stream
              </button>
            ) : manifest?.vlc_url ? (
              <>
                Open it in VLC or Infuse below
                {manifest.downloading ? ', or wait until it finishes so Jellyfin can convert the audio' : ''}.
              </>
            ) : manifest?.downloading ? (
              <>Wait until it finishes downloading so Jellyfin can convert the audio.</>
            ) : null}
          </div>
        ) : null}

        {loading ? (
          <p className="bp-muted" style={{ marginTop: '1rem' }}>
            Preparing stream…
          </p>
        ) : null}

        <div className="bp-theater-stage">
          <video
            ref={videoRef}
            controls
            playsInline
            onTimeUpdate={() => void saveProgress(false)}
            onPause={() => void saveProgress(true)}
            onEnded={() => void saveProgress(true)}
          >
            {subtitleUrl ? (
              <track kind="subtitles" src={subtitleUrl} label={subtitleLabel || 'Local Subtitles'} default />
            ) : null}
          </video>
        </div>

        <div className="bp-row bp-theater-controls">
          <div className="bp-nav-actions">
            {audioTracks.length > 1 ? (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: '0.4rem', fontSize: 13 }}>
                <span className="bp-kicker">Audio</span>
                <select
                  className="bp-input"
                  style={{ height: 38, width: 'auto', fontSize: 13, padding: '0 0.9rem' }}
                  value={activeAudioTrack}
                  onChange={(e) => selectAudioTrack(Number(e.target.value))}
                >
                  {audioTracks.map((trk, idx) => (
                    <option key={trk.id ?? idx} value={idx}>
                      {trk.name || trk.lang || `Track ${idx + 1}`}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            <label style={{ display: 'inline-flex', alignItems: 'center', gap: '0.4rem', fontSize: 13 }}>
              <span className="bp-kicker">Subtitles</span>
              <select
                className="bp-input"
                style={{ height: 38, width: 'auto', maxWidth: '18rem', fontSize: 13, padding: '0 0.9rem' }}
                value={subtitleChoice}
                onChange={(e) => handleSubtitleChoice(e.target.value)}
              >
                <option value="off">Off</option>
                {subtitleTracks.map((track) => (
                  <option key={track.id} value={track.id} disabled={track.status === 'failed'}>
                    {subtitleOptionLabel(track)}
                  </option>
                ))}
                {subtitleChoice === 'local' ? <option value="local">{subtitleLabel || 'Loaded file'}</option> : null}
                {online.enabled && online.hits.length > 0 ? (
                  <optgroup label="Online (OpenSubtitles)">
                    {online.hits.slice(0, 8).map((hit) => (
                      <option key={hit.file_id} value={`os:${hit.file_id}`}>
                        {onlineSubtitleLabel(hit)}
                      </option>
                    ))}
                  </optgroup>
                ) : null}
              </select>
            </label>
            {online.loading ? <span className="bp-muted">Looking for online subtitles…</span> : null}
            {subtitleNotice ? <span className="bp-alert">{subtitleNotice}</span> : null}

            <label className="bp-pill bp-pill-ghost" style={{ cursor: 'pointer' }}>
              Load .vtt / .srt
              <input
                type="file"
                accept=".vtt,.srt"
                className="sr-only"
                onChange={(e) => handleSubtitleFile(e.target.files?.[0])}
              />
            </label>

            {subtitleRaw ? (
              <>
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  onClick={() => shiftSubtitleOffset(-0.5)}
                >
                  -0.5s
                </button>
                <span className="bp-tag">{subtitleOffset >= 0 ? `+${subtitleOffset}s` : `${subtitleOffset}s`}</span>
                <button
                  type="button"
                  className="bp-pill bp-pill-ghost"
                  onClick={() => shiftSubtitleOffset(0.5)}
                >
                  +0.5s
                </button>
              </>
            ) : null}
          </div>

          <div className="bp-nav-actions">
            {manifest?.vlc_url ? (
              <a href={manifest.vlc_url} className="bp-pill bp-pill-ghost">
                VLC
              </a>
            ) : null}
            {manifest?.mpv_url ? (
              <a href={manifest.mpv_url} className="bp-pill bp-pill-ghost">
                MPV
              </a>
            ) : null}
            {manifest?.infuse_url ? (
              <a href={manifest.infuse_url} className="bp-pill bp-pill-ghost">
                Infuse
              </a>
            ) : null}
          </div>
        </div>

        <p className="bp-muted bp-theater-keys">
          Shortcuts: Space Play/Pause · ←/→ ±10s · J/L ±30s · M Mute · F Fullscreen · Esc Close
        </p>
      </div>
    </div>
  );
}
